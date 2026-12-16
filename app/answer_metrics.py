"""Anonymous per-answer metrics for the admin page: how many answers, how many failed and why, how long they took,
which provider answered, and the tokens and estimated cost behind them.

Answer runs (``agent_runs``) are sealed with each profile's key, so the server cannot read them without a PIN. This
module keeps a separate, unsealed ``answer_metrics`` row per chat answer or failed attempt, holding only: the local
day (no time of day), the agent (finance or portfolio), the outcome and error code, the provider that answered or
last failed, whether it failed over, the answer's duration, its model-call count and its prompt and completion
token counts. No profile, chat, question, answer, figure, IP address or browser is stored, so a row cannot be tied
back to a person; like ``page_views``, rows are kept ``RETENTION_DAYS`` days, are never sent anywhere, and are not
part of a profile's export or deletion. Only profiles that accepted the notice and save history on this computer
are counted (``snapshots.snapshots_allowed``); private mode never is. Recording is off until
``ANSWER_METRICS_ENABLED=true``: a copy turns it on once its privacy notice describes these rows.

Cost is estimated when read, from ``PRICE_<PROVIDER>_INPUT_PER_MTOK`` / ``PRICE_<PROVIDER>_OUTPUT_PER_MTOK`` (US
dollars per million tokens), in ``Decimal``. A provider without both prices, or an answer whose provider reported no
tokens, has no cost (``None``), never 0. Tokens of an answer that failed over count toward the provider that
answered, so a failover's cost is approximate.
"""

from __future__ import annotations

import logging
import math
import os
import secrets
from collections import Counter
from collections.abc import Sequence
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Final, Literal

from .agent_events import summarize
from .db import connect_db

logger = logging.getLogger("ca_mode.answer_metrics")

RETENTION_DAYS: Final = 90
REPORT_DAYS: Final = 14
MAX_CODE_CHARS: Final = 40
MILLION: Final = Decimal(1_000_000)
Status = Literal["answered", "refused", "failed"]
ANSWERED: Final = frozenset({"answered", "refused"})


def is_enabled() -> bool:
    """Off by default: on only with ``ANSWER_METRICS_ENABLED`` set to true (the privacy notice must cover it first)."""
    return os.getenv("ANSWER_METRICS_ENABLED", "").strip().lower() in {"1", "true", "yes", "on"}


def record(
    *, today: date, agent_type: str, status: Status, provider: str | None, failed_over: bool,
    duration_ms: int | None, events: Sequence[dict[str, Any]] | None, code: str | None = None,
) -> None:
    """Add one answer's row and drop rows older than the retention period. A failure is logged, never raised."""
    summary = summarize(list(events or []))
    cutoff = (today - timedelta(days=RETENTION_DAYS - 1)).isoformat()
    try:
        with connect_db() as connection:
            connection.execute(
                "INSERT INTO answer_metrics(id, day, agent_type, status, error_code, provider, failed_over, duration_ms, "
                "model_calls, prompt_tokens, completion_tokens) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (secrets.token_hex(16), today.isoformat(), agent_type[:20], status, (code or None) and code[:MAX_CODE_CHARS],
                 (provider or None) and provider[:20], int(failed_over), duration_ms,
                 summary["modelCalls"] if events else None, summary["promptTokens"], summary["completionTokens"]),
            )
            connection.execute("DELETE FROM answer_metrics WHERE day < ?", (cutoff,))
    except Exception:  # noqa: BLE001 - metrics must never fail an answer
        logger.warning("answer_metrics_record_failed", exc_info=True)


def outcome_status(events: Sequence[dict[str, Any]] | None) -> Status:
    """``refused`` when the run ended in a refusal (a deliberate answer, not a failure), else ``answered``."""
    return "refused" if summarize(list(events or []))["termination"] == "refused" else "answered"


def price(provider: str, direction: Literal["INPUT", "OUTPUT"]) -> Decimal | None:
    raw = os.getenv(f"PRICE_{provider.upper()}_{direction}_PER_MTOK", "").strip()
    if not raw:
        return None
    try:
        value = Decimal(raw)
    except InvalidOperation:
        return None
    return value if value.is_finite() and value >= 0 else None


