"""Sales figures for the analytics reports in one call (30 Nov 2026, Stream E: real numbers).

Before this the analytics service read the order list (cut at 100 orders) and then each order's timeline
one by one, and OTIF, closed orders and lead time ignored the chosen period. Here the database answers:
every order of the plant (no cap), its lines and dispatch logs in two grouped queries, and every period
figure follows the dates asked for:

- Closed in the period: orders closed (not cancelled) whose last dispatch (else their closing time) falls
  in the period.
- OTIF: of those, the ones whose last dispatch was on or before the earliest line due date AND that were
  dispatched in full (fulfilled = ordered less short-closed and held quantity).
- Order to last dispatch: average days from the order date (PO date, else internal date, else created)
  to the last dispatch, for orders closed in the period.
- Dispatched quantity per day from the dispatch logs in the period.
- Delayed orders: open orders with an open line due before today (point in time, all of them).

Read only.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..database import get_db
from ..due_risk import plant_today
from ..models import SalesOrder, SalesOrderDispatchLog, SalesOrderLine
from ..order_closure import CANCELLED as CLOSURE_CANCELLED
from ..utils.auth import SUPER_ROLES, apply_plant_scope, get_current_plant_scope, get_current_user

router = APIRouter(prefix="/analytics-feed", tags=["analytics-feed"])

IST_OFFSET = timedelta(hours=5, minutes=30)
OPEN_STATUSES = {"approved", "released", "partially_released", "partially_dispatched"}
BACKLOG_STATUSES = {"released", "partially_released", "partially_dispatched"}
APPROVAL_STATUSES = {"draft", "submitted"}
MAX_RANGE_DAYS = 400
# Who may read this feed: the roles that may open a report built from it (Sales pulse, Dispatch & SLA,
# Plant comparison and Exceptions under Reports, the Owner pack on the plant head's and planner's home).
# Others (Operator, Watchman, GRN, RMIssue, Transport, Accounts) get 403, shown as "Not available for your role".
FEED_ROLES = {"Sales", "SOApprover", "PlantManager", "SupervisorEntry", "Planner", "Production", "Dispatch", "Store", "QC", "InwardQC",
              "InProcessQC"}


def _status(order: Any) -> str:
    value = getattr(order, "status", None)
    return str(getattr(value, "value", value) or "").lower()


def _local_day(value: Optional[datetime]) -> Optional[date]:
    return (value + IST_OFFSET).date() if value else None


def order_day(order: Any) -> Optional[date]:
    """The order date people use: PO date, else the internal order date, else when it was made."""
    return getattr(order, "po_date", None) or getattr(order, "internal_order_date", None) or _local_day(getattr(order, "created_at", None))


def order_state(order: Any, lines: list[Any], logs_by_line: dict[str, list[Any]], today: date) -> dict[str, Any]:
    """Everything the reports need about one order. Pure: plain attribute access only (unit-tested)."""
    status = _status(order)
    cancelled = (getattr(order, "closure_kind", None) or "") == CLOSURE_CANCELLED
    dispatch_days = [
        _local_day(log.created_at)
        for line in lines
        for log in logs_by_line.get(str(line.id), [])
        if getattr(log, "created_at", None)
    ]
    final_dispatch = max(dispatch_days) if dispatch_days else None
    due_dates = [line.due_date for line in lines if getattr(line, "due_date", None)]
    earliest_due = min(due_dates) if due_dates else None
    ordered = sum(float(line.qty or 0) - float(line.short_closed_qty or 0) - float(line.hold_qty or 0) for line in lines)
    fulfilled = sum(float(line.fulfilled_qty or 0) for line in lines)
    in_full = ordered <= 0.0001 or fulfilled + 0.0001 >= ordered
    open_due = [
        line.due_date for line in lines
        if getattr(line, "due_date", None)
        and float(line.fulfilled_qty or 0) + float(line.short_closed_qty or 0) + float(line.hold_qty or 0) + 0.0001 < float(line.qty or 0)
    ]
    closed = status == "closed" and not cancelled
    closed_day = (final_dispatch or _local_day(getattr(order, "closure_at", None))) if closed else None
    on_time = bool(closed and final_dispatch and earliest_due and final_dispatch <= earliest_due)
    delayed = status in OPEN_STATUSES and bool(open_due) and min(open_due) < today
    no_rate = any(getattr(line, "rate_per_pc", None) in (None, 0) for line in lines)
    released_at = _local_day(getattr(order, "released_at", None))
    return {
        "status": status, "cancelled": cancelled, "closed": closed, "closed_day": closed_day, "final_dispatch": final_dispatch,
        "earliest_due": earliest_due, "open_due": min(open_due) if open_due else None, "on_time": on_time, "in_full": in_full,
        "delayed": delayed, "no_rate": no_rate, "no_due": not due_dates, "order_day": order_day(order), "released_day": released_at,
        "open_value": sum(max(0.0, float(line.qty or 0) - float(line.fulfilled_qty or 0) - float(line.short_closed_qty or 0) - float(line.hold_qty or 0))
                          * float(line.rate_per_pc or 0) for line in lines) if status in OPEN_STATUSES else 0.0,
    }


def booked_of(lines: list[Any]) -> tuple[float, float]:
    """₹ and pcs of an order as booked (qty × rate; a line with no rate adds its pcs, not ₹)."""
    value = sum(float(line.qty or 0) * float(line.rate_per_pc or 0) for line in lines)
    return value, sum(float(line.qty or 0) for line in lines)


def open_qty_of(lines: list[Any]) -> float:
    return sum(max(0.0, float(line.qty or 0) - float(line.fulfilled_qty or 0) - float(line.short_closed_qty or 0) - float(line.hold_qty or 0)) for line in lines)


def percentile(values: list[float], p: float) -> Optional[float]:
    """Nearest rank: p50 = half the orders took this many days or fewer, p90 = the slowest tenth took more."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, -(-len(ordered) * p // 100))  # ceil
    return float(ordered[int(rank) - 1])


