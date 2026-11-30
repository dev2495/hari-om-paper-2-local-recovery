"""Production figures for the analytics reports in one call (30 Nov 2026, Stream E: real numbers).

Before this the analytics service rebuilt every report by fetching job cards one at a time (up to 500
calls, capped at 500 cards) and read a ``stages`` list the card list never carries, so machine, operator
and stage figures were always empty. This router answers from the database directly, with no caps:

- ``cards``: open job cards by stage, the cards held at a gate, cards made and closed in the period.
- ``floor``: the floor log (runs with machine, operator, times): output per day and stage, run hours per
  machine (for machine use = run hours logged / available shift hours), operators, a 7 x 24 heat map of
  run hours, rejections by stage and reason, and days per stage.
- ``quality``: in-process inspections in the period counted by the database, and the open QC holds.
- ``adherence``: the Planning performance figure (slots done in their own slot), for the roles that may
  read that report; any other role gets this part as a failure with its reason, never a 0.

Read only. Each part reports its own failure in ``parts`` so a broken part never reads as a zero.
"""
from __future__ import annotations

import time
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any, Iterable, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_
from sqlalchemy.orm import Session

from ..database import get_db
from ..entry_models import FgBox, StageEntry
from ..lifecycle_rules import canonical_shift, plant_today, stage_unit
from ..models import JobCard, JobCardStage, QualityHold, QualityInspection
from ..utils.auth import SUPER_ROLES, get_current_plant_scope, get_current_user

router = APIRouter(prefix="/analytics-feed", tags=["analytics-feed"])

FLOOR_STAGES = ("SLITTING", "WINDER", "OVEN", "PROCESS", "PACKING")
STAGE_WORDS = {"SLITTING": "Slitting", "WINDER": "Winding", "OVEN": "Oven", "PROCESS": "Process", "PACKING": "Packing"}
CLOSED_CARD = {"COMPLETED", "CANCELLED", "CLOSED"}
ADHERENCE_ROLES = {"PlantManager", "Planner", "Production", "QC"}
# Who may read this feed at all: the roles that may open a report built from it (Throughput / Operations,
# Quality analytics, Variance, Plant comparison and Exceptions under Reports, the Owner pack on the plant
# head's and planner's home). Any other login (Operator, Watchman, GRN, RMIssue, Transport, Accounts) gets
# 403, which the analytics service shows as "Not available for your role", never as 0.
FEED_ROLES = {"PlantManager", "SupervisorEntry", "Planner", "Production", "QC", "InwardQC", "InProcessQC", "Store", "Dispatch",
              "Sales", "SOApprover"}
# Operator names and their output (Employee performance, Operations) only for the roles that open those reports.
OPERATOR_ROLES = {"PlantManager", "SupervisorEntry", "Planner", "Production"}
SECTIONS = ("cards", "floor", "quality", "adherence")
MAX_RANGE_DAYS = 400
IST_OFFSET = timedelta(hours=5, minutes=30)


# ── pure helpers (unit-tested) ──────────────────────────────────────────────────────────────


def moment(value: Any) -> Optional[datetime]:
    if not value:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def run_hours(start: Any, end: Any) -> Optional[float]:
    """Hours of one run from the start and end time written on it (None when missing or not sensible)."""
    begin, finish = moment(start), moment(end)
    if not begin or not finish:
        return None
    hours = (finish - begin).total_seconds() / 3600.0
    return round(hours, 3) if 0 < hours <= 24 else None


def shift_of(value: Any) -> Optional[str]:
    try:
        return canonical_shift(value)
    except ValueError:
        return str(value or "").upper() or None


def operator_key(operator_id: Any, name: Any) -> str:
    return f"id:{operator_id}" if operator_id else f"name:{' '.join(str(name or '').split()).upper()}"


