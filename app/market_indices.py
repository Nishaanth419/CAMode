"""Index prices from Yahoo Finance: five for the strip on every page, and the long list behind "See more".

Up to ``MAX_SYMBOLS`` indices come in one small request (``download``), made by the server and shared by every
profile: it names only the indices, so nothing about a user is sent. The strip's five (``INDICES``) are read at most once
a minute while the Indian market is open. The rest (``MORE_INDICES``, Indian and world) are read only while
someone has the list open, at most every ``MORE_SECONDS``. The two are kept apart (``_strip``, ``_more``),
so a slow long list never holds up the strip.

Prices live in memory only. Each carries Yahoo's own time for it (``regularMarketTime``;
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
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Final, Literal

import httpx

from .amfi import USER_AGENT

logger = logging.getLogger("ca_mode.market_indices")

# India has no daylight saving, so a fixed offset needs no tz data.
IST: Final = timezone(timedelta(hours=5, minutes=30), "IST")
SOURCE: Final = "Yahoo Finance"
SPARK_URL: Final = "https://query1.finance.yahoo.com/v7/finance/spark"
MAX_SYMBOLS: Final = 20  # Yahoo answers 400 to more.
# For one whole answer, however slowly it arrives; the page gives up after 20 seconds.
TIMEOUT_SECONDS: Final = 8

MARKET_OPENS: Final = time(9, 15)
MARKET_CLOSES: Final = time(15, 30)
# SENSEX arrives about 15 minutes late, so its closing price is only there by now.
LAST_PRICES_BY: Final = time(15, 50)

LIVE_SECONDS: Final = 60
# Some market is open at most hours, so the long list has one pace.
MORE_SECONDS: Final = 5 * 60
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
    expiry_weekday: int | None = None  # None: no options, or none marked here.
    expiry: Literal["weekly", "monthly"] = "monthly"


@dataclass(frozen=True)
class Group:
    title: str
    indices: tuple[Index, ...]


INDICES: Final = (
    Index("nifty", "NIFTY", "^NSEI", TUESDAY, "weekly"),
    Index("sensex", "SENSEX", "^BSESN", THURSDAY, "weekly"),
    Index("banknifty", "BANKNIFTY", "^NSEBANK", TUESDAY, "monthly"),
    Index("midcpnifty", "MIDCPNIFTY", "NIFTY_MID_SELECT.NS", TUESDAY, "monthly"),
    Index("finnifty", "FINNIFTY", "NIFTY_FIN_SERVICE.NS", TUESDAY, "monthly"),
)

# What "See more" lists, in order. A search of Yahoo found no GIFT Nifty (2026-12-29).
GROUPS: Final = (
    Group("India", INDICES + (
        Index("niftynxt50", "NIFTY NEXT 50", "^NSMIDCP", TUESDAY, "monthly"),
        Index("bankex", "BSE BANKEX", "BSE-BANK.BO", THURSDAY, "monthly"),
        Index("nifty100", "NIFTY 100", "^CNX100"),
        Index("nifty200", "NIFTY 200", "^CNX200"),
        Index("nifty500", "NIFTY 500", "^CRSLDX"),
        Index("bse500", "BSE 500", "BSE-500.BO"),
        Index("midcap100", "NIFTY MIDCAP 100", "NIFTY_MIDCAP_100.NS"),
        Index("midcap150", "NIFTY MIDCAP 150", "NIFTYMIDCAP150.NS"),
        Index("smallcap100", "NIFTY SMALLCAP 100", "^CNXSC"),
        Index("smallcap250", "NIFTY SMALLCAP 250", "NIFTYSMLCAP250.NS"),
        Index("bsemidcap150", "BSE 150 MIDCAP", "MID150.BO"),
        Index("bsesmallcap250", "BSE 250 SMALLCAP", "SML250.BO"),
        Index("indiavix", "INDIA VIX", "^INDIAVIX"),
    )),
    Group("US and Americas", (
        Index("sp500", "S&P 500", "^GSPC"),
        Index("nasdaq100", "NASDAQ 100", "^NDX"),
        Index("nasdaq", "NASDAQ Composite", "^IXIC"),
        Index("dowjones", "Dow Jones", "^DJI"),
        Index("russell2000", "Russell 2000", "^RUT"),
        Index("vix", "VIX (US)", "^VIX"),
        Index("tsx", "S&P/TSX (Canada)", "^GSPTSE"),
        Index("bovespa", "Bovespa (Brazil)", "^BVSP"),
        Index("ipc", "IPC (Mexico)", "^MXX"),
    )),
    Group("Asia Pacific", (
        Index("nikkei225", "Nikkei 225 (Japan)", "^N225"),
        Index("hangseng", "Hang Seng (Hong Kong)", "^HSI"),
        Index("shanghai", "Shanghai Composite (China)", "000001.SS"),
        Index("csi300", "CSI 300 (China)", "000300.SS"),
        Index("kospi", "KOSPI (South Korea)", "^KS11"),
        Index("taiex", "TAIEX (Taiwan)", "^TWII"),
        Index("asx200", "ASX 200 (Australia)", "^AXJO"),
        Index("sti", "Straits Times (Singapore)", "^STI"),
        Index("jakarta", "IDX Composite (Indonesia)", "^JKSE"),
    )),
    Group("Europe", (
        Index("ftse100", "FTSE 100 (UK)", "^FTSE"),
        Index("dax", "DAX (Germany)", "^GDAXI"),
        Index("cac40", "CAC 40 (France)", "^FCHI"),
        Index("eurostoxx50", "Euro Stoxx 50", "^STOXX50E"),
        Index("smi", "SMI (Switzerland)", "^SSMI"),
        Index("ibex35", "IBEX 35 (Spain)", "^IBEX"),
        Index("ftsemib", "FTSE MIB (Italy)", "FTSEMIB.MI"),
    )),
    Group("Indian sectors", (
        Index("niftyit", "NIFTY IT", "^CNXIT"),
        Index("niftyauto", "NIFTY AUTO", "^CNXAUTO"),
        Index("niftypharma", "NIFTY PHARMA", "^CNXPHARMA"),
        Index("niftyhealthcare", "NIFTY HEALTHCARE", "NIFTY_HEALTHCARE.NS"),
        Index("niftyfmcg", "NIFTY FMCG", "^CNXFMCG"),
        Index("niftyconsumerdurables", "NIFTY CONSUMER DURABLES", "NIFTY_CONSR_DURBL.NS"),
        Index("niftymetal", "NIFTY METAL", "^CNXMETAL"),
        Index("niftyenergy", "NIFTY ENERGY", "^CNXENERGY"),
        Index("niftyoilandgas", "NIFTY OIL & GAS", "NIFTY_OIL_AND_GAS.NS"),
        Index("niftyrealty", "NIFTY REALTY", "^CNXREALTY"),
        Index("niftyinfra", "NIFTY INFRA", "^CNXINFRA"),
        Index("niftypsubank", "NIFTY PSU BANK", "^CNXPSUBANK"),
        Index("niftyprivatebank", "NIFTY PRIVATE BANK", "NIFTY_PVT_BANK.NS"),
        Index("niftypse", "NIFTY PSE", "^CNXPSE"),
        Index("niftymedia", "NIFTY MEDIA", "^CNXMEDIA"),
    )),
)
MORE_INDICES: Final = tuple(index for group in GROUPS for index in group.indices if index not in INDICES)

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
    indices: tuple[Index, ...]
    quotes: dict[str, tuple[Quote, datetime]] = field(default_factory=dict)  # Each with when it was read, which is not the price's own time.
    fetched_at: datetime | None = None
    failed_at: datetime | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


_strip = _State(INDICES)
_more = _State(MORE_INDICES)


def reset_state() -> None:
    global _strip, _more
    _strip, _more = _State(INDICES), _State(MORE_INDICES)


def is_enabled() -> bool:
    return os.getenv("MARKET_INDICES_ENABLED", "true").strip().lower() not in {"0", "false", "no", "off"}


# ── Trading days and expiries ─────────────────────────────────────────────────

def is_trading_day(day: date) -> bool:
    """A weekday that is not a listed holiday; a year without a list counts every weekday."""
    return day.weekday() < 5 and day not in TRADING_HOLIDAYS.get(day.year, frozenset())


def expires_on(index: Index, day: date) -> bool:
    """Whether the index's options expire on ``day``: its weekday, or the trading day before a holiday."""
    if index.expiry_weekday is None or not is_trading_day(day):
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