def summarise(orders: list[Any], lines_by_order: dict[str, list[Any]], logs_by_line: dict[str, list[Any]], start: date, end: date, today: date) -> dict[str, Any]:
    """The period figures (pure, unit-tested)."""
    days: dict[str, dict[str, Any]] = {}

    def bucket(day: date) -> dict[str, Any]:
        key = day.isoformat()
        return days.setdefault(key, {"date": key, "orders_created": 0, "orders_closed": 0, "dispatch_qty": 0.0, "dispatch_value": 0.0,
                                     "booked_value": 0.0, "booked_qty": 0.0})

    closed_rows: list[dict[str, Any]] = []
    delayed_rows: list[dict[str, Any]] = []
    lead_days: list[float] = []
    release_days: list[float] = []
    release_to_dispatch: list[float] = []
    counts = defaultdict(int)
    dispatch_qty = 0.0
    dispatch_value = 0.0
    open_value = 0.0
    # 30 Nov 2026 Reports R2: booked in the period (orders dated in it, not cancelled) in ₹ and pcs; late value.
    booked_value = booked_qty = late_value = 0.0
    for order in orders:
        lines = lines_by_order.get(str(order.id), [])
        state = order_state(order, lines, logs_by_line, today)
        if state["cancelled"]:
            counts["cancelled"] += 1
        if state["status"] in BACKLOG_STATUSES:
            counts["backlog"] += 1
        if state["status"] in APPROVAL_STATUSES:
            counts["approval_queue"] += 1
        if state["status"] in OPEN_STATUSES:
            counts["open"] += 1
            open_value += state["open_value"]
            if state["no_rate"]:
                counts["open_without_rate"] += 1
            if state["no_due"]:
                counts["open_without_due"] += 1
        made_day = state["order_day"]
        if made_day and start <= made_day <= end:
            bucket(made_day)["orders_created"] += 1
            counts["created"] += 1
            if not state["cancelled"]:
                order_value, order_qty = booked_of(lines)
                row = bucket(made_day)
                row["booked_value"] = round(row["booked_value"] + order_value, 2)
                row["booked_qty"] = round(row["booked_qty"] + order_qty, 2)
                booked_value += order_value
                booked_qty += order_qty
                counts["booked"] += 1
        for line in lines:
            rate = float(line.rate_per_pc or 0)
            for log in logs_by_line.get(str(line.id), []):
                day = _local_day(log.created_at)
                if day and start <= day <= end:
                    qty = float(log.qty or 0)
                    row = bucket(day)
                    row["dispatch_qty"] = round(row["dispatch_qty"] + qty, 2)
                    row["dispatch_value"] = round(row["dispatch_value"] + qty * rate, 2)
                    dispatch_qty += qty
                    dispatch_value += qty * rate
        if state["closed"] and state["closed_day"] and start <= state["closed_day"] <= end:
            bucket(state["closed_day"])["orders_closed"] += 1
            counts["closed"] += 1
            measured = bool(state["final_dispatch"] and state["earliest_due"])
            if not measured:
                counts["closed_without_due"] += 1
            if measured:
                counts["otif_measured"] += 1
                if state["on_time"] and state["in_full"]:
                    counts["otif"] += 1
                if state["on_time"]:
                    counts["on_time"] += 1
            lead = (state["final_dispatch"] - made_day).days if state["final_dispatch"] and made_day and state["final_dispatch"] >= made_day else None
            if lead is not None:
                lead_days.append(lead)
            if state["final_dispatch"] and state["released_day"] and state["final_dispatch"] >= state["released_day"]:
                release_to_dispatch.append((state["final_dispatch"] - state["released_day"]).days)
            if state["released_day"] and made_day and state["released_day"] >= made_day:
                release_days.append((state["released_day"] - made_day).days)
            closed_rows.append({"order_id": str(order.id), "order_no": order.order_no, "customer_id": str(order.customer_id),
                                "closed_on": state["closed_day"].isoformat(), "due_date": state["earliest_due"].isoformat() if state["earliest_due"] else None,
                                "last_dispatch": state["final_dispatch"].isoformat() if state["final_dispatch"] else None,
                                "on_time": state["on_time"], "in_full": state["in_full"], "plant_id": str(order.plant_id or "").lower(),
                                "lead_days": lead})
        if state["delayed"]:
            late_value += state["open_value"]
            delayed_rows.append({"order_id": str(order.id), "order_no": order.order_no, "customer_id": str(order.customer_id),
                                 "due_date": state["open_due"].isoformat(), "days_late": (today - state["open_due"]).days,
                                 "status": state["status"], "plant_id": str(order.plant_id or "").lower(),
                                 "open_value": round(state["open_value"], 2), "open_qty": round(open_qty_of(lines), 2),
                                 "po_number": getattr(order, "po_number", None)})
    delayed_rows.sort(key=lambda row: row["due_date"])

    def avg(values: list[float]) -> Optional[float]:
        return round(sum(values) / len(values), 2) if values else None

    series = []
    cursor = start
    while cursor <= end:
        series.append(days.get(cursor.isoformat()) or {"date": cursor.isoformat(), "orders_created": 0, "orders_closed": 0, "dispatch_qty": 0.0, "dispatch_value": 0.0,
                                                       "booked_value": 0.0, "booked_qty": 0.0})
        cursor += timedelta(days=1)
    return {
        "summary": {
            "orders": len(orders), "open_orders": counts["open"], "backlog_orders": counts["backlog"], "approval_queue": counts["approval_queue"],
            "orders_created": counts["created"], "closed_orders": counts["closed"], "otif_measured": counts["otif_measured"],
            "otif_orders": counts["otif"], "on_time_orders": counts["on_time"],
            "otif_percent": round(counts["otif"] * 100.0 / counts["otif_measured"], 2) if counts["otif_measured"] else None,
            "order_to_dispatch_days": avg(lead_days), "order_to_release_days": avg(release_days), "release_to_dispatch_days": avg(release_to_dispatch),
            "delayed_orders": len(delayed_rows), "dispatch_qty": round(dispatch_qty, 2), "dispatch_value": round(dispatch_value, 2),
            "open_value": round(open_value, 2), "open_without_rate": counts["open_without_rate"], "open_without_due": counts["open_without_due"],
            "cancelled_orders": counts["cancelled"],
            # 30 Nov 2026 Reports R2 (added; nothing above changed)
            "booked_orders": counts["booked"], "booked_value": round(booked_value, 2), "booked_qty": round(booked_qty, 2),
            "late_value": round(late_value, 2), "closed_without_due": counts["closed_without_due"],
            "order_to_dispatch_p50_days": percentile(lead_days, 50), "order_to_dispatch_p90_days": percentile(lead_days, 90),
        },
        "series": series,
        "delayed_rows": delayed_rows,
        "closed_rows": closed_rows,
    }


