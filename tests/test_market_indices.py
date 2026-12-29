"""The index strip's prices (app.market_indices). Yahoo Finance is always faked here."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta

import httpx
import pytest

from app import db, market_indices as mi

TUESDAY = datetime(2026, 12, 29, 10, 0, tzinfo=mi.IST)  # market open, the last Tuesday of the month


def chart(price=25410.0, previous=25390.65, at: datetime = TUESDAY) -> dict:
    """One index in the layout of Yahoo's chart endpoint (recorded 2026-12-29, trimmed to what is read)."""
    return {"chart": {"result": [{"meta": {
        "currency": "INR", "regularMarketPrice": price, "chartPreviousClose": previous,
        "regularMarketTime": int(at.timestamp()),
    }}], "error": None}}


class Feed:
    """A fake Yahoo: counts rounds of requests and can fail."""

    def __init__(self, **by_id):
        self.calls: list[str] = []
        self.by_id = by_id
        self.error: Exception | None = None

    async def __call__(self, index: mi.Index) -> dict:
        self.calls.append(index.id)
        await asyncio.sleep(0)
        if self.error:
            raise self.error
        answer = self.by_id.get(index.id, chart())
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture(autouse=True)
def turned_on(monkeypatch):
    monkeypatch.setenv("MARKET_INDICES_ENABLED", "true")


def read(feed: Feed, now: datetime = TUESDAY) -> dict:
    return asyncio.run(mi.snapshot(now, fetch=feed))


def row(payload: dict, index_id: str) -> dict:
    return next(item for item in payload["indices"] if item["id"] == index_id)


def test_change_and_percent_come_from_the_previous_close():
    payload = read(Feed(banknifty=chart(63300.0, 63391.75)))
    assert [item["label"] for item in payload["indices"]] == ["NIFTY", "SENSEX", "BANKNIFTY", "MIDCPNIFTY", "FINNIFTY"]
    nifty = row(payload, "nifty")
    assert (nifty["price"], nifty["change"], nifty["changePct"]) == (25410.0, 19.35, 0.08)
    assert nifty["asOf"] == int(TUESDAY.timestamp() * 1000)
    bank = row(payload, "banknifty")
    assert (bank["change"], bank["changePct"]) == (-91.75, -0.14)
    assert payload["available"] and payload["marketOpen"] and payload["source"] == "Yahoo Finance"


@pytest.mark.parametrize("bad", [
    chart(price=None), chart(price=0), chart(price=1e27), chart(price="n/a"), chart(price=float("nan")), {"chart": {"result": None}}, {}, [],
    httpx.ReadTimeout("slow"),
])
def test_an_unreadable_index_is_missing_never_zero_and_the_others_still_show(bad):
    payload = read(Feed(sensex=bad))
    sensex = row(payload, "sensex")
    assert (sensex["price"], sensex["change"], sensex["changePct"], sensex["asOf"]) == (None, None, None, None)
    assert row(payload, "nifty")["price"] == 25410.0


@pytest.mark.parametrize("previous", [None, 0, "x", 1e-30])
def test_without_a_previous_close_the_price_shows_and_the_change_is_missing(previous):
    nifty = row(read(Feed(nifty=chart(previous=previous))), "nifty")
    assert (nifty["price"], nifty["change"], nifty["changePct"]) == (25410.0, None, None)


def test_a_move_that_rounds_to_nothing_is_a_plain_zero():
    nifty = row(read(Feed(nifty=chart(25390.649, 25390.65))), "nifty")
    assert str(nifty["change"]) == "0.0" and str(nifty["changePct"]) == "0.0"


def test_callers_share_one_round_of_requests():
    feed = Feed()

    async def many():
        return await asyncio.gather(*(mi.snapshot(TUESDAY, fetch=feed) for _ in range(20)))

    payloads = asyncio.run(many())
    assert len(feed.calls) == len(mi.INDICES)
    assert all(p["available"] for p in payloads)
    read(feed, TUESDAY + timedelta(seconds=30))
    assert len(feed.calls) == len(mi.INDICES)
    read(feed, TUESDAY + timedelta(seconds=60))
    assert len(feed.calls) == 2 * len(mi.INDICES)


