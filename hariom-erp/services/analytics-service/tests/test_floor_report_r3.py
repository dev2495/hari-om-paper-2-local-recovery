"""30 Nov 2026 Reports R3 (Floor): the Production report's stage outputs, plan and machine-use state.

- each stage in its own unit: wound and baked bamboos are never added, and bamboos never meet pcs;
- reject % per stage, None (not 0) when the stage made nothing;
- the plan per stage and per bucket (the plan line of the output charts);
- machine use is "Not measured" with the reason when no run carries times (decision 10), and the hour grid
  needs at least half the runs timed;
- the production report keeps its fields, adds these keys, and compares them with the period before.
"""
from datetime import date

from src import floor_report, report_builder
from src.feeds import Part
from src.report_builder import build_report, bucketise

A = "plant-a"
PLANTS = [{"id": A, "name": "Plant A", "code": "A"}]
SCOPE = {"scope_all": False, "selected_plant_id": A, "allowed_plants": [A]}

DAILY = [
    {"date": "2026-11-29", "winder_qty": 600, "winder_made": 610, "winder_rejected": 10, "oven_qty": 560, "oven_made": 560, "oven_rejected": 0,
     "process_qty": 6000, "process_made": 6100, "process_rejected": 100, "packing_qty": 5800},
    {"date": "2026-11-30", "winder_qty": 558, "winder_made": 558, "winder_rejected": 0, "oven_qty": 532, "oven_made": 540, "oven_rejected": 8,
     "process_qty": 6500, "process_made": 6500, "process_rejected": 0, "packing_qty": 6700},
]
PLAN = [
    {"date": "2026-11-29", "stage": "WINDER", "planned_qty": 600.0}, {"date": "2026-11-29", "stage": "OVEN", "planned_qty": 580.0},
    {"date": "2026-11-29", "stage": "PROCESS", "planned_qty": 7000.0}, {"date": "2026-11-30", "stage": "PROCESS", "planned_qty": 6900.0},
    {"date": "2026-11-30", "stage": "PACKING", "planned_qty": 99.0},  # packing is not planned: ignored
]


def test_each_stage_keeps_its_own_unit_and_wound_and_baked_are_not_added():
    rows = {row["stage"]: row for row in floor_report.stage_output(DAILY)}
    assert rows["WINDER"]["good"] == 1158 and rows["WINDER"]["unit"] == "bamboo"
    assert rows["OVEN"]["good"] == 1092 and rows["OVEN"]["unit"] == "bamboo"
    assert rows["PROCESS"]["good"] == 12500 and rows["PROCESS"]["unit"] == "pcs"
    assert rows["PACKING"]["good"] == 12500 and rows["PACKING"]["unit"] == "pcs"
    # No figure anywhere is wound + baked (2,250).
    summary = floor_report.floor_summary(DAILY, PLAN, True, 4, 4)
    assert 2250 not in summary.values()
    assert summary["winder_qty"] == 1158 and summary["oven_qty"] == 1092 and summary["process_qty"] == 12500


def test_reject_percent_per_stage_and_none_when_nothing_was_made():
    rows = {row["stage"]: row for row in floor_report.stage_output(DAILY)}
    assert rows["WINDER"]["reject_percent"] == round(10 * 100 / 1168, 1)
    assert rows["PROCESS"]["reject_percent"] == round(100 * 100 / 12600, 1)
    assert rows["SLITTING"]["reject_percent"] is None  # nothing slit: not measured, never 0 %
    assert floor_report.reject_percent(0, 0) is None and floor_report.reject_percent(0, 10) == 0.0
    assert rows["WINDER"]["days_with_output"] == 2 and rows["SLITTING"]["days_with_output"] == 0


def test_plan_totals_and_plan_line_per_bucket_in_the_stage_unit():
    assert floor_report.plan_totals(PLAN) == {"WINDER": 600, "OVEN": 580, "PROCESS": 13900}
    series = bucketise(floor_report.plan_daily(PLAN), date(2026, 11, 24), date(2026, 11, 30), "day", floor_report.PLAN_SERIES_KEYS)
    by_day = {row["bucket"]: row for row in series}
    assert len(series) == 7 and by_day["2026-11-24"]["process_plan"] == 0
    assert by_day["2026-11-29"] == {"bucket": "2026-11-29", "slitting_plan": 0, "winder_plan": 600.0, "oven_plan": 580.0, "process_plan": 7000.0}
    assert by_day["2026-11-30"]["process_plan"] == 6900.0 and "packing_plan" not in by_day["2026-11-30"]


