"""The index strip's prices (app.market_indices). Yahoo Finance is always faked here."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta

import httpx
import pytest

from app import db, market_indices as mi

TUESDAY = datetime(2026, 12, 29, 10, 0, tzinfo=mi.IST)  # market open, the last Tuesday of the month


def meta(price=25410.0, previous=25390.65, at: datetime = TUESDAY) -> dict:
    """One index's figures as Yahoo's spark endpoint gives them (recorded 2026-12-29, trimmed to what is read)."""
    return {
        "currency": "INR", "regularMarketPrice": price, "chartPreviousClose": previous,
        "regularMarketTime": int(at.timestamp()),
    }


def spark(indices, **by_id) -> dict:
    """One answer in that endpoint's layout. An index given as None is left out, as Yahoo does with one it does not know."""
    found = {index.symbol: by_id.get(index.id, meta()) for index in indices}
    return {"spark": {"result": [
        {"symbol": symbol, "response": [{"meta": figures}]} for symbol, figures in found.items() if figures is not None
    ], "error": None}}


class Feed:
    """A fake Yahoo: remembers which indices each request named, and can fail."""

    def __init__(self, **by_id):
        self.requests: list[list[str]] = []
        self.by_id = by_id
        self.error: Exception | None = None

    @property
    def calls(self) -> list[str]:
        return [index_id for request in self.requests for index_id in request]

    async def __call__(self, indices: tuple[mi.Index, ...]) -> dict:
        self.requests.append([index.id for index in indices])
        await asyncio.sleep(0)
        if self.error:
            raise self.error
        return spark(indices, **self.by_id)


@pytest.fixture(autouse=True)
def turned_on(monkeypatch):
    monkeypatch.setenv("MARKET_INDICES_ENABLED", "true")


def read(feed: Feed, now: datetime = TUESDAY) -> dict:
    return asyncio.run(mi.snapshot(now, fetch=feed))


def read_all(feed: Feed, now: datetime = TUESDAY) -> dict:
    return asyncio.run(mi.every_index(now, fetch=feed))


def row(payload: dict, index_id: str) -> dict:
    rows = payload["indices"] if "indices" in payload else [item for group in payload["groups"] for item in group["indices"]]
    return next(item for item in rows if item["id"] == index_id)


def test_change_and_percent_come_from_the_previous_close():
    payload = read(Feed(banknifty=meta(63300.0, 63391.75)))
    assert [item["label"] for item in payload["indices"]] == ["NIFTY", "SENSEX", "BANKNIFTY", "MIDCPNIFTY", "FINNIFTY"]
    nifty = row(payload, "nifty")
    assert (nifty["price"], nifty["change"], nifty["changePct"]) == (25410.0, 19.35, 0.08)
    assert nifty["asOf"] == int(TUESDAY.timestamp() * 1000)
    bank = row(payload, "banknifty")
    assert (bank["change"], bank["changePct"]) == (-91.75, -0.14)
    assert payload["available"] and payload["marketOpen"] and payload["source"] == "Yahoo Finance"


@pytest.mark.parametrize("bad", [
    meta(price=None), meta(price=0), meta(price=1e27), meta(price="n/a"), meta(price=float("nan")), {}, [], "x", None,
])
def test_an_unreadable_index_is_missing_never_zero_and_the_others_still_show(bad):
    payload = read(Feed(sensex=bad))
    sensex = row(payload, "sensex")
    assert (sensex["price"], sensex["change"], sensex["changePct"], sensex["asOf"]) == (None, None, None, None)
    assert row(payload, "nifty")["price"] == 25410.0


@pytest.mark.parametrize("bad", [None, [], {}, {"spark": None}, {"spark": {"result": None}}, {"spark": {"result": 5}}])
def test_an_unreadable_answer_is_unavailable(bad):
    async def fetch(indices):
        return bad

    assert asyncio.run(mi.snapshot(TUESDAY, fetch=fetch))["available"] is False


@pytest.mark.parametrize("entry", [None, {}, {"symbol": "^BSESN"}, {"symbol": "^BSESN", "response": None}, {"symbol": "^BSESN", "response": []},
                                   {"symbol": ["^BSESN"], "response": [{"meta": meta()}]}])
def test_one_broken_entry_does_not_lose_the_others(entry):
    answer = spark(mi.INDICES, sensex=None)
    answer["spark"]["result"].insert(0, entry)
    assert set(mi.parse_quotes(answer)) == {index.symbol for index in mi.INDICES} - {"^BSESN"}


def test_each_price_goes_to_its_own_index_whatever_the_order():
    async def fetch(indices):
        answer = spark(indices, nifty=meta(1.0), sensex=meta(2.0))
        answer["spark"]["result"].reverse()
        return answer

    payload = asyncio.run(mi.snapshot(TUESDAY, fetch=fetch))
    assert (row(payload, "nifty")["price"], row(payload, "sensex")["price"]) == (1.0, 2.0)