def _is_before_session(meta: dict[str, Any], seconds: Decimal) -> bool:
    """Whether the price is older than the session Yahoo counts from.

    A delayed market has no new price for its first minutes, but its previous close has already moved on:
    the old price is then compared with itself, and the change would read as zero.
    """
    try:
        opened = _positive(meta["currentTradingPeriod"]["regular"]["start"])
    except (KeyError, TypeError):
        return False
    return opened is not None and seconds < opened


def parse_quote(meta: Any) -> Quote | None:
    """The price in one index's figures, or None when it has none; a missing previous close leaves the change None."""
    price = _positive(meta.get("regularMarketPrice")) if isinstance(meta, dict) else None
    if price is None:
        return None
    previous = _positive(meta.get("chartPreviousClose"))
    seconds = _positive(meta.get("regularMarketTime"))
    if price == previous and seconds and _is_before_session(meta, seconds):
        previous = None
    return Quote(
        price=_round(price),
        change=_round(price - previous) if previous else None,
        change_pct=_round((price - previous) / previous * 100) if previous else None,
        as_of_ms=int(seconds) * 1000 if seconds else None,
    )


def parse_quotes(payload: Any) -> dict[str, Quote]:
    """The prices in one answer by symbol. Yahoo leaves out a symbol it does not know; an unreadable one is left out here."""
    try:
        entries = list(payload["spark"]["result"])
    except (KeyError, TypeError):
        return {}
    quotes: dict[str, Quote] = {}
    for entry in entries:
        try:
            symbol, meta = entry["symbol"], entry["response"][0]["meta"]
        except (KeyError, IndexError, TypeError):
            continue
        if isinstance(symbol, str) and (found := parse_quote(meta)):
            quotes[symbol] = found
    return quotes


