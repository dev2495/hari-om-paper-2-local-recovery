"""30 Nov 2026 Reports R2: the Sales and Dispatch reports' added figures (booked ₹, late ₹, lead-time spread over
every plant, closed orders without a due date, on time and what waits at the gate). Existing fields unchanged."""
from datetime import date

from src.feeds import Part
from src.report_builder import Ctx, dispatch_report, nearest_rank, sales_report

A, B = "plant-a", "plant-b"
TODAY = date(2026, 11, 30)


def _ctx(parts):
    built = {}
    for name, by_plant in parts.items():
        part = Part(name=name)
        part.by_plant.update(by_plant)
        built[name] = part
    plants = [{"id": A, "name": "Plant A"}, {"id": B, "name": "Plant B"}]
    return Ctx(built, [A, B], plants, date(2026, 11, 1), TODAY, "week", {"scope_all": True}, TODAY)


def _feed(booked, leads, closed_without_due=0, late_value=0.0):
    return {"summary": {"orders": 3, "closed_orders": len(leads), "otif_measured": len(leads), "otif_orders": len(leads), "on_time_orders": len(leads),
                        "dispatch_qty": 100.0, "dispatch_value": 500.0, "booked_orders": 1, "booked_value": booked, "booked_qty": 10.0,
                        "late_value": late_value, "closed_without_due": closed_without_due, "order_to_dispatch_days": 5.0},
            "series": [{"date": "2026-11-03", "dispatch_qty": 100.0, "dispatch_value": 500.0, "booked_value": booked, "booked_qty": 10.0}],
            "delayed_rows": [], "closed_rows": [{"lead_days": lead} for lead in leads]}


def test_sales_adds_booked_late_and_lead_spread_across_plants():
    report = sales_report(_ctx({"sales": {A: _feed(1000.0, [2, 4], closed_without_due=1, late_value=300.0), B: _feed(500.0, [30])}, "customers": {A: [], B: []}}))
    s = report["summary"]
    assert s["booked_value"] == 1500.0 and s["booked_qty"] == 20.0 and s["booked_orders"] == 2
    assert s["late_value"] == 300.0 and s["closed_without_due"] == 1
    assert s["order_to_dispatch_p50_days"] == 4.0 and s["order_to_dispatch_p90_days"] == 30.0  # over every plant's orders, not an average of plants
    assert sum(row["booked_value"] for row in report["series"]) == 1500.0
    assert any(note["key"] == "closed_no_due" for note in report["meta"]["data_notes"])
    for key in ("backlog_orders", "closed_orders", "otif_percent", "dispatch_value", "open_value", "delayed_orders"):
        assert key in s  # the old keys stay


def test_sales_says_none_when_the_sales_service_does_not_send_the_new_figures():
    old = {"summary": {"orders": 1, "closed_orders": 0, "dispatch_qty": 0.0}, "series": [], "delayed_rows": [], "closed_rows": [{"order_id": "x"}]}
    s = sales_report(_ctx({"sales": {A: old, B: old}, "customers": {A: [], B: []}}))["summary"]
    assert s["booked_value"] is None and s["order_to_dispatch_p50_days"] is None  # never a false 0


def test_dispatch_on_time_and_waiting_at_the_gate():
    ready = [{"id": "1", "remaining_qty": 200.0, "due_date": "2026-11-27"}, {"id": "2", "remaining_qty": 100.0, "due_date": "2026-12-04"},
             {"id": "3", "remaining_qty": 0.0, "due_date": "2026-11-01"}]
    report = dispatch_report(_ctx({"sales": {A: _feed(0, [1, 2]), B: _feed(0, [])}, "ready": {A: ready, B: []}}))
    s = report["summary"]
    assert s["ready_job_count"] == 2 and s["waiting_qty"] == 300.0
    assert s["late_at_gate"] == 1 and s["oldest_late_days"] == 3
    assert s["otif_percent"] == 100.0 and s["otif_measured"] == 2
    assert "dispatch_value" in report["series"][0]


def test_nearest_rank():
    assert nearest_rank([], 50) is None
    assert nearest_rank([5, 1, 3, 2], 50) == 2.0
    assert nearest_rank([5, 1, 3, 2], 90) == 5.0
