"""app/error_reports.py: Sentry stays off without a DSN, and what it sends carries no user data."""

from __future__ import annotations

import json
import logging

import pytest
import sentry_sdk
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sentry_sdk.envelope import Envelope
from sentry_sdk.transport import Transport

from app import error_reports

PAN = "ABCDE1234F"
TOKEN = "tok_live_9f8e7d6c5b4a"
COOKIE = "session-cookie-5a4b3c2d1e"
MESSAGE = "my PAN is ABCDE1234F, what is my net worth of 12,34,567"
CHAT_ID = "chat7f3e9a1b"
EMAIL = "someone@example.com"
SECRETS = (PAN, TOKEN, COOKIE, MESSAGE, "net worth", CHAT_ID, EMAIL, "12,34,567")


class CapturingTransport(Transport):
    def __init__(self, options=None):
        super().__init__(options)
        self.envelopes: list[Envelope] = []

    def capture_envelope(self, envelope: Envelope) -> None:
        self.envelopes.append(envelope)

    def text(self) -> str:
        return "\n".join(envelope.serialize().decode("utf-8", "replace") for envelope in self.envelopes)

    def items(self, kind: str) -> list[dict]:
        return [item.payload.json for envelope in self.envelopes for item in envelope.items
                if item.type == kind and item.payload.json is not None]


@pytest.fixture
def sentry(monkeypatch):
    monkeypatch.delenv("SENTRY_DSN", raising=False)
    monkeypatch.setattr(error_reports, "_started", False)  # put back after the test
    monkeypatch.setenv("SENTRY_RELEASE", "sha-1234567")
    monkeypatch.setenv("SENTRY_TRACES_SAMPLE_RATE", "1.0")
    transport = CapturingTransport()
    assert error_reports.init(dsn="https://public@sentry.invalid/1", transport=transport)
    yield transport
    sentry_sdk.get_client().close()
    sentry_sdk.init()


def test_off_without_a_dsn(monkeypatch):
    monkeypatch.delenv("SENTRY_DSN", raising=False)
    assert error_reports.init() is False
    assert not sentry_sdk.get_client().is_active()
    error_reports.capture(ValueError(MESSAGE))  # a no-op without init()


def test_capture_sends_a_caught_error_as_its_type_only(sentry):
    try:
        raise KeyError(MESSAGE)
    except KeyError as error:
        error_reports.capture(error)
    sentry_sdk.flush()
    [event] = sentry.items("event")
    assert [value["type"] for value in event["exception"]["values"]] == ["KeyError"]
    for secret in SECRETS:
        assert secret not in sentry.text()


def test_release_and_sampling_from_env(monkeypatch):
    monkeypatch.delenv("SENTRY_RELEASE", raising=False)
    monkeypatch.setenv("APP_REVISION", "abc1234")
    assert error_reports.release() == "abc1234"
    monkeypatch.setenv("SENTRY_RELEASE", "v2")
    assert error_reports.release() == "v2"
    for value, rate in (("0.5", 0.5), ("7", 1.0), ("-1", 0.0), ("lots", error_reports.DEFAULT_TRACES_SAMPLE_RATE)):
        monkeypatch.setenv("SENTRY_TRACES_SAMPLE_RATE", value)
        assert error_reports.traces_sample_rate() == rate


def test_a_failing_request_reports_only_type_frames_route_and_release(sentry):
    app = FastAPI()

    @app.post("/api/chats/{chat_id}/messages")
    async def ask(chat_id: str, request: Request):
        body = await request.json()
        question = body["message"]  # a local variable holding the user's text
        logging.getLogger("ca_mode.test").info("answer_started", extra={"user_id": CHAT_ID, "admin": EMAIL})
        logging.getLogger("ca_mode.test").error("Could not answer %s", question)
        raise ValueError(f"model refused: {question} ({PAN})")

    client = TestClient(app, raise_server_exceptions=False)
    response = client.post(
        f"/api/chats/{CHAT_ID}/messages?token={TOKEN}&pan={PAN}",
        json={"message": MESSAGE, "email": EMAIL},
        headers={"Authorization": f"Bearer {TOKEN}", "Cookie": f"indmoney_session={COOKIE}",
                 "X-Api-Key": TOKEN, "Referer": f"https://camode.example/?q={PAN}", "Accept": "application/json"},
    )
    assert response.status_code == 500
    sentry_sdk.flush()

    sent = sentry.text()
    for secret in SECRETS:
        assert secret not in sent, f"{secret!r} was sent to Sentry"

    events = sentry.items("event")
    errors = [event for event in events if event.get("exception")]
    assert errors, "the exception was not reported"
    error = errors[0]
    assert [value["type"] for value in error["exception"]["values"]] == ["ValueError"]
    assert all("value" not in value for value in error["exception"]["values"])
    frames = error["exception"]["values"][0]["stacktrace"]["frames"]
    assert frames and all(set(frame) <= {"module", "filename", "function", "lineno", "in_app"} for frame in frames)
    assert any(frame.get("function") == "ask" for frame in frames)
    assert error["transaction"] == "/api/chats/{chat_id}/messages"
    assert error["release"] == "sha-1234567"
    assert error["request"] == {"method": "POST", "headers": {"accept": "application/json"}} \
        or error["request"]["headers"].keys() <= error_reports.ALLOWED_HEADERS
    assert "breadcrumbs" not in error and "user" not in error and "extra" not in error and "tags" not in error

    # The ERROR log line with an argument is sent without its message.
    assert all("logentry" not in event for event in events)
    transactions = sentry.items("transaction")
    assert transactions and transactions[0]["transaction"] == "/api/chats/{chat_id}/messages"