def new_client(transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=TIMEOUT_SECONDS, headers={"User-Agent": USER_AGENT}, transport=transport)


async def download(client: httpx.AsyncClient, indices: tuple[Index, ...]) -> Any:
    symbols = ",".join(index.symbol for index in indices)
    async with asyncio.timeout(TIMEOUT_SECONDS):
        response = await client.get(SPARK_URL, params={"symbols": symbols, "range": "1d", "interval": "1d"})
        response.raise_for_status()
        return json.loads(response.content)


# ── Keeping prices fresh ──────────────────────────────────────────────────────

Fetch = Callable[[tuple[Index, ...]], Awaitable[Any]]


def _between(now: datetime, start: time, end: time) -> bool:
    return is_trading_day(now.date()) and start <= now.time() < end


def _lasts(state: _State, now: datetime) -> int:
    """Seconds a list's prices are good for."""
    if state is _more:
        return MORE_SECONDS
    return LIVE_SECONDS if _between(now, MARKET_OPENS, LAST_PRICES_BY) else IDLE_SECONDS


def _pace(state: _State, now: datetime) -> int:
    """Seconds until a list is worth asking for again; the strip wakes at the open."""
    pace = _lasts(state, now)
    if state is _strip and is_trading_day(now.date()) and now.time() < MARKET_OPENS:
        opens = datetime.combine(now.date(), MARKET_OPENS, tzinfo=now.tzinfo)
        pace = max(1, min(IDLE_SECONDS, int((opens - now).total_seconds())))
    return max(pace, RETRY_SECONDS) if _is_failing(state, now) else pace


def _seconds_since(moment: datetime | None, now: datetime) -> float:
    return (now - moment).total_seconds() if moment else float("inf")