@pytest.mark.parametrize("previous", [None, 0, "x", 1e-30])
def test_without_a_previous_close_the_price_shows_and_the_change_is_missing(previous):
    nifty = row(read(Feed(nifty=meta(previous=previous))), "nifty")
    assert (nifty["price"], nifty["change"], nifty["changePct"]) == (25410.0, None, None)


def test_a_delayed_market_that_just_opened_has_no_change_yet_rather_than_zero():
    """Seen on the FTSE at its open: the old close compared with itself, because the previous close had moved on."""
    opened = {"currentTradingPeriod": {"regular": {"start": int(TUESDAY.timestamp())}}}
    waiting = meta(82519.08, 82519.08, at=TUESDAY - timedelta(hours=18))
    waiting |= opened
    sensex = row(read(Feed(sensex=waiting)), "sensex")
    assert (sensex["price"], sensex["change"], sensex["changePct"]) == (82519.08, None, None)

    mi.reset_state()
    closed = meta(7418.97, 7430.93, at=TUESDAY - timedelta(hours=7))  # Before its next session: a real change.
    closed |= opened
    assert row(read(Feed(sensex=closed)), "sensex")["change"] == -11.96


def test_a_move_that_rounds_to_nothing_is_a_plain_zero():
    nifty = row(read(Feed(nifty=meta(25390.649, 25390.65))), "nifty")
    assert str(nifty["change"]) == "0.0" and str(nifty["changePct"]) == "0.0"


def test_callers_share_one_round_of_requests():
    feed = Feed()

    async def many():
        return await asyncio.gather(*(mi.snapshot(TUESDAY, fetch=feed) for _ in range(20)))

    payloads = asyncio.run(many())
    assert len(feed.requests) == 1  # All five in one request.
    assert all(p["available"] for p in payloads)
    read(feed, TUESDAY + timedelta(seconds=30))
    assert len(feed.calls) == len(mi.INDICES)
    read(feed, TUESDAY + timedelta(seconds=60))
    assert len(feed.calls) == 2 * len(mi.INDICES)


def test_a_slow_refresh_does_not_hold_up_readers_who_have_prices():
    read(Feed())

    async def during_refresh():
        release = asyncio.Event()

        async def slow(indices):
            await release.wait()
            return spark(indices, nifty=meta(26000.0))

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
    feed.by_id = {index.id: meta(26000.0) for index in mi.INDICES} | {"sensex": None}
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
    answer = meta()
    answer["regularMarketTime"] = "1e999999"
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
        asyncio.run(mi.download(mi.new_client(transport), mi.INDICES))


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
    feed = Feed(**{index.id: meta(at=friday_close) for index in mi.INDICES})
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


def test_the_request_names_only_the_indices_and_the_app():
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=spark(mi.INDICES))

    asyncio.run(mi.download(mi.new_client(httpx.MockTransport(answer)), mi.INDICES))
    assert len(seen) == 1
    assert (seen[0].url.host, seen[0].url.path) == ("query1.finance.yahoo.com", "/v7/finance/spark")
    assert dict(seen[0].url.params) == {"symbols": ",".join(index.symbol for index in mi.INDICES), "range": "1d", "interval": "1d"}
    assert seen[0].headers["user-agent"] == "CA-Mode/1.0"
    assert "cookie" not in seen[0].headers


# ── The long list ("See more") ─────────────────────────────────────────────────

def test_every_index_is_listed_once_with_the_strips_five_first():
    payload = read_all(Feed())
    assert [group["title"] for group in payload["groups"]] == ["India", "US and Americas", "Asia Pacific", "Europe", "Indian sectors"]
    rows = [item for group in payload["groups"] for item in group["indices"]]
    assert [item["id"] for item in rows[:5]] == [index.id for index in mi.INDICES]
    assert len({item["id"] for item in rows}) == len(rows) == len(mi.INDICES) + len(mi.MORE_INDICES)
    assert len({index.symbol for index in mi.INDICES + mi.MORE_INDICES}) == len(rows)
    assert {"S&P 500", "NASDAQ 100"} <= {item["label"] for item in rows}
    assert row(payload, "sp500")["price"] == 25410.0
    assert payload["source"] == "Yahoo Finance" and payload["available"]


def test_the_strip_never_asks_for_the_long_list_and_both_share_its_five():
    feed = Feed()
    read(feed)
    assert feed.calls == [index.id for index in mi.INDICES]
    read_all(feed)
    assert sorted(feed.calls) == sorted(index.id for index in mi.INDICES + mi.MORE_INDICES)


