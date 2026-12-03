"""app/answer_metrics.py: anonymous per-answer rows, their figures on the admin page, and what they never hold."""

from __future__ import annotations

import logging
from datetime import date, timedelta
from decimal import Decimal

import pytest

from app import answer_metrics, db, limits, main
from app.agent import AgentResult, AgentRunError
from conftest import sign_up
from test_admin import operator, admin_mode  # noqa: F401 - fixtures

TODAY = date(2026, 12, 3)


@pytest.fixture(autouse=True)
def enabled(monkeypatch):
    monkeypatch.setenv("ANSWER_METRICS_ENABLED", "true")


def events(prompt: int | None, completion: int | None, *, reason: str = "answered", calls: int = 1) -> list[dict]:
    recorded = [{"kind": "model_call", "atMs": 0}] * calls
    recorded.append({"kind": "model_result", "atMs": 10, **({"promptTokens": prompt} if prompt is not None else {}),
                     **({"completionTokens": completion} if completion is not None else {})})
    return [*recorded, {"kind": "termination", "reason": reason, "atMs": 20}]


def rows() -> list[dict]:
    with db.connect_db() as connection:
        return [dict(row) for row in connection.execute("SELECT * FROM answer_metrics")]


def test_record_keeps_only_counts_and_prunes_old_days():
    answer_metrics.record(today=TODAY - timedelta(days=answer_metrics.RETENTION_DAYS), agent_type="finance",
                          status="answered", provider="openai", failed_over=False, duration_ms=1, events=events(1, 1))
    answer_metrics.record(today=TODAY, agent_type="portfolio", status="failed", code="provider_error", provider="openrouter",
                          failed_over=False, duration_ms=900, events=events(None, None))
    [row] = rows()
    assert set(row) == {"id", "day", "agent_type", "status", "error_code", "provider", "failed_over", "duration_ms",
                        "model_calls", "prompt_tokens", "completion_tokens"}
    assert row["day"] == TODAY.isoformat() and row["status"] == "failed" and row["error_code"] == "provider_error"
    assert row["prompt_tokens"] is None and row["completion_tokens"] is None  # not reported, never 0
    assert len(row["id"]) == 32


def test_record_never_raises(monkeypatch, caplog):
    def broken():
        raise db.sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(answer_metrics, "connect_db", broken)
    with caplog.at_level(logging.WARNING):
        answer_metrics.record(today=TODAY, agent_type="finance", status="answered", provider="openai",
                              failed_over=False, duration_ms=1, events=[])
    assert "answer_metrics_record_failed" in caplog.text


def test_cost_needs_both_prices_and_reported_tokens(monkeypatch):
    assert answer_metrics.answer_cost("openai", 1000, 100) is None
    monkeypatch.setenv("PRICE_OPENAI_INPUT_PER_MTOK", "0.75")
    assert answer_metrics.answer_cost("openai", 1000, 100) is None
    monkeypatch.setenv("PRICE_OPENAI_OUTPUT_PER_MTOK", "4.5")
    assert answer_metrics.answer_cost("openai", 1_000_000, 100_000) == Decimal("1.2")
    assert answer_metrics.answer_cost("openai", None, 100) is None
    for bad in ("lots", "-1", "NaN"):
        monkeypatch.setenv("PRICE_OPENAI_OUTPUT_PER_MTOK", bad)
        assert answer_metrics.price("openai", "OUTPUT") is None


def test_percentile_is_nearest_rank():
    assert answer_metrics.percentile([], 0.5) is None
    assert answer_metrics.percentile([5], 0.95) == 5
    values = list(range(1, 101))
    assert answer_metrics.percentile(values, 0.5) == 50
    assert answer_metrics.percentile(values, 0.95) == 95


def test_stats(monkeypatch):
    monkeypatch.setenv("PRICE_OPENROUTER_INPUT_PER_MTOK", "0.1")
    monkeypatch.setenv("PRICE_OPENROUTER_OUTPUT_PER_MTOK", "0.5")
    record = answer_metrics.record
    record(today=TODAY, agent_type="finance", status="answered", provider="openrouter", failed_over=False,
           duration_ms=2000, events=events(20_000, 1_000))
    record(today=TODAY, agent_type="portfolio", status="refused", provider="openrouter", failed_over=False,
           duration_ms=4000, events=events(10_000, 500, reason="refused"))
    record(today=TODAY - timedelta(days=1), agent_type="portfolio", status="answered", provider="openai",
           failed_over=True, duration_ms=30_000, events=events(None, None))
    record(today=TODAY - timedelta(days=1), agent_type="finance", status="failed", code="provider_error",
           provider="openai", failed_over=True, duration_ms=60_000, events=events(5_000, 0))
    record(today=TODAY - timedelta(days=30), agent_type="finance", status="answered", provider="openai",
           failed_over=False, duration_ms=1, events=[])

    stats = answer_metrics.stats(today=TODAY, days=3)
    assert stats["answers"] == 3 and stats["failed"] == 1 and stats["failureRate"] == 0.25
    assert stats["perDay"] == [
        {"day": "2026-12-03", "answers": 2, "failed": 0},
        {"day": "2026-12-02", "answers": 1, "failed": 1},
        {"day": "2026-12-01", "answers": 0, "failed": 0},
    ]
    assert stats["failuresByCode"] == [{"code": "provider_error", "count": 1, "rate": 0.25}]
    assert stats["durationMs"] == {"p50": 4000, "p95": 30_000, "count": 3}
    assert stats["failovers"] == 1
    openrouter, openai = stats["providers"]
    assert openrouter == {"provider": "openrouter", "answers": 2, "failed": 0, "failedOver": 0, "tokensPerAnswer": 15750,
                          "costPerAnswerUsd": "0.001875", "priced": True}
    # OpenAI has no price and its answer reported no tokens: no figure rather than 0.
    assert openai == {"provider": "openai", "answers": 1, "failed": 1, "failedOver": 1, "tokensPerAnswer": None,
                      "costPerAnswerUsd": None, "priced": False}
    assert stats["estimatedCostUsd"] == "0.003750"


