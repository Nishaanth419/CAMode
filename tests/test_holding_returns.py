"""XIRR on the Holdings page: each mutual fund row matched to the detailed CAS (``mf_returns.add_fund_returns``)."""

from __future__ import annotations

import base64
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from app import cas, mf_ledger, mf_math, mf_returns, snapshots
from app.portfolio_math import same_fund_name
from fixtures import indmoney_sample
from mf_fixtures import scheme, statement
from test_mf_returns import TODAY, ledger, nav, pct

ISIN = "INF179K01VK6"
OTHER = "INF846K01DP8"
SIMPLE = [("2024-01-10", "PURCHASE", "1000", "10", "100")]


def holding(name="HDFC Index Fund Nifty 50", code="118989", asset_type="MF"):
    return {"name": name, "code": code, "asset_type": asset_type}


def fund_return(row, schemes, navs=None):
    mf_returns.add_fund_returns([row], schemes, nav() if navs is None else navs, TODAY)
    return row["fund_return"]


def folios(*pairs):
    """A ledger with one statement per (folio number, scheme)."""
    result = []
    for folio, item in pairs:
        data = statement(item, folio=folio)
        result.append({
            "uploadedAt": 1, "period_from": data.statement_period.from_, "period_to": data.statement_period.to,
            "ledger": mf_ledger.extract(data, mf_ledger.folio_key_for(b"s" * 32)),
        })
    return mf_ledger.build(result)


@pytest.mark.parametrize("code", [ISIN, ISIN.lower()])
def test_isin_match_equals_the_returns_page(code):
    schemes = ledger(scheme())
    found = fund_return(holding("Any name", code), schemes)

    page = mf_returns.scheme_returns(schemes[0], nav(), TODAY)
    assert found == {"xirr": page["xirr"], "absoluteReturnPct": None, "returnReason": None, "status": "ok", "reason": None}
    assert found["xirr"] is not None


def test_an_isin_that_is_not_in_the_cas_never_falls_back_to_the_name():
    found = fund_return(holding(code=OTHER), ledger(scheme()))

    assert (found["status"], found["xirr"], found["absoluteReturnPct"]) == ("not_in_cas", None, None)
    assert found["reason"]


def test_indmoney_name_matches_the_statement_name():
    assert fund_return(holding(), ledger(scheme()))["status"] == "ok"


def test_amfi_name_matches_when_the_statement_name_differs():
    schemes = ledger(scheme("H1 Old Name Fund"))

    assert fund_return(holding("HDFC Index Fund"), schemes)["status"] == "ok"
    assert fund_return(holding("HDFC Index Fund"), schemes, {})["status"] == "not_in_cas"


def test_indmoneys_own_code_is_never_read_as_an_amfi_code():
    assert fund_return(holding("Another Fund", "120716"), ledger(scheme(amfi="120716")))["status"] == "not_in_cas"


def test_two_plans_of_a_fund_are_ambiguous_until_the_name_says_which():
    schemes = ledger(
        scheme("Axis Bluechip Fund - Direct Growth", ISIN, close="10", transactions=SIMPLE),
        scheme("Axis Bluechip Fund - Regular Growth", OTHER, close="10", transactions=SIMPLE),
    )
    navs = {}

    unclear = fund_return(holding("Axis Bluechip Fund"), schemes, navs)
    assert (unclear["status"], unclear["xirr"]) == ("ambiguous_match", None)
    assert fund_return(holding("Axis Bluechip Fund Direct Growth"), schemes, navs)["status"] in mf_returns.INCLUDED


def test_a_fully_sold_plan_is_not_the_holding():
    sold = scheme("Axis Bluechip Fund - Regular Growth", OTHER, close="0", transactions=[
        *SIMPLE, ("2025-01-10", "REDEMPTION", "-1100", "-10", "110")])
    held = scheme("Axis Bluechip Fund - Direct Growth", ISIN, close="10", transactions=SIMPLE)

    assert fund_return(holding("Axis Bluechip Fund"), ledger(sold, held))["status"] == "ok"
    assert fund_return(holding("Axis Bluechip Fund"), ledger(sold))["status"] == "not_in_cas"


