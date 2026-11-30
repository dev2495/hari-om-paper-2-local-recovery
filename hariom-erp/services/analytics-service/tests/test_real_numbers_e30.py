"""30 Nov 2026 Stream E: real numbers in the KPI cards and reports.

Machine use has one definition, stock value is ₹ only with no-cost items listed, a failed part reads
None with its reason (never 0), All plants adds up per plant, the cache works without Redis, and the
period drives the period figures.
"""
from datetime import date

from src import feeds
from src.feeds import Part, PartResult, TtlCache, fetch_parts
from src.report_builder import (
    Ctx,
    available_hours,
    bucketise,
    inventory_report,
    machine_use_rows,
    overall_machine_use,
    plant_compare,
    production_report,
    sales_report,
    variance_report,
)

A, B = "plant-a", "plant-b"
PLANTS = [{"id": A, "name": "Plant A", "code": "A"}, {"id": B, "name": "Plant B", "code": "B"}]


def _ctx(parts: dict, plant_ids=(A,), start=date(2026, 11, 1), end=date(2026, 11, 30), today=date(2026, 11, 30)) -> Ctx:
    scope = {"scope_all": len(plant_ids) > 1, "selected_plant_id": None if len(plant_ids) > 1 else plant_ids[0], "allowed_plants": list(plant_ids)}
    return Ctx(parts, list(plant_ids), PLANTS, start, end, "day", scope, today)


def _part(name: str, by_plant: dict, errors: dict | None = None) -> Part:
    part = Part(name=name)
    part.by_plant.update(by_plant)
    part.errors.update(errors or {})
    return part


# ── machine use ─────────────────────────────────────────────────────────────────────────────


def test_machine_use_is_run_hours_over_available_shift_hours():
    machines = {A: [{"id": "w1", "code": "WINDER_01", "name": "Winder 1", "department": "WINDER"},
                    {"id": "w2", "code": "WINDER_02", "name": "Winder 2", "department": "WINDER"},
                    {"id": "old", "code": "OLD", "name": "Retired", "is_active": False}]}
    floor = {A: {"machines": [{"machine_id": "w1", "stage": "WINDER", "runs": 4, "run_hours": 48.0, "untimed_runs": 1, "good": 100, "made": 110, "rejected": 10}]}}
    rows = machine_use_rows(machines, floor, date(2026, 11, 1), date(2026, 11, 10), date(2026, 11, 30))
    by_id = {row["machine_id"]: row for row in rows}
    assert set(by_id) == {"w1", "w2"}  # a retired machine is not available
    assert by_id["w1"]["available_hours"] == 240.0  # 10 days × two 12-hour shifts
    assert by_id["w1"]["utilization_percent"] == 20.0  # 48 of 240 h
    assert by_id["w2"]["utilization_percent"] == 0.0  # available but not run
    assert overall_machine_use(rows) == 10.0  # 48 of 480 h


def test_available_hours_stop_at_today():
    assert available_hours(date(2026, 11, 25), date(2026, 12, 5), date(2026, 11, 30)) == 6 * 24.0
    assert available_hours(date(2026, 12, 1), date(2026, 12, 5), date(2026, 11, 30)) == 0.0


def test_production_report_reads_floor_log_cards_and_adherence():
    prod = {A: {
        "parts": {"cards": {"ok": True}, "floor": {"ok": True}, "adherence": {"ok": True}},
        "cards": {"active_job_cards": 5, "stage_pipeline": [{"stage_type": "WINDER", "count": 3}, {"stage_type": "OVEN", "count": 2}],
                  "blocked_count": 1, "blocked_rows": [{"job_card_id": "c1", "reason": "QC hold"}]},
        "floor": {"runs": 3, "untimed_runs": 1, "runs_without_machine": 0, "machines": [],
                  "series": [{"date": "2026-11-02", "winder_qty": 10, "packing_qty": 400}, {"date": "2026-11-03", "packing_qty": 100}],
                  "operators": [{"operator_key": "id:1", "operator": "Ravi", "runs": 3}], "rejects": [], "stage_days": []},
        "adherence": {"slots": 10, "done": 6, "partly": 1, "moved": 1, "not_run": 2},
    }}
    report = production_report(_ctx({"prod": _part("prod", prod), "machines": _part("machines", {A: []})}))
    assert report["summary"]["active_job_cards"] == 5
    assert report["summary"]["blocked_jobs"] == 1
    assert report["summary"]["schedule_adherence_percent"] == 60.0  # 6 done of 10 finished slots
    assert report["summary"]["packed_qty"] == 500
    assert any(note["key"] == "untimed_runs" for note in report["meta"]["data_notes"])
    assert {row["stage_type"]: row["count"] for row in report["stage_pipeline"]} == {"WINDER": 3, "OVEN": 2}


