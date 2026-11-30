"""Per-customer sales figures for Customer 360 (30 Nov 2026 Reports R2, server additions 2 and 3).

Before this the analytics service read the order list (cut at 500 orders) and kept the first 50 customers;
a customer with nothing closed showed 0% on time. Here the database answers, with no cap:

- ``GET /analytics-feed/customers``: one row per customer who has ever ordered in the plant. Period figures
  (booked, dispatched, closed, on time in full, order → last dispatch) follow the dates asked for; the open
  book and late orders are as of now; ``months`` holds the six months up to the period's last month.
- ``GET /analytics-feed/customers/{customer_id}``: one customer: the same row, month by month, the open order
  lines (late first), the dispatches of the period, the sizes bought and the closures.

The rules are the sales feed's (``analytics_feed.order_state``): closed in the period = closed (not
cancelled) with the last dispatch in the period; on time in full = last dispatch on or before the earliest
due date and dispatched in full; on time is ``None`` (not 0%) when nothing closed with a due date.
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
from ..models import SalesOrder, SalesOrderDispatchLog, SalesOrderLine, SalesOrderLineColor
from ..order_closure import SHORT_CLOSED
from ..utils.auth import SUPER_ROLES, apply_plant_scope, get_current_plant_scope, get_current_user
from .analytics_feed import (
    FEED_ROLES,
    MAX_RANGE_DAYS,
    OPEN_STATUSES,
    _local_day,
    booked_of,
    open_qty_of,
    order_state,
    percentile,
)

router = APIRouter(prefix="/analytics-feed", tags=["analytics-feed"])

MONTHS_BACK = 6
STATUS_WORDS = {
    "draft": "Draft", "submitted": "Waiting for approval", "approved": "Not released", "released": "In production",
    "partially_released": "Part released", "partially_dispatched": "Part sent", "closed": "Closed", "on_hold": "On hold",
}


def month_key(day: date) -> str:
    return f"{day.year:04d}-{day.month:02d}"


def month_keys(end: date, count: int = MONTHS_BACK) -> list[str]:
    """The ``count`` months up to and including the month of ``end``, oldest first."""
    index = end.year * 12 + end.month - 1
    keys = []
    for back in range(count - 1, -1, -1):
        year, month = divmod(index - back, 12)
        keys.append(f"{year:04d}-{month + 1:02d}")
    return keys


def _new_row(customer_id: str, plant_id: str, months: list[str]) -> dict[str, Any]:
    return {
        "customer_id": customer_id, "plant_id": plant_id,
        "orders_total": 0, "orders_open": 0, "open_value": 0.0, "open_qty": 0.0, "orders_delayed": 0, "late_value": 0.0,
        "booked_orders": 0, "booked_value": 0.0, "booked_qty": 0.0, "dispatched_qty": 0.0, "dispatched_value": 0.0, "dispatches": 0,
        "closed_orders": 0, "otif_measured": 0, "otif_orders": 0, "on_time_orders": 0, "closed_without_due": 0,
        "lead_days_sum": 0.0, "lead_days_count": 0, "lead_days": [],
        "cancelled_orders": 0, "short_closed_orders": 0, "open_without_rate": 0,
        "last_dispatch_day": None, "last_order_day": None, "first_order_day": None,
        "months": {key: {"month": key, "booked_value": 0.0, "booked_qty": 0.0, "dispatched_value": 0.0, "dispatched_qty": 0.0,
                         "closed_orders": 0, "otif_measured": 0, "otif_orders": 0} for key in months},
    }


def _later(a: Optional[date], b: Optional[date]) -> Optional[date]:
    return max(filter(None, (a, b)), default=None)


def _earlier(a: Optional[date], b: Optional[date]) -> Optional[date]:
    return min(filter(None, (a, b)), default=None)


def customer_rows(orders: list[Any], lines_by_order: dict[str, list[Any]], logs_by_line: dict[str, list[Any]], start: date, end: date,
                  today: date) -> list[dict[str, Any]]:
    """One row per (plant, customer). Pure: attribute access only (unit-tested)."""
    months = month_keys(end)
    rows: dict[tuple[str, str], dict[str, Any]] = {}
    for order in orders:
        customer_id = str(order.customer_id)
        plant_id = str(order.plant_id or "").lower()
        row = rows.get((plant_id, customer_id))
        if row is None:
            row = rows[(plant_id, customer_id)] = _new_row(customer_id, plant_id, months)
        lines = lines_by_order.get(str(order.id), [])
        state = order_state(order, lines, logs_by_line, today)
        made = state["order_day"]
        row["orders_total"] += 1
        row["last_order_day"] = _later(row["last_order_day"], made)
        row["first_order_day"] = _earlier(row["first_order_day"], made)
        if state["status"] in OPEN_STATUSES:
            row["orders_open"] += 1
            row["open_value"] += state["open_value"]
            row["open_qty"] += open_qty_of(lines)
            if state["no_rate"]:
                row["open_without_rate"] += 1
            if state["delayed"]:
                row["orders_delayed"] += 1
                row["late_value"] += state["open_value"]
        if made and not state["cancelled"]:
            value, pcs = booked_of(lines)
            if start <= made <= end:
                row["booked_orders"] += 1
                row["booked_value"] += value
                row["booked_qty"] += pcs
            bucket = row["months"].get(month_key(made))
            if bucket is not None:
                bucket["booked_value"] += value
                bucket["booked_qty"] += pcs
        for line in lines:
            rate = float(line.rate_per_pc or 0)
            for log in logs_by_line.get(str(line.id), []):
                day = _local_day(getattr(log, "created_at", None))
                if not day:
                    continue
                qty = float(log.qty or 0)
                row["last_dispatch_day"] = _later(row["last_dispatch_day"], day)
                if start <= day <= end:
                    row["dispatched_qty"] += qty
                    row["dispatched_value"] += qty * rate
                    row["dispatches"] += 1
                bucket = row["months"].get(month_key(day))
                if bucket is not None:
                    bucket["dispatched_qty"] += qty
                    bucket["dispatched_value"] += qty * rate
        closed_day = state["closed_day"] if state["closed"] else None
        measured = bool(state["final_dispatch"] and state["earliest_due"])
        good = bool(state["on_time"] and state["in_full"])
        if closed_day:
            bucket = row["months"].get(month_key(closed_day))
            if bucket is not None:
                bucket["closed_orders"] += 1
                if measured:
                    bucket["otif_measured"] += 1
                    bucket["otif_orders"] += int(good)
        if closed_day and start <= closed_day <= end:
            row["closed_orders"] += 1
            if measured:
                row["otif_measured"] += 1
                row["otif_orders"] += int(good)
                row["on_time_orders"] += int(bool(state["on_time"]))
            else:
                row["closed_without_due"] += 1
            if state["final_dispatch"] and made and state["final_dispatch"] >= made:
                lead = (state["final_dispatch"] - made).days
                row["lead_days_sum"] += lead
                row["lead_days_count"] += 1
                row["lead_days"].append(lead)
        closure_day = _local_day(getattr(order, "closure_at", None))
        if closure_day and start <= closure_day <= end:
            if state["cancelled"]:
                row["cancelled_orders"] += 1
            elif (getattr(order, "closure_kind", None) or "") == SHORT_CLOSED:
                row["short_closed_orders"] += 1
    return [finish_row(row) for row in rows.values()]


def finish_row(row: dict[str, Any]) -> dict[str, Any]:
    for key in ("open_value", "open_qty", "late_value", "booked_value", "booked_qty", "dispatched_qty", "dispatched_value", "lead_days_sum"):
        row[key] = round(row[key], 2)
    row["otif_percent"] = round(row["otif_orders"] * 100.0 / row["otif_measured"], 1) if row["otif_measured"] else None
    row["order_to_dispatch_days"] = round(row["lead_days_sum"] / row["lead_days_count"], 1) if row["lead_days_count"] else None
    row["order_to_dispatch_p90_days"] = percentile(row["lead_days"], 90)
    row["average_rate"] = round(row["dispatched_value"] / row["dispatched_qty"], 2) if row["dispatched_qty"] else None
    for key in ("last_dispatch_day", "last_order_day", "first_order_day"):
        row[key] = row[key].isoformat() if row[key] else None
    months = []
    for bucket in row["months"].values():
        months.append({**{k: (round(v, 2) if isinstance(v, float) else v) for k, v in bucket.items()},
                       "otif_percent": round(bucket["otif_orders"] * 100.0 / bucket["otif_measured"], 1) if bucket["otif_measured"] else None})
    row["months"] = months
    return row


def _colours(line: Any, colours_by_line: dict[str, list[Any]]) -> str:
    names = [str(c.color) for c in colours_by_line.get(str(line.id), []) if getattr(c, "color", None)]
    return " / ".join(dict.fromkeys(names)) or str(getattr(line, "parchment_color", None) or "")


def customer_view(orders: list[Any], lines_by_order: dict[str, list[Any]], logs_by_line: dict[str, list[Any]],
                  colours_by_line: dict[str, list[Any]], start: date, end: date, today: date) -> dict[str, Any]:
    """One customer's page: open lines (late first), dispatches of the period, sizes and closures. Pure."""
    rows = customer_rows(orders, lines_by_order, logs_by_line, start, end, today)
    open_lines: list[dict[str, Any]] = []
    dispatches: list[dict[str, Any]] = []
    sizes: dict[tuple[str, str], dict[str, Any]] = {}
    closures: list[dict[str, Any]] = []
    for order in orders:
        lines = lines_by_order.get(str(order.id), [])
        state = order_state(order, lines, logs_by_line, today)
        for line in lines:
            rate = float(line.rate_per_pc or 0) if line.rate_per_pc is not None else None
            colour = _colours(line, colours_by_line)
            size = str(line.size_label or line.product_code or "Size not set")
            open_qty = max(0.0, float(line.qty or 0) - float(line.fulfilled_qty or 0) - float(line.short_closed_qty or 0) - float(line.hold_qty or 0))
            if state["status"] in OPEN_STATUSES and open_qty > 0.0001:
                due = getattr(line, "due_date", None)
                open_lines.append({
                    "order_id": str(order.id), "order_no": order.order_no, "po_number": getattr(order, "po_number", None), "line_id": str(line.id),
                    "plant_id": str(order.plant_id or "").lower(), "size_label": size, "colour": colour or None, "qty": float(line.qty or 0),
                    "sent_qty": float(line.fulfilled_qty or 0), "open_qty": round(open_qty, 2), "rate_per_pc": rate,
                    "open_value": round(open_qty * (rate or 0), 2) if rate else None, "due_date": due.isoformat() if due else None,
                    "days_late": (today - due).days if due and due < today else 0, "days_to_due": (due - today).days if due and due >= today else None,
                    "status": state["status"], "status_words": STATUS_WORDS.get(state["status"], state["status"].replace("_", " ").capitalize()),
                })
            for log in logs_by_line.get(str(line.id), []):
                day = _local_day(getattr(log, "created_at", None))
                if not day or not (start <= day <= end):
                    continue
                qty = float(log.qty or 0)
                dispatches.append({"date": day.isoformat(), "order_id": str(order.id), "order_no": order.order_no, "ref": getattr(log, "dispatch_line_ref", None),
                                   "size_label": size, "colour": colour or None, "qty": qty, "value": round(qty * (rate or 0), 2) if rate else None,
                                   "due_date": line.due_date.isoformat() if getattr(line, "due_date", None) else None,
                                   "on_time": bool(line.due_date and day <= line.due_date) if getattr(line, "due_date", None) else None})
                bucket = sizes.setdefault((size, colour), {"size_label": size, "colour": colour or None, "dispatched_qty": 0.0, "dispatched_value": 0.0,
                                                           "booked_qty": 0.0})
                bucket["dispatched_qty"] += qty
                bucket["dispatched_value"] += qty * (rate or 0)
            made = state["order_day"]
            if made and start <= made <= end and not state["cancelled"]:
                bucket = sizes.setdefault((size, colour), {"size_label": size, "colour": colour or None, "dispatched_qty": 0.0, "dispatched_value": 0.0,
                                                           "booked_qty": 0.0})
                bucket["booked_qty"] += float(line.qty or 0)
        closure_day = _local_day(getattr(order, "closure_at", None))
        kind = getattr(order, "closure_kind", None)
        if kind and closure_day and start <= closure_day <= end:
            closures.append({"order_id": str(order.id), "order_no": order.order_no, "kind": kind, "date": closure_day.isoformat(),
                             "reason": getattr(order, "closure_reason", None) or getattr(order, "closure_reason_code", None)})
    open_lines.sort(key=lambda row: (-(row["days_late"] or 0), row["due_date"] or "9999-12-31", row["order_no"] or ""))
    dispatches.sort(key=lambda row: (row["date"], row["order_no"] or ""), reverse=True)
    size_rows = sorted(({**row, "dispatched_qty": round(row["dispatched_qty"], 2), "dispatched_value": round(row["dispatched_value"], 2),
                         "booked_qty": round(row["booked_qty"], 2)} for row in sizes.values()),
                       key=lambda row: (-(row["dispatched_qty"] + row["booked_qty"]), row["size_label"]))
    return {"rows": rows, "open_lines": open_lines, "dispatches": dispatches, "sizes": size_rows, "closures": closures}


