"""30 Nov 2026 Reports R3 (Floor): the extra figures of the Production report (Throughput + Operations).

Pure helpers (unit-tested in tests/test_floor_report_r3.py) that the production report adds to its answer:

- each stage's output in its own unit: good, made, rejected and reject % per stage (Winding and Oven count
  bamboos, Slitting, Process and Packing count pcs). Wound and baked bamboos are never added together, and
  bamboos are never added to pcs;
- the plan per stage (from the planner's slots, each in the stage's unit) as summary totals and a per-bucket
  ``plan_series`` for the plan line on the output charts;
- machine use's honest state (decision 10): "Not measured" with the reason when no run carries start and end
  times, and whether the 7 × 24 hour grid may be shown (at least half the runs timed).
"""
from __future__ import annotations

from typing import Any, Iterable, Optional

STAGES = ("SLITTING", "WINDER", "OVEN", "PROCESS", "PACKING")
STAGE_WORDS = {"SLITTING": "Slitting", "WINDER": "Winding", "OVEN": "Oven", "PROCESS": "Process", "PACKING": "Packing"}
BAMBOO_STAGES = {"WINDER", "OVEN"}
PLANNED_STAGES = ("SLITTING", "WINDER", "OVEN", "PROCESS")

# The summary keys added here that belong to the period (compared with the period before).
FLOOR_PERIOD_KEYS = (
    "slitting_qty", "winder_qty", "oven_qty", "process_qty",
    "winder_reject_percent", "oven_reject_percent", "process_reject_percent", "packing_reject_percent",
    "winder_plan_qty", "oven_plan_qty", "process_plan_qty", "slitting_plan_qty", "timed_runs",
)
PLAN_SERIES_KEYS = tuple(f"{stage.lower()}_plan" for stage in PLANNED_STAGES)


def stage_unit(stage: str) -> str:
    return "bamboo" if str(stage).upper() in BAMBOO_STAGES else "pcs"