def test_machine_use_is_not_measured_with_the_reason_when_runs_have_no_times():
    state = floor_report.machine_use_state(91, 91)
    assert state["measured"] is False and state["reason"] == "91 runs have no start or end time" and state["hour_grid"] is False
    assert floor_report.machine_use_state(1, 1)["reason"] == "1 run has no start or end time"
    none = floor_report.machine_use_state(0, 0)
    assert none["measured"] is False and none["reason"] == "No floor run in this period"
    some = floor_report.machine_use_state(10, 6)
    assert some["measured"] is True and some["timed_runs"] == 4 and some["reason"] == "6 of 10 runs have no times and are left out"
    assert some["hour_grid"] is False  # 4 of 10 timed: under half
    assert floor_report.machine_use_state(10, 5)["hour_grid"] is True  # half timed: the grid shows
    assert floor_report.machine_use_state(None, None)["measured"] is None  # floor log not read: unknown, not "not measured"


# ── the production report end to end on fake parts ─────────────────────────────────────────────────────────


def _parts(start, end, with_floor=True):
    floor = {"runs": 4, "untimed_runs": 4, "series": DAILY if start.month == 11 else [{"date": "2026-10-20", "winder_qty": 400, "winder_made": 400}],
             "machines": [], "operators": [], "rejects": [], "stage_days": []}
    adherence = {"done": 9, "partly": 0, "moved": 0, "not_run": 1, "slots": 10, "plan_by_day": PLAN if start.month == 11 else []}
    prod = Part(name="prod")
    if with_floor:
        prod.by_plant[A] = {"cards": {"active_job_cards": 3, "stage_pipeline": [], "blocked_rows": []}, "floor": floor, "adherence": adherence}
    else:
        prod.errors[A] = "The production service did not answer."
    machines = Part(name="machines")
    machines.by_plant[A] = []
    return {"prod": prod, "machines": machines}


def _fake(monkeypatch, with_floor=True):
    def fetch(names, token, plant_ids, start, end, cache_scope, **_):
        built = _parts(start, end, with_floor)
        return {name: built[name] for name in names if name in built}

    monkeypatch.setattr(report_builder, "fetch_parts", fetch)
    monkeypatch.setattr(report_builder, "fetch_plants", lambda token, scope: PLANTS)


def test_production_report_adds_the_floor_keys_and_compares_them(monkeypatch):
    _fake(monkeypatch)
    report = build_report("production", "t", SCOPE, "2026-11-01", "2026-11-30", "day", today=date(2026, 11, 30), compare="previous")
    summary = report["summary"]
    assert summary["winder_qty"] == 1158 and summary["oven_qty"] == 1092 and summary["process_qty"] == 12500
    assert summary["packed_qty"] == 12500  # existing figure kept
    assert summary["process_plan_qty"] == 13900 and summary["winder_plan_qty"] == 600
    assert summary["machine_use_measured"] is False and report["machine_use"]["reason"] == "4 runs have no start or end time"
    assert len(report["plan_series"]) == 30 and report["plan_series"][28]["process_plan"] == 7000.0
    assert {row["stage"] for row in report["stage_output"]} == set(floor_report.STAGES)
    before = report["compare"]["summary"]
    assert before["winder_qty"] == 400 and before["process_qty"] == 0
    assert report["compare"]["change"]["winder_qty"]["kind"] == "relative"
    assert "process_reject_percent" not in report["compare"]["change"]  # nothing made in Oct: no % to compare with


def test_production_report_without_the_floor_log_says_unknown_not_zero(monkeypatch):
    _fake(monkeypatch, with_floor=False)
    report = build_report("production", "t", SCOPE, "2026-11-01", "2026-11-30", "day", today=date(2026, 11, 30), compare="none")
    summary = report["summary"]
    assert summary["winder_qty"] is None and summary["process_plan_qty"] is None and summary["machine_use_measured"] is None
    assert report["stage_output"] == [] and report["plan_series"] == []
