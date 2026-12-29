"""Prices of five Indian indices for the strip at the top of every page, from Yahoo Finance.

One small request per index (``download``), made by the server at most once a minute while the market
is open and shared by every profile: the requests name only the index, so nothing about a user is
sent. Prices live in memory only. Each carries Yahoo's own time for it (``regularMarketTime``;
SENSEX runs about 15 minutes late), so an old price is never shown as a current one. When Yahoo
fails for an index, its last price stays for up to ``KEEP_SECONDS`` after it was read.

The feed is unofficial: it can change, or refuse this server, at any time; the strip then hides.
``MARKET_INDICES_ENABLED=false`` turns it off.

``expires_on()`` marks the days an index's options expire. It needs the exchange's holidays, kept by
hand in ``TRADING_HOLIDAYS``: add each year's list when NSE publishes it (December). A year without
a list has no expiry badges rather than guessed ones.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Final, Literal
from urllib.parse import quote

import httpx

from .amfi import USER_AGENT

logger = logging.getLogger("ca_mode.market_indices")

# India has no daylight saving, so a fixed offset needs no tz data.
IST: Final = timezone(timedelta(hours=5, minutes=30), "IST")
SOURCE: Final = "Yahoo Finance"
CHART_URL: Final = "https://query1.finance.yahoo.com/v8/finance/chart/"
# For the whole answer, however slowly it arrives; the page gives up after 20 seconds.
TIMEOUT_SECONDS: Final = 8

MARKET_OPENS: Final = time(9, 15)
MARKET_CLOSES: Final = time(15, 30)
# SENSEX arrives about 15 minutes late, so its closing price is only there by now.
LAST_PRICES_BY: Final = time(15, 50)

LIVE_SECONDS: Final = 60
IDLE_SECONDS: Final = 15 * 60
RETRY_SECONDS: Final = 5 * 60
KEEP_SECONDS: Final = 24 * 3600
# A page polling every LIVE_SECONDS must find its prices due, not a moment too young.
_DUE_SLACK_SECONDS: Final = 5

TUESDAY: Final = 1
THURSDAY: Final = 3


@dataclass(frozen=True)
class Index:
    id: str
    label: str
    symbol: str
    expiry_weekday: int
    expiry: Literal["weekly", "monthly"]


INDICES: Final = (
    Index("nifty", "NIFTY", "^NSEI", TUESDAY, "weekly"),
    Index("sensex", "SENSEX", "^BSESN", THURSDAY, "weekly"),
    Index("banknifty", "BANKNIFTY", "^NSEBANK", TUESDAY, "monthly"),
    Index("midcpnifty", "MIDCPNIFTY", "NIFTY_MID_SELECT.NS", TUESDAY, "monthly"),
    Index("finnifty", "FINNIFTY", "NIFTY_FIN_SERVICE.NS", TUESDAY, "monthly"),
)

# Weekdays NSE and BSE are closed. 2026 holds only the days since this was added. The 2027 dates are the same
# on four brokers' and data sites' lists (read 2026-12-29); the exchanges' own pages could not be read then.
TRADING_HOLIDAYS: Final[dict[int, frozenset[date]]] = {
    2026: frozenset(),
    2027: frozenset(date.fromisoformat(f"2027-{day}") for day in (
        "01-26", "03-10", "03-22", "03-26", "04-14", "04-15", "04-19", "05-17", "06-16", "10-29",
    )),
}


@dataclass(frozen=True)
class Quote:
    price: Decimal
    change: Decimal | None
    change_pct: Decimal | None
    as_of_ms: int | None


@dataclass
class _State:
    quotes: dict[str, tuple[Quote, datetime]]  # Each with when it was read, which is not the price's own time.
    fetched_at: datetime | None
    failed_at: datetime | None
    lock: asyncio.Lock


_state = _State({}, None, None, asyncio.Lock())


def reset_state() -> None:
    global _state
    _state = _State({}, None, None, asyncio.Lock())


def is_enabled() -> bool:
    return os.getenv("MARKET_INDICES_ENABLED", "true").strip().lower() not in {"0", "false", "no", "off"}


# ── Trading days and expiries ─────────────────────────────────────────────────

def is_trading_day(day: date) -> bool:
    """A weekday that is not a listed holiday; a year without a list counts every weekday."""
    return day.weekday() < 5 and day not in TRADING_HOLIDAYS.get(day.year, frozenset())


def expires_on(index: Index, day: date) -> bool:
    """Whether the index's options expire on ``day``: its weekday, or the trading day before a holiday."""
    if not is_trading_day(day):
        return False
    for ahead in range(7):
        nominal = day + timedelta(days=ahead)
        if nominal.weekday() != index.expiry_weekday:
            continue
        if nominal.year not in TRADING_HOLIDAYS:
            return False
        if index.expiry == "monthly" and (nominal + timedelta(days=7)).month == nominal.month:
            return False
        actual = nominal
        while not is_trading_day(actual):
            actual -= timedelta(days=1)
        return actual == day
    return False


# ── Reading Yahoo's answer ────────────────────────────────────────────────────

