"""30 Nov 2026 Reports R2 (server additions 2 and 3): Customer 360 on the report-builder pattern.

No cap on customers, names from Masters (never ids), on time None when nothing closed, the risk rule of
decision 7 in words, a failed part named instead of read as 0, the period before compared, and one
customer's page with its open lines at their stage, complaints and freight.
"""
from datetime import date

import pytest

from src import customer_360 as c360
from src.feeds import PartResult

A = "plant-a"
SCOPE = {"scope_all": False, "selected_plant_id": A, "allowed_plants": [A]}
TODAY = date(2026, 11, 30)


def _feed_row(index, **over):
    row = {"customer_id": f"c{index}", "plant_id": A, "orders_total": 2, "orders_open": 1, "open_value": 1000.0, "open_qty": 100.0,
           "orders_delayed": 0, "late_value": 0.0, "booked_orders": 1, "booked_value": 500.0, "booked_qty": 50.0, "dispatched_qty": 10.0 * (index + 1),
           "dispatched_value": 100.0 * (index + 1), "dispatches": 1, "closed_orders": 1, "otif_measured": 1, "otif_orders": 1, "on_time_orders": 1,
           "closed_without_due": 0, "lead_days_sum": 10.0, "lead_days_count": 1, "lead_days": [10], "cancelled_orders": 0, "short_closed_orders": 0,
           "open_without_rate": 0, "last_dispatch_day": "2026-11-20", "last_order_day": "2026-11-01", "first_order_day": "2026-01-05",
           "months": [{"month": "2026-11", "dispatched_value": 100.0}], "otif_percent": 100.0, "order_to_dispatch_days": 10.0}
    row.update(over)
    return row


def _fake(responses):
    calls = []

    def fetch(url, token, params=None, plant_id=None, cache_scope="", **_):
        calls.append((url, params))
        for key, answer in responses.items():
            if key in url:
                return answer(params) if callable(answer) else answer
        return PartResult(ok=False, status=404, error="no such part")

    return fetch, calls


@pytest.fixture(autouse=True)
def _plants(monkeypatch):
    monkeypatch.setattr(c360, "fetch_plants", lambda token, scope: [{"id": A, "name": "Plant A"}])


# ── rules ────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("delayed,otif,want", [
    (3, None, "critical"), (1, 70.0, "critical"), (1, 80.0, "watch"), (1, None, "watch"), (0, 85.0, "watch"), (0, None, "ok"), (0, 95.0, "ok"),
])
def test_risk_rule_of_decision_7(delayed, otif, want):
    risk, reason = c360.risk_of(delayed, otif)
    assert risk == want
    assert reason  # always said in words


def test_risk_reason_words():
    assert c360.risk_of(1, 60.0)[1] == "1 order late now and on time 60% (under 75%)"
    assert c360.risk_of(0, 82.5)[1] == "On time 82.5% (under 90%)"
    assert c360.risk_of(4, None)[1] == "4 orders late now"


def test_default_period_is_last_three_months():
    assert c360.default_period(None, None, TODAY) == (date(2026, 9, 1), TODAY)
    assert c360.default_period(None, "2026-02-10", TODAY) == (date(2025, 12, 1), date(2026, 2, 10))
    assert c360.default_period("2026-11-01", "2026-11-30", TODAY) == (date(2026, 11, 1), date(2026, 11, 30))


def test_stage_words():
    assert c360.stage_words([{"status": "IN_PROGRESS", "current_stage": "OVEN"}, {"status": "IN_PROGRESS", "current_stage": "WINDER"}], "released") == "Oven · Winding"
    assert c360.stage_words([], "approved") == "Not released"
    assert c360.stage_words([{"status": "COMPLETED", "current_stage": "DONE"}], "partially_dispatched") == "Cards done"


# ── the list ─────────────────────────────────────────────────────────────────────────────────────


def test_list_has_every_customer_names_and_compare(monkeypatch):
    rows = [_feed_row(i) for i in range(60)]
    rows[0].update(orders_delayed=3, late_value=900.0)
    rows[1].update(otif_measured=0, otif_orders=0, otif_percent=None, closed_orders=0)
    masters = [{"id": f"c{i}", "name": f"Customer number {i} Private Limited", "customer_code": f"C{i}", "billing_city": "Surat" if i else None} for i in range(59)]

    def sales(params):
        before = params["date_to"] < "2026-09-01"
        return PartResult(ok=True, data={"rows": [_feed_row(i, dispatched_value=50.0) for i in range(3)] if before else rows, "months": ["2026-11"]})

    fetch, calls = _fake({"/analytics-feed/customers": sales, "/master/customers/": PartResult(ok=True, data=masters)})
    monkeypatch.setattr(c360, "fetch_part", fetch)
    report = c360.customer_360_report("t", SCOPE, None, None, "who", today=TODAY)
    assert len(report["rows"]) == 60  # no 50-customer cap
    assert report["available_range"] == {"start_date": "2026-09-01", "end_date": "2026-11-30"}
    first = report["rows"][0]
    assert first["customer_name"] == "Customer number 59 Private Limited" or first["customer_name"] == "Customer not in Masters"
    by_id = {row["customer_id"]: row for row in report["rows"]}
    assert by_id["c59"]["customer_name"] == "Customer not in Masters" and not by_id["c59"]["in_masters"]
    assert by_id["c0"]["risk"] == "critical" and by_id["c0"]["risk_label"] == "At risk" and by_id["c0"]["late_now"]
    assert by_id["c1"]["otif_percent"] is None and by_id["c1"]["risk"] == "ok"  # nothing closed: not 0%, not "watch"
    summary = report["summary"]
    assert summary["customers"] == 60 and summary["late_orders"] == 3 and summary["late_customers"] == 1
    assert summary["total_dispatched_value"] == sum(100.0 * (i + 1) for i in range(60))
    assert summary["top3_share"] == round((6000 + 5900 + 5800) * 100 / summary["dispatched_value"], 1)
    assert summary["chips"]["at_risk"] == 1 and summary["chips"]["all"] == 60
    assert report["meta"]["parts"]["rows"]["ok"] is True
    keys = {note["key"] for note in report["meta"]["data_notes"]}
    assert {"no_city", "not_in_masters"} <= keys
    compare = report["compare"]
    assert compare["ok"] is True and compare["period"] == {"start_date": "2026-06-01", "end_date": "2026-08-31"}
    assert compare["summary"]["dispatched_value"] == 150.0
    assert "open_value" in compare["now_keys"] and "dispatched_value" not in compare["now_keys"]
    # the old fields stay
    for key in ("orders_open", "orders_closed", "orders_delayed", "dispatched_qty", "dispatched_value", "open_value", "on_time_count", "completed_count",
                "last_dispatch_at", "otif_percent", "risk"):
        assert key in first
    assert any(params and params.get("date_from") == "2026-09-01" for _, params in calls)


