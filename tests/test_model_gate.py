from __future__ import annotations

import asyncio
import time

import httpx
import pytest

from app import agent, model_gate


def ok_response():
    return httpx.Response(200, json={}, request=httpx.Request("POST", "http://model/v1/chat/completions"))


async def slow(seconds, response=None):
    await asyncio.sleep(seconds)
    return response or ok_response()


@pytest.mark.asyncio
async def test_a_new_chat_gives_up_quickly_when_every_slot_is_taken(monkeypatch):
    monkeypatch.setenv("MODEL_QUEUE_SECONDS", "0.05")
    holder = asyncio.create_task(model_gate.call("ollama", lambda: slow(0.5)))
    await asyncio.sleep(0.01)

    started = time.monotonic()
    with model_gate.chat_budget(30), pytest.raises(model_gate.ModelBusy) as busy:
        await model_gate.call("ollama", lambda: slow(0))

    assert time.monotonic() - started < 0.3
    assert busy.value.retry_after_seconds >= 5
    assert "busy" in str(busy.value)
    holder.cancel()


@pytest.mark.asyncio
async def test_a_chat_already_answering_waits_for_its_next_slot(monkeypatch):
    monkeypatch.setenv("MODEL_QUEUE_SECONDS", "0.05")
    with model_gate.chat_budget(5):
        await model_gate.call("ollama", lambda: slow(0))  # admitted
        holder = asyncio.create_task(model_gate.call("ollama", lambda: slow(0.2)))
        await asyncio.sleep(0.01)

        response = await model_gate.call("ollama", lambda: slow(0))  # waits past the 0.05 s queue limit

    assert response.is_success
    await holder


@pytest.mark.asyncio
async def test_slots_follow_ollama_num_parallel(monkeypatch):
    monkeypatch.setenv("OLLAMA_NUM_PARALLEL", "2")
    monkeypatch.setenv("MODEL_QUEUE_SECONDS", "0.05")
    first = asyncio.create_task(model_gate.call("ollama", lambda: slow(0.3)))
    await asyncio.sleep(0.01)

    assert (await model_gate.call("ollama", lambda: slow(0))).is_success  # the second slot
    assert model_gate.status()["concurrency"] == 2
    await first


@pytest.mark.asyncio
async def test_each_provider_has_its_own_queue(monkeypatch):
    monkeypatch.setenv("MODEL_QUEUE_SECONDS", "0.05")
    holder = asyncio.create_task(model_gate.call("ollama", lambda: slow(0.3)))
    await asyncio.sleep(0.01)

    assert (await model_gate.call("openai", lambda: slow(0))).is_success
    holder.cancel()


@pytest.mark.parametrize(("env", "expected"), [
    ({}, {"ollama": 1, "groq": 4, "openai": 4}),
    ({"MODEL_CONCURRENCY_GROQ": "2", "MODEL_CONCURRENCY_OPENAI": "6"}, {"ollama": 1, "groq": 2, "openai": 6}),
    ({"MODEL_CONCURRENCY": "3"}, {"ollama": 3, "groq": 4, "openai": 4}),  # the unsuffixed name stays Ollama's
    ({"MODEL_CONCURRENCY_GROQ": "zero", "MODEL_CONCURRENCY_OPENAI": "0"}, {"ollama": 1, "groq": 4, "openai": 1}),
])
def test_each_provider_reads_its_own_concurrency(monkeypatch, env, expected):
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert {provider: model_gate.concurrency(provider) for provider in expected} == expected


@pytest.mark.asyncio
async def test_a_full_cloud_queue_turns_a_new_chat_away(monkeypatch):
    monkeypatch.setenv("MODEL_CONCURRENCY_GROQ", "1")
    monkeypatch.setenv("MODEL_QUEUE_SECONDS", "0.05")
    holder = asyncio.create_task(model_gate.call("groq", lambda: slow(0.5)))
    await asyncio.sleep(0.01)

    with model_gate.chat_budget(30), pytest.raises(model_gate.ModelBusy):
        await model_gate.call("groq", lambda: slow(0))
    assert model_gate.status()["providers"]["groq"] == {"concurrency": 1, "waiting": 0}
    holder.cancel()


@pytest.mark.asyncio
async def test_a_chat_admitted_by_one_provider_still_queues_for_another(monkeypatch):
    monkeypatch.setenv("MODEL_CONCURRENCY_OPENAI", "1")
    monkeypatch.setenv("MODEL_QUEUE_SECONDS", "0.05")
    holder = asyncio.create_task(model_gate.call("openai", lambda: slow(0.5)))
    await asyncio.sleep(0.01)

    with model_gate.chat_budget(30):
        await model_gate.call("groq", lambda: slow(0))  # admitted by Groq
        with pytest.raises(model_gate.ModelBusy):  # a failover to OpenAI waits only the queue time for its first slot
            await model_gate.call("openai", lambda: slow(0))
    holder.cancel()


def response(status, headers=None):
    return httpx.Response(status, headers=headers or {}, request=httpx.Request("POST", "http://model/v1/chat/completions"))