def answer_cost(provider: str | None, prompt_tokens: int | None, completion_tokens: int | None) -> Decimal | None:
    """Estimated US dollars for one answer; ``None`` without both prices or without reported tokens."""
    if provider is None or prompt_tokens is None or completion_tokens is None:
        return None
    input_price, output_price = price(provider, "INPUT"), price(provider, "OUTPUT")
    if input_price is None or output_price is None:
        return None
    return (Decimal(prompt_tokens) * input_price + Decimal(completion_tokens) * output_price) / MILLION


def percentile(values: Sequence[int], fraction: float) -> int | None:
    """Nearest-rank percentile; ``None`` for no values."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(fraction * len(ordered)) - 1)]


def _money(value: Decimal | None) -> str | None:
    return None if value is None else str(value.quantize(Decimal("0.000001")))


def _mean(values: Sequence[int]) -> int | None:
    return round(sum(values) / len(values)) if values else None


def stats(*, today: date, days: int = REPORT_DAYS) -> dict[str, Any]:
    """The admin page's answer figures for the last ``days`` days (today included)."""
    since = (today - timedelta(days=days - 1)).isoformat()
    with connect_db() as connection:
        rows = connection.execute(
            "SELECT day, status, error_code, provider, failed_over, duration_ms, prompt_tokens, completion_tokens "
            "FROM answer_metrics WHERE day >= ?", (since,),
        ).fetchall()

    per_day = {(today - timedelta(days=offset)).isoformat(): {"answers": 0, "failed": 0} for offset in range(days)}
    codes: Counter[str] = Counter()
    durations: list[int] = []
    providers: dict[str, dict[str, Any]] = {}
    total_cost, costed = Decimal(0), 0
    for row in rows:
        answered = row["status"] in ANSWERED
        day = per_day.setdefault(row["day"], {"answers": 0, "failed": 0})
        day["answers" if answered else "failed"] += 1
        if not answered:
            codes[row["error_code"] or "unknown"] += 1
        elif row["duration_ms"] is not None:
            durations.append(row["duration_ms"])
        cost = answer_cost(row["provider"], row["prompt_tokens"], row["completion_tokens"])
        if cost is not None:
            total_cost += cost
            costed += 1
        name = row["provider"] or "none"
        entry = providers.setdefault(name, {"answers": 0, "failed": 0, "failedOver": 0, "tokens": [], "costs": []})
        entry["answers" if answered else "failed"] += 1
        entry["failedOver"] += int(bool(row["failed_over"])) if answered else 0
        if answered and row["prompt_tokens"] is not None and row["completion_tokens"] is not None:
            entry["tokens"].append(row["prompt_tokens"] + row["completion_tokens"])
        if answered and cost is not None:
            entry["costs"].append(cost)

    answers = sum(day["answers"] for day in per_day.values())
    failed = sum(day["failed"] for day in per_day.values())
    attempts = answers + failed
    return {
        "enabled": is_enabled(),
        "days": days,
        "answers": answers,
        "failed": failed,
        "failureRate": round(failed / attempts, 4) if attempts else None,
        "perDay": [{"day": day, **counts} for day, counts in sorted(per_day.items(), reverse=True)],
        "failuresByCode": [{"code": code, "count": count, "rate": round(count / attempts, 4)}
                           for code, count in codes.most_common()],
        "durationMs": {"p50": percentile(durations, 0.5), "p95": percentile(durations, 0.95), "count": len(durations)},
        "failovers": sum(entry["failedOver"] for entry in providers.values()),
        "providers": [{
            "provider": name, "answers": entry["answers"], "failed": entry["failed"], "failedOver": entry["failedOver"],
            "tokensPerAnswer": _mean(entry["tokens"]),
            "costPerAnswerUsd": _money(sum(entry["costs"], Decimal(0)) / len(entry["costs"])) if entry["costs"] else None,
            "priced": price(name, "INPUT") is not None and price(name, "OUTPUT") is not None,
        } for name, entry in sorted(providers.items(), key=lambda item: -item[1]["answers"])],
        # Failed attempts spend tokens too, so the total covers every row with reported tokens and a price.
        "estimatedCostUsd": _money(total_cost) if costed else None,
    }