def test_scrub_event_keeps_only_allowed_fields():
    event = {
        "event_id": "e1", "level": "error", "release": "r1", "environment": "production", "platform": "python",
        "transaction": "/api/chat", "transaction_info": {"source": "route"}, "server_name": "host-1",
        "message": MESSAGE, "logentry": {"message": "Chat agent request failed: %s", "params": [MESSAGE]},
        "exception": {"values": [{
            "type": "HTTPStatusError", "module": "httpx", "value": f"401 for {TOKEN}",
            "mechanism": {"type": "starlette", "handled": False, "data": {"token": TOKEN}},
            "stacktrace": {"frames": [{
                "filename": "app/agent.py", "function": "call", "lineno": 3, "in_app": True, "module": "app.agent",
                "vars": {"pan": PAN}, "context_line": f"x = '{PAN}'", "pre_context": [TOKEN],
            }]},
        }]},
        "request": {"method": "POST", "url": f"https://camode.example/api/chat?pan={PAN}", "query_string": f"pan={PAN}",
                    "data": {"message": MESSAGE}, "cookies": {"s": COOKIE},
                    "headers": {"Authorization": TOKEN, "Content-Type": "application/json", "User-Agent": EMAIL}},
        "breadcrumbs": {"values": [{"message": MESSAGE}]}, "user": {"id": CHAT_ID, "email": EMAIL},
        "tags": {"user": EMAIL}, "extra": {"question": MESSAGE},
        "contexts": {"trace": {"trace_id": "t", "span_id": "s", "op": "http.server", "data": {"q": PAN}}},
    }
    scrubbed = error_reports.scrub_event(event)
    assert not any(secret in json.dumps(scrubbed) for secret in SECRETS)
    assert scrubbed == {
        "event_id": "e1", "level": "error", "release": "r1", "environment": "production", "platform": "python",
        "transaction": "/api/chat", "transaction_info": {"source": "route"},
        "exception": {"values": [{"type": "HTTPStatusError", "module": "httpx",
                                  "mechanism": {"type": "starlette", "handled": False},
                                  "stacktrace": {"frames": [{"module": "app.agent", "filename": "app/agent.py",
                                                             "function": "call", "lineno": 3, "in_app": True}]}}]},
        "request": {"method": "POST", "headers": {"Content-Type": "application/json"}},
        "contexts": {"trace": {"trace_id": "t", "span_id": "s", "op": "http.server"}},
    }


def test_scrub_event_keeps_a_bare_event_name():
    kept = error_reports.scrub_event({"logentry": {"message": "agent_run_failed", "params": []}})
    assert kept == {"logentry": {"message": "agent_run_failed"}}
    assert error_reports.scrub_event({"logentry": {"message": f"failed for {EMAIL}"}}) == {}


def test_scrub_transaction_strips_span_queries_and_data():
    scrubbed = error_reports.scrub_transaction({
        "type": "transaction", "transaction": "/api/chat", "request": {"method": "POST", "query_string": TOKEN},
        "spans": [{"op": "http.client", "description": f"GET https://mcp.example/oauth?code={TOKEN}#{PAN}",
                   "data": {"url": TOKEN}, "span_id": "1", "start_timestamp": 1, "timestamp": 2}],
        "extra": {"question": MESSAGE}, "user": {"email": EMAIL},
    })
    assert not any(secret in json.dumps(scrubbed) for secret in SECRETS)
    assert scrubbed["spans"] == [{"op": "http.client", "description": "GET https://mcp.example/oauth",
                                  "span_id": "1", "start_timestamp": 1, "timestamp": 2}]


def test_no_breadcrumbs():
    assert error_reports.drop_breadcrumb({"category": "log", "message": MESSAGE}) is None