def test_a_failed_sales_part_is_named_never_zero(monkeypatch):
    fetch, _ = _fake({"/analytics-feed/customers": PartResult(ok=False, status=403, error="Not available for your role."),
                      "/master/customers/": PartResult(ok=True, data=[])})
    monkeypatch.setattr(c360, "fetch_part", fetch)
    report = c360.customer_360_report("t", SCOPE, "2026-11-01", "2026-11-30", "who", compare="none", today=TODAY)
    assert report["rows"] == [] and report["summary"]["dispatched_value"] is None and report["summary"]["customers"] is None
    assert report["meta"]["parts"]["rows"]["ok"] is False and report["meta"]["parts"]["rows"]["error"] == "Not available for your role."
    assert "compare" not in report


# ── one customer ─────────────────────────────────────────────────────────────────────────────────


def test_one_customer_page(monkeypatch):
    one = {"rows": [_feed_row(7, orders_delayed=1, otif_measured=4, otif_orders=2, otif_percent=50.0,
                              months=[{"month": "2026-10", "dispatched_value": 10.0, "booked_value": 20.0, "otif_measured": 2, "otif_orders": 1},
                                      {"month": "2026-11", "dispatched_value": 30.0, "booked_value": 0.0, "otif_measured": 2, "otif_orders": 1}])],
           "open_lines": [{"order_id": "o1", "order_no": "SO/26/11/12", "line_id": "l1", "plant_id": A, "status": "released", "days_late": 6, "due_date": "2026-11-24"},
                          {"order_id": "o2", "order_no": "SO/26/11/38", "line_id": "l2", "plant_id": A, "status": "approved", "days_late": 0, "due_date": "2026-12-02"}],
           "dispatches": [{"date": "2026-11-20", "qty": 10}], "sizes": [{"size_label": "125 x 137 x 120", "dispatched_qty": 10}], "closures": []}
    fetch, calls = _fake({
        "/analytics-feed/customers/c7": PartResult(ok=True, data=one),
        "/analytics-feed/customers": PartResult(ok=True, data={"rows": [_feed_row(i) for i in range(10)]}),
        "/master/customers/": PartResult(ok=True, data=[{"id": "c7", "name": "Ganesh Polytex Pvt Ltd", "customer_code": "GPX-014", "billing_city": "Surat"}]),
        "/customer-rejections": PartResult(ok=True, data=[{"customer_name": "ganesh  polytex pvt ltd", "effective_date": "2026-11-12", "reason_label": "Shade mismatch",
                                                            "rejected_qty": 2400}, {"customer_name": "Someone else", "effective_date": "2026-11-12"}]),
        "/transport/reports/customer-cost": PartResult(ok=True, data={"rows": [{"customer_id": "c7", "kg": 1000, "cost": 1850, "trips": 31}]}),
        "/job-cards": PartResult(ok=True, data=[{"sales_order_line_id": "l1", "status": "IN_PROGRESS", "current_stage": "PACKING", "job_card_no": "26/11/09"}]),
    })
    monkeypatch.setattr(c360, "fetch_part", fetch)
    page = c360.customer_360_report("t", SCOPE, "2026-09-01", "2026-11-30", "who", customer_id="c7", today=TODAY)
    assert page["customer"]["name"] == "Ganesh Polytex Pvt Ltd" and page["customer"]["city"] == "Surat"
    assert page["summary"]["risk"] == "critical" and page["summary"]["risk_reason"] == "1 order late now and on time 50% (under 75%)"
    assert page["summary"]["otif_percent"] == 50.0 and page["summary"]["dispatched_value"] == 800.0
    assert [row["stage"] for row in page["open_lines"]] == ["Packing", "Not released"]
    assert page["open_lines"][0]["job_cards"] == ["26/11/09"]
    assert sum(1 for url, params in calls if url.endswith("/job-cards")) == 1  # the not-released order is not looked up
    assert [m["otif_percent"] for m in page["months"]] == [50.0, 50.0]
    assert page["complaints"][0]["reason"] == "Shade mismatch" and len(page["complaints"]) == 1
    assert page["freight"] == {"kg": 1000.0, "cost": 1850.0, "trips": 31, "cost_per_kg": 1.85}
    assert page["plant"]["customers"] == 10 and page["plant"]["otif_percent"] == 100.0
    assert page["meta"]["parts"]["stages"]["ok"] is True
    assert page["compare"]["mode"] == "previous"