def test_adherence_part_refused_for_a_role_is_an_error_not_zero():
    prod = {A: {"parts": {"cards": {"ok": True}, "floor": {"ok": True}, "adherence": {"ok": False, "status": 403, "error": "Schedule adherence comes from Planning performance, which this role cannot open."}},
                "cards": {"active_job_cards": 1, "stage_pipeline": [], "blocked_rows": []}, "floor": {"series": [], "machines": []}, "adherence": None}}
    report = production_report(_ctx({"prod": _part("prod", prod), "machines": _part("machines", {A: []})}))
    assert report["summary"]["schedule_adherence_percent"] is None
    status = report["meta"]["parts"]["schedule_adherence_percent"]
    assert status["ok"] is False and "Planning performance" in status["error"]
    assert report["summary"]["active_job_cards"] == 1  # the other parts still show


# ── sales follows the period, All plants adds up ───────────────────────────────────────────


def _sales(otif, measured, closed, delayed, dispatch, no_rate=0):
    return {"summary": {"otif_orders": otif, "otif_measured": measured, "closed_orders": closed, "delayed_orders": delayed, "dispatch_qty": dispatch,
                        "backlog_orders": 3, "open_without_rate": no_rate, "order_to_dispatch_days": 4.0, "release_to_dispatch_days": 2.0},
            "series": [{"date": "2026-11-05", "orders_closed": closed, "dispatch_qty": dispatch}],
            "delayed_rows": [{"order_id": f"o{i}", "customer_id": "c1", "due_date": "2026-11-01"} for i in range(delayed)]}


def test_sales_all_plants_otif_is_recounted_from_orders_not_averaged():
    part = _part("sales", {A: _sales(9, 10, 10, 1, 100.0), B: _sales(0, 2, 2, 0, 50.0, no_rate=4)})
    report = sales_report(_ctx({"sales": part, "customers": _part("customers", {A: [{"id": "c1", "name": "Acme"}], B: []})}, plant_ids=(A, B)))
    assert report["summary"]["otif_percent"] == 75.0  # 9 of 12, not the mean of 90% and 0%
    assert report["summary"]["closed_orders"] == 12
    assert report["summary"]["dispatch_qty"] == 150.0
    assert report["delayed_rows"][0]["customer_name"] == "Acme"
    assert any(note["key"] == "no_rate" and note["count"] == 4 for note in report["meta"]["data_notes"])


def test_one_plant_failing_fails_the_part_with_the_plant_named():
    part = _part("sales", {A: _sales(1, 1, 1, 0, 1.0)}, errors={B: "The sales service is not answering."})
    report = sales_report(_ctx({"sales": part, "customers": _part("customers", {A: [], B: []})}, plant_ids=(A, B)))
    assert report["summary"]["otif_percent"] is None
    assert "Plant B" in report["meta"]["parts"]["otif_percent"]["error"]


def test_bucketise_fills_every_bucket_and_sums_weeks():
    rows = [{"date": "2026-11-02", "dispatch_qty": 5}, {"date": "2026-11-03", "dispatch_qty": 7}, {"date": "2026-11-12", "dispatch_qty": 1}]
    weekly = bucketise(rows, date(2026, 11, 1), date(2026, 11, 14), "week", ["dispatch_qty"])
    assert [row["bucket"] for row in weekly] == ["2026-10-26", "2026-11-02", "2026-11-09"]
    assert [row["dispatch_qty"] for row in weekly] == [0, 12, 1]


# ── stock: ₹ only, no-cost listed, low stock by the reorder rule ────────────────────────────


def _stock(total, no_cost, low_rows, by_type):
    return {"value": {"total_inr": total, "by_type": by_type, "no_cost": {"count": len(no_cost), "items": no_cost}},
            "low_stock": {"count": len(low_rows), "critical": 0, "no_reorder_level_count": 2, "rows": low_rows},
            "health": {"usable_kg": 100.0, "reserved_kg": 0.0, "qc_pending_kg": 20.0, "hold_kg": 5.0},
            "tiles": {"paper_on_hand": {"kg": 125.0, "reels": 3}}, "age": [], "racks": []}