# ── the routes ─────────────────────────────────────────────────────────────────────────────────────


def _period(date_from: Optional[date], date_to: Optional[date]) -> tuple[date, date, date]:
    today = plant_today()
    end = date_to or today
    start = date_from or (end - timedelta(days=89))
    if start > end:
        start, end = end, start
    if (end - start).days + 1 > MAX_RANGE_DAYS:
        raise HTTPException(status_code=400, detail=f"Choose at most {MAX_RANGE_DAYS} days")
    return start, min(end, today) if end > today else end, today


def _allowed(current_user: dict) -> None:
    roles = set(current_user.get("roles") or [])
    if not (roles & SUPER_ROLES or roles & FEED_ROLES):
        raise HTTPException(status_code=403, detail="Customer figures are for the roles that open the sales and customer reports.")


def _load(db: Session, plant_scope: dict, customer_id: Optional[str] = None, with_colours: bool = False):
    query = apply_plant_scope(db.query(SalesOrder), SalesOrder.plant_id, plant_scope)
    if customer_id:
        query = query.filter(SalesOrder.customer_id == customer_id)
    orders = query.all()
    lines_by_order: dict[str, list[Any]] = defaultdict(list)
    logs_by_line: dict[str, list[Any]] = defaultdict(list)
    colours_by_line: dict[str, list[Any]] = defaultdict(list)
    order_ids = [order.id for order in orders]
    if order_ids:
        lines = db.query(SalesOrderLine).filter(SalesOrderLine.sales_order_id.in_(order_ids)).all()
        for line in lines:
            lines_by_order[str(line.sales_order_id)].append(line)
        line_ids = [line.id for line in lines]
        if line_ids:
            for log in db.query(SalesOrderDispatchLog).filter(SalesOrderDispatchLog.line_id.in_(line_ids)).all():
                logs_by_line[str(log.line_id)].append(log)
            if with_colours:
                for colour in db.query(SalesOrderLineColor).filter(SalesOrderLineColor.sales_order_line_id.in_(line_ids)).all():
                    colours_by_line[str(colour.sales_order_line_id)].append(colour)
    return orders, lines_by_order, logs_by_line, colours_by_line