def _num(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    return float(value)


def _whole(value: float) -> float | int:
    return int(value) if float(value).is_integer() else round(value, 2)


def reject_percent(rejected: float, made: float) -> Optional[float]:
    """Rejected ÷ made of one stage, one decimal. None when nothing was made (not 0: nothing was measured)."""
    return round(rejected * 100.0 / made, 1) if made else None


def stage_output(daily: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per stage in its own unit: good, made, rejected, reject % and the days with output. From the floor
    feed's daily rows ({date, <stage>_qty, <stage>_made, <stage>_rejected})."""
    totals = {stage: {"good": 0.0, "made": 0.0, "rejected": 0.0, "days": set()} for stage in STAGES}
    for row in daily:
        for stage in STAGES:
            key = stage.lower()
            good = _num(row.get(f"{key}_qty"))
            made = _num(row.get(f"{key}_made"))
            rejected = _num(row.get(f"{key}_rejected"))
            block = totals[stage]
            block["good"] += good
            # A day with good output but no made figure (older feeds) still made at least what was good.
            block["made"] += made if made else good + rejected
            block["rejected"] += rejected
            if good or made or rejected:
                block["days"].add(str(row.get("date") or "")[:10])
    out = []
    for stage in STAGES:
        block = totals[stage]
        out.append({
            "stage": stage, "label": STAGE_WORDS[stage], "unit": stage_unit(stage),
            "good": _whole(block["good"]), "made": _whole(block["made"]), "rejected": _whole(block["rejected"]),
            "reject_percent": reject_percent(block["rejected"], block["made"]), "days_with_output": len(block["days"] - {""}),
        })
    return out


def plan_totals(plan_rows: Iterable[dict[str, Any]]) -> dict[str, float | int]:
    """Planned quantity per stage in its own unit ({"WINDER": 1160, "PROCESS": 13900})."""
    totals: dict[str, float] = {}
    for row in plan_rows:
        stage = str(row.get("stage") or "").upper()
        if stage not in PLANNED_STAGES:
            continue
        totals[stage] = totals.get(stage, 0.0) + _num(row.get("planned_qty"))
    return {stage: _whole(value) for stage, value in totals.items()}


def plan_daily(plan_rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Plan rows ({date, stage, planned_qty}) as daily rows ({date, winder_plan, oven_plan, …}) to bucketise."""
    days: dict[str, dict[str, Any]] = {}
    for row in plan_rows:
        stage = str(row.get("stage") or "").upper()
        day = str(row.get("date") or "")[:10]
        if stage not in PLANNED_STAGES or not day:
            continue
        entry = days.setdefault(day, {"date": day})
        key = f"{stage.lower()}_plan"
        entry[key] = round(entry.get(key, 0.0) + _num(row.get("planned_qty")), 3)
    return [days[key] for key in sorted(days)]


def machine_use_state(runs: Optional[int], untimed: Optional[int]) -> dict[str, Any]:
    """Whether machine use is measured (decision 10): it needs runs with start and end times.

    - no runs → not measured ("No floor run in this period");
    - no run timed → not measured ("91 runs have no start or end time");
    - some timed → measured, with the untimed ones named (they are left out);
    The 7 × 24 hour grid is shown only when at least half the runs carry times.
    """
    if runs is None or untimed is None:
        return {"measured": None, "timed_runs": None, "untimed_runs": untimed, "runs": runs, "reason": None, "hour_grid": False}
    runs, untimed = int(runs), max(0, min(int(untimed), int(runs)))
    timed = runs - untimed
    if runs == 0:
        reason: Optional[str] = "No floor run in this period"
        measured = False
    elif timed == 0:
        reason = "1 run has no start or end time" if runs == 1 else f"{runs:,} runs have no start or end time"
        measured = False
    else:
        measured = True
        reason = None if not untimed else (f"{untimed:,} of {runs:,} runs have no times and are left out")
    return {"measured": measured, "timed_runs": timed, "untimed_runs": untimed, "runs": runs, "reason": reason,
            "hour_grid": runs > 0 and timed * 2 >= runs}


def floor_summary(daily: list[dict[str, Any]], plan_rows: list[dict[str, Any]], plan_ok: bool, runs: Optional[int],
                  untimed: Optional[int]) -> dict[str, Any]:
    """The summary keys this module adds (all None when the floor log could not be read)."""
    by_stage = {row["stage"]: row for row in stage_output(daily)}
    plans = plan_totals(plan_rows) if plan_ok else {}
    use = machine_use_state(runs, untimed)
    summary: dict[str, Any] = {}
    for stage in ("SLITTING", "WINDER", "OVEN", "PROCESS"):
        summary[f"{stage.lower()}_qty"] = by_stage[stage]["good"]
    for stage in ("WINDER", "OVEN", "PROCESS", "PACKING"):
        summary[f"{stage.lower()}_reject_percent"] = by_stage[stage]["reject_percent"]
    for stage in PLANNED_STAGES:
        summary[f"{stage.lower()}_plan_qty"] = plans.get(stage, 0) if plan_ok else None
    summary["timed_runs"] = use["timed_runs"]
    summary["machine_use_measured"] = use["measured"]
    return summary


def extend_production(report: dict[str, Any], daily: list[dict[str, Any]], plan_rows: list[dict[str, Any]], floor_ok: bool, plan_ok: bool,
                      bucketise, start, end, granularity: str) -> dict[str, Any]:
    """Adds the R3 keys to a built production report in place (existing keys untouched)."""
    summary = report.setdefault("summary", {})
    if floor_ok:
        summary.update(floor_summary(daily, plan_rows, plan_ok, summary.get("runs"), summary.get("untimed_runs")))
        report["stage_output"] = stage_output(daily)
    else:
        summary.update({key: None for key in FLOOR_PERIOD_KEYS})
        summary["machine_use_measured"] = None
        report["stage_output"] = []
    report["machine_use"] = machine_use_state(summary.get("runs"), summary.get("untimed_runs")) if floor_ok else machine_use_state(None, None)
    report["plan_series"] = bucketise(plan_daily(plan_rows), start, end, granularity, PLAN_SERIES_KEYS) if plan_ok else []
    report["plan_ok"] = plan_ok
    return report