class Replies:
    """A model that answers each call with the next item, raising it when it is an exception."""

    def __init__(self, *items):
        self.items = list(items)
        self.calls = 0

    async def __call__(self):
        self.calls += 1
        item = self.items.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [429, 502, 503, 504])
async def test_a_transient_status_is_asked_again_once(status):
    model, told = Replies(response(status), ok_response()), []
    with model_gate.retry_listener(told.append):
        result = await model_gate.call("groq", model)

    assert result.is_success and model.calls == 2
    assert told == [{"reason": "model_retry", "detail": f"groq answered HTTP {status}; asked again after 0 s"}]


@pytest.mark.asyncio
async def test_a_second_failure_is_returned_as_it_is():
    model = Replies(response(503), response(503))
    assert (await model_gate.call("openai", model)).status_code == 503 and model.calls == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [400, 401, 500])
async def test_other_errors_are_not_retried(status):
    # 400 and 500 are usually the model's own malformed tool call, which the agent handles; 401 will not change.
    model = Replies(response(status))
    assert (await model_gate.call("groq", model)).status_code == status and model.calls == 1


@pytest.mark.asyncio
async def test_retry_after_is_honoured():
    model = Replies(response(429, {"Retry-After": "0.2"}), ok_response())
    started = time.monotonic()
    assert (await model_gate.call("groq", model)).is_success
    assert time.monotonic() - started >= 0.2


@pytest.mark.asyncio
async def test_a_long_retry_after_is_not_waited_for():
    model = Replies(response(429, {"Retry-After": str(model_gate.MAX_RETRY_WAIT_SECONDS + 40)}))
    assert (await model_gate.call("groq", model)).status_code == 429 and model.calls == 1


@pytest.mark.asyncio
async def test_no_retry_when_the_budget_has_no_room_for_it():
    model = Replies(response(503))
    with model_gate.chat_budget(model_gate.MIN_RETRY_SECONDS - 1):
        assert (await model_gate.call("groq", model)).status_code == 503
    assert model.calls == 1


@pytest.mark.asyncio
async def test_a_read_timeout_is_asked_again_and_a_second_one_raised():
    told = []
    with model_gate.retry_listener(told.append):
        assert (await model_gate.call("groq", Replies(httpx.ReadTimeout(""), ok_response()))).is_success
        with pytest.raises(httpx.ReadTimeout):
            await model_gate.call("groq", Replies(httpx.ReadTimeout(""), httpx.ReadTimeout("")))
    assert [item["reason"] for item in told] == ["model_retry", "model_retry"]


class SlowTimeout(Replies):
    """A model that hangs for ``seconds`` and then times out on reading."""

    def __init__(self, seconds):
        super().__init__()
        self.seconds = seconds

    async def __call__(self):
        self.calls += 1
        await asyncio.sleep(self.seconds)
        raise httpx.ReadTimeout("")


@pytest.mark.asyncio
async def test_a_timeout_is_not_retried_when_a_second_one_would_leave_no_room_to_fail_over():
    # Scaled down: a cloud call hangs for its 120 s read timeout in a 240 s budget. A retry of the same length
    # would end the chat in chat_deadline; raising at once lets agent.run_agent fail over with the time left.
    reserve = model_gate.FAILOVER_RESERVE_SECONDS
    model = SlowTimeout(0.2)
    with model_gate.chat_budget(reserve + 0.3), pytest.raises(httpx.ReadTimeout):
        await model_gate.call("openrouter", model)
    assert model.calls == 1
    model = SlowTimeout(0.2)
    with model_gate.chat_budget(reserve + 5), pytest.raises(httpx.ReadTimeout):
        await model_gate.call("openrouter", model)
    assert model.calls == 2
    assert agent.MIN_FAILOVER_SECONDS == reserve


@pytest.mark.asyncio
async def test_a_connect_timeout_is_not_retried():
    # The host is down or asleep: a second try only doubles the wait before the failover.
    model = Replies(httpx.ConnectTimeout(""))
    with pytest.raises(httpx.ConnectTimeout):
        await model_gate.call("ollama", model)
    assert model.calls == 1


@pytest.mark.asyncio
async def test_retry_can_be_turned_off():
    model = Replies(response(503))
    assert (await model_gate.call("groq", model, retry=False)).status_code == 503 and model.calls == 1


@pytest.mark.asyncio
async def test_the_slot_is_free_while_a_retry_waits(monkeypatch):
    monkeypatch.setenv("MODEL_CONCURRENCY_GROQ", "1")
    monkeypatch.setenv("MODEL_QUEUE_SECONDS", "0.1")
    waiting = asyncio.create_task(model_gate.call("groq", Replies(response(429, {"Retry-After": "0.4"}), ok_response())))
    await asyncio.sleep(0.05)

    with model_gate.chat_budget(30):  # a new chat gets the slot within its 0.1 s queue wait
        assert (await model_gate.call("groq", lambda: slow(0))).is_success
    assert (await waiting).is_success


