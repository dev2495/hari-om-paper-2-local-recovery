"""30 Nov 2026 Reports R0 (server addition 4): previous-period compare.

The period before has the same length (a whole month → the whole month before), every report answers
``compare=previous`` with the same headline figures for it, right-now figures are named instead of compared,
a failed period-before never breaks the period itself, and every existing field stays.
"""
from datetime import date

import pytest

from src import report_builder
from src.feeds import Part
from src.report_builder import build_report, change_of, previous_period

A = "plant-a"
PLANTS = [{"id": A, "name": "Plant A", "code": "A"}]
SCOPE = {"scope_all": False, "selected_plant_id": A, "allowed_plants": [A]}
TODAY = date(2026, 11, 30)


# ── the period before ───────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "start,end,want",
    [
        ((2026, 11, 1), (2026, 11, 30), ((2026, 10, 1), (2026, 10, 31))),  # this month (whole) → whole October
        ((2026, 10, 1), (2026, 10, 31), ((2026, 9, 1), (2026, 9, 30))),  # last month → September
        ((2026, 3, 1), (2026, 3, 31), ((2026, 2, 1), (2026, 2, 28))),  # March → February (28 days)
        ((2026, 12, 1), (2026, 12, 15), ((2026, 11, 1), (2026, 11, 15))),  # month to date → same days a month before
        ((2026, 3, 1), (2026, 3, 30), ((2026, 2, 1), (2026, 2, 28))),  # clamped to the shorter month
        ((2026, 10, 1), (2026, 11, 30), ((2026, 8, 1), (2026, 9, 30))),  # two whole months → the two before
        ((2026, 1, 1), (2026, 1, 20), ((2025, 12, 1), (2025, 12, 20))),  # across the year
        ((2026, 11, 24), (2026, 11, 30), ((2026, 11, 17), (2026, 11, 23))),  # 7 days → the 7 days before
        ((2026, 11, 30), (2026, 11, 30), ((2026, 11, 29), (2026, 11, 29))),  # today → yesterday
        ((2026, 11, 5), (2026, 11, 20), ((2026, 10, 20), (2026, 11, 4))),  # custom 16 days → 16 days before
    ],
)
def test_previous_period_same_length_before(start, end, want):
    assert previous_period(date(*start), date(*end)) == (date(*want[0]), date(*want[1]))


def test_change_is_points_for_percentages_and_relative_otherwise():
    assert change_of(86.0, 90.0, "otif_percent") == {"previous": 90.0, "current": 86.0, "delta": -4.0, "delta_percent": -4.4, "kind": "points"}
    assert change_of(120, 100, "dispatch_qty")["delta_percent"] == 20.0
    assert change_of(120, 100, "dispatch_qty")["kind"] == "relative"
    assert change_of(5, 0, "dispatch_qty")["delta_percent"] is None  # a % of nothing means nothing
    assert change_of(None, 100, "dispatch_qty") is None  # not measured now: no compare
    assert change_of(100, None, "dispatch_qty") is None  # not measured before: no compare
    assert change_of(True, 1, "x") is None


# ── end to end on fake parts ────────────────────────────────────────────────────────────────


def _sales_feed(dispatch_qty, dispatch_value, otif_orders, otif_measured, backlog):
    return {
        "summary": {"orders": 10, "open_orders": backlog, "backlog_orders": backlog, "approval_queue": 1, "orders_created": 4, "closed_orders": otif_measured,
                    "otif_measured": otif_measured, "otif_orders": otif_orders, "on_time_orders": otif_orders, "delayed_orders": 2,
                    "dispatch_qty": dispatch_qty, "dispatch_value": dispatch_value, "open_value": 500000.0, "open_without_rate": 0, "open_without_due": 0,
                    "order_to_dispatch_days": 6.0, "release_to_dispatch_days": 4.0, "order_to_release_days": 2.0},
        "series": [], "delayed_rows": [],
    }


def _fake_fetch(calls, fail_before=False):
    """fetch_parts stand-in: November and October answer different sales figures."""

    def fetch(names, token, plant_ids, start, end, cache_scope, **_):
        calls.append((tuple(names), start, end))
        if fail_before and start < date(2026, 11, 1):
            raise RuntimeError("boom")
        november = start >= date(2026, 11, 1)
        parts = {}
        for name in names:
            part = Part(name=name)
            if name == "sales":
                part.by_plant[A] = _sales_feed(1200.0 if november else 1000.0, 3_86_000.0 if november else 3_45_000.0, 43 if november else 45, 50, 27)
            elif name == "customers":
                part.by_plant[A] = []
            elif name == "ready":
                part.by_plant[A] = []
            elif name == "flagged":
                part.by_plant[A] = []
            elif name == "machines":
                part.by_plant[A] = []
            else:
                part.by_plant[A] = {}
            parts[name] = part
        return parts

    return fetch


