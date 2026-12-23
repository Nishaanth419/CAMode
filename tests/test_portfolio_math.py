from __future__ import annotations

import json

import pytest

from app import portfolio_math, snapshots
from fixtures import indmoney_sample


@pytest.fixture
def metrics():
    return portfolio_math.compute_metrics(indmoney_sample.results())


def test_totals_come_from_the_snapshot(metrics):
    assert metrics["totals"] == {
        "net_worth_inr": 1200000.0, "current_value_inr": 1250000.0, "invested_inr": 980000.0, "liabilities_inr": 50000.0,
    }


def test_pnl_leaves_out_holdings_without_a_cost_basis(metrics):
    # HDFC Bank (linked broker, invested_amount 0) would otherwise show a 100% gain.
    assert metrics["pnl"] == {
        "basis": "holdings with a reported invested amount", "holdings_counted": 5,
        "invested_inr": 830000.0, "current_value_inr": 970000.0, "pnl_inr": 140000.0, "pnl_pct": 16.87,
        "holdings_excluded": 1,
    }
    hdfc = next(item for item in metrics["top_holdings"] if item["code"] == "HDFCBANK")
    assert hdfc["invested_inr"] is None and hdfc["pnl_inr"] is None and hdfc["pnl_pct"] is None
    assert any("₹1,30,000.00 have no invested amount" in note for note in metrics["data_notes"])


def test_figures_by_type_match_the_overall_pnl(metrics):
    by_type = portfolio_math.figures_by_type(portfolio_math.all_holdings(indmoney_sample.results()))
    assert set(by_type) == {"MF", "IND_STOCK", "US_STOCK"}
    for key in ("holdings_counted", "holdings_excluded", "invested_inr", "current_value_inr", "pnl_inr"):
        assert sum(item["pnl"][key] for item in by_type.values()) == metrics["pnl"][key]
    # The stocks' value includes HDFC Bank (no cost reported); their P&L does not.
    stocks = by_type["IND_STOCK"]
    assert stocks["pnl"]["holdings_excluded"] == 1
    assert stocks["totals"]["current_value_inr"] == stocks["pnl"]["current_value_inr"] + 130000.0


def test_figures_by_type_without_any_cost_are_missing_not_zero():
    rows = [{"asset_type": "IND_STOCK", "current_value_inr": 1300.5, "invested_inr": None}]
    figures = portfolio_math.figures_by_type(rows)["IND_STOCK"]
    assert figures["totals"] == {"current_value_inr": 1300.5}
    assert figures["pnl"] == {
        "basis": "holdings with a reported invested amount", "holdings_counted": 0, "holdings_excluded": 1,
        "invested_inr": None, "current_value_inr": None, "pnl_inr": None, "pnl_pct": None,
    }
    assert portfolio_math.figures_by_type([]) == {}


def test_broker_split_and_portfolio_shares(metrics):
    assert [(row["broker"], row["holdings"], row["current_value_inr"], row["share_of_listed_holdings_pct"])
            for row in metrics["by_broker"]] == [
        ("Mutual funds (no broker listed)", 2, 500000.0, 45.45),
        ("INDmoney", 3, 470000.0, 42.73),
        ("Zerodha", 1, 130000.0, 11.82),
    ]
    infosys = next(item for item in metrics["top_holdings"] if item["code"] == "INFY")
    assert infosys["share_of_portfolio_pct"] == 14.4  # 1,80,000 of 12,50,000, not INDmoney's holding_percent


def test_concentration(metrics):
    assert metrics["concentration"] == {
        "holdings_count": 6, "largest_holding": "Parag Parikh Flexi Cap Fund", "largest_holding_pct": 30.0,
        "top_5_pct": 80.0, "top_10_pct": 88.0,
    }


def test_usd_is_reported_separately(metrics):
    assert metrics["usd"] == {"US_STOCK": {"current_value_usd": 1200.0, "invested_usd": 960.0}}
    apple = next(item for item in metrics["top_holdings"] if item["code"] == "AAPL")
    assert apple["current_value_inr"] == 100000.0 and apple["current_value_usd"] == 1200.0
    assert metrics["totals"]["current_value_inr"] == 1250000.0  # USD never added in


