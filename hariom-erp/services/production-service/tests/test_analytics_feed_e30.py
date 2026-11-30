"""30 Nov 2026 Stream E: production figures for the reports come from the floor log (pure helpers)."""
from datetime import date

from src.routers.analytics_feed import heat_grid, machine_hours, operator_rows, output_series, reject_rows, run_hours, stage_days


def _run(**kw):
    base = {"kind": "PRODUCTION", "stage": "WINDER", "operator_key": "id:1", "operator_name": "Ravi", "made": 10, "good": 9, "rejected": 1,
            "date": "2026-11-02", "shift": "SHIFT_A", "job_card_id": "c1", "machine_id": "w1", "hours": None, "start": None, "end": None}
    base.update(kw)
    return base


def test_run_hours_needs_both_times_and_a_sensible_span():
    assert run_hours("2026-11-02T08:00:00", "2026-11-02T11:30:00") == 3.5
    assert run_hours("2026-11-02T08:00:00", None) is None
    assert run_hours("2026-11-02T11:00:00", "2026-11-02T08:00:00") is None  # reversed
    assert run_hours("2026-11-01T08:00:00", "2026-11-03T08:00:00") is None  # over 24 h


def test_machine_hours_counts_timed_and_untimed_runs():
    rows = machine_hours([_run(hours=4.0), _run(hours=None), _run(machine_id=None, hours=2.0)])
    assert rows["w1"]["run_hours"] == 4.0 and rows["w1"]["runs"] == 2 and rows["w1"]["untimed_runs"] == 1
    assert set(rows) == {"w1"}  # a run without a machine is not a machine's hours


def test_heat_grid_spreads_a_run_over_the_hours_it_covered():
    grid = heat_grid([_run(start="2026-11-02T08:30:00", end="2026-11-02T10:00:00", hours=1.5)])["w1"]
    assert grid[0][8] == 0.5 and grid[0][9] == 1.0  # 2 Nov 2026 is a Monday
    assert sum(sum(row) for row in grid) == 1.5


def test_output_series_and_rejects_keep_each_stage_in_its_own_unit():
    runs = [_run(), _run(stage="PROCESS", made=100, good=95, rejected=5, reject_reason="Crushed"), _run(date="2026-11-03", hours=2.0)]
    series = output_series(runs)
    assert series[0] == {"date": "2026-11-02", "runs": 2, "winder_qty": 9, "winder_rejected": 1, "winder_made": 10,
                         "process_qty": 95, "process_rejected": 5, "process_made": 100}
    assert series[1]["winder_hours"] == 2.0
    rejects = {(row["stage"], row["reason"]): row for row in reject_rows(runs)}
    assert rejects[("PROCESS", "Crushed")]["qty"] == 5 and rejects[("PROCESS", "Crushed")]["unit"] == "pcs"
    assert rejects[("WINDER", "No reason written")]["unit"] == "bamboo"


def test_operators_and_stage_days():
    runs = [_run(), _run(date="2026-11-04"), _run(operator_key="id:2", operator_name="Sita", stage="OVEN", job_card_id="c2")]
    ops = {row["operator"]: row for row in operator_rows(runs)}
    assert ops["Ravi"]["runs"] == 2 and ops["Ravi"]["shifts_worked"] == 2 and ops["Ravi"]["cards"] == 1
    days = stage_days(runs, {("c1", "WINDER"): True, ("c2", "OVEN"): False}, date(2026, 11, 1), date(2026, 11, 30))
    assert days == [{"stage": "WINDER", "label": "Winding", "avg_days": 3.0, "samples": 1}]  # 2–4 Nov; the open oven stage is left out


def test_feed_refuses_roles_that_open_no_report_built_from_it():
    import pytest
    from fastapi import HTTPException

    from src.routers.analytics_feed import FEED_ROLES, OPERATOR_ROLES, production_feed

    for role in ("Operator", "Watchman", "GRN", "RMIssue", "Transport", "Accounts"):
        with pytest.raises(HTTPException) as caught:
            production_feed(date_from=None, date_to=None, sections=None, db=None, plant_scope={}, user={"roles": [role]})
        assert caught.value.status_code == 403
    assert {"Planner", "QC", "Store", "PlantManager"} <= FEED_ROLES
    assert "QC" not in OPERATOR_ROLES and "Store" not in OPERATOR_ROLES