def test_folios_of_one_fund_are_pooled():
    schemes = folios(
        ("1/1", scheme(close="10", transactions=SIMPLE)),
        ("2/2", scheme(close="10", transactions=[("2025-01-10", "PURCHASE", "1200", "10", "120")])),
    )
    assert len(schemes) == 2

    expected = mf_math.xirr([(date(2024, 1, 10), Decimal("-1000")), (date(2025, 1, 10), Decimal("-1200")),
                             (date(2026, 11, 10), Decimal("2600"))])
    assert fund_return(holding(), schemes)["xirr"] == pct(expected.rate)


def test_one_unusable_folio_leaves_the_fund_without_a_return():
    schemes = folios(
        ("1/1", scheme(close="10", transactions=SIMPLE)),
        ("2/2", scheme(close="99", transactions=SIMPLE)),
    )
    found = fund_return(holding(), schemes)

    assert (found["status"], found["xirr"], found["absoluteReturnPct"]) == ("unreconciled", None, None)
    assert "do not add up" in found["reason"]


def test_under_a_year_is_the_plain_return_not_an_xirr():
    found = fund_return(holding(), ledger(scheme(close="10", transactions=[("2026-06-01", "PURCHASE", "1000", "10", "100")])))

    assert (found["xirr"], found["absoluteReturnPct"], found["returnReason"]) == (None, 30.0, "under_one_year")


def test_only_mutual_funds_get_a_return():
    stock = holding("HDFC Index Fund Nifty 50", ISIN, "IND_STOCK")
    mf_returns.add_fund_returns([stock], ledger(scheme()), nav(), TODAY)
    assert "fund_return" not in stock


@pytest.mark.parametrize(("one", "other", "same"), [
    ("HDFC Index Fund Nifty 50", "HDFC Index Fund Nifty 50 Plan - Direct", True),
    ("Parag Parikh Flexi Cap Fund", "Parag Parikh Flexi Cap Fund - Direct Plan - Growth Option", True),
    ("Kotak Large & Midcap Fund", "Kotak Large and Mid Cap Fund - Direct Plan", True),
    ("HDFC Flexi Cap Fund", "HDFC Flexi Cap Fund - Growth (formerly HDFC Equity Fund) (Non-Demat)", True),
    ("UTI Nifty 50 Index Fund", "UTI Nifty Next 50 Index Fund", False),
    ("Motilal Oswal Nifty 50 Index Fund", "Motilal Oswal Nifty 500 Index Fund", False),
    ("SBI Large Cap Fund", "SBI Large & Midcap Fund", False),
    ("Axis Fund Direct Growth", "Axis Fund Regular Growth", False),
    ("Axis Fund Direct Growth", "Axis Fund Direct IDCW", False),
    ("Axis Fund IDCW Payout", "Axis Fund IDCW Reinvestment", False),
    ("Direct Growth", "Fund Direct Growth", False),
    ("", "", False),
])
def test_same_fund_name(one, other, same):
    assert same_fund_name(one, other) is same
    assert same_fund_name(other, one) is same


# ── API ────────────────────────────────────────────────────────────────────────

@pytest.fixture
def snapshot(signed_in):
    snapshots.store_snapshot(signed_in["id"], datetime.now(timezone.utc), indmoney_sample.results(), {})


def test_combined_holdings_carry_the_cas_return_on_every_tab(client, signed_in, snapshot, monkeypatch):
    monkeypatch.setattr(cas.casparser, "read_cas_pdf", lambda file, password: statement())
    client.post("/api/cas", json={"password": "x", "pdfBase64": base64.b64encode(b"%PDF-1.7 synthetic").decode()})

    body = client.get("/api/holdings/combined").json()

    assert body["fundReturns"] == {"available": True, "statementTo": "2026-09-30"}
    expected = client.get("/api/returns").json()["schemes"][0]["xirr"]
    for view in (body["combined"], body["sources"][0]):
        rows = {item["name"]: item for item in view["holdings"]}
        assert rows["HDFC Index Fund Nifty 50"]["fund_return"]["xirr"] == expected
        assert rows["Parag Parikh Flexi Cap Fund"]["fund_return"]["status"] == "not_in_cas"
        assert "fund_return" not in rows["Infosys"]


def test_combined_holdings_without_a_detailed_cas_say_how_to_get_returns(client, signed_in, snapshot):
    body = client.get("/api/holdings/combined").json()

    assert body["fundReturns"] == {"available": False, "hint": mf_ledger.HINT}
    assert all("fund_return" not in item for item in body["combined"]["holdings"])
