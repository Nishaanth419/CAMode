"""Load test for CA Mode's chat path: each simulated person has their own local profile and asks the Finance Agent.

Each user, once: creates a profile (PIN sign-up), signs out, signs in with the PIN, unlocks the history, accepts
the privacy notice and opens a chat. Then, in a loop: one streamed ``POST /api/chat`` (``Accept:
text/event-stream``), read to its end, with a pause between questions. One question at a time per profile, as the
app enforces (``chatInFlight``).

Outcomes are reported per answer, as Locust requests named:

- ``chat request``: the HTTP response itself (its time is until the stream's headers);
- ``chat answer``: the whole answer, until the stream's ``answer`` event; a failure is named by the error event's
  flag: ``modelBusy`` (every model slot stayed taken for ``MODEL_QUEUE_SECONDS``), ``chatDeadline`` (past
  ``CHAT_DEADLINE_SECONDS``), or the HTTP status and flag of a refusal (``chatInFlight``, a usage limit);
- ``chat first draft``: time until the first ``delta`` event (only for answers that streamed).

With ``LOAD_STEPS`` (for example ``5,10,20,30``) the run steps the number of users up, ``LOAD_STEP_SECONDS`` each
(default 120), keeping the users (and their profiles) from the step before. With ``LOAD_LOG`` set to a file, every
answer is also written there as one JSON line (time, users, outcome, seconds), which ``loadtest/summarise.py``
groups by step.

Only point it at a copy you run yourself with a stub model (``loadtest/stub_model.py``) or one you pay for; it creates
profiles named ``load-…``. See ``loadtest/README.md``.

    locust -f loadtest/locustfile.py --host http://127.0.0.1:8090 --headless -u 20 -r 2 -t 3m
"""

from __future__ import annotations

import json
import os
import secrets
import time
from typing import Any

from locust import HttpUser, LoadTestShape, between, events, task

PIN = os.environ.get("LOAD_PIN", "4826-load")
QUESTION = os.environ.get("LOAD_QUESTION", "What is an index fund and how is it different from an active fund?")
THINK_MIN = float(os.environ.get("LOAD_THINK_MIN", "2"))
THINK_MAX = float(os.environ.get("LOAD_THINK_MAX", "6"))
STEPS = [int(n) for n in os.environ.get("LOAD_STEPS", "").split(",") if n.strip()]
STEP_SECONDS = int(os.environ.get("LOAD_STEP_SECONDS", "120"))
LOG = os.environ.get("LOAD_LOG", "")


class ChatUser(HttpUser):
    wait_time = between(THINK_MIN, THINK_MAX)

    def on_start(self) -> None:
        name = f"load-{secrets.token_hex(4)}"
        created = self.client.post("/api/users", json={"displayName": name, "pin": PIN}, name="sign up")
        created.raise_for_status()
        user_id = created.json()["user"]["id"]
        self.client.post("/api/session/logout", name="sign out").raise_for_status()
        self.client.post("/api/session/login", json={"userId": user_id, "pin": PIN}, name="sign in").raise_for_status()
        # Signing in with the PIN already unlocks; this is the call a browser makes after a server restart.
        self.client.post("/api/session/unlock", json={"pin": PIN}, name="unlock").raise_for_status()
        version = self.client.get("/api/privacy", name="privacy").json()["policyVersion"]
        self.client.post("/api/privacy/consent", name="consent", json={
            "policyVersion": version, "storageMode": "device", "snapshotRetentionDays": 30,
        }).raise_for_status()
        chat = self.client.post("/api/chats", json={"agentType": "finance"}, name="new chat")
        chat.raise_for_status()
        self.chat_id = chat.json()["id"]

    @task
    def ask(self) -> None:
        started = time.perf_counter()
        first_draft: float | None = None
        failure: str | None = None
        with self.client.post(
            "/api/chat", name="chat request", stream=True, catch_response=True,
            headers={"Accept": "text/event-stream"},
            json={"message": QUESTION, "chatId": self.chat_id, "agentType": "finance"},
        ) as response:
            if response.status_code != 200:
                failure = f"HTTP {response.status_code} {_flag(_json(response.text))}"
                response.failure(failure)
            else:
                response.success()
                failure = "stream ended without an answer"
                for event, data in _events(response.iter_lines(decode_unicode=True)):
                    if event == "delta" and first_draft is None:
                        first_draft = time.perf_counter() - started
                    elif event == "answer":
                        failure = None
                        break
                    elif event == "error":
                        failure = _flag(data)
                        break
        seconds = time.perf_counter() - started
        events.request.fire(request_type="SSE", name="chat answer", response_time=seconds * 1000, response_length=0,
                            exception=RuntimeError(failure) if failure else None, context={})
        if first_draft is not None:
            events.request.fire(request_type="SSE", name="chat first draft", response_time=first_draft * 1000,
                                response_length=0, exception=None, context={})
        if LOG:
            record = {"t": round(time.time(), 2), "users": self.environment.runner.user_count,
                      "outcome": failure or "answer", "seconds": round(seconds, 2),
                      "firstDraft": round(first_draft, 2) if first_draft is not None else None}
            with open(LOG, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(record) + "\n")


if STEPS:
    # Defined only with LOAD_STEPS: Locust uses any shape class in the file and then ignores -u, -r and -t.
    class Steps(LoadTestShape):
        """Step the users up through ``LOAD_STEPS``, ``LOAD_STEP_SECONDS`` each, then stop."""

        def tick(self) -> tuple[int, float] | None:
            step = int(self.get_run_time() // STEP_SECONDS)
            return (STEPS[step], 5.0) if step < len(STEPS) else None


def _events(lines: Any) -> Any:
    """Yield ``(event, data)`` pairs from a server-sent event stream (comments, such as keepalives, skipped)."""
    event, data = "message", ""
    for line in lines:
        if line is None:
            continue
        if line == "":
            if data:
                yield event, _json(data)
            event, data = "message", ""
        elif line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data += line[5:].strip()


def _json(text: str) -> dict[str, Any]:
    try:
        value = json.loads(text)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _flag(body: dict[str, Any]) -> str:
    """The failure's kind: the error body's true flag (modelBusy, chatDeadline, chatInFlight, ...) or its status."""
    flags = [key for key, value in body.items() if value is True]
    return ", ".join(flags) or f"status {body.get('status', '?')}"