def test_asset_type_and_class_splits(metrics):
    assert [(row["asset_type"], row["share_of_portfolio_pct"]) for row in metrics["by_asset_type"]] == [
        ("MF", 40.0), ("IND_STOCK", 40.0), ("EPF", 12.0), ("US_STOCK", 8.0),
    ]
    assert metrics["by_asset_class"] == [{"assetclass_l2": "Equity", "current_value_inr": 1100000.0, "share_pct": 88.0}]
    assert metrics["by_market_cap_direct_stocks"][0]["share_pct"] == 100.0


def test_notes_flag_missing_types_and_mismatched_totals():
    results = indmoney_sample.results()
    mismatched = indmoney_sample.holdings(indmoney_sample.MF)
    mismatched["asset_summary"]["total_value"] = 600000
    results["networth_holdings:MF"] = json.dumps(mismatched)

    notes = portfolio_math.compute_metrics(results)["data_notes"]

    assert any(note.startswith("Holdings were not fetched for: EPF") for note in notes)
    assert "MF holdings add up to ₹5,00,000.00 but INDmoney reports ₹6,00,000.00." in notes


def test_top_holdings_and_all_holdings():
    rows = [indmoney_sample._row(f"S{i}", f"Stock {i}", "IND_STOCK", 1000, 1000 + i, 1, "INDmoney") for i in range(15)]
    results = {"networth_holdings:IND_STOCK": json.dumps(indmoney_sample.holdings(rows))}

    top = portfolio_math.compute_metrics(results)
    every = portfolio_math.compute_metrics(results, include_all_holdings=True)

    assert len(top["top_holdings"]) == 10 and top["top_holdings"][0]["code"] == "S14"
    assert "all_holdings" not in top and len(every["all_holdings"]) == 15
    assert "top_holdings" not in every and "by_asset_class" not in every
    assert set(every["all_holdings"][0]) <= set(portfolio_math.COMPACT_HOLDING_FIELDS.values())
    # The code (an INDS ind_key, a scheme id) is what the detail tools take, so the model never looks a holding up by name.
    assert [row["code"] for row in every["all_holdings"][:2]] == ["S14", "S13"]


@pytest.mark.parametrize("results", [{}, {"networth_snapshot": "not json"}, {"networth_holdings:MF": "{}"}])
def test_missing_or_malformed_data_yields_empty_figures(results):
    metrics = portfolio_math.compute_metrics(results)
    assert metrics["totals"]["net_worth_inr"] is None
    assert metrics["top_holdings"] == [] and metrics["pnl"]["pnl_pct"] is None


@pytest.mark.parametrize(("value", "text"), [
    (0, "₹0.00"), (999, "₹999.00"), (1000, "₹1,000.00"), (130000, "₹1,30,000.00"),
    (1234567.5, "₹12,34,567.50"), (123456789, "₹12,34,56,789.00"), (-50000.456, "-₹50,000.46"),
])
def test_inr_uses_indian_grouping(value, text):
    assert portfolio_math.inr(value) == text


def test_holdings_types_to_fetch():
    assert snapshots.holdings_types_to_fetch(json.dumps(indmoney_sample.SNAPSHOT)) == ["MF", "IND_STOCK", "US_STOCK", "EPF"]
    unknown_names = json.dumps({"investments": [{"asset_type": "Stocks", "current_value": 10}]})
    assert snapshots.holdings_types_to_fetch(unknown_names) == list(snapshots.HOLDINGS_ASSET_TYPES)
    assert snapshots.holdings_types_to_fetch(None) == list(snapshots.HOLDINGS_ASSET_TYPES)


def test_indmoney_stock_label_maps_to_the_holdings_type(metrics):
    # INDmoney labels Indian stocks "STOCK" in the summary and rows; networth_holdings only takes IND_STOCK.
    assert {item["asset_type"] for item in metrics["by_asset_type"]} == {"MF", "IND_STOCK", "US_STOCK", "EPF"}
    assert {item["asset_type"] for item in metrics["top_holdings"] if item["code"] in {"INFY", "HDFCBANK"}} == {"IND_STOCK"}
    assert not any("IND_STOCK" in note or "STOCK holdings" in note for note in metrics["data_notes"])
    assert metrics["data_notes"][-2:] == [
        "Holdings were not fetched for: EPF; broker and per-holding figures exclude them.",
        "USD amounts are shown separately and are never added to INR totals.",
    ]


def test_old_snapshots_fall_back_to_raw_text():
    snapshot = {"asOfDate": "2026-10-01", "capturedAt": 0, "results": {"networth_snapshot": "Net worth ₹10"}, "errors": {}}

    payload = snapshots._snapshot_payload(snapshot)

    assert payload["raw"] == {"networth_snapshot": "Net worth ₹10"}