def _positive(value: Any) -> Decimal | None:
    """A sane positive number, or None. The bounds hold any price or time and keep the sums below exact."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() and Decimal("0.0001") < number < Decimal("1e12") else None


def _round(value: Decimal) -> Decimal:
    # Adding zero turns -0.00 into 0.00.
    return value.quantize(Decimal("0.01")) + 0


def parse_quote(payload: Any) -> Quote | None:
    """The price in one chart answer, or None when it has none; a missing previous close leaves the change None."""
    try:
        meta = payload["chart"]["result"][0]["meta"]
        price = _positive(meta.get("regularMarketPrice"))
    except (KeyError, IndexError, TypeError, AttributeError):
        return None
    if price is None:
        return None
    previous = _positive(meta.get("chartPreviousClose"))
    seconds = _positive(meta.get("regularMarketTime"))
    return Quote(
        price=_round(price),
        change=_round(price - previous) if previous else None,
        change_pct=_round((price - previous) / previous * 100) if previous else None,
        as_of_ms=int(seconds) * 1000 if seconds else None,
    )


async def download(index: Index, *, transport: httpx.AsyncBaseTransport | None = None) -> Any:
    session = httpx.AsyncClient(timeout=TIMEOUT_SECONDS, headers={"User-Agent": USER_AGENT}, transport=transport)
    async with asyncio.timeout(TIMEOUT_SECONDS), session as client:
        response = await client.get(CHART_URL + quote(index.symbol, safe=""), params={"range": "1d", "interval": "1d"})
        response.raise_for_status()
        return json.loads(response.content)


# ── Keeping prices fresh ──────────────────────────────────────────────────────

def _between(now: datetime, start: time, end: time) -> bool:
    return is_trading_day(now.date()) and start <= now.time() < end


def _pace(now: datetime) -> int:
    """Seconds until the prices are worth asking for again, waking at the open."""
    if _between(now, MARKET_OPENS, LAST_PRICES_BY):
        return LIVE_SECONDS
    if is_trading_day(now.date()) and now.time() < MARKET_OPENS:
        opens = datetime.combine(now.date(), MARKET_OPENS, tzinfo=now.tzinfo)
        return max(1, min(IDLE_SECONDS, int((opens - now).total_seconds())))
    return IDLE_SECONDS


def _seconds_since(moment: datetime | None, now: datetime) -> float:
    return (now - moment).total_seconds() if moment else float("inf")


def _is_due(state: _State, now: datetime) -> bool:
    if _seconds_since(state.failed_at, now) < RETRY_SECONDS:
        return False
    live = _between(now, MARKET_OPENS, LAST_PRICES_BY)
    return _seconds_since(state.fetched_at, now) >= (LIVE_SECONDS if live else IDLE_SECONDS) - _DUE_SLACK_SECONDS


def _held(state: _State, now: datetime) -> dict[str, Quote]:
    """The prices still recent enough to show."""
    return {index_id: found for index_id, (found, read_at) in state.quotes.items() if _seconds_since(read_at, now) <= KEEP_SECONDS}


async def _refresh(state: _State, now: datetime, fetch: Callable[[Index], Awaitable[Any]]) -> None:
    answers = await asyncio.gather(*(fetch(index) for index in INDICES), return_exceptions=True)
    quotes = {
        index.id: found for index, answer in zip(INDICES, answers, strict=True)
        if not isinstance(answer, BaseException) and (found := parse_quote(answer))
    }
    missing = [index.id for index in INDICES if index.id not in quotes]
    if missing:
        errors = sorted({type(answer).__name__ for answer in answers if isinstance(answer, BaseException)})
        logger.warning("market_indices_missing", extra={"indices": ",".join(missing), "error": ",".join(errors) or "unreadable"})
    if quotes:
        state.quotes |= {index_id: (found, now) for index_id, found in quotes.items()}
        state.fetched_at, state.failed_at = now, None
    else:
        state.failed_at = now


def _row(index: Index, found: Quote | None, today: date) -> dict[str, Any]:
    def number(value: Decimal | None) -> float | None:
        return None if value is None else float(value)

    return {
        "id": index.id, "label": index.label,
        "price": number(found.price) if found else None,
        "change": number(found.change) if found else None,
        "changePct": number(found.change_pct) if found else None,
        "asOf": found.as_of_ms if found else None,
        "expiresToday": expires_on(index, today),
    }


async def snapshot(now: datetime, *, fetch: Callable[[Index], Awaitable[Any]] | None = None) -> dict[str, Any]:
    """The strip's figures, refreshed first when they are due.

    One caller refreshes at a time; the others get the prices already held, and wait only when there are none.
    ``refreshSeconds`` tells the page when to ask again (None: never, the strip is turned off).
    """
    now = now.astimezone(IST)
    state = _state
    enabled = is_enabled()
    if enabled and _is_due(state, now) and not (state.lock.locked() and _held(state, now)):
        async with state.lock:
            if _is_due(state, now):
                await _refresh(state, now, fetch or download)
    held = _held(state, now) if enabled else {}
    failing = _seconds_since(state.failed_at, now) < RETRY_SECONDS
    return {
        "available": bool(held),
        "marketOpen": _between(now, MARKET_OPENS, MARKET_CLOSES),
        "refreshSeconds": None if not enabled else max(_pace(now), RETRY_SECONDS) if failing else _pace(now),
        "source": SOURCE,
        "indices": [_row(index, held.get(index.id), now.date()) for index in INDICES] if held else [],
    }