def test_a_slow_refresh_does_not_hold_up_readers_who_have_prices():
    read(Feed())

    async def during_refresh():
        release = asyncio.Event()

        async def slow(index):
            await release.wait()
            return chart(26000.0)

        later = TUESDAY + timedelta(minutes=2)
        refreshing = asyncio.create_task(mi.snapshot(later, fetch=slow))
        await asyncio.sleep(0)
        waiting = await asyncio.wait_for(mi.snapshot(later, fetch=slow), timeout=1)
        release.set()
        return waiting, await refreshing

    waiting, refreshed = asyncio.run(during_refresh())
    assert row(waiting, "nifty")["price"] == 25410.0
    assert row(refreshed, "nifty")["price"] == 26000.0


def test_a_failed_refresh_keeps_the_last_prices_with_their_time_and_waits_before_retrying():
    feed = Feed()
    read(feed)
    feed.error = httpx.ConnectError("down")
    later = TUESDAY + timedelta(minutes=2)
    payload = read(feed, later)
    assert row(payload, "nifty")["price"] == 25410.0
    assert row(payload, "nifty")["asOf"] == int(TUESDAY.timestamp() * 1000)
    tried = len(feed.calls)
    read(feed, later + timedelta(minutes=4))
    assert len(feed.calls) == tried
    read(feed, later + timedelta(minutes=5))
    assert len(feed.calls) == tried + len(mi.INDICES)


def test_one_failing_index_keeps_its_last_price_for_a_day_while_the_others_move_on():
    feed = Feed()
    read(feed)
    feed.by_id = {index.id: chart(26000.0) for index in mi.INDICES} | {"sensex": httpx.ReadTimeout("slow")}
    soon = read(feed, TUESDAY + timedelta(minutes=1))
    assert (row(soon, "sensex")["price"], row(soon, "nifty")["price"]) == (25410.0, 26000.0)
    assert row(soon, "sensex")["asOf"] == int(TUESDAY.timestamp() * 1000)
    assert row(read(feed, TUESDAY + timedelta(hours=23)), "sensex")["price"] == 25410.0
    late = read(feed, TUESDAY + timedelta(hours=25))
    assert (row(late, "sensex")["price"], row(late, "nifty")["price"]) == (None, 26000.0)


def test_everyone_waits_for_the_first_prices_after_more_than_a_day():
    read(Feed())

    async def together():
        later = TUESDAY + timedelta(hours=25)
        return await asyncio.gather(*(mi.snapshot(later, fetch=Feed()) for _ in range(3)))

    assert [payload["available"] for payload in asyncio.run(together())] == [True, True, True]


def test_an_absurd_time_is_missing():
    answer = chart()
    answer["chart"]["result"][0]["meta"]["regularMarketTime"] = "1e999999"
    nifty = row(read(Feed(nifty=answer)), "nifty")
    assert (nifty["price"], nifty["asOf"]) == (25410.0, None)


def test_a_trickling_answer_is_cut_off(monkeypatch):
    monkeypatch.setattr(mi, "TIMEOUT_SECONDS", 0.05)

    class Trickle(httpx.AsyncByteStream):
        async def __aiter__(self):
            for _ in range(100):
                await asyncio.sleep(0.02)
                yield b" "

    transport = httpx.MockTransport(lambda request: httpx.Response(200, stream=Trickle()))
    with pytest.raises(TimeoutError):
        asyncio.run(mi.download(mi.INDICES[0], transport=transport))


def test_prices_are_dropped_after_a_day_without_a_successful_refresh():
    feed = Feed()
    read(feed)
    feed.error = httpx.ConnectError("down")
    assert read(feed, TUESDAY + timedelta(hours=23))["available"]
    gone = read(feed, TUESDAY + timedelta(hours=25))
    assert gone["available"] is False and gone["indices"] == []


def test_nothing_ever_read_is_unavailable_and_says_when_to_ask_again():
    feed = Feed()
    feed.error = httpx.ConnectError("down")
    payload = read(feed)
    assert payload["available"] is False and payload["indices"] == [] and payload["refreshSeconds"] == 300


def test_a_weekend_shows_fridays_close():
    friday_close = datetime(2027, 1, 8, 15, 30, tzinfo=mi.IST)
    sunday = datetime(2027, 1, 10, 12, 0, tzinfo=mi.IST)
    feed = Feed(**{index.id: chart(at=friday_close) for index in mi.INDICES})
    payload = read(feed, sunday)
    assert payload["available"] and payload["marketOpen"] is False and payload["refreshSeconds"] == 900
    assert row(payload, "nifty")["asOf"] == int(friday_close.timestamp() * 1000)