def test_every_holding_carries_indmoneys_asset_class():
    from app.portfolio_math import all_holdings
    from tests.fixtures import indmoney_sample

    holdings = all_holdings(indmoney_sample.results())

    assert holdings and {item["asset_class"] for item in holdings} == {"Equity"}


@pytest.mark.parametrize("query", [
    "Motilal Oswal Midcap Direct Growth",
    "motilal oswal mid cap fund direct plan growth",
    "Motilal Oswal Midcap Fund - Direct Plan - Growth",
    "midcap motilal",
])
def test_name_matches_ignores_filler_words_spacing_and_order(query):
    assert portfolio_math.name_matches(query, "Motilal Oswal Midcap Fund - Direct Plan - Growth Option")


@pytest.mark.parametrize("query", ["Motilal Oswal Smallcap Direct Growth", "fund", "", "  - "])
def test_name_matches_needs_every_meaningful_word(query):
    assert not portfolio_math.name_matches(query, "Motilal Oswal Midcap Fund - Direct Plan - Growth Option")


@pytest.mark.parametrize(("query", "name"), [
    # Plan and option words the name does not carry at all (INDmoney's short scheme names).
    ("Parag Parikh Flexi Cap Direct Growth", "Parag Parikh Flexi Cap Fund"),
    ("HDFC Index Fund Nifty 50 Plan Direct Growth", "HDFC Index Fund Nifty 50"),
    # Company suffixes on either side.
    ("Tata Consultancy Services Limited", "Tata Consultancy Services Ltd"),
    ("Infosys Ltd", "Infosys"),
    # "and" for "&", and short forms of a word.
    ("Mirae Asset Large and Midcap", "Mirae Asset Large & Midcap Fund"),
    ("ICICI Pru Bluechip", "ICICI Prudential Bluechip Fund"),
    ("ICICI Pru Life", "ICICI Prudential Life Insurance Company Ltd"),
    # A ticker-style acronym of the name.
    ("TCS", "Tata Consultancy Services Ltd"),
])
def test_name_matches_reads_common_indian_name_variants(query, name):
    assert portfolio_math.name_matches(query, name)


@pytest.mark.parametrize(("query", "name"), [
    ("Parag Parikh Flexi Cap Direct Growth", "Parag Parikh Flexi Cap Fund - Regular Plan - Growth"),
    ("Parag Parikh Flexi Cap Direct Growth", "Parag Parikh Flexi Cap Fund - Direct Plan - IDCW"),
    ("HDFC Bank", "HDFC Life Insurance Company Ltd"),
    ("TCS", "Tata Steel Ltd"),
    ("ICICI Pru Life", "ICICI Prudential Bluechip Fund"),
    ("Ltd", "Infosys Ltd"),
])
def test_name_matches_still_tells_plans_and_companies_apart(query, name):
    assert not portfolio_math.name_matches(query, name)


HELD = {"120503": "Parag Parikh Flexi Cap Fund Direct Growth", "INDS01200": "ICICI Prudential Life Insurance Company Ltd"}


def test_mark_held_flags_the_lookup_candidates_the_user_holds():
    reply = json.dumps([{"ind_key": "122639", "name": "Parag Parikh Conservative Hybrid Fund"},
                        {"ind_key": "120503", "name": "Parag Parikh Flexi Cap Fund"},
                        {"ind_key": "inds01200", "name": "ICICI Prudential Life Insurance"}])

    marked = json.loads(portfolio_math.mark_held(reply, HELD))

    assert [row.get("held") for row in marked] == [None, True, True]
    assert marked[1]["heldAs"] == "Parag Parikh Flexi Cap Fund Direct Growth"


@pytest.mark.parametrize("reply", [
    json.dumps([{"ind_key": "INDS1", "name": "Alpha"}]),  # nothing held
    json.dumps({"error": "validation_error"}),
    "not json",
])
def test_mark_held_leaves_other_replies_unchanged(reply):
    assert portfolio_math.mark_held(reply, HELD) == reply
    assert portfolio_math.mark_held(json.dumps([{"ind_key": "120503"}]), {}) == json.dumps([{"ind_key": "120503"}])


def test_held_codes_maps_each_holding_code_to_its_name():
    held = portfolio_math.held_codes(indmoney_sample.results())
    assert held["120503"] == "Parag Parikh Flexi Cap Fund" and held["TCS"] == "Tata Consultancy Services"