def test_inventory_value_is_rupees_by_type_and_lists_no_cost_items():
    stock = _part("stock", {A: _stock(1000.0, [{"item_id": "i9", "name": "Box R-150"}], [{"item_id": "i1", "name": "Kraft 350", "usable_qty": 50, "severity": "WARNING"}],
                                      [{"type": "PAPER", "label": "Paper", "value_inr": 800.0, "items": 2}, {"type": "PACKAGING", "label": "Packaging", "value_inr": 200.0, "items": 1}]),
                            B: _stock(500.0, [], [], [{"type": "PAPER", "label": "Paper", "value_inr": 500.0, "items": 1}])})
    report = inventory_report(_ctx({"stock": stock, "ready": _part("ready", {A: [], B: []})}, plant_ids=(A, B)))
    summary = report["summary"]
    assert summary["total_value"] == 1500.0
    assert {row["type"]: row["value_inr"] for row in summary["value_by_type"]} == {"PAPER": 1300.0, "PACKAGING": 200.0}
    assert summary["no_cost_count"] == 1 and report["no_cost_items"][0]["name"] == "Box R-150"
    assert summary["low_stock_count"] == 1 and report["risk_items"]["low_stock"][0]["available_qty"] == 50
    assert any(note["key"] == "no_cost" for note in report["meta"]["data_notes"])
    rows = plant_compare(_ctx({"stock": stock, "ready": _part("ready", {A: [], B: []}), "prod": _part("prod", {}), "sales": _part("sales", {})}, plant_ids=(A, B)))["rows"]
    assert [row["inventory_value"] for row in rows] == [1000.0, 500.0]  # one row per plant


def test_failed_stock_part_is_none_never_zero():
    report = inventory_report(_ctx({"stock": _part("stock", {}, errors={A: "The stock service is not answering."}), "ready": _part("ready", {A: []})}))
    assert report["summary"]["total_value"] is None
    assert report["summary"]["low_stock_count"] is None
    assert report["meta"]["parts"]["total_value"]["ok"] is False


# ── variance from the month-end close ───────────────────────────────────────────────────────


def test_variance_reads_month_end_close_and_says_when_actuals_are_missing():
    close = {"total_theoretical_consumption_kg": 1000.0, "total_ledger_issued_kg": 1100.0, "total_actual_month_end_consumption_kg": 0.0,
             "total_variance_kg": 0.0, "total_variance_cost": 0.0, "rows": []}
    report = variance_report(_ctx({"close": _part("close", {A: close}), "prod": _part("prod", {A: {"floor": {"rejects": []}}})}))
    assert report["summary"]["theoretical_kg"] == 1000.0
    assert report["summary"]["issued_vs_theory_kg"] == 100.0
    assert report["summary"]["actual_kg"] is None  # not entered yet: not a 0
    assert any(note["key"] == "actual_missing" for note in report["meta"]["data_notes"])


# ── fetching: parallel parts, 2-minute cache without Redis ─────────────────────────────────


def test_ttl_cache_expires_after_its_time():
    cache = TtlCache(120)
    cache.set("k", {"v": 1}, now=0.0)
    assert cache.get("k", now=119.0) == {"v": 1}
    assert cache.get("k", now=121.0) is None


def test_fetch_parts_calls_each_plant_and_keeps_failures_apart():
    seen = []

    def fake(url, token, params=None, plant_id=None, cache_scope="", timeout=0):
        seen.append((url.rsplit("/", 1)[-1] or url, plant_id))
        if plant_id == B:
            return PartResult(ok=False, status=403, error="Not available for your role.")
        return PartResult(ok=True, data={"summary": {}})

    parts = fetch_parts(["sales", "stock"], "token", [A, B], date(2026, 11, 1), date(2026, 11, 30), "", fetch=fake)
    assert len(seen) == 4
    assert parts["sales"].by_plant == {A: {"summary": {}}}
    assert parts["sales"].errors == {B: "Not available for your role."}
    assert not parts["stock"].ok


def test_fetch_part_caches_in_process_when_redis_is_absent(monkeypatch):
    calls = {"n": 0}

    class _Response:
        status_code = 200
        text = "{}"

        def json(self):
            calls["n"] += 1
            return {"ok": True}

    monkeypatch.setattr(feeds, "get_redis_client", lambda: None)
    monkeypatch.setattr(feeds.requests, "get", lambda *args, **kwargs: _Response())
    feeds.LOCAL_CACHE.clear()
    first = feeds.fetch_part("http://svc/x", "t", cache_scope="user|Owner")
    second = feeds.fetch_part("http://svc/x", "t", cache_scope="user|Owner")
    assert first.ok and second.ok and second.cached
    assert calls["n"] == 1


def test_failure_reason_names_the_role_problem():
    text = feeds.explain_failure("http://production-service:8004/x", 403, '{"detail": "Operation not permitted for your role"}')
    assert text.startswith("Not available for your role")