def _stamp(payload: dict[str, Any], start: date, end: date) -> dict[str, Any]:
    payload["calculated_at"] = datetime.utcnow().isoformat() + "Z"
    payload["period"] = {"start_date": start.isoformat(), "end_date": end.isoformat()}
    payload["months"] = month_keys(end)
    return payload


@router.get("/customers")
def customers_feed(
    date_from: Optional[date] = Query(None),
    date_to: Optional[date] = Query(None),
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(get_current_user),
):
    _allowed(current_user)
    start, end, today = _period(date_from, date_to)
    orders, lines_by_order, logs_by_line, _ = _load(db, plant_scope)
    return _stamp({"rows": customer_rows(orders, lines_by_order, logs_by_line, start, end, today)}, start, end)


@router.get("/customers/{customer_id}")
def customer_feed(
    customer_id: str,
    date_from: Optional[date] = Query(None),
    date_to: Optional[date] = Query(None),
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(get_current_user),
):
    _allowed(current_user)
    try:
        import uuid

        uuid.UUID(str(customer_id))
    except ValueError:
        raise HTTPException(status_code=400, detail="Not a customer id")
    start, end, today = _period(date_from, date_to)
    orders, lines_by_order, logs_by_line, colours_by_line = _load(db, plant_scope, customer_id, with_colours=True)
    return _stamp(customer_view(orders, lines_by_order, logs_by_line, colours_by_line, start, end, today), start, end)