@pytest.mark.parametrize("now", [TUESDAY, TUESDAY.replace(hour=21), TUESDAY.replace(hour=1)])
def test_the_long_list_refreshes_every_five_minutes_at_any_hour(now):
    feed = Feed()
    read_all(feed, now)
    read_all(feed, now + timedelta(minutes=4))
    assert feed.calls.count("sp500") == 1
    read_all(feed, now + timedelta(minutes=5))
    assert feed.calls.count("sp500") == 2


def test_the_long_list_follows_the_faster_of_the_two_paces():
    assert read_all(Feed())["refreshSeconds"] == 60
    assert read_all(Feed(), TUESDAY.replace(hour=21))["refreshSeconds"] == 300


def test_a_slow_long_list_does_not_hold_up_the_strip():
    async def run():
        released = asyncio.Event()

        async def fetch(indices):
            if indices != mi.INDICES:
                await released.wait()
            return spark(indices)

        slow = asyncio.create_task(mi.every_index(TUESDAY, fetch=fetch))
        await asyncio.sleep(0)
        strip = await asyncio.wait_for(mi.snapshot(TUESDAY, fetch=fetch), 1)
        assert not slow.done()
        released.set()
        return strip, await slow

    strip, everything = asyncio.run(run())
    assert strip["available"] and row(everything, "sp500")["price"] == 25410.0


def test_the_long_list_takes_three_requests_of_at_most_twenty_indices():
    feed = Feed()
    asyncio.run(mi._ask(mi.MORE_INDICES, feed))
    assert [len(request) for request in feed.requests] == [20, 20, 13]
    assert feed.calls == [index.id for index in mi.MORE_INDICES]


def test_a_failed_request_loses_only_its_own_indices():
    async def fetch(indices):
        if any(index.id == "sp500" for index in indices):
            raise httpx.ReadTimeout("slow")
        return spark(indices)

    payload = asyncio.run(mi.every_index(TUESDAY, fetch=fetch))
    assert (row(payload, "sp500")["price"], row(payload, "nifty")["price"], row(payload, "niftymetal")["price"]) == (None, 25410.0, 25410.0)


def test_a_failure_just_before_the_open_still_wakes_at_the_open():
    feed = Feed()
    feed.error = httpx.ConnectError("down")
    assert read(feed, TUESDAY.replace(hour=9, minute=5))["refreshSeconds"] == 600


def test_mostly_failing_waits_too():
    assert read(Feed(sensex=None, banknifty=None, finnifty={}))["refreshSeconds"] == 300
    mi.reset_state()
    assert read(Feed(sensex=None, banknifty=None))["refreshSeconds"] == 60


def test_expiry_badges_in_the_long_list():
    def expiring(day):
        return {index.id for index in mi.MORE_INDICES if mi.expires_on(index, date.fromisoformat(day))}

    assert expiring("2026-12-29") == {"niftynxt50"}  # the last Tuesday
    assert expiring("2026-12-31") == {"bankex"}  # the last Thursday
    assert expiring("2026-12-22") == set()


def test_the_long_list_is_off_with_the_strip(monkeypatch):
    monkeypatch.setenv("MARKET_INDICES_ENABLED", "false")
    feed = Feed()
    assert read_all(feed) == {"available": False, "refreshSeconds": None, "source": "Yahoo Finance", "groups": []}
    assert feed.calls == []


# ── The route ─────────────────────────────────────────────────────────────────

@pytest.fixture
def fake_feed(monkeypatch):
    feed = Feed()
    monkeypatch.setattr(mi, "download", lambda client, indices: feed(indices))
    return feed


@pytest.mark.parametrize("path", ["/api/market/indices", "/api/market/indices/all"])
def test_the_route_needs_a_profile(client, fake_feed, path):
    assert client.get(path).status_code == 401
    assert fake_feed.calls == []


def test_the_route_returns_the_strip(client, signed_in, fake_feed):
    response = client.get("/api/market/indices")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert row(response.json(), "nifty")["price"] == 25410.0


def test_the_long_list_route(client, signed_in, fake_feed):
    response = client.get("/api/market/indices/all")
    assert response.status_code == 200
    assert row(response.json(), "nasdaq100")["price"] == 25410.0


@pytest.mark.parametrize("path", ["/api/market/indices", "/api/market/indices/all"])
def test_polling_does_not_keep_an_idle_session_alive(client, signed_in, fake_feed, path):
    with db.connect_db() as connection:
        connection.execute("UPDATE oauth_sessions SET updated_at = updated_at - 60000")
        before = connection.execute("SELECT id, updated_at FROM oauth_sessions").fetchall()
    client.get(path)
    with db.connect_db() as connection:
        after = connection.execute("SELECT id, updated_at FROM oauth_sessions").fetchall()
    assert [tuple(r) for r in before] == [tuple(r) for r in after]