@pytest.mark.parametrize(("headers", "expected"), [
    ({"Retry-After": "7"}, 7.0),
    ({"retry-after-ms": "1500", "Retry-After": "2"}, 1.5),
    ({"Retry-After": "soon"}, None),
    ({}, None),
])
def test_retry_after_is_read_as_seconds_or_milliseconds(headers, expected):
    assert model_gate.retry_after_seconds(response(429, headers)) == expected


def test_retry_after_may_be_an_http_date():
    from email.utils import formatdate

    seconds = model_gate.retry_after_seconds(response(503, {"Retry-After": formatdate(time.time() + 30, usegmt=True)}))
    assert 25 <= seconds <= 31


@pytest.mark.asyncio
async def test_the_chat_budget_cuts_a_call_off():
    with model_gate.chat_budget(0.05), pytest.raises(model_gate.DeadlineReached):
        await model_gate.call("ollama", lambda: slow(1))
    with model_gate.chat_budget(0), pytest.raises(model_gate.DeadlineReached):
        await model_gate.call("openai", lambda: slow(0))


@pytest.mark.asyncio
async def test_a_call_deadline_narrows_the_budget():
    with model_gate.chat_budget(30):
        with model_gate.call_deadline(time.monotonic() + 0.05), pytest.raises(model_gate.DeadlineReached):
            await model_gate.call("ollama", lambda: slow(1))
        assert model_gate.remaining() > 20  # the chat budget itself is untouched


@pytest.mark.asyncio
async def test_the_last_successful_answer_is_remembered():
    assert model_gate.status()["lastSuccessAt"] == {}
    failed = httpx.Response(500, request=httpx.Request("POST", "http://model"))

    await model_gate.call("ollama", lambda: slow(0, failed))
    assert model_gate.status()["lastSuccessAt"] == {}

    before = time.time() * 1000
    await model_gate.call("ollama", lambda: slow(0))
    assert model_gate.status()["lastSuccessAt"]["ollama"] >= before - 1


class OllamaClient:
    def __init__(self, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def post(self, url, headers=None, json=None):
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": "A budget plans spending."}}]},
                              request=httpx.Request("POST", url))

    async def get(self, url):
        return httpx.Response(200, json={"models": [{"name": "ca-mode", "context_length": 32768}]},
                              request=httpx.Request("GET", url))


@pytest.mark.asyncio
async def test_a_busy_model_ends_the_answer_with_model_busy(monkeypatch):
    monkeypatch.setenv("OLLAMA_MODEL", "ca-mode")
    monkeypatch.setenv("MODEL_QUEUE_SECONDS", "0.05")
    monkeypatch.setattr(agent.httpx, "AsyncClient", OllamaClient)
    holder = asyncio.create_task(model_gate.call("ollama", lambda: slow(0.5)))
    await asyncio.sleep(0.01)

    with model_gate.chat_budget(30), pytest.raises(agent.AgentRunError) as failed:
        await agent.run_agent("What is a budget?", "https://unused", None, [], "finance", "ollama")

    assert failed.value.code == "model_busy"
    assert failed.value.retry_after >= 5
    holder.cancel()


@pytest.mark.asyncio
async def test_wait_listener_is_told_when_the_slot_is_taken(monkeypatch):
    monkeypatch.setenv("MODEL_CONCURRENCY", "1")
    told = []
    holder = asyncio.create_task(model_gate.call("ollama", lambda: slow(0.1)))
    await asyncio.sleep(0.01)

    async def waiting_call():
        with model_gate.chat_budget(5), model_gate.wait_listener(lambda: told.append(1)):
            return await model_gate.call("ollama", lambda: slow(0))

    assert (await waiting_call()).is_success
    await holder
    assert told == [1]


@pytest.mark.asyncio
async def test_wait_listener_is_quiet_when_a_slot_is_free(monkeypatch):
    monkeypatch.setenv("MODEL_CONCURRENCY", "1")
    told = []
    with model_gate.chat_budget(5), model_gate.wait_listener(lambda: told.append(1)):
        await model_gate.call("ollama", lambda: slow(0))
    assert told == []


@pytest.mark.asyncio
async def test_a_failing_wait_listener_never_fails_the_call(monkeypatch):
    monkeypatch.setenv("MODEL_CONCURRENCY", "1")
    holder = asyncio.create_task(model_gate.call("ollama", lambda: slow(0.1)))
    await asyncio.sleep(0.01)

    def broken():
        raise RuntimeError("boom")

    with model_gate.chat_budget(5), model_gate.wait_listener(broken):
        response = await model_gate.call("ollama", lambda: slow(0))
    await holder
    assert response.is_success


@pytest.mark.asyncio
async def test_cloud_providers_never_call_the_wait_listener(monkeypatch):
    monkeypatch.setenv("MODEL_CONCURRENCY", "1")
    told = []
    holder = asyncio.create_task(model_gate.call("ollama", lambda: slow(0.1)))
    await asyncio.sleep(0.01)
    with model_gate.wait_listener(lambda: told.append(1)):
        await model_gate.call("openai", lambda: slow(0))
    await holder
    assert told == []