def test_stats_without_answers_has_no_rates():
    stats = answer_metrics.stats(today=TODAY)
    assert stats["failureRate"] is None and stats["estimatedCostUsd"] is None
    assert stats["durationMs"] == {"p50": None, "p95": None, "count": 0}
    assert len(stats["perDay"]) == answer_metrics.REPORT_DAYS


# ── Recorded by the chat endpoint ──────────────────────────────────────────────

QUESTION = "My PAN is ABCDE1234F; is my 12,34,567 net worth enough?"


def ask(client, agent_type="finance"):
    chat = client.post("/api/chats", json={"agentType": agent_type}).json()
    return client.post("/api/chat", json={"message": QUESTION, "chatId": chat["id"], "agentType": agent_type})


def test_an_answer_records_a_row_without_its_text(client, signed_in, monkeypatch):
    async def fake_run_agent(*args, **kwargs):
        return AgentResult("You hold 12,34,567.", [], events(1200, 80, calls=2), provider="openai")

    monkeypatch.setattr(main, "run_agent", fake_run_agent)
    assert ask(client).status_code == 200
    [row] = rows()
    assert row["status"] == "answered" and row["provider"] == "openai" and row["failed_over"] == 0
    assert (row["model_calls"], row["prompt_tokens"], row["completion_tokens"]) == (2, 1200, 80)
    assert row["day"] == limits.local_now().date().isoformat() and row["duration_ms"] >= 0
    stored = repr(row)
    for private in ("ABCDE1234F", "12,34,567", signed_in["id"], "net worth"):
        assert private not in stored


def test_a_failover_answer_names_the_backup(client, signed_in, monkeypatch):
    async def fake_run_agent(*args, **kwargs):
        return AgentResult("Answer.", [], events(10, 5), provider="openai")

    monkeypatch.setenv("AI_PROVIDER", "openrouter")
    monkeypatch.setattr(main, "default_provider", lambda: "openrouter")
    monkeypatch.setattr(main, "run_agent", fake_run_agent)
    assert ask(client).status_code == 200
    [row] = rows()
    assert row["provider"] == "openai" and row["failed_over"] == 1


def test_a_failed_answer_records_its_code_and_logs_fields_only(client, signed_in, monkeypatch, caplog):
    async def fake_run_agent(*args, **kwargs):
        raise AgentRunError(f"OpenAI said: {QUESTION}", [], code="provider_error", events=events(300, 0), provider="openai")

    monkeypatch.setattr(main, "run_agent", fake_run_agent)
    with caplog.at_level(logging.WARNING, logger="ca_mode"):
        assert ask(client).status_code == 502
    [row] = rows()
    assert row["status"] == "failed" and row["error_code"] == "provider_error" and row["prompt_tokens"] == 300
    [record] = [record for record in caplog.records if record.getMessage() == "chat_answer_failed"]
    assert record.code == "provider_error" and record.provider == "openai" and record.error == "AgentRunError"
    assert "ABCDE1234F" not in caplog.text


def test_an_unknown_failure_counts_as_unknown(client, signed_in, monkeypatch):
    async def fake_run_agent(*args, **kwargs):
        raise KeyError("choices")

    captured = []
    monkeypatch.setattr(main.error_reports, "capture", captured.append)
    monkeypatch.setattr(main, "run_agent", fake_run_agent)
    assert ask(client).status_code == 502
    assert [type(error) for error in captured] == [KeyError]  # unexpected failures go to Sentry when it is on
    assert [(row["status"], row["error_code"], row["model_calls"]) for row in rows()] == [("failed", "unknown", None)]


def test_off_unless_enabled(client, signed_in, monkeypatch):
    monkeypatch.delenv("ANSWER_METRICS_ENABLED")

    async def fake_run_agent(*args, **kwargs):
        return AgentResult("Answer.", [], events(10, 5), provider="openai")

    monkeypatch.setattr(main, "run_agent", fake_run_agent)
    assert ask(client).status_code == 200
    assert rows() == []
    assert answer_metrics.stats(today=TODAY)["enabled"] is False


def test_private_mode_is_never_counted(client, monkeypatch):
    sign_up(client, "Private", storage_mode="private")

    async def fake_run_agent(*args, **kwargs):
        return AgentResult("Answer.", [], events(10, 5), provider="openai")

    monkeypatch.setattr(main, "run_agent", fake_run_agent)
    assert ask(client).status_code == 200
    assert rows() == []


def test_admin_overview_shows_answer_figures(operator):  # noqa: F811 - fixture
    answer_metrics.record(today=limits.local_now().date(), agent_type="finance", status="failed", code="chat_deadline",
                          provider="openai", failed_over=False, duration_ms=240_000, events=[])
    answers = operator.get("/api/admin/overview").json()["answers"]
    assert answers["failed"] == 1
    assert answers["failuresByCode"] == [{"code": "chat_deadline", "count": 1, "rate": 1.0}]


@pytest.mark.parametrize("status", ["answered", "refused"])
def test_outcome_status(status):
    assert answer_metrics.outcome_status(events(1, 1, reason=status)) == status
    assert answer_metrics.outcome_status(None) == "answered"