@router.get("/sales")
def sales_feed(
    date_from: Optional[date] = Query(None),
    date_to: Optional[date] = Query(None),
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(get_current_user),
):
    roles = set(current_user.get("roles") or [])
    if not (roles & SUPER_ROLES or roles & FEED_ROLES):
        raise HTTPException(status_code=403, detail="Sales figures are for the roles that open the sales, dispatch and plant reports.")
    today = plant_today()
    end = date_to or today
    start = date_from or (end - timedelta(days=29))
    if start > end:
        start, end = end, start
    if (end - start).days + 1 > MAX_RANGE_DAYS:
        raise HTTPException(status_code=400, detail=f"Choose at most {MAX_RANGE_DAYS} days")
    orders = apply_plant_scope(db.query(SalesOrder), SalesOrder.plant_id, plant_scope).all()
    order_ids = [order.id for order in orders]
    lines_by_order: dict[str, list[Any]] = defaultdict(list)
    logs_by_line: dict[str, list[Any]] = defaultdict(list)
    if order_ids:
        lines = db.query(SalesOrderLine).filter(SalesOrderLine.sales_order_id.in_(order_ids)).all()
        for line in lines:
            lines_by_order[str(line.sales_order_id)].append(line)
        line_ids = [line.id for line in lines]
        if line_ids:
            for log in db.query(SalesOrderDispatchLog).filter(SalesOrderDispatchLog.line_id.in_(line_ids)).all():
                logs_by_line[str(log.line_id)].append(log)
    payload = summarise(orders, lines_by_order, logs_by_line, start, min(end, today) if end > today else end, today)
    payload["calculated_at"] = datetime.utcnow().isoformat() + "Z"
    payload["period"] = {"start_date": start.isoformat(), "end_date": end.isoformat()}
    return payload