def _is_failing(state: _State, now: datetime) -> bool:
    return _seconds_since(state.failed_at, now) < RETRY_SECONDS


def _is_due(state: _State, now: datetime) -> bool:
    return not _is_failing(state, now) and _seconds_since(state.fetched_at, now) >= _lasts(state, now) - _DUE_SLACK_SECONDS


def _held(state: _State, now: datetime) -> dict[str, Quote]:
    """The prices still recent enough to show."""
    return {index_id: found for index_id, (found, read_at) in state.quotes.items() if _seconds_since(read_at, now) <= KEEP_SECONDS}


async def _ask(indices: tuple[Index, ...], fetch: Fetch | None) -> list[Any]:
    """The answers for a list, ``MAX_SYMBOLS`` indices to each; a request that fails leaves its error in its place."""
    if fetch is None:
        async with new_client() as client:
            return await _ask(indices, lambda batch: download(client, batch))
    batches = [indices[start:start + MAX_SYMBOLS] for start in range(0, len(indices), MAX_SYMBOLS)]
    return await asyncio.gather(*(fetch(batch) for batch in batches), return_exceptions=True)


async def _refresh(state: _State, now: datetime, fetch: Fetch | None) -> None:
    answers = await _ask(state.indices, fetch)
    by_symbol: dict[str, Quote] = {}
    for answer in answers:
        if not isinstance(answer, BaseException):
            by_symbol |= parse_quotes(answer)
    quotes = {index.id: by_symbol[index.symbol] for index in state.indices if index.symbol in by_symbol}
    missing = [index.id for index in state.indices if index.id not in quotes]
    if missing:
        errors = sorted({type(answer).__name__ for answer in answers if isinstance(answer, BaseException)})
        logger.warning("market_indices_missing", extra={"indices": ",".join(missing), "error": ",".join(errors) or "unreadable"})
    if quotes:
        state.quotes |= {index_id: (found, now) for index_id, found in quotes.items()}
        state.fetched_at = now
    # Most of them missing is a sign to ask less, not again at the next turn.
    state.failed_at = now if len(missing) * 2 > len(state.indices) else None


async def _current(state: _State, now: datetime, fetch: Fetch | None) -> dict[str, Quote]:
    """A list's prices, refreshed first when they are due.

    One caller refreshes at a time; the others get the prices already held, and wait only when there are none.
    """
    if _is_due(state, now) and not (state.lock.locked() and _held(state, now)):
        async with state.lock:
            if _is_due(state, now):
                await _refresh(state, now, fetch)
    return _held(state, now)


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


async def snapshot(now: datetime, *, fetch: Fetch | None = None) -> dict[str, Any]:
    """The strip's figures. ``refreshSeconds`` tells the page when to ask again (None: never, it is turned off)."""
    now = now.astimezone(IST)
    enabled = is_enabled()
    held = await _current(_strip, now, fetch) if enabled else {}
    return {
        "available": bool(held),
        "marketOpen": _between(now, MARKET_OPENS, MARKET_CLOSES),
        "refreshSeconds": _pace(_strip, now) if enabled else None,
        "source": SOURCE,
        "indices": [_row(index, held.get(index.id), now.date()) for index in INDICES] if held else [],
    }


async def every_index(now: datetime, *, fetch: Fetch | None = None) -> dict[str, Any]:
    """The "See more" list by group, the strip's five included; each list is refreshed at its own pace."""
    now = now.astimezone(IST)
    enabled = is_enabled()
    held: dict[str, Quote] = {}
    if enabled:
        strip, more = await asyncio.gather(_current(_strip, now, fetch), _current(_more, now, fetch))
        held = strip | more
    return {
        "available": bool(held),
        "refreshSeconds": min(_pace(_strip, now), _pace(_more, now)) if enabled else None,
        "source": SOURCE,
        "groups": [
            {"title": group.title, "indices": [_row(index, held.get(index.id), now.date()) for index in group.indices]}
            for group in GROUPS
        ] if held else [],
    }