@pytest.fixture
def fake(monkeypatch):
    calls = []
    monkeypatch.setattr(report_builder, "fetch_parts", _fake_fetch(calls))
    monkeypatch.setattr(report_builder, "fetch_plants", lambda token, scope: PLANTS)
    return calls


def test_sales_report_compares_with_the_whole_month_before(fake):
    report = build_report("sales", "t", SCOPE, "2026-11-01", "2026-11-30", "day", cache_scope="me", compare="previous", today=TODAY)
    compare = report["compare"]
    assert compare["period"] == {"start_date": "2026-10-01", "end_date": "2026-10-31"}
    assert compare["ok"] is True
    assert compare["summary"]["dispatch_qty"] == 1000.0
    assert compare["summary"]["dispatch_value"] == 3_45_000.0
    assert compare["change"]["dispatch_qty"]["delta_percent"] == 20.0
    assert compare["change"]["otif_percent"]["kind"] == "points"
    assert compare["change"]["otif_percent"]["delta"] == -4.0  # 86% vs 90%
    # right-now figures are named, never compared
    assert "backlog_orders" in compare["now_keys"] and "backlog_orders" not in compare["summary"]
    assert "open_value" in compare["now_keys"]
    # the existing fields stay as they were
    assert report["summary"]["dispatch_qty"] == 1200.0 and report["summary"]["dispatch_value"] == 3_86_000.0
    assert {"summary", "series", "delayed_rows", "meta", "filters", "available_range"} <= set(report)
    # both periods were fetched (the period before from its own dates)
    assert {(start, end) for _, start, end in fake} == {(date(2026, 11, 1), date(2026, 11, 30)), (date(2026, 10, 1), date(2026, 10, 31))}


def test_compare_none_and_no_compare_leave_the_answer_as_before(fake):
    plain = build_report("sales", "t", SCOPE, "2026-11-01", "2026-11-30", "day", cache_scope="me", today=TODAY)
    none = build_report("sales", "t", SCOPE, "2026-11-01", "2026-11-30", "day", cache_scope="me", compare="none", today=TODAY)
    assert "compare" not in plain and "compare" not in none
    assert all(start >= date(2026, 11, 1) for _, start, _ in fake)  # no period-before fetch at all


def test_a_failed_period_before_never_breaks_the_period(monkeypatch):
    calls = []
    monkeypatch.setattr(report_builder, "fetch_parts", _fake_fetch(calls, fail_before=True))
    monkeypatch.setattr(report_builder, "fetch_plants", lambda token, scope: PLANTS)
    report = build_report("dispatch", "t", SCOPE, "2026-11-01", "2026-11-30", "day", cache_scope="me", compare="previous", today=TODAY)
    assert report["summary"]["dispatch_qty"] == 1200.0
    assert report["compare"]["ok"] is False
    assert "period before" in report["compare"]["error"]
    assert report["compare"]["summary"]["dispatch_qty"] is None  # missing, never 0
    assert report["compare"]["change"] == {}


def test_owner_pack_compares_headline_and_each_section(fake):
    pack = build_report("owner_pack", "t", SCOPE, "2026-11-01", "2026-11-30", "day", cache_scope="me", compare="previous", today=TODAY)
    compare = pack["compare"]
    assert compare["period"]["start_date"] == "2026-10-01"
    assert compare["summary"]["dispatch_qty"] == 1000.0
    assert compare["summary"]["dispatch_value"] == 3_45_000.0
    assert compare["change"]["dispatch_value"]["delta_percent"] == pytest.approx(11.9, abs=0.1)
    assert "inventory_value" in compare["now_keys"] and "backlog_orders" in compare["now_keys"]
    assert set(compare["sections"]) == {"production", "sales", "quality", "dispatch", "variance"}
    assert pack["sales"]["compare"]["summary"]["dispatch_qty"] == 1000.0
    # the pack's existing fields stay
    assert {"headline", "production", "sales", "quality", "dispatch", "inventory", "plant_compare", "exceptions", "reconciliation", "variance", "meta"} <= set(pack)
    assert pack["headline"]["dispatch_value"] == 3_86_000.0


def test_right_now_reports_say_so_without_a_period_before(fake):
    report = build_report("inventory", "t", SCOPE, "2026-11-01", "2026-11-30", "day", cache_scope="me", compare="previous", today=TODAY)
    assert report["compare"]["period"] is None and report["compare"]["summary"] == {}
    assert "total_value" in report["compare"]["now_keys"]
    assert all(start >= date(2026, 11, 1) for _, start, _ in fake)


def test_plants_compare_per_plant_row(fake):
    report = build_report("plants", "t", SCOPE, "2026-11-01", "2026-11-30", "day", cache_scope="me", compare="previous", today=TODAY)
    row = report["compare"]["rows"][A]
    assert row["summary"]["dispatch_qty"] == 1000.0
    assert row["change"]["dispatch_qty"]["delta_percent"] == 20.0
