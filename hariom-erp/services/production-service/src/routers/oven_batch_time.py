"""Oven batch time from the floor log (30 Nov 2026, plan section 6).

    GET /machines/oven-batch-times?days=30[&machine_id=…]

For each oven, the average time from loading to unloading of the batches logged on the floor in the last ``days``
days: every submitted oven entry with a start and an end time (or the cycle hours typed on it) is one batch.
"Last 30 days: 5.9 h per batch (42 batches, from the oven log)" on System › Machines, so the master's
"Oven batch time (hours)" can be corrected from real data. Read only; nothing here changes the plan.

A batch whose end is before its start (flagged ``time_reversed`` on the card) or that runs over 24 h is a
writing slip, not a batch time, and is left out (counted as ``left_out``).
"""
from __future__ import annotations

import math
import uuid
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..database import get_db
from ..entry_models import StageEntry
from ..lifecycle_rules import plant_today
from ..utils.auth import get_current_plant, get_current_user
from .planning import _to_uuid

router = APIRouter(tags=["oven batch time"])

MAX_BATCH_HOURS = 24.0


def _moment(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return stamp.replace(tzinfo=None) if stamp.tzinfo is None else stamp


def batch_hours(details: dict[str, Any] | None) -> Optional[float]:
    """Hours of one logged oven batch: end time minus start time, else the cycle hours typed on the entry.
    None when it is not a usable batch time (missing, reversed, zero, over 24 h, not a number)."""
    details = details or {}
    if details.get("time_reversed"):
        return None
    start, end = _moment(details.get("start_time")), _moment(details.get("end_time"))
    hours: Optional[float] = None
    if start is not None and end is not None:
        try:
            hours = (end - start).total_seconds() / 3600
        except TypeError:  # one aware and one naive stamp
            hours = (end.replace(tzinfo=None) - start.replace(tzinfo=None)).total_seconds() / 3600
    elif details.get("cycle_time_hours") is not None:
        try:
            hours = float(details["cycle_time_hours"])
        except (TypeError, ValueError):
            hours = None
    if hours is None or not math.isfinite(hours) or hours <= 0 or hours > MAX_BATCH_HOURS:
        return None
    return hours


def summarise(rows: list[tuple[Any, dict[str, Any] | None]]) -> dict[str, dict[str, Any]]:
    """(machine_id, details) rows -> per machine: average hours (1 decimal), batches counted, rows left out."""
    hours_by_machine: dict[str, list[float]] = defaultdict(list)
    left_out: dict[str, int] = defaultdict(int)
    for machine_id, details in rows:
        if not machine_id:
            continue
        key = str(machine_id)
        hours = batch_hours(details)
        if hours is None:
            left_out[key] += 1
        else:
            hours_by_machine[key].append(hours)
    out: dict[str, dict[str, Any]] = {}
    for key in set(hours_by_machine) | set(left_out):
        values = hours_by_machine.get(key, [])
        out[key] = {
            "machine_id": key, "batches": len(values), "left_out": left_out.get(key, 0),
            "average_hours": round(sum(values) / len(values), 1) if values else None,
            "shortest_hours": round(min(values), 1) if values else None, "longest_hours": round(max(values), 1) if values else None,
        }
    return out


@router.get("/machines/oven-batch-times")
def oven_batch_times(
    days: int = Query(default=30, ge=1, le=365),
    machine_id: Optional[uuid.UUID] = Query(default=None),
    db: Session = Depends(get_db),
    plant: str = Depends(get_current_plant),
    current_user: dict = Depends(get_current_user),
):
    since = plant_today() - timedelta(days=days)
    query = db.query(StageEntry.machine_id, StageEntry.details).filter(
        StageEntry.plant_id == _to_uuid(plant), StageEntry.stage == "OVEN", StageEntry.kind == "PRODUCTION",
        StageEntry.status.notin_(["DRAFT", "VOID"]), StageEntry.business_date >= since, StageEntry.machine_id.isnot(None),
    )
    if machine_id:
        query = query.filter(StageEntry.machine_id == machine_id)
    machines = summarise(query.all())
    return {"days": days, "since": since.isoformat(), "source": "oven log", "machines": machines}