@pytest.mark.parametrize(("clock", "is_open", "refresh"), [
    ((9, 0), False, 900),    # exactly 15 minutes before the open
    ((9, 10), False, 300),   # wakes at the open
    ((9, 15), True, 60),
    ((15, 29), True, 60),
    ((15, 30), False, 60),   # SENSEX is about 15 minutes late, so the final close is still coming
    ((15, 49), False, 60),
    ((15, 50), False, 900),
])
def test_refresh_pace_through_the_day(clock, is_open, refresh):
    payload = read(Feed(), TUESDAY.replace(hour=clock[0], minute=clock[1]))
    assert (payload["marketOpen"], payload["refreshSeconds"]) == (is_open, refresh)


def test_the_time_zone_of_the_caller_does_not_matter():
    from datetime import UTC
    assert read(Feed(), TUESDAY.astimezone(UTC))["marketOpen"] is True


def test_a_holiday_is_closed():
    assert read(Feed(), datetime(2027, 1, 26, 11, 0, tzinfo=mi.IST))["marketOpen"] is False


@pytest.mark.parametrize(("day", "expiring"), [
    ("2026-12-29", {"nifty", "banknifty", "midcpnifty", "finnifty"}),  # last Tuesday (the user's screenshot)
    ("2026-12-31", {"sensex"}),
    ("2027-01-05", {"nifty"}),
    ("2027-01-06", set()),
    ("2027-01-25", {"nifty", "banknifty", "midcpnifty", "finnifty"}),  # Tuesday 26th is Republic Day
    ("2027-01-26", set()),
    ("2027-04-13", {"nifty", "sensex"}),  # Wednesday 14th and Thursday 15th are both holidays
    ("2027-04-14", set()),
    ("2027-04-15", set()),
    ("2028-01-04", set()),  # no holiday list for the year: no badge rather than a guess
])
def test_expiry_days(day, expiring):
    assert {index.id for index in mi.INDICES if mi.expires_on(index, date.fromisoformat(day))} == expiring


def test_expiry_is_worked_out_when_read_not_when_fetched():
    feed = Feed()
    read(feed, TUESDAY.replace(hour=23, minute=59))
    after_midnight = read(feed, datetime(2026, 12, 30, 0, 1, tzinfo=mi.IST))
    assert len(feed.calls) == len(mi.INDICES)
    assert not any(item["expiresToday"] for item in after_midnight["indices"])


def test_turned_off_asks_nothing_and_tells_the_page_to_stop(monkeypatch):
    monkeypatch.setenv("MARKET_INDICES_ENABLED", "false")
    feed = Feed()
    payload = read(feed)
    assert payload == {"available": False, "marketOpen": True, "refreshSeconds": None, "source": "Yahoo Finance", "indices": []}
    assert feed.calls == []


def test_the_request_names_only_the_index_and_the_app(monkeypatch):
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=chart())

    asyncio.run(mi.download(mi.INDICES[0], transport=httpx.MockTransport(answer)))
    assert str(seen[0].url) == "https://query1.finance.yahoo.com/v8/finance/chart/%5ENSEI?range=1d&interval=1d"
    assert seen[0].headers["user-agent"] == "CA-Mode/1.0"
    assert "cookie" not in seen[0].headers


# ── The route ─────────────────────────────────────────────────────────────────

@pytest.fixture
def fake_feed(monkeypatch):
    feed = Feed()
    monkeypatch.setattr(mi, "download", feed)
    return feed


def test_the_route_needs_a_profile(client, fake_feed):
    assert client.get("/api/market/indices").status_code == 401
    assert fake_feed.calls == []


def test_the_route_returns_the_strip(client, signed_in, fake_feed):
    response = client.get("/api/market/indices")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert row(response.json(), "nifty")["price"] == 25410.0


def test_polling_does_not_keep_an_idle_session_alive(client, signed_in, fake_feed):
    with db.connect_db() as connection:
        connection.execute("UPDATE oauth_sessions SET updated_at = updated_at - 60000")
        before = connection.execute("SELECT id, updated_at FROM oauth_sessions").fetchall()
    client.get("/api/market/indices")
    with db.connect_db() as connection:
        after = connection.execute("SELECT id, updated_at FROM oauth_sessions").fetchall()
    assert [tuple(r) for r in before] == [tuple(r) for r in after]