def machine_hours(runs: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Per machine: runs, run hours logged, runs without times, made / good / rejected and the stage."""
    out: dict[str, dict[str, Any]] = {}
    for run in runs:
        machine_id = run.get("machine_id")
        if not machine_id or run.get("kind") != "PRODUCTION":
            continue
        row = out.setdefault(machine_id, {"machine_id": machine_id, "stage": run["stage"], "unit": stage_unit(run["stage"]), "runs": 0,
                                          "timed_runs": 0, "untimed_runs": 0, "run_hours": 0.0, "made": 0, "good": 0, "rejected": 0})
        row["runs"] += 1
        row["made"] += int(run.get("made") or 0)
        row["good"] += int(run.get("good") or 0)
        row["rejected"] += int(run.get("rejected") or 0)
        if run.get("hours") is None:
            row["untimed_runs"] += 1
        else:
            row["timed_runs"] += 1
            row["run_hours"] += float(run["hours"])
    for row in out.values():
        row["run_hours"] = round(row["run_hours"], 2)
    return out


def heat_grid(runs: Iterable[dict[str, Any]]) -> dict[str, list[list[float]]]:
    """Per machine, run hours by weekday (Mon = 0) and hour of day (IST), spread over the hours a run covered."""
    grid: dict[str, list[list[float]]] = {}
    for run in runs:
        machine_id = run.get("machine_id")
        begin, finish = moment(run.get("start")), moment(run.get("end"))
        if not machine_id or not begin or not finish or run.get("hours") is None:
            continue
        cells = grid.setdefault(machine_id, [[0.0] * 24 for _ in range(7)])
        cursor = begin
        while cursor < finish:
            next_hour = (cursor.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1))
            step_end = min(next_hour, finish)
            cells[cursor.weekday()][cursor.hour] += (step_end - cursor).total_seconds() / 3600.0
            cursor = step_end
    return {key: [[round(value, 2) for value in row] for row in rows] for key, rows in grid.items()}


def operator_rows(runs: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    cards: dict[tuple[str, str], set] = defaultdict(set)
    shifts: dict[tuple[str, str], set] = defaultdict(set)
    for run in runs:
        if run.get("kind") != "PRODUCTION":
            continue
        key = (run["operator_key"], run["stage"])
        row = groups.setdefault(key, {"operator_key": run["operator_key"], "operator": run.get("operator_name") or "Not recorded",
                                      "operator_code": run.get("operator_code"), "stage": run["stage"], "stage_label": STAGE_WORDS.get(run["stage"], run["stage"].title()),
                                      "unit": stage_unit(run["stage"]), "runs": 0, "made": 0, "good": 0, "rejected": 0, "hours": 0.0, "timed_runs": 0,
                                      "last_activity_at": None})
        row["runs"] += 1
        row["made"] += int(run.get("made") or 0)
        row["good"] += int(run.get("good") or 0)
        row["rejected"] += int(run.get("rejected") or 0)
        if run.get("hours") is not None:
            row["hours"] += float(run["hours"])
            row["timed_runs"] += 1
        if run.get("job_card_id"):
            cards[key].add(run["job_card_id"])
        if run.get("date"):
            shifts[key].add((run["date"], run.get("shift") or "?"))
        at = run.get("at") or run.get("date")
        if at and (row["last_activity_at"] is None or str(at) > str(row["last_activity_at"])):
            row["last_activity_at"] = str(at)
    out = []
    for key, row in groups.items():
        row["cards"] = len(cards[key])
        row["shifts_worked"] = len(shifts[key])
        row["hours"] = round(row["hours"], 1) if row["timed_runs"] else None
        row["reject_pct"] = round(row["rejected"] * 100.0 / row["made"], 1) if row["made"] else None
        out.append(row)
    return sorted(out, key=lambda item: (-item["good"], item["operator"].upper()))


def output_series(runs: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Good quantity per business day and stage (each stage in its own unit), plus runs per day."""
    days: dict[str, dict[str, Any]] = {}
    for run in runs:
        if run.get("kind") != "PRODUCTION" or not run.get("date"):
            continue
        row = days.setdefault(run["date"], {"date": run["date"], "runs": 0})
        key = f"{run['stage'].lower()}_qty"
        row[key] = row.get(key, 0) + int(run.get("good") or 0)
        rejected_key = f"{run['stage'].lower()}_rejected"
        row[rejected_key] = row.get(rejected_key, 0) + int(run.get("rejected") or 0)
        made_key = f"{run['stage'].lower()}_made"
        row[made_key] = row.get(made_key, 0) + int(run.get("made") or 0)
        if run.get("hours") is not None:
            hours_key = f"{run['stage'].lower()}_hours"
            row[hours_key] = round(row.get(hours_key, 0.0) + float(run["hours"]), 3)
        row["runs"] += 1
    return [days[key] for key in sorted(days)]


def reject_rows(runs: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rejected quantity by stage and the reason written on the run (each stage in its own unit)."""
    buckets: dict[tuple[str, str], dict[str, Any]] = {}
    for run in runs:
        rejected = int(run.get("rejected") or 0)
        if run.get("kind") != "PRODUCTION" or rejected <= 0:
            continue
        reason = str(run.get("reject_reason") or "").strip() or "No reason written"
        key = (run["stage"], reason)
        row = buckets.setdefault(key, {"stage": run["stage"], "stage_label": STAGE_WORDS.get(run["stage"], run["stage"].title()), "reason": reason,
                                       "unit": stage_unit(run["stage"]), "qty": 0, "events": 0})
        row["qty"] += rejected
        row["events"] += 1
    return sorted(buckets.values(), key=lambda row: -row["qty"])


# 30 Nov Reports R3 (Floor): the plan per day and stage, for the plan line on the Production report's output charts.
def plan_by_day(slots: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Planned quantity per plan date and stage, in the stage's own unit (bamboos at Winding and Oven, pcs
    elsewhere), from the planner's slots. A slot the floor no longer needed (stage finished earlier) is not
    plan. Pure (unit-tested)."""
    days: dict[tuple[str, str], dict[str, Any]] = {}
    for slot in slots:
        stage = str(slot.get("stage") or "").upper()
        day = str(slot.get("plan_date") or "")[:10]
        if not stage or not day or str(slot.get("result") or "").upper() == "NOT_NEEDED":
            continue
        row = days.setdefault((day, stage), {"date": day, "stage": stage, "unit": stage_unit(stage), "planned_qty": 0.0, "slots": 0})
        row["planned_qty"] = round(row["planned_qty"] + float(slot.get("planned_qty") or 0.0), 3)
        row["slots"] += 1
    return [days[key] for key in sorted(days)]


def stage_days(runs: Iterable[dict[str, Any]], closed_stages: dict[tuple[str, str], bool], start: date, end: date) -> list[dict[str, Any]]:
    """Average days a stage was worked on, per stage: first run day to last run day (both counted), for
    stages that are closed and whose last run falls in the period."""
    spans: dict[tuple[str, str], list[str]] = defaultdict(list)
    for run in runs:
        if run.get("kind") == "PRODUCTION" and run.get("date") and run.get("job_card_id"):
            spans[(run["job_card_id"], run["stage"])].append(run["date"])
    totals: dict[str, list[int]] = defaultdict(list)
    for (card_id, stage), dates in spans.items():
        if not closed_stages.get((card_id, stage)):
            continue
        first, last = date.fromisoformat(min(dates)), date.fromisoformat(max(dates))
        if last < start or last > end:
            continue
        totals[stage].append((last - first).days + 1)
    out = []
    for stage in FLOOR_STAGES:
        values = totals.get(stage)
        if values:
            out.append({"stage": stage, "label": STAGE_WORDS[stage], "avg_days": round(sum(values) / len(values), 2), "samples": len(values)})
    return out


# ── database reads ──────────────────────────────────────────────────────────────────────────


def _scope(query, column, plant_scope: dict):
    from .planning import _apply_plant_scope_filter

    return _apply_plant_scope_filter(query, column, plant_scope)


def _customer(job: JobCard) -> Optional[str]:
    snapshot = job.spec_snapshot or {}
    return snapshot.get("customer_name_snapshot") or snapshot.get("customer_name")


def collect_floor_runs(db: Session, plant_scope: dict, start: date, end: date) -> list[dict[str, Any]]:
    """Every floor run in the period: batch entries (V2 cards) and the old one-form stages (V1 cards)."""
    runs: list[dict[str, Any]] = []
    query = (
        db.query(StageEntry, JobCard.id, JobCard.job_card_no, JobCard.plant_id)
        .join(JobCard, JobCard.id == StageEntry.job_card_id)
        .filter(StageEntry.status == "SUBMITTED", StageEntry.kind.in_(["PRODUCTION", "QC_ONLY"]), StageEntry.stage.in_(FLOOR_STAGES),
                StageEntry.business_date >= start, StageEntry.business_date <= end)
    )
    for entry, card_id, card_no, plant_id in _scope(query, JobCard.plant_id, plant_scope).all():
        details = entry.details or {}
        production = entry.kind == "PRODUCTION"
        runs.append({
            "source": "BATCH", "kind": "PRODUCTION" if production else "QC", "stage": entry.stage,
            "operator_key": operator_key(entry.operator_id, entry.operator_name), "operator_name": entry.operator_name, "operator_code": entry.operator_code,
            "made": entry.produced or 0, "good": entry.accepted or 0, "rejected": entry.rejected or 0,
            "reject_reason": details.get("reject_label") or details.get("reject_reason"),
            "date": entry.business_date.isoformat() if entry.business_date else None, "shift": shift_of(entry.shift_code),
            "start": details.get("start_time"), "end": details.get("end_time"),
            "hours": run_hours(details.get("start_time"), details.get("end_time")) if production else None,
            "at": entry.created_at.isoformat() if entry.created_at else None,
            "job_card_id": str(card_id), "job_card_no": card_no, "plant_id": str(plant_id),
            "machine_id": str(entry.machine_id) if entry.machine_id else None,
        })

    stage_query = (
        db.query(JobCardStage, JobCard)
        .join(JobCard, JobCard.id == JobCardStage.job_card_id)
        .filter(JobCardStage.stage_type.in_(FLOOR_STAGES), JobCardStage.status.in_(["COMPLETED", "RUNNING"]),
                or_(JobCardStage.actual_end.isnot(None), JobCardStage.actual_start.isnot(None)))
    )
    lower = datetime.combine(start, datetime.min.time()) - timedelta(days=1)
    stage_query = stage_query.filter(or_(JobCardStage.actual_end >= lower, JobCardStage.actual_start >= lower))
    for row, job in _scope(stage_query, JobCard.plant_id, plant_scope).all():
        if (job.spec_snapshot or {}).get("entry_model") == "V2":
            continue  # counted from the batch entries above
        snapshot = row.entry_snapshot or {}
        at = row.actual_end or row.actual_start
        day = (at + IST_OFFSET).date() if at else None
        if not day or day < start or day > end:
            continue
        output, scrap = int(row.output_qty or 0), int(row.scrap_qty or 0)
        name = snapshot.get("operator_name")
        runs.append({
            "source": "CARD_FORM", "kind": "PRODUCTION", "stage": row.stage_type,
            "operator_key": operator_key(snapshot.get("operator_id"), name), "operator_name": name, "operator_code": snapshot.get("operator_code"),
            "made": output + scrap, "good": output, "rejected": scrap, "reject_reason": snapshot.get("reject_label") or snapshot.get("scrap_reason"),
            "date": day.isoformat(), "shift": shift_of(snapshot.get("shift_code") or row.shift_code),
            "start": snapshot.get("start_time"), "end": snapshot.get("end_time"),
            "hours": run_hours(snapshot.get("start_time"), snapshot.get("end_time")),
            "at": at.isoformat() if at else None,
            "job_card_id": str(job.id), "job_card_no": job.job_card_no, "plant_id": str(job.plant_id),
            "machine_id": str(row.machine_id) if row.machine_id else None,
        })
    return runs


def _closed_stages(db: Session, card_ids: set[str]) -> dict[tuple[str, str], bool]:
    if not card_ids:
        return {}
    rows = (db.query(JobCardStage.job_card_id, JobCardStage.stage_type, JobCardStage.status)
            .filter(JobCardStage.job_card_id.in_(list(card_ids)), JobCardStage.stage_type.in_(FLOOR_STAGES)).all())
    return {(str(card_id), stage): status == "COMPLETED" for card_id, stage, status in rows}


def cards_section(db: Session, plant_scope: dict, start: date, end: date) -> dict[str, Any]:
    jobs = _scope(db.query(JobCard.id, JobCard.job_card_no, JobCard.status, JobCard.current_stage, JobCard.planned_qty, JobCard.plant_id,
                           JobCard.created_at, JobCard.closed_at, JobCard.spec_snapshot), JobCard.plant_id, plant_scope).all()
    open_jobs = [job for job in jobs if str(job.status or "").upper() not in CLOSED_CARD]
    by_stage: dict[str, int] = defaultdict(int)
    for job in open_jobs:
        by_stage[str(job.current_stage or "WINDER").upper()] += 1

    holds = (_scope(db.query(QualityHold.job_card_id).filter(QualityHold.status == "HOLD"), QualityHold.plant_id, plant_scope).all())
    held_cards = {str(row[0]) for row in holds}
    open_ids = [job.id for job in open_jobs]
    stage_status: dict[tuple[str, str], str] = {}
    if open_ids:
        for card_id, stage, status in (db.query(JobCardStage.job_card_id, JobCardStage.stage_type, JobCardStage.status)
                                       .filter(JobCardStage.job_card_id.in_(open_ids)).all()):
            stage_status[(str(card_id), str(stage).upper())] = str(status or "").upper()
    blocked = []
    for job in open_jobs:
        current = str(job.current_stage or "WINDER").upper()
        status = stage_status.get((str(job.id), current))
        on_hold = str(job.id) in held_cards
        waiting = current != "DISPATCH" and status in {"PLANNED", "ASSIGNED"}
        if not on_hold and not waiting:
            continue
        snapshot = job.spec_snapshot or {}
        blocked.append({"job_card_id": str(job.id), "job_card_no": job.job_card_no, "customer_name": snapshot.get("customer_name_snapshot") or snapshot.get("customer_name") or "—",
                        "current_stage": current, "status": "QC hold" if on_hold else (status or "").title(), "reason": "QC hold" if on_hold else "Stage not started",
                        "planned_qty": float(job.planned_qty or 0), "plant_id": str(job.plant_id)})
    blocked.sort(key=lambda row: (row["reason"] != "QC hold", row["job_card_no"] or ""))

    def in_period(value: Optional[datetime]) -> bool:
        return bool(value) and start <= (value + IST_OFFSET).date() <= end

    return {
        "total_cards": len(jobs),
        "active_job_cards": len(open_jobs),
        "stage_pipeline": [{"stage_type": stage, "count": count} for stage, count in sorted(by_stage.items())],
        "blocked_count": len(blocked),
        "blocked_rows": blocked,
        "created_in_period": sum(1 for job in jobs if in_period(job.created_at)),
        "closed_in_period": sum(1 for job in jobs if in_period(job.closed_at)),
    }


def quality_section(db: Session, plant_scope: dict, start: date, end: date) -> dict[str, Any]:
    lower = datetime.combine(start, datetime.min.time()) - IST_OFFSET
    upper = datetime.combine(end + timedelta(days=1), datetime.min.time()) - IST_OFFSET
    rows = _scope(db.query(QualityInspection.created_at, QualityInspection.status, QualityInspection.stage_type)
                  .filter(QualityInspection.created_at >= lower, QualityInspection.created_at < upper), QualityInspection.plant_id, plant_scope).all()
    days: dict[str, dict[str, Any]] = {}
    fail_by_stage: dict[str, int] = defaultdict(int)
    passed = failed = pending = 0
    for created_at, status, stage in rows:
        day = (created_at + IST_OFFSET).date().isoformat()
        bucket = days.setdefault(day, {"date": day, "checked": 0, "passed": 0, "failed": 0, "pending": 0})
        bucket["checked"] += 1
        verdict = str(status or "").upper()
        if verdict == "PASS":
            passed += 1
            bucket["passed"] += 1
        elif verdict == "FAIL":
            failed += 1
            bucket["failed"] += 1
            fail_by_stage[str(stage or "UNKNOWN").upper()] += 1
        else:
            pending += 1
            bucket["pending"] += 1
    holds = (_scope(db.query(QualityHold, JobCard.job_card_no).join(JobCard, JobCard.id == QualityHold.job_card_id)
                    .filter(QualityHold.status == "HOLD"), QualityHold.plant_id, plant_scope)
             .order_by(QualityHold.created_at.desc()).all())
    hold_rows = [{"id": str(hold.id), "job_card_id": str(hold.job_card_id), "job_card_no": card_no, "stage_type": hold.stage_type,
                  "reason": hold.reason_label or hold.reason, "status": hold.status, "created_at": hold.created_at.isoformat() if hold.created_at else None,
                  "plant_id": str(hold.plant_id)} for hold, card_no in holds]
    measured = passed + failed
    return {
        "checked": len(rows), "passed": passed, "failed": failed, "pending_or_record_only": pending, "measured": measured,
        "pass_rate": round(passed * 100.0 / measured, 2) if measured else None,
        "series": [days[key] for key in sorted(days)],
        "fail_by_stage": [{"stage_type": stage, "count": count} for stage, count in sorted(fail_by_stage.items(), key=lambda item: -item[1])],
        "active_holds": len(hold_rows), "hold_rows": hold_rows,
    }


VOID_BOX = {"VOID", "VOIDED", "CANCELLED", "UNPACKED", "REMOVED", "DELETED"}


def packed_boxes(db: Session, plant_scope: dict, start: date, end: date) -> tuple[dict[str, int], set[str]]:
    """Pieces packed per day from the boxes (cards packed box-wise log no PACKING run), and those cards."""
    lower = datetime.combine(start, datetime.min.time()) - IST_OFFSET - timedelta(days=1)
    rows = _scope(db.query(FgBox.job_card_id, FgBox.qty, FgBox.status, FgBox.business_date, FgBox.packed_at)
                  .filter(or_(FgBox.business_date >= start, FgBox.packed_at >= lower)), FgBox.plant_id, plant_scope).all()
    days: dict[str, int] = defaultdict(int)
    cards: set[str] = set()
    for card_id, qty, status, business_date, packed_at in rows:
        if str(status or "").upper() in VOID_BOX:
            continue
        day = business_date or ((packed_at + IST_OFFSET).date() if packed_at else None)
        if not day or day < start or day > end:
            continue
        days[day.isoformat()] += int(qty or 0)
        cards.add(str(card_id))
    return days, cards


def floor_section(db: Session, plant_scope: dict, start: date, end: date) -> dict[str, Any]:
    runs = collect_floor_runs(db, plant_scope, start, end)
    boxes_by_day, boxed_cards = packed_boxes(db, plant_scope, start, end)
    # A card packed box-wise is counted from its boxes, not also from a packing form.
    runs = [run for run in runs if not (run["stage"] == "PACKING" and run["job_card_id"] in boxed_cards)]
    production_runs = [run for run in runs if run["kind"] == "PRODUCTION"]
    series = output_series(production_runs)
    by_day = {row["date"]: row for row in series}
    for day, qty in boxes_by_day.items():
        row = by_day.setdefault(day, {"date": day, "runs": 0})
        row["packing_qty"] = row.get("packing_qty", 0) + qty
        row["packing_made"] = row.get("packing_made", 0) + qty
        row["packed_boxes_qty"] = qty
    series = [by_day[key] for key in sorted(by_day)]
    closed = _closed_stages(db, {run["job_card_id"] for run in production_runs})
    return {
        "runs": len(production_runs),
        "qc_entries": len(runs) - len(production_runs),
        "untimed_runs": sum(1 for run in production_runs if run.get("hours") is None),
        "runs_without_machine": sum(1 for run in production_runs if not run.get("machine_id")),
        "runs_without_operator": sum(1 for run in production_runs if not run.get("operator_name")),
        "series": series,
        "machines": list(machine_hours(production_runs).values()),
        "heatmap": heat_grid(production_runs),
        "operators": operator_rows(production_runs),
        "rejects": reject_rows(production_runs),
        "stage_days": stage_days(production_runs, closed, start, end),
    }


def adherence_section(db: Session, plant_scope: dict, start: date, end: date, user: dict) -> dict[str, Any]:
    roles = set(user.get("roles") or [])
    if not (roles & SUPER_ROLES or roles & ADHERENCE_ROLES):
        raise PermissionError("Schedule adherence comes from Planning performance, which this role cannot open.")
    from . import planning_overview as po

    plant_id = plant_scope.get("selected_plant_id")
    built = po._build(db, plant_scope, list(po.PLAN_STAGES), start, end, user.get("token", ""), plant_id)
    counts = po._counts(built["slots"])
    return {"adherence_percent": counts.get("adherence_pct"), "slots": counts.get("slots"), "done": counts.get("done"),
            "partly": counts.get("partly"), "moved": counts.get("moved"), "not_run": counts.get("not_run"),
            "upcoming": counts.get("upcoming"), "in_progress": counts.get("in_progress"),
            # 30 Nov Reports R3 (Floor): the plan line of the output charts.
            "plan_by_day": plan_by_day(built["slots"])}


@router.get("/production")
def production_feed(
    date_from: Optional[date] = Query(None),
    date_to: Optional[date] = Query(None),
    sections: Optional[str] = Query(None, description="Comma list of cards, floor, quality, adherence (default all)"),
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    user: dict = Depends(get_current_user),
):
    roles = set(user.get("roles") or [])
    if not (roles & SUPER_ROLES or roles & FEED_ROLES):
        raise HTTPException(status_code=403, detail="Production figures are for the roles that open the production, quality and plant reports.")
    end = date_to or plant_today()
    start = date_from or (end - timedelta(days=29))
    if start > end:
        start, end = end, start
    if (end - start).days + 1 > MAX_RANGE_DAYS:
        raise HTTPException(status_code=400, detail=f"Choose at most {MAX_RANGE_DAYS} days")
    wanted = [part.strip().lower() for part in (sections or "").split(",") if part.strip()] or list(SECTIONS)
    payload: dict[str, Any] = {"calculated_at": datetime.utcnow().isoformat() + "Z", "period": {"start_date": start.isoformat(), "end_date": end.isoformat()},
                               "parts": {}}
    builders = {
        "cards": lambda: cards_section(db, plant_scope, start, end),
        "floor": lambda: floor_section(db, plant_scope, start, end),
        "quality": lambda: quality_section(db, plant_scope, start, end),
        "adherence": lambda: adherence_section(db, plant_scope, start, end, user),
    }
    for name in wanted:
        builder = builders.get(name)
        if builder is None:
            continue
        began = time.perf_counter()
        try:
            payload[name] = builder()
            if name == "floor" and not (roles & SUPER_ROLES or roles & OPERATOR_ROLES):
                payload[name]["operators"] = []
                payload[name]["operators_hidden"] = True
            payload["parts"][name] = {"ok": True, "ms": round((time.perf_counter() - began) * 1000)}
        except PermissionError as exc:
            payload[name] = None
            payload["parts"][name] = {"ok": False, "status": 403, "error": str(exc)}
        except HTTPException:
            raise
        except Exception as exc:  # one part failing never blanks the others
            db.rollback()
            payload[name] = None
            payload["parts"][name] = {"ok": False, "status": 500, "error": f"Could not work out {name}: {type(exc).__name__}"}
    return payload
