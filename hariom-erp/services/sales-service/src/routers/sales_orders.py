from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from math import isfinite, isclose
from typing import Any, List, Optional
import logging
import uuid
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import and_, func, literal, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, joinedload

from ..database import get_db
from ..parchment_master import check_master_colour, refuse_placeholder
from ..open_demand import collect_open_demand
from ..due_risk import plant_today
from ..models import (
    SalesOrder,
    SalesOrderLine,
    SalesOrderNumberCounter,
    SalesOrderReleaseLot,
    SalesOrderStatus,
    SalesOrderDispatchLog,
    SalesOrderLineColor,
    SalesOrderPoChange,
    SalesOrderReleaseLotReturn,
)
from ..color_allocation import (
    ColorAllocationError,
    ColorSplit,
    color_key,
    color_summary,
    line_commercials,
    normalize_color_splits,
    plan_color_release,
    released_by_color,
    validate_splits_cover_releases,
)
from ..commercial import (
    ORIGIN_CUSTOMER_PO,
    ORIGIN_INTERNAL,
    ORIGIN_REVIEW,
    SalesCommercialError,
    validate_delivery_schedule_input,
    validate_origin_and_external_po,
    validate_order_lines_delivery_dates,
    validate_persisted_order,
    resolve_parchment_variant,
)
from ..order_closure import (
    hold_reason_text,
    CANCELLED as CLOSURE_CANCELLED,
    CLOSURE_ROLES,
    SHORT_CLOSED as CLOSURE_SHORT_CLOSED,
    cancel_stuck_lots,
    closure_options,
    display_status,
    lines_after_drop,
    shrink_colour_splits,
    trim_schedules,
)
from ..reasons import resolve_reason, token_of
from ..closure_report import closure_report
from ..pending_workspace import (
    build_pending_workspace,
    export_pending_csv,
    load_open_orders,
)
from ..schedule_service import (
    commit_entire_po,
    commit_line_schedules,
    group_move_remainder,
    list_order_schedules,
    load_order_for_schedule,
    mutate_schedule_row,
    preview_entire_po,
    preview_line_schedules,
    serialize_schedule_row,
)
from ..utils.auth import (
    accepted_persisted_plant_ids,
    apply_plant_scope,
    get_current_plant,
    get_current_plant_scope,
    get_current_user,
    require_role,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/sales-orders", tags=["sales-orders"])


class LineColorInput(BaseModel):
    color: str = Field(..., min_length=1, max_length=100)
    color_id: Optional[uuid.UUID] = None
    qty: float = Field(..., ge=0)
    # Rate of this colour (₹/pc). Blank = the line's Rate / Pc applies.
    rate_per_pc: Optional[float] = Field(default=None, ge=0)


class SalesOrderLineInput(BaseModel):
    id: Optional[uuid.UUID] = None
    approved_spec_id: uuid.UUID
    line_no: Optional[int] = None
    product_code: Optional[str] = None
    size_label: Optional[str] = Field(default=None, max_length=160)
    parchment_required: Optional[bool] = None
    parchment_color_id: Optional[uuid.UUID] = None
    parchment_color: Optional[str] = None
    # Optional color breakup (parchment lines). Sum may stay below qty; the rest is "unassigned".
    color_splits: Optional[List[LineColorInput]] = None
    rate_per_pc: Optional[float] = Field(default=None, ge=0)
    qty: float = Field(..., gt=0)
    # Optional everywhere (client 2026-10-28): blank = "No date"; a given date must follow the PO date.
    due_date: Optional[date] = None

    @field_validator("qty")
    @classmethod
    def qty_must_be_finite(cls, value: float) -> float:
        if not isfinite(value):
            raise ValueError("Quantity must be a finite number")
        return value


class DeliveryScheduleInput(BaseModel):
    """Dated quantity row. Validated with the same R05 rule as line delivery dates."""
    line_no: Optional[int] = None
    delivery_date: date
    qty: float = Field(..., gt=0)


class SalesOrderCreate(BaseModel):
    customer_id: uuid.UUID
    origin: Optional[str] = None
    po_number: Optional[str] = None
    po_date: Optional[date] = None
    internal_order_date: Optional[date] = None
    notes: Optional[str] = None
    expiry_date: Optional[date] = None
    lines: List[SalesOrderLineInput] = Field(..., min_length=1)
    delivery_schedules: Optional[List[DeliveryScheduleInput]] = None


class SalesOrderUpdate(BaseModel):
    customer_id: Optional[uuid.UUID] = None
    origin: Optional[str] = None
    po_number: Optional[str] = None
    po_date: Optional[date] = None
    internal_order_date: Optional[date] = None
    notes: Optional[str] = None
    expiry_date: Optional[date] = None
    status: Optional[str] = None
    lines: Optional[List[SalesOrderLineInput]] = None
    delivery_schedules: Optional[List[DeliveryScheduleInput]] = None


class DispatchValidationPayload(BaseModel):
    qty: float = Field(..., gt=0)
    approved_spec_id: Optional[uuid.UUID] = None
    dispatch_line_ref: Optional[str] = Field(default=None, min_length=1, max_length=100)


class RecordDispatchPayload(BaseModel):
    qty: float = Field(..., gt=0)
    dispatch_line_ref: str = Field(..., min_length=1, max_length=100)


class SalesOrderLineReleasePayload(BaseModel):
    release_qty: float = Field(..., gt=0)
    winder_machine_id: uuid.UUID
    product_code: Optional[str] = None
    release_lot_id: Optional[uuid.UUID] = None
    # Required for parchment lines: one release lot (= one job card) is exactly one color.
    parchment_color: Optional[str] = Field(default=None, max_length=100)
    parchment_color_id: Optional[uuid.UUID] = None
    release_remark: Optional[str] = Field(default=None, max_length=240)

    @field_validator("release_qty")
    @classmethod
    def release_qty_must_be_finite(cls, value: float) -> float:
        if not isfinite(value):
            raise ValueError("Release quantity must be a finite number")
        return value


class ReleaseLotJobCardSyncPayload(BaseModel):
    job_card_id: uuid.UUID


class LineColorsPayload(BaseModel):
    color_splits: List[LineColorInput] = Field(default_factory=list)


class ReleaseLotAmendPayload(BaseModel):
    """Planner edit of a queued (not yet scheduled) job card: qty and/or color."""

    job_card_id: uuid.UUID
    release_qty: Optional[float] = Field(default=None, gt=0)
    parchment_color: Optional[str] = Field(default=None, max_length=100)
    parchment_color_id: Optional[uuid.UUID] = None
    release_remark: Optional[str] = Field(default=None, max_length=240)
    reason: Optional[str] = Field(default=None, max_length=500)


class ReleaseLotReturnPayload(BaseModel):
    """Force-close: the unmade balance of a job card goes back to the line as unreleased."""

    job_card_id: uuid.UUID
    returned_qty: float = Field(..., ge=0)
    reason: Optional[str] = Field(default=None, max_length=500)
    # JOB_CARD_CLOSE master reason production already checked (owner decision 4); stored as sent.
    reason_code: Optional[str] = Field(default=None, max_length=40)
    reason_label: Optional[str] = Field(default=None, max_length=200)
    reason_note: Optional[str] = Field(default=None, max_length=1000)


class ReleaseLotReallocatePayload(BaseModel):
    carry_forward_job_card_id: uuid.UUID
    gap_qty: float = Field(..., gt=0, allow_inf_nan=False)
    release_lot_id: Optional[uuid.UUID] = None


def carry_forward_lot_split(original_released_qty: float, gap_qty: float) -> tuple[float, float]:
    """Compute the P1.10 release-lot split (pure, no DB).

    The original lot shrinks to the produced portion; a NEW lot carries the
    gap. Total released qty across both lots is conserved (modulo float
    rounding) and the original never goes negative.

    Returns ``(shrunk_original_qty, new_lot_qty)``.
    """
    gap = float(gap_qty or 0.0)
    shrunk = max(0.0, round(float(original_released_qty or 0.0) - gap, 4))
    return shrunk, gap


class SalesOrderLineShortClosePayload(BaseModel):
    job_card_id: uuid.UUID
    produced_qty: float = Field(..., ge=0, allow_inf_nan=False)
    gap_qty: float = Field(..., gt=0, allow_inf_nan=False)
    reason_code: str
    notes: Optional[str] = None
    # SHORT_CLOSE master label / note production already checked (owner decision 4); stored as sent.
    reason_label: Optional[str] = Field(default=None, max_length=200)
    reason_note: Optional[str] = Field(default=None, max_length=1000)
    # V2 uses an absolute released-allocation target so a committed Sales call
    # can be retried after its response was lost without shortening the SO twice.
    expected_release_qty: Optional[float] = Field(None, gt=0, allow_inf_nan=False)


class SalesOrderReleaseLotResponse(BaseModel):
    id: uuid.UUID
    order_id: uuid.UUID
    line_id: uuid.UUID
    release_lot_id: uuid.UUID
    release_qty: float
    source_release_lot_id: Optional[uuid.UUID] = None
    winder_machine_id: Optional[uuid.UUID]
    product_code: Optional[str]
    status: str
    job_card_id: Optional[uuid.UUID]
    parchment_color: Optional[str] = None
    parchment_color_id: Optional[uuid.UUID] = None
    returned_qty: float = 0.0
    created_by: str
    approved_by: Optional[str]
    created_at: datetime
    # Return-balance only: True when the order is short-closed or cancelled, so the handed-back pcs were dropped
    # instead of going back on the order for release (verification issue #8).
    balance_dropped: Optional[bool] = None


class SalesOrderDeliveryScheduleResponse(BaseModel):
    id: uuid.UUID
    order_id: uuid.UUID
    line_id: uuid.UUID
    plant_id: str
    delivery_date: date
    quantity: float
    status: str
    revision: int
    immutable: bool = False
    created_by: Optional[str] = None
    created_at: Optional[datetime] = None
    allocations: List[dict] = Field(default_factory=list)


class SalesOrderLineResponse(BaseModel):
    id: uuid.UUID
    line_no: int
    approved_spec_id: uuid.UUID
    product_code: Optional[str]
    size_label: Optional[str] = None
    parchment_required: bool = False
    parchment_color_id: Optional[uuid.UUID] = None
    parchment_color: Optional[str]
    rate_per_pc: Optional[float]
    # Colour-wise commercials: each colour at its own rate, undecided qty at the line rate.
    line_value: Optional[float] = None
    effective_rate_per_pc: Optional[float] = None
    qty: float
    due_date: Optional[date] = None
    earliest_delivery_date: Optional[date] = None
    released_qty: float
    fulfilled_qty: float
    remaining_qty: float
    release_remaining_qty: float
    hold_qty: float = 0.0
    short_closed_qty: float = 0.0
    pending_qty: float = 0.0
    release_lots: List[SalesOrderReleaseLotResponse] = Field(default_factory=list)
    color_splits: List[dict] = Field(default_factory=list)
    unassigned_color_qty: float = 0.0
    dispatch_logs: List[dict] = Field(default_factory=list)
    delivery_schedules: List[dict] = Field(default_factory=list)
    remaining_to_schedule_qty: float = 0.0


class SalesOrderResponse(BaseModel):
    id: uuid.UUID
    order_no: str
    plant_id: str
    customer_id: uuid.UUID
    origin: str = ORIGIN_CUSTOMER_PO
    origin_review_required: bool = False
    po_number: Optional[str]
    po_date: Optional[date]
    internal_order_date: Optional[date] = None
    notes: Optional[str]
    status: str
    created_by: str
    approved_by: Optional[str]
    # "Owner" / "Admin" when the person who entered the order approved it (user decision 2026-10-30).
    self_approved_role: Optional[str] = None
    released_by: Optional[str]
    created_at: datetime
    approved_at: Optional[datetime]
    released_at: Optional[datetime]
    schedule_revision: int = 0
    expiry_date: Optional[date] = None
    is_held: bool = False
    hold_reason: Optional[str] = None
    hold_reason_code: Optional[str] = None
    hold_history: list[dict] = []
    held_at: Optional[datetime] = None
    held_by: Optional[str] = None
    closure_kind: Optional[str] = None
    closure_reason_code: Optional[str] = None
    closure_reason: Optional[str] = None
    closure_note: Optional[str] = None
    closure_by: Optional[str] = None
    closure_at: Optional[datetime] = None
    # What the order allows now (cancel / short close), with the reason when not allowed.
    closure_options: dict = Field(default_factory=dict)
    # Internal order still waiting for the customer's PO (client 2026-10-28).
    awaiting_customer_po: bool = False
    # Whether the customer PO number may be changed now: free before release, once after release.
    po_change_options: dict = Field(default_factory=dict)
    po_changes: List[dict] = Field(default_factory=list)
    lines: List[SalesOrderLineResponse]


class ActionResponse(BaseModel):
    message: str
    order_id: uuid.UUID
    status: str


class DispatchValidationResponse(BaseModel):
    order_id: uuid.UUID
    order_status: str
    line_id: uuid.UUID
    qty: float
    remaining_qty: float
    valid: bool


def _timeline_event(
    *,
    event_id: str,
    event_type: str,
    title: str,
    message: str,
    created_at: Optional[datetime],
    actor: Optional[str] = None,
    line_id: Optional[uuid.UUID] = None,
    qty: Optional[float] = None,
    metadata: Optional[dict] = None,
) -> dict:
    return {
        "id": event_id,
        "event_type": event_type,
        "title": title,
        "message": message,
        "created_at": created_at,
        "actor": actor or "system",
        "line_id": str(line_id) if line_id else None,
        "qty": round(float(qty), 2) if qty is not None else None,
        "metadata": metadata or {},
    }


def _serialize_line(line: SalesOrderLine) -> dict:
    from ..schedule_policy import remaining_to_schedule, earliest_pending_delivery

    release_lots = [lot for lot in getattr(line, "release_lots", []) if str(lot.status or "").lower() != "cancelled"]
    released_qty = sum(float(lot.released_qty or 0.0) for lot in release_lots)
    parchment_required = bool(getattr(line, "parchment_required", False))
    parchment_color = getattr(line, "parchment_color", None) if parchment_required else None
    parchment_color_id = getattr(line, "parchment_color_id", None) if parchment_required else None
    schedules = list(getattr(line, "delivery_schedules", []) or [])
    line_splits = _line_splits(line) if parchment_required else []
    colors = color_summary(line.qty, line_splits, released_by_color(release_lots)) if parchment_required else {"color_splits": [], "unassigned_color_qty": 0.0}
    return {
        **colors,
        **line_commercials(line.qty, line.rate_per_pc, line_splits),
        "id": line.id,
        "line_no": int(line.line_no or 1),
        "approved_spec_id": line.approved_spec_id,
        "product_code": line.product_code,
        "size_label": getattr(line, "size_label", None),
        "parchment_required": parchment_required,
        "parchment_color_id": parchment_color_id,
        "parchment_color": parchment_color,
        "rate_per_pc": line.rate_per_pc,
        "qty": line.qty,
        "due_date": line.due_date,
        "earliest_delivery_date": earliest_pending_delivery(line),
        "released_qty": round(released_qty, 2),
        "fulfilled_qty": line.fulfilled_qty,
        "remaining_qty": max(0.0, line.qty - line.fulfilled_qty),
        "release_remaining_qty": max(0.0, line.qty - released_qty),
        "hold_qty": round(float(getattr(line, "hold_qty", 0.0) or 0.0), 2),
        "short_closed_qty": round(float(getattr(line, "short_closed_qty", 0.0) or 0.0), 2),
        "pending_qty": round(max(0.0, float(line.qty or 0.0) - float(line.fulfilled_qty or 0.0) - float(getattr(line, "hold_qty", 0.0) or 0.0)), 2),
        "remaining_to_schedule_qty": remaining_to_schedule(line, schedules),
        "delivery_schedules": [
            serialize_schedule_row(row)
            for row in sorted(schedules, key=lambda item: (item.delivery_date or date.max, str(item.id)))
        ],
        "release_lots": [
            {
                "id": lot.id,
                "order_id": line.sales_order_id,
                "line_id": lot.sales_order_line_id,
                "release_lot_id": lot.id,
                "release_qty": lot.released_qty,
                "source_release_lot_id": getattr(lot, "source_release_lot_id", None),
                "winder_machine_id": lot.winder_machine_id,
                "product_code": lot.product_code,
                "status": lot.status,
                "job_card_id": lot.job_card_id,
                "parchment_color": getattr(lot, "parchment_color", None),
                "parchment_color_id": getattr(lot, "parchment_color_id", None),
                "returned_qty": float(getattr(lot, "returned_qty", 0.0) or 0.0),
                "created_by": lot.released_by or "unknown",
                "approved_by": lot.released_by_identity or lot.released_by,
                "created_at": lot.created_at,
            }
            for lot in sorted(release_lots, key=lambda lot: lot.created_at or datetime.min)
        ],
        "dispatch_logs": [
            {
                "id": str(log.id),
                "dispatch_line_ref": log.dispatch_line_ref,
                "qty": float(log.qty or 0.0),
                "created_at": log.created_at,
            }
            for log in sorted(getattr(line, "dispatch_logs", []), key=lambda log: log.created_at or datetime.min)
        ],
    }


PO_CHANGE_CONFIRMED = "CONFIRMED"
PO_CHANGE_EDITED = "EDITED"


def _order_ever_released(order: SalesOrder) -> bool:
    """Has this order EVER been released to the floor?

    The once-only PO change is for the order's whole life (client 2026-10-28), so a force-closed
    card that made nothing (its lot cancelled, the order back to approved) must not reopen free
    PO editing. ``released_at`` is stamped on the first release and never cleared; any release
    lot, cancelled or not, also counts.
    """
    if getattr(order, "released_at", None) is not None:
        return True
    status = getattr(order.status, "value", order.status)
    if str(status or "").lower() in {"released", "partially_released", "partially_dispatched"}:
        return True
    return any(
        True
        for line in (order.lines or [])
        for _lot in (getattr(line, "release_lots", None) or [])
    )


def awaiting_customer_po(order: SalesOrder) -> bool:
    """An order made without a customer PO number: "Internal order · waiting for customer PO"."""
    origin = str(getattr(order, "origin", None) or ORIGIN_CUSTOMER_PO).upper()
    return origin != ORIGIN_CUSTOMER_PO and not (order.po_number or "").strip()


def po_change_options(order: SalesOrder) -> dict:
    """Customer PO number rules (client 2026-10-28): free before release, ONCE after release, then locked."""
    status = display_status(order)
    if status in {"closed", "cancelled"}:
        return {"allowed": False, "mode": "locked", "reason": "The order is closed, so its customer PO cannot change."}
    # The one change after release is for the order's whole life: once used it stays locked, even
    # if every job card is later cancelled and the order is back to "not released".
    used = next((row for row in (getattr(order, "po_changes", None) or []) if row.after_release), None)
    if used is None and not _order_ever_released(order):
        return {"allowed": True, "mode": "free", "reason": None}
    if used is not None:
        when = used.changed_at.strftime("%d %b %Y").lstrip("0") if used.changed_at else "earlier"
        return {
            "allowed": False,
            "mode": "locked",
            # The login stays out of the sentence (it reaches the user as a 409 too); the page names the person.
            "reason": f"The customer PO was already changed once after release ({when}); it is now locked.",
            "changed_by": used.changed_by,
            "changed_at": used.changed_at.isoformat() if used.changed_at else None,
        }
    return {
        "allowed": True,
        "mode": "once",
        "reason": "Job cards are released: the customer PO can be changed only once from now on, then it locks.",
    }


def _po_change_row(row: SalesOrderPoChange) -> dict:
    return {
        "id": str(row.id),
        "kind": row.kind,
        "old_po_number": row.old_po_number,
        "new_po_number": row.new_po_number,
        "old_po_date": row.old_po_date.isoformat() if row.old_po_date else None,
        "new_po_date": row.new_po_date.isoformat() if row.new_po_date else None,
        "after_release": bool(row.after_release),
        "note": row.note,
        "changed_by": row.changed_by,
        "changed_at": row.changed_at,
    }


def _serialize_order(order: SalesOrder) -> dict:
    origin = str(getattr(order, "origin", None) or ORIGIN_CUSTOMER_PO)
    return {
        "awaiting_customer_po": awaiting_customer_po(order),
        "po_change_options": po_change_options(order),
        "po_changes": [_po_change_row(row) for row in (getattr(order, "po_changes", None) or [])],
        "id": order.id,
        "order_no": order.order_no,
        "customer_id": order.customer_id,
        "origin": origin,
        "origin_review_required": bool(getattr(order, "origin_review_required", False)) or origin == ORIGIN_REVIEW,
        "po_number": order.po_number,
        "po_date": order.po_date,
        "internal_order_date": getattr(order, "internal_order_date", None),
        "notes": order.notes,
        "status": display_status(order),
        "created_by": order.created_by,
        "approved_by": order.approved_by,
        "self_approved_role": getattr(order, "self_approved_role", None),
        "released_by": order.released_by,
        "created_at": order.created_at,
        "approved_at": order.approved_at,
        "released_at": order.released_at,
        "schedule_revision": int(getattr(order, "schedule_revision", 0) or 0),
        "expiry_date": getattr(order, "expiry_date", None),
        "is_held": getattr(order, "held_at", None) is not None,
        "hold_reason": getattr(order, "hold_reason", None),
        "hold_reason_code": getattr(order, "hold_reason_code", None),
        "hold_history": list(getattr(order, "hold_history", None) or []),
        "held_at": getattr(order, "held_at", None),
        "held_by": getattr(order, "held_by", None),
        "closure_kind": getattr(order, "closure_kind", None),
        "closure_reason_code": getattr(order, "closure_reason_code", None),
        "closure_reason": getattr(order, "closure_reason", None),
        "closure_note": getattr(order, "closure_note", None),
        "closure_by": getattr(order, "closure_by", None),
        "closure_at": getattr(order, "closure_at", None),
        "closure_options": closure_options(order),
        "plant_id": str(order.plant_id),
        "lines": [
            _serialize_line(line)
            for line in sorted(order.lines, key=lambda item: (int(item.line_no or 0), str(item.id)))
        ],
    }


ORDER_NO_TIMEZONE = ZoneInfo("Asia/Kolkata")


def order_month_key(moment: Optional[datetime] = None) -> str:
    """``YYMM`` of the plant-local month (orders are numbered per calendar month in IST)."""
    local = moment or datetime.now(ORDER_NO_TIMEZONE)
    if local.tzinfo is None:
        local = local.replace(tzinfo=ZoneInfo("UTC")).astimezone(ORDER_NO_TIMEZONE)
    return local.strftime("%y%m")


def format_order_no(month_key: str, seq: int) -> str:
    """Short reference like job cards: ``SO/26/10/01`` (series restarts monthly, grows past 99)."""
    return f"SO/{month_key[:2]}/{month_key[2:]}/{int(seq):02d}"


def existing_order_seq_max(db: Session, month_key: str) -> int:
    """Highest ``NN`` already persisted for ``SO/YY/MM/NN`` in this month."""
    value = db.execute(
        text(
            "SELECT COALESCE(MAX(CAST(split_part(order_no, '/', 4) AS INTEGER)), 0) "
            "FROM sales_orders "
            "WHERE order_no LIKE :pfx AND split_part(order_no, '/', 4) ~ '^[0-9]+$'"
        ),
        {"pfx": f"SO/{month_key[:2]}/{month_key[2:]}/%"},
    ).scalar()
    return int(value or 0)


def next_counter_seq(current_last_seq: int | None, max_existing: int) -> int:
    """Jump the allocator past both the counter and any pre-counter rows."""
    base = int(current_last_seq or 0)
    return max(base, int(max_existing or 0)) + 1


def _next_order_no(db: Session, plant_id: Optional[str] = None) -> str:
    """Allocate the next sales order reference atomically using plant number-series settings.

    Defaults to ``SO/YY/MM/NN`` restarting every month at 01, while allowing Owner/Admin to
    change prefix, separator, date parts, padding, reset period, or starting sequence.
    """
    from ..number_series import format_series_value, get_or_create_series, ist_today, period_key_for

    today = ist_today()
    pid = str(plant_id or "DEFAULT")
    cfg = get_or_create_series(db, pid, "SALES_ORDER")
    pkey = period_key_for(cfg.reset_period, today)
    counter_key = pkey if not plant_id else f"{pid}:{pkey}"
    month_key = order_month_key()
    max_existing = existing_order_seq_max(db, month_key) if cfg.reset_period == "MONTHLY" and (cfg.prefix or "").upper() == "SO" else 0
    min_floor = max(max_existing, max(int(cfg.next_number or 1) - 1, 0))
    stmt = (
        pg_insert(SalesOrderNumberCounter)
        .values(date_key=counter_key, last_seq=min_floor + 1)
        .on_conflict_do_update(
            index_elements=[SalesOrderNumberCounter.date_key],
            set_={
                "last_seq": func.greatest(SalesOrderNumberCounter.last_seq, literal(min_floor)) + 1
            },
        )
        .returning(SalesOrderNumberCounter.last_seq)
    )
    seq = int(db.execute(stmt).scalar_one())
    candidate = format_series_value(cfg, seq, today)
    while db.query(SalesOrder.id).filter(SalesOrder.order_no == candidate).first():
        seq = int(
            db.execute(
                pg_insert(SalesOrderNumberCounter)
                .values(date_key=counter_key, last_seq=seq + 1)
                .on_conflict_do_update(
                    index_elements=[SalesOrderNumberCounter.date_key],
                    set_={"last_seq": func.greatest(SalesOrderNumberCounter.last_seq, literal(seq)) + 1},
                )
                .returning(SalesOrderNumberCounter.last_seq)
            ).scalar_one()
        )
        candidate = format_series_value(cfg, seq, today)
    return candidate


DEFAULT_EXPIRY_DAYS = 45


def default_expiry_date(po_date: Optional[date], internal_order_date: Optional[date], today: Optional[date] = None) -> date:
    """Commercial validity: PO (or internal order) date + 45 days."""
    base = po_date or internal_order_date or today or date.today()
    return base + timedelta(days=DEFAULT_EXPIRY_DAYS)


def _sync_order_status(order: SalesOrder):
    total_qty = sum(line.qty for line in order.lines)
    fulfilled_qty = sum(line.fulfilled_qty for line in order.lines)

    if total_qty <= 0:
        return

    if fulfilled_qty <= 0:
        return

    if fulfilled_qty < total_qty:
        order.status = SalesOrderStatus.PARTIALLY_DISPATCHED
    else:
        order.status = SalesOrderStatus.CLOSED


def _lot_payload(lot: SalesOrderReleaseLot, order_id) -> dict:
    return {
        "id": lot.id,
        "order_id": order_id,
        "line_id": lot.sales_order_line_id,
        "release_lot_id": lot.id,
        "release_qty": lot.released_qty,
        "source_release_lot_id": getattr(lot, "source_release_lot_id", None),
        "winder_machine_id": lot.winder_machine_id,
        "product_code": lot.product_code,
        "status": lot.status,
        "job_card_id": lot.job_card_id,
        "parchment_color": getattr(lot, "parchment_color", None),
        "parchment_color_id": getattr(lot, "parchment_color_id", None),
        "release_remark": getattr(lot, "release_remark", None),
        "returned_qty": float(getattr(lot, "returned_qty", 0.0) or 0.0),
        "created_by": lot.released_by or "unknown",
        "approved_by": lot.released_by_identity or lot.released_by,
        "created_at": lot.created_at,
    }


def _resolve_release_color(
    line: SalesOrderLine,
    color: Optional[str],
    color_id: Optional[uuid.UUID],
    release_qty: float,
    *,
    exclude_lot_id: Optional[uuid.UUID] = None,
) -> tuple[Optional[str], Optional[uuid.UUID]]:
    """One release lot = one color. Validates the color balance and tops it up from unassigned.

    Parchment is compulsory at release (client 2026-10-28, "there is no none"): a line ordered
    without parchment, or with its colour still undecided, must get a colour here. A plain line
    becomes a parchment line with that colour; a release without a colour is refused.
    """
    name = (color or "").strip()
    if not bool(getattr(line, "parchment_required", False)):
        if not name and color_id is None:
            raise HTTPException(
                status_code=400,
                detail=f"Line {int(line.line_no or 0)}: choose the parchment colour for this release — every job card needs a parchment colour",
            )
        line.parchment_required = True
    splits = _line_splits(line)
    if not name and color_id is not None:
        name = next((split.color for split in splits if split.color_id == color_id), "")
    if not name and color_id is not None:
        # Only the master colour id was sent: take the master's name for it.
        name, color_id = check_master_colour("", color_id, line_no=int(line.line_no or 0) or None)
    if not name and len(splits) == 1 and splits[0].qty + 1e-6 >= float(line.qty or 0.0):
        # Whole line is one color: releasing it needs no extra choice.
        name, color_id = splits[0].color, splits[0].color_id
    if not name:
        raise HTTPException(
            status_code=400,
            detail=f"Line {int(line.line_no or 0)}: choose the parchment colour for this release — one job card is one colour",
        )
    # "There is no none": a placeholder word is never a colour, and a colour that is not on the
    # order yet must be an active parchment master colour (the dialog only offers those).
    line_no = int(line.line_no or 0) or None
    refuse_placeholder(name, line_no)
    on_line = next(
        (
            split
            for split in splits
            if split.key == color_key(color_id, name)
            or (color_id is None and (split.color or "").strip().lower() == name.lower())
        ),
        None,
    )
    if on_line is None:
        name, color_id = check_master_colour(name, color_id, line_no=line_no)
        # The same master colour may already be on the line under its id: release from that split.
        same = next((split for split in splits if color_id is not None and split.color_id == color_id), None)
        if same is not None:
            name = same.color
    elif color_id is None and on_line.color_id is not None:
        name, color_id = on_line.color, on_line.color_id
    lots = [lot for lot in (line.release_lots or []) if exclude_lot_id is None or lot.id != exclude_lot_id]
    try:
        extra = plan_color_release(
            line_qty=float(line.qty or 0.0),
            splits=splits,
            released=released_by_color(lots),
            color=name,
            color_id=color_id,
            release_qty=float(release_qty),
            line_no=int(line.line_no or 0) or None,
        )
    except ColorAllocationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if extra > 0:
        key = color_key(color_id, name)
        grown = [
            ColorSplit(color=split.color, qty=split.qty + (extra if split.key == key else 0.0), color_id=split.color_id)
            for split in splits
        ]
        if not any(split.key == key for split in splits):
            grown.append(ColorSplit(color=name, qty=extra, color_id=color_id))
        _write_line_splits(line, grown)
    return name, color_id


def _released_qty(line: SalesOrderLine) -> float:
    return sum(
        float(lot.released_qty or 0.0)
        for lot in getattr(line, "release_lots", [])
        if str(lot.status or "").lower() != "cancelled"
    )


def _sync_release_status(order: SalesOrder):
    total_qty = sum(float(line.qty or 0.0) for line in order.lines)
    released_qty = sum(_released_qty(line) for line in order.lines)
    if total_qty <= 0 or released_qty <= 0:
        return
    # A later partial release must not erase real dispatch progress already recorded on the order.
    if order.status == SalesOrderStatus.PARTIALLY_DISPATCHED:
        return
    if released_qty < total_qty:
        order.status = SalesOrderStatus.PARTIALLY_RELEASED
    elif order.status not in [SalesOrderStatus.PARTIALLY_DISPATCHED, SalesOrderStatus.CLOSED]:
        order.status = SalesOrderStatus.RELEASED


def _http_commercial(exc: SalesCommercialError) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


def _apply_line_fields(target: SalesOrderLine, incoming: SalesOrderLineInput, index: int) -> None:
    required, color_id, color = resolve_parchment_variant(
        parchment_required=incoming.parchment_required,
        parchment_color=incoming.parchment_color,
        parchment_color_id=incoming.parchment_color_id,
        line_no=incoming.line_no or index,
    )
    target.line_no = incoming.line_no or index
    target.approved_spec_id = incoming.approved_spec_id
    target.product_code = (incoming.product_code or "").strip() or None
    target.size_label = (incoming.size_label or "").strip() or None
    target.parchment_required = required
    target.parchment_color_id = color_id
    target.parchment_color = color
    target.rate_per_pc = incoming.rate_per_pc
    target.qty = incoming.qty
    target.due_date = incoming.due_date
    _apply_color_splits(target, incoming, index)


def _line_splits(line: SalesOrderLine) -> list[ColorSplit]:
    return [
        ColorSplit(color=row.color, qty=float(row.qty or 0.0), color_id=row.color_id, rate_per_pc=getattr(row, "rate_per_pc", None))
        for row in (getattr(line, "color_splits", None) or [])
    ]


def _write_line_splits(line: SalesOrderLine, splits: list[ColorSplit]) -> None:
    existing = {color_key(row.color_id, row.color): row for row in list(line.color_splits or [])}
    wanted = {split.key: split for split in splits}
    for key, row in existing.items():
        if key not in wanted:
            line.color_splits.remove(row)
    known_names = {(row.color or "").strip().lower() for row in existing.values()}
    for key, split in wanted.items():
        row = existing.get(key)
        if row is None:
            # A colour new on this line must be a real parchment master colour (never "none").
            if (split.color or "").strip().lower() in known_names:
                refuse_placeholder(split.color, int(line.line_no or 0) or None)
            else:
                check_master_colour(split.color, split.color_id, line_no=int(line.line_no or 0) or None)
            line.color_splits.append(SalesOrderLineColor(color=split.color, color_id=split.color_id, qty=round(split.qty, 4), rate_per_pc=split.rate_per_pc))
        else:
            row.qty = round(split.qty, 4)
            row.color = split.color
            row.rate_per_pc = split.rate_per_pc
    # Line-level color stays meaningful for older screens: the single color, or none when mixed.
    if len(splits) == 1:
        line.parchment_color, line.parchment_color_id = splits[0].color, splits[0].color_id
    elif len(splits) > 1:
        line.parchment_color, line.parchment_color_id = "Multiple colors", None
    else:
        line.parchment_color, line.parchment_color_id = None, None


def _apply_color_splits(target: SalesOrderLine, incoming: SalesOrderLineInput, index: int) -> None:
    line_no = incoming.line_no or index
    if not target.parchment_required:
        if released_by_color(getattr(target, "release_lots", []) or []).keys() - {color_key(None, None)}:
            raise HTTPException(status_code=400, detail=f"Line {line_no}: colored quantity is already released; parchment cannot be removed")
        for row in list(target.color_splits or []):
            target.color_splits.remove(row)
        return
    try:
        if incoming.color_splits is not None:
            splits = normalize_color_splits(incoming.color_splits, line_qty=incoming.qty, line_no=line_no)
        elif target.parchment_color and not list(target.color_splits or []):
            # Legacy single-color payload: the whole line is that color.
            splits = [ColorSplit(color=target.parchment_color, qty=float(incoming.qty), color_id=target.parchment_color_id)]
        else:
            splits = normalize_color_splits(
                [{"color": row.color, "color_id": row.color_id, "qty": row.qty, "rate_per_pc": getattr(row, "rate_per_pc", None)} for row in (target.color_splits or [])],
                line_qty=incoming.qty,
                line_no=line_no,
            )
        validate_splits_cover_releases(splits, released_by_color(getattr(target, "release_lots", []) or []), line_no=line_no)
    except ColorAllocationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _write_line_splits(target, splits)


def _upsert_order_lines(order: SalesOrder, lines: List[SalesOrderLineInput]) -> None:
    existing = {str(line.id): line for line in list(order.lines)}
    kept: set[str] = set()
    for index, incoming in enumerate(lines, start=1):
        target = None
        if incoming.id is not None and str(incoming.id) in existing:
            target = existing[str(incoming.id)]
            kept.add(str(incoming.id))
        if target is None:
            target = SalesOrderLine(fulfilled_qty=0.0)
            order.lines.append(target)
        _apply_line_fields(target, incoming, index)
    for line_id, line in existing.items():
        if line_id in kept:
            continue
        if _released_qty(line) > 0 or float(line.fulfilled_qty or 0.0) > 0:
            raise HTTPException(
                status_code=400,
                detail=f"Cannot remove line {int(line.line_no or 0)} after release or dispatch",
            )
        order.lines.remove(line)


def _validate_commercial_payload(
    *,
    origin: Optional[str],
    customer_id,
    po_number: Optional[str],
    po_date,
    internal_order_date,
    lines: List[SalesOrderLineInput],
    delivery_schedules: Optional[List[DeliveryScheduleInput]] = None,
):
    try:
        resolved_origin, resolved_po_number, resolved_po_date, resolved_internal_date = validate_origin_and_external_po(
            origin=origin or ORIGIN_CUSTOMER_PO,
            customer_id=customer_id,
            po_number=po_number,
            po_date=po_date,
            internal_order_date=internal_order_date,
        )
        validate_order_lines_delivery_dates(
            origin=resolved_origin,
            customer_po_date=resolved_po_date,
            lines=lines,
        )
        validate_delivery_schedule_input(
            origin=resolved_origin,
            customer_po_date=resolved_po_date,
            schedule_rows=[
                {"line_no": row.line_no, "delivery_date": row.delivery_date, "qty": row.qty}
                for row in (delivery_schedules or [])
            ],
        )
        for index, line in enumerate(lines, start=1):
            resolve_parchment_variant(
                parchment_required=line.parchment_required,
                parchment_color=line.parchment_color,
                parchment_color_id=line.parchment_color_id,
                line_no=line.line_no or index,
            )
    except SalesCommercialError as exc:
        raise _http_commercial(exc) from exc
    return resolved_origin, resolved_po_number, resolved_po_date, resolved_internal_date


@router.post("", response_model=SalesOrderResponse)
def create_sales_order(
    payload: SalesOrderCreate,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin", "Sales"])),
):
    if not payload.lines:
        raise HTTPException(status_code=400, detail="At least one line is required")

    origin, po_number, po_date, internal_order_date = _validate_commercial_payload(
        origin=payload.origin,
        customer_id=payload.customer_id,
        po_number=payload.po_number,
        po_date=payload.po_date,
        internal_order_date=payload.internal_order_date,
        lines=payload.lines,
        delivery_schedules=payload.delivery_schedules,
    )

    order = SalesOrder(
        order_no=_next_order_no(db, plant_id=str(plant_id)),
        customer_id=payload.customer_id,
        origin=origin,
        origin_review_required=origin == ORIGIN_REVIEW,
        po_number=po_number,
        po_date=po_date,
        internal_order_date=internal_order_date,
        notes=payload.notes,
        plant_id=plant_id,
        status=SalesOrderStatus.DRAFT,
        created_by=current_user.get("sub", "unknown"),
        expiry_date=payload.expiry_date or default_expiry_date(po_date, internal_order_date),
    )
    db.add(order)
    db.flush()

    for index, line in enumerate(payload.lines, start=1):
        target = SalesOrderLine(
            sales_order_id=order.id,
            fulfilled_qty=0.0,
        )
        _apply_line_fields(target, line, index)
        db.add(target)

    db.commit()
    db.refresh(order)
    order = (
        db.query(SalesOrder)
        .options(joinedload(SalesOrder.lines).joinedload(SalesOrderLine.release_lots))
        .filter(SalesOrder.id == order.id)
        .first()
    )
    try:
        from ..utils.audit_client import emit_audit_event
        emit_audit_event(
            token=current_user.get("token", ""),
            event_type="sales_order_created",
            entity_type="sales_order",
            entity_id=str(order.id),
            plant_id=str(plant_id),
            actor_role="Sales",
            actor_email=current_user.get("sub"),
            summary=f"Sales order {order.order_no} created with {len(payload.lines)} line(s)",
            payload={"order_no": order.order_no, "customer_id": str(payload.customer_id), "line_count": len(payload.lines)},
        )
    except Exception:
        pass
    return _serialize_order(order)


class SalesOrderBulkImport(BaseModel):
    orders: List[SalesOrderCreate] = Field(..., min_length=1)


@router.post("/import", response_model=List[SalesOrderResponse])
def bulk_import_sales_orders(
    payload: SalesOrderBulkImport,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin", "Sales"])),
):
    """Bulk create uses the same commercial contract as single-order create (R05/R08/R10)."""
    if not payload.orders:
        raise HTTPException(status_code=400, detail="At least one sales order is required")
    for index, row in enumerate(payload.orders, start=1):
        try:
            _validate_commercial_payload(
                origin=row.origin,
                customer_id=row.customer_id,
                po_number=row.po_number,
                po_date=row.po_date,
                internal_order_date=row.internal_order_date,
                lines=row.lines,
                delivery_schedules=row.delivery_schedules,
            )
        except HTTPException as exc:
            detail = exc.detail
            raise HTTPException(status_code=400, detail=f"Import row {index}: {detail}") from exc
    return [create_sales_order(row, db, plant_id, current_user) for row in payload.orders]


@router.get("", response_model=List[SalesOrderResponse])
def list_sales_orders(
    status: Optional[str] = Query(None),
    status_group: Optional[str] = Query(None),
    customer_id: Optional[uuid.UUID] = Query(None),
    search: Optional[str] = Query(None, min_length=1, max_length=120),
    origin: Optional[str] = Query(None, description="CUSTOMER_PO | INTERNAL"),
    due: Optional[str] = Query(None, description="overdue | priority (next 3 plant days) | week (due within 7 days) — open lines only"),
    search_customer_ids: Optional[str] = Query(None, description="Comma-separated customer ids whose name/code matched the search text (OR-ed into the search)"),
    unreleased: bool = Query(False, description="Only orders with quantity not yet released"),
    held: bool = Query(False),
    expired: bool = Query(False),
    date_from: Optional[date] = Query(None, description="PO / internal order date from"),
    date_to: Optional[date] = Query(None),
    sort: Optional[str] = Query(None, description="newest | oldest | due | po_date"),
    reason_code: Optional[str] = Query(None, max_length=40, description="Cancel / short close or customer hold reason code"),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(get_current_user),
):
    query = apply_plant_scope(
        db.query(SalesOrder).options(
            joinedload(SalesOrder.lines).joinedload(SalesOrderLine.release_lots),
            joinedload(SalesOrder.lines).joinedload(SalesOrderLine.dispatch_logs),
            joinedload(SalesOrder.lines).joinedload(SalesOrderLine.delivery_schedules),
        ),
        SalesOrder.plant_id,
        plant_scope,
    )
    if status and status.strip().lower() == "cancelled":
        query = query.filter(SalesOrder.closure_kind == CLOSURE_CANCELLED)
    elif status and "," in status:
        # One status tab can cover several statuses (e.g. In production = released + partially released).
        try:
            wanted = [SalesOrderStatus(part.strip()) for part in status.split(",") if part.strip()]
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid status")
        query = query.filter(SalesOrder.status.in_(wanted))
        if SalesOrderStatus.CLOSED in wanted:
            query = query.filter(or_(SalesOrder.closure_kind.is_(None), SalesOrder.closure_kind != CLOSURE_CANCELLED))
    elif status:
        try:
            status_enum = SalesOrderStatus(status)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid status")
        query = query.filter(SalesOrder.status == status_enum)
        if status_enum == SalesOrderStatus.CLOSED:
            # Closed = finished (dispatched, short-closed or on hold); cancelled orders have their own filter.
            query = query.filter(or_(SalesOrder.closure_kind.is_(None), SalesOrder.closure_kind != CLOSURE_CANCELLED))
    elif status_group:
        normalized_group = status_group.strip().lower()
        if normalized_group != "open":
            raise HTTPException(status_code=400, detail="Invalid status_group")
        query = query.filter(SalesOrder.status != SalesOrderStatus.CLOSED)
    if customer_id:
        query = query.filter(SalesOrder.customer_id == customer_id)
    if reason_code and reason_code.strip():
        # Register filter by reason (1 Nov 2026): the order was cancelled / short-closed or is held for it.
        wanted_code = reason_code.strip().upper()
        query = query.filter(or_(SalesOrder.closure_reason_code == wanted_code, SalesOrder.hold_reason_code == wanted_code))
    if search:
        needle = f"%{search.strip()}%"
        clauses = [
            SalesOrder.order_no.ilike(needle),
            SalesOrder.po_number.ilike(needle),
            SalesOrder.origin.ilike(needle),
            SalesOrder.notes.ilike(needle),
            SalesOrder.lines.any(SalesOrderLine.product_code.ilike(needle)),
            SalesOrder.lines.any(SalesOrderLine.parchment_color.ilike(needle)),
            SalesOrder.lines.any(SalesOrderLine.size_label.ilike(needle)),
            SalesOrder.lines.any(SalesOrderLine.color_splits.any(SalesOrderLineColor.color.ilike(needle))),
        ]
        try:
            clauses.append(SalesOrder.customer_id == uuid.UUID(search.strip()))
        except ValueError:
            pass
        # Customer name / code live in master data, so the screen sends the ids that matched the text.
        matched_customers = []
        for raw in str(search_customer_ids or "").split(","):
            try:
                matched_customers.append(uuid.UUID(raw.strip()))
            except ValueError:
                continue
        if matched_customers:
            clauses.append(SalesOrder.customer_id.in_(matched_customers))
        query = query.filter(or_(*clauses))

    today = plant_today()
    open_line = SalesOrderLine.fulfilled_qty + SalesOrderLine.hold_qty < SalesOrderLine.qty
    if origin:
        query = query.filter(SalesOrder.origin == origin.strip().upper())
    if due == "overdue":
        query = query.filter(SalesOrder.status != SalesOrderStatus.CLOSED, SalesOrder.lines.any(and_(open_line, SalesOrderLine.due_date < today)))
    elif due == "week":
        query = query.filter(SalesOrder.status != SalesOrderStatus.CLOSED, SalesOrder.lines.any(and_(open_line, SalesOrderLine.due_date >= today, SalesOrderLine.due_date <= today + timedelta(days=7))))
    elif due == "priority":
        # Same window as the pending workspace's "priority": today and the next two plant days.
        query = query.filter(SalesOrder.status != SalesOrderStatus.CLOSED, SalesOrder.lines.any(and_(open_line, SalesOrderLine.due_date >= today, SalesOrderLine.due_date <= today + timedelta(days=2))))
    if unreleased:
        released_subq = (
            select(func.coalesce(func.sum(SalesOrderReleaseLot.released_qty), 0.0))
            .where(
                SalesOrderReleaseLot.sales_order_line_id == SalesOrderLine.id,
                func.lower(func.coalesce(SalesOrderReleaseLot.status, "")) != "cancelled",
            )
            .correlate(SalesOrderLine)
            .scalar_subquery()
        )
        query = query.filter(SalesOrder.status != SalesOrderStatus.CLOSED, SalesOrder.lines.any(SalesOrderLine.qty - SalesOrderLine.hold_qty > released_subq + 0.001))
    if held:
        query = query.filter(SalesOrder.held_at.isnot(None))
    if expired:
        query = query.filter(SalesOrder.expiry_date < today, SalesOrder.status != SalesOrderStatus.CLOSED)
    order_date = func.coalesce(SalesOrder.po_date, SalesOrder.internal_order_date)
    if date_from:
        query = query.filter(order_date >= date_from)
    if date_to:
        query = query.filter(order_date <= date_to)
    sort_key = (sort or "newest").lower()
    if sort_key == "oldest":
        ordering = [SalesOrder.created_at.asc()]
    elif sort_key == "po_date":
        ordering = [order_date.desc().nullslast(), SalesOrder.created_at.desc()]
    elif sort_key == "due":
        earliest_due = (
            select(func.min(SalesOrderLine.due_date))
            .where(SalesOrderLine.sales_order_id == SalesOrder.id, open_line)
            .correlate(SalesOrder)
            .scalar_subquery()
        )
        ordering = [earliest_due.asc().nullslast(), SalesOrder.created_at.desc()]
    else:
        ordering = [SalesOrder.created_at.desc()]
    orders = query.order_by(*ordering).offset(offset).limit(limit).all()
    return [_serialize_order(order) for order in orders]


class SalesOrderAggregatesResponse(BaseModel):
    cancelled_order_count: int = 0
    draft_count: int
    ready_count: int
    approved_count: int
    planner_synced_count: int
    open_order_count: int
    total_order_count: int
    open_qty: float
    remaining_qty: float
    booked_value: float = 0.0
    open_order_book_value: float = 0.0
    released_open_value: float = 0.0
    dispatched_value: float = 0.0
    open_value_by_customer: List[dict] = Field(default_factory=list)
    expired_open_count: int = 0
    expiring_7d_count: int = 0
    held_order_count: int = 0
    hold_qty: float = 0.0
    # One count per status tab of the Orders list (client 2026-10-27): draft, submitted, approved,
    # released, partially_released, partially_dispatched, closed (not cancelled), cancelled, held, all.
    status_counts: dict = Field(default_factory=dict)


class DeliveryScheduleRowInput(BaseModel):
    model_config = {"allow_inf_nan": False}
    id: Optional[uuid.UUID] = None
    line_id: uuid.UUID
    delivery_date: date
    quantity: float = Field(..., gt=0)
    status: Optional[str] = "committed"


class DeliverySchedulePreviewPayload(BaseModel):
    rows: List[DeliveryScheduleRowInput] = Field(..., min_length=1)


class DeliveryScheduleCommitPayload(BaseModel):
    expected_revision: int = 0
    rows: List[DeliveryScheduleRowInput] = Field(..., min_length=1)
    allocations: Optional[List[dict]] = None


class ScheduleEntirePoLineSplit(BaseModel):
    model_config = {"allow_inf_nan": False}
    delivery_date: date
    quantity: float = Field(..., gt=0)
    status: Optional[str] = "committed"


class ScheduleEntirePoPayload(BaseModel):
    expected_revision: int = 0
    default_date: Optional[date] = None
    line_splits: Optional[dict[str, List[ScheduleEntirePoLineSplit]]] = None


class DeliverySchedulePatchPayload(BaseModel):
    model_config = {"allow_inf_nan": False}
    quantity: Optional[float] = Field(default=None, gt=0)
    delivery_date: Optional[date] = None
    status: Optional[str] = None


class GroupMoveRemainderPayload(BaseModel):
    day_delta: int = Field(ge=-366, le=366)
    expected_revision: int = 0
    preview_only: bool = False


class BulkReleaseLinePayload(BaseModel):
    line_id: uuid.UUID
    release_qty: float = Field(..., gt=0)
    winder_machine_id: uuid.UUID
    product_code: Optional[str] = None
    release_lot_id: Optional[uuid.UUID] = None
    parchment_color: Optional[str] = Field(default=None, max_length=100)
    parchment_color_id: Optional[uuid.UUID] = None
    release_remark: Optional[str] = Field(default=None, max_length=240)


@router.get("/reports/closures-by-reason")
def closures_by_reason_report(
    date_from: Optional[date] = Query(None, description="Closed on or after"),
    date_to: Optional[date] = Query(None, description="Closed on or before"),
    customer_id: Optional[uuid.UUID] = Query(None),
    kind: Optional[str] = Query(None, description="CANCELLED | SHORT_CLOSED"),
    reason_code: Optional[str] = Query(None, max_length=40),
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(get_current_user),
):
    """Cancelled / short-closed orders by reason, customer and month: order count, pcs and value lost."""
    query = apply_plant_scope(
        db.query(SalesOrder).options(joinedload(SalesOrder.lines)).filter(SalesOrder.closure_kind.in_([CLOSURE_CANCELLED, CLOSURE_SHORT_CLOSED])),
        SalesOrder.plant_id,
        plant_scope,
    )
    if date_from:
        query = query.filter(SalesOrder.closure_at >= datetime.combine(date_from, datetime.min.time()))
    if date_to:
        query = query.filter(SalesOrder.closure_at < datetime.combine(date_to + timedelta(days=1), datetime.min.time()))
    if customer_id:
        query = query.filter(SalesOrder.customer_id == customer_id)
    if kind and kind.strip().upper() in (CLOSURE_CANCELLED, CLOSURE_SHORT_CLOSED):
        query = query.filter(SalesOrder.closure_kind == kind.strip().upper())
    if reason_code and reason_code.strip():
        query = query.filter(SalesOrder.closure_reason_code == reason_code.strip().upper())
    return closure_report(query.all())


@router.get("/aggregates", response_model=SalesOrderAggregatesResponse)
def get_sales_order_aggregates(
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(get_current_user),
):
    del current_user
    base = apply_plant_scope(db.query(SalesOrder), SalesOrder.plant_id, plant_scope)
    total_order_count = int(base.count() or 0)
    draft_count = int(base.filter(SalesOrder.status.in_([SalesOrderStatus.DRAFT, SalesOrderStatus.SUBMITTED])).count() or 0)
    ready_statuses = [
        SalesOrderStatus.APPROVED,
        SalesOrderStatus.RELEASED,
        SalesOrderStatus.PARTIALLY_RELEASED,
        SalesOrderStatus.PARTIALLY_DISPATCHED,
    ]
    ready_count = int(base.filter(SalesOrder.status.in_(ready_statuses)).count() or 0)
    approved_count = int(base.filter(SalesOrder.status == SalesOrderStatus.APPROVED).count() or 0)
    open_order_count = int(base.filter(SalesOrder.status != SalesOrderStatus.CLOSED).count() or 0)

    open_qty_query = apply_plant_scope(
        db.query(func.coalesce(func.sum(SalesOrderLine.qty - SalesOrderLine.fulfilled_qty), 0.0)).join(
            SalesOrder, SalesOrder.id == SalesOrderLine.sales_order_id
        ).filter(SalesOrder.status != SalesOrderStatus.CLOSED),
        SalesOrder.plant_id,
        plant_scope,
    )
    open_qty = float(open_qty_query.scalar() or 0.0)

    synced_query = apply_plant_scope(
        db.query(func.count(func.distinct(SalesOrderReleaseLot.sales_order_id)))
        .join(SalesOrder, SalesOrder.id == SalesOrderReleaseLot.sales_order_id)
        .filter(SalesOrderReleaseLot.job_card_id.isnot(None))
        .filter(func.lower(func.coalesce(SalesOrderReleaseLot.status, "")) != "cancelled"),
        SalesOrder.plant_id,
        plant_scope,
    )
    planner_synced_count = int(synced_query.scalar() or 0)

    not_cancelled = or_(SalesOrder.closure_kind.is_(None), SalesOrder.closure_kind != CLOSURE_CANCELLED)
    cancelled_order_count = int(base.filter(SalesOrder.closure_kind == CLOSURE_CANCELLED).count() or 0)
    booked_value = float(
        apply_plant_scope(
            db.query(func.coalesce(func.sum(SalesOrderLine.qty * func.coalesce(SalesOrderLine.rate_per_pc, 0.0)), 0.0)).join(
                SalesOrder, SalesOrder.id == SalesOrderLine.sales_order_id
            ).filter(not_cancelled),
            SalesOrder.plant_id,
            plant_scope,
        ).scalar()
        or 0.0
    )
    open_order_book_value = float(
        apply_plant_scope(
            db.query(
                func.coalesce(
                    func.sum((SalesOrderLine.qty - SalesOrderLine.fulfilled_qty) * func.coalesce(SalesOrderLine.rate_per_pc, 0.0)),
                    0.0,
                )
            )
            .join(SalesOrder, SalesOrder.id == SalesOrderLine.sales_order_id)
            .filter(SalesOrder.status != SalesOrderStatus.CLOSED),
            SalesOrder.plant_id,
            plant_scope,
        ).scalar()
        or 0.0
    )
    dispatched_value = float(
        apply_plant_scope(
            db.query(func.coalesce(func.sum(SalesOrderLine.fulfilled_qty * func.coalesce(SalesOrderLine.rate_per_pc, 0.0)), 0.0)).join(
                SalesOrder, SalesOrder.id == SalesOrderLine.sales_order_id
            ),
            SalesOrder.plant_id,
            plant_scope,
        ).scalar()
        or 0.0
    )
    released_rows = apply_plant_scope(
        db.query(
            SalesOrderLine.id,
            SalesOrderLine.fulfilled_qty,
            SalesOrderLine.rate_per_pc,
            SalesOrderReleaseLot.released_qty,
            SalesOrderReleaseLot.status,
        )
        .join(SalesOrder, SalesOrder.id == SalesOrderLine.sales_order_id)
        .outerjoin(SalesOrderReleaseLot, SalesOrderReleaseLot.sales_order_line_id == SalesOrderLine.id)
        .filter(SalesOrder.status != SalesOrderStatus.CLOSED),
        SalesOrder.plant_id,
        plant_scope,
    ).all()
    released_by_line: dict[str, dict[str, float]] = {}
    for row in released_rows:
        bucket = released_by_line.setdefault(
            str(row.id),
            {"fulfilled": float(row.fulfilled_qty or 0.0), "rate": float(row.rate_per_pc or 0.0), "released": 0.0},
        )
        if str(row.status or "").lower() != "cancelled":
            bucket["released"] += float(row.released_qty or 0.0)
    released_open_value = sum(
        max(0.0, bucket["released"] - bucket["fulfilled"]) * bucket["rate"] for bucket in released_by_line.values()
    )

    customer_open_value = func.coalesce(
        func.sum((SalesOrderLine.qty - SalesOrderLine.fulfilled_qty) * func.coalesce(SalesOrderLine.rate_per_pc, 0.0)),
        0.0,
    ).label("open_value")
    customer_value_query = (
        apply_plant_scope(
            db.query(
                SalesOrder.customer_id,
                customer_open_value,
            )
            .join(SalesOrderLine, SalesOrderLine.sales_order_id == SalesOrder.id)
            .filter(SalesOrder.status != SalesOrderStatus.CLOSED)
            .group_by(SalesOrder.customer_id),
            SalesOrder.plant_id,
            plant_scope,
        )
        .order_by(customer_open_value.desc())
        .limit(5)
    )
    open_value_by_customer = [
        {"customer_id": str(row.customer_id), "open_value": round(float(row.open_value or 0.0), 2)}
        for row in customer_value_query.all()
        if float(row.open_value or 0.0) > 0
    ]

    today = plant_today()
    open_orders = base.filter(SalesOrder.status != SalesOrderStatus.CLOSED)
    expired_open_count = int(open_orders.filter(SalesOrder.expiry_date < today).count() or 0)
    expiring_7d_count = int(
        open_orders.filter(SalesOrder.expiry_date >= today, SalesOrder.expiry_date <= today + timedelta(days=7)).count() or 0
    )
    held_order_count = int(base.filter(SalesOrder.held_at.isnot(None)).count() or 0)
    hold_qty_query = apply_plant_scope(
        db.query(func.coalesce(func.sum(SalesOrderLine.hold_qty), 0.0)).join(
            SalesOrder, SalesOrder.id == SalesOrderLine.sales_order_id
        ).filter(SalesOrder.held_at.isnot(None)),
        SalesOrder.plant_id,
        plant_scope,
    )
    hold_qty = float(hold_qty_query.scalar() or 0.0)
    status_counts = {
        row[0].value if hasattr(row[0], "value") else str(row[0]): int(row[1] or 0)
        for row in base.with_entities(SalesOrder.status, func.count(SalesOrder.id)).filter(SalesOrder.status != SalesOrderStatus.CLOSED).group_by(SalesOrder.status).all()
    }
    status_counts["closed"] = int(base.filter(SalesOrder.status == SalesOrderStatus.CLOSED, not_cancelled).count() or 0)
    status_counts["cancelled"] = cancelled_order_count
    status_counts["held"] = held_order_count
    status_counts["all"] = total_order_count

    return {
        "status_counts": status_counts,
        "cancelled_order_count": cancelled_order_count,
        "expired_open_count": expired_open_count,
        "expiring_7d_count": expiring_7d_count,
        "held_order_count": held_order_count,
        "hold_qty": round(hold_qty, 2),
        "draft_count": draft_count,
        "ready_count": ready_count,
        "approved_count": approved_count,
        "planner_synced_count": planner_synced_count,
        "open_order_count": open_order_count,
        "total_order_count": total_order_count,
        "open_qty": round(open_qty, 2),
        "remaining_qty": round(max(open_qty, 0.0), 2),
        "booked_value": round(booked_value, 2),
        "open_order_book_value": round(open_order_book_value, 2),
        "released_open_value": round(released_open_value, 2),
        "dispatched_value": round(dispatched_value, 2),
        "open_value_by_customer": open_value_by_customer,
    }


def _pending_filters(
    *,
    search: Optional[str],
    customer_id: Optional[uuid.UUID],
    source: Optional[str],
    status: Optional[str],
    product: Optional[str],
    due_from: Optional[date],
    due_to: Optional[date],
    due_risk: Optional[str],
    missing_schedule: Optional[bool],
) -> dict:
    return {
        "search": search,
        "customer_id": str(customer_id) if customer_id else None,
        "source": source,
        "status": status,
        "product": product,
        "due_from": due_from,
        "due_to": due_to,
        "due_risk": due_risk,
        "missing_schedule": missing_schedule,
    }


@router.get("/pending")
def list_pending_orders(
    search: Optional[str] = Query(None, min_length=1, max_length=120),
    customer_id: Optional[uuid.UUID] = Query(None),
    source: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    product: Optional[str] = Query(None),
    due_from: Optional[date] = Query(None),
    due_to: Optional[date] = Query(None),
    due_risk: Optional[str] = Query(None),
    missing_schedule: Optional[bool] = Query(None),
    sort: str = Query("due_date"),
    direction: str = Query("asc"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(get_current_user),
):
    del current_user
    orders = load_open_orders(db, plant_scope)
    return build_pending_workspace(
        orders,
        filters=_pending_filters(
            search=search,
            customer_id=customer_id,
            source=source,
            status=status,
            product=product,
            due_from=due_from,
            due_to=due_to,
            due_risk=due_risk,
            missing_schedule=missing_schedule,
        ),
        limit=limit,
        offset=offset,
        sort=sort,
        direction=direction,
        plant_scope=plant_scope,
    )


@router.get("/pending/export")
def export_pending_orders(
    search: Optional[str] = Query(None, min_length=1, max_length=120),
    customer_id: Optional[uuid.UUID] = Query(None),
    source: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    product: Optional[str] = Query(None),
    due_from: Optional[date] = Query(None),
    due_to: Optional[date] = Query(None),
    due_risk: Optional[str] = Query(None),
    missing_schedule: Optional[bool] = Query(None),
    sort: str = Query("due_date"),
    direction: str = Query("asc"),
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(get_current_user),
):
    del current_user
    orders = load_open_orders(db, plant_scope)
    payload = build_pending_workspace(
        orders,
        filters=_pending_filters(
            search=search,
            customer_id=customer_id,
            source=source,
            status=status,
            product=product,
            due_from=due_from,
            due_to=due_to,
            due_risk=due_risk,
            missing_schedule=missing_schedule,
        ),
        limit=10_000_000,
        offset=0,
        sort=sort,
        direction=direction,
        plant_scope=plant_scope,
    )
    csv_body = export_pending_csv(payload)
    return StreamingResponse(
        iter([csv_body]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=pending-orders.csv"},
    )


def _group_rows_by_line(rows: List[DeliveryScheduleRowInput]) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    for row in rows:
        grouped.setdefault(str(row.line_id), []).append(
            {
                "id": str(row.id) if row.id else None,
                "line_id": str(row.line_id),
                "delivery_date": row.delivery_date,
                "quantity": row.quantity,
                "status": row.status or "committed",
            }
        )
    return grouped


def _write_scope(plant_id: str) -> dict:
    """A write changes an order of one concrete plant only (never "All visible plants")."""
    return {"scope_all": False, "selected_plant_id": plant_id, "allowed_plants": [], "is_owner": False}


@router.get("/{order_id}/delivery-schedules")
def get_order_delivery_schedules(
    order_id: uuid.UUID,
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(get_current_user),
):
    del current_user
    order = load_order_for_schedule(db, order_id, plant_scope)
    return list_order_schedules(order)


@router.post("/{order_id}/delivery-schedules/preview")
def preview_order_delivery_schedules(
    order_id: uuid.UUID,
    payload: DeliverySchedulePreviewPayload,
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(require_role(["Owner", "Admin", "Sales", "Planner"])),
):
    del current_user
    order = load_order_for_schedule(db, order_id, plant_scope)
    return preview_line_schedules(order, _group_rows_by_line(payload.rows))


@router.post("/{order_id}/delivery-schedules/commit")
def commit_order_delivery_schedules(
    order_id: uuid.UUID,
    payload: DeliveryScheduleCommitPayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin", "Sales", "Planner"])),
):
    order = load_order_for_schedule(db, order_id, _write_scope(plant_id))
    return commit_line_schedules(
        db,
        order=order,
        proposed_by_line=_group_rows_by_line(payload.rows),
        expected_revision=payload.expected_revision,
        actor=str(current_user.get("sub") or "unknown"),
        allocations=payload.allocations,
    )


@router.post("/{order_id}/schedule-entire-po/preview")
def preview_schedule_entire_po(
    order_id: uuid.UUID,
    payload: ScheduleEntirePoPayload,
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(require_role(["Owner", "Admin", "Sales", "Planner"])),
):
    del current_user
    order = load_order_for_schedule(db, order_id, plant_scope)
    splits = None
    if payload.line_splits:
        splits = {
            line_id: [item.model_dump() if hasattr(item, "model_dump") else item.dict() for item in rows]
            for line_id, rows in payload.line_splits.items()
        }
    return preview_entire_po(order, default_date=payload.default_date, line_splits=splits)


@router.post("/{order_id}/schedule-entire-po/commit")
def commit_schedule_entire_po(
    order_id: uuid.UUID,
    payload: ScheduleEntirePoPayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin", "Sales", "Planner"])),
):
    order = load_order_for_schedule(db, order_id, _write_scope(plant_id))
    splits = None
    if payload.line_splits:
        splits = {
            line_id: [item.model_dump() if hasattr(item, "model_dump") else item.dict() for item in rows]
            for line_id, rows in payload.line_splits.items()
        }
    return commit_entire_po(
        db,
        order=order,
        expected_revision=payload.expected_revision,
        actor=str(current_user.get("sub") or "unknown"),
        default_date=payload.default_date,
        line_splits=splits,
    )


@router.patch("/{order_id}/delivery-schedules/{schedule_id}")
def patch_delivery_schedule_row(
    order_id: uuid.UUID,
    schedule_id: uuid.UUID,
    payload: DeliverySchedulePatchPayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin", "Sales", "Planner"])),
):
    order = load_order_for_schedule(db, order_id, _write_scope(plant_id))
    return mutate_schedule_row(
        db,
        order=order,
        schedule_id=schedule_id,
        updates=payload.model_dump() if hasattr(payload, "model_dump") else payload.dict(),
        actor=str(current_user.get("sub") or "unknown"),
    )


@router.post("/{order_id}/delivery-schedules/group-move")
def group_move_order_remainder(
    order_id: uuid.UUID,
    payload: GroupMoveRemainderPayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin", "Sales", "Planner"])),
):
    order = load_order_for_schedule(db, order_id, _write_scope(plant_id))
    return group_move_remainder(
        db,
        order=order,
        day_delta=payload.day_delta,
        expected_revision=payload.expected_revision,
        actor=str(current_user.get("sub") or "unknown"),
        preview_only=payload.preview_only,
    )


@router.post("/release-bulk")
def bulk_release_sales_order_lines(
    payload: List[BulkReleaseLinePayload],
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin", "Sales", "Planner"])),
):
    """Release several rows (lines and colours) together: every lot is created, or none is.

    Pass a release_lot_id per row so a retry after a lost response returns the same lots.
    """
    if not payload:
        raise HTTPException(status_code=400, detail="Bulk release requires at least one line")
    created = []
    try:
        for index, item in enumerate(payload, start=1):
            try:
                created.append(_release_line_in_transaction(
                    db,
                    item.line_id,
                    SalesOrderLineReleasePayload(
                        release_qty=item.release_qty,
                        winder_machine_id=item.winder_machine_id,
                        product_code=item.product_code,
                        release_lot_id=item.release_lot_id,
                        parchment_color=item.parchment_color,
                        parchment_color_id=item.parchment_color_id,
                        release_remark=item.release_remark,
                    ),
                    plant_id,
                    current_user,
                ))
            except HTTPException as exc:
                raise HTTPException(status_code=exc.status_code, detail=f"Row {index}: {str(exc.detail).rstrip('. ')}. Nothing was released.") from exc
        db.commit()
    except Exception:
        db.rollback()
        raise
    lots = []
    for lot, order_id in created:
        db.refresh(lot)
        lots.append(_lot_payload(lot, order_id))
    return {"lots": lots, "count": len(lots), "policy": "all_or_nothing"}


@router.get("/spec-usage/{spec_id}")
def get_spec_usage(
    spec_id: uuid.UUID,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(get_current_user),
):
    """Open order lines still using a specification (live-spec edit lock)."""
    rows = (
        db.query(SalesOrderLine, SalesOrder)
        .join(SalesOrder)
        .filter(
            SalesOrderLine.approved_spec_id == spec_id,
            SalesOrder.status != SalesOrderStatus.CLOSED,
            SalesOrderLine.fulfilled_qty + SalesOrderLine.hold_qty < SalesOrderLine.qty,
        )
        .all()
    )
    return {
        "spec_id": str(spec_id),
        "open_lines": len(rows),
        "orders": sorted({order.order_no for _line, order in rows})[:20],
    }


class SpecSupersedePayload(BaseModel):
    from_spec_id: uuid.UUID
    to_spec_id: uuid.UUID


@router.post("/spec-supersede")
def supersede_spec_on_open_lines(
    payload: SpecSupersedePayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin"])),
):
    """An approved spec revision takes over open lines of the version it replaces.

    Only lines with nothing released yet move; a line already released to
    production keeps its version, so the revision waits until it is finished.
    Idempotent: a repeat finds no lines left on the old version.
    """
    if payload.from_spec_id == payload.to_spec_id:
        return {"moved": 0, "lines": []}
    rows = (
        db.query(SalesOrderLine, SalesOrder)
        .join(SalesOrder)
        .filter(
            SalesOrder.plant_id.in_(accepted_persisted_plant_ids(plant_id)),
            SalesOrderLine.approved_spec_id == payload.from_spec_id,
            SalesOrder.status != SalesOrderStatus.CLOSED,
            SalesOrderLine.fulfilled_qty + SalesOrderLine.hold_qty < SalesOrderLine.qty,
        )
        .with_for_update(of=SalesOrderLine)
        .all()
    )
    # Released quantity already turned into job cards stays on the version those cards froze.
    # A lot production never picked up (no job card) simply follows the line to the revision.
    blocked = [
        (line, order)
        for line, order in rows
        if any(lot.job_card_id and str(lot.status or "").lower() != "cancelled" for lot in (line.release_lots or []))
    ]
    if blocked:
        names = ", ".join(sorted({f"{order.order_no} line {line.line_no:g}" for line, order in blocked})[:10])
        raise HTTPException(
            status_code=409,
            detail={
                "code": "SPEC_IN_PRODUCTION",
                "message": (
                    f"The current version is already released to production on {names}. "
                    "Finish or close those lines first, then approve this revision."
                ),
                "lines": [str(line.id) for line, _order in blocked],
            },
        )
    for line, _order in rows:
        line.approved_spec_id = payload.to_spec_id
    db.commit()
    return {"moved": len(rows), "lines": [str(line.id) for line, _order in rows]}


class CustomerReassignPayload(BaseModel):
    from_customer_id: uuid.UUID
    to_customer_id: uuid.UUID
    dry_run: bool = False


@router.post("/customer-reassign")
def reassign_customer_orders(
    payload: CustomerReassignPayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin"])),
):
    """Correct a duplicate customer record: its orders move to the customer they belong to.

    Production keeps its own copy of the customer once it builds a job card from a
    lot, so an order with such a lot stops the move; a lot production never picked
    up simply moves with its order. Idempotent: a repeat finds no orders left.
    """
    if payload.from_customer_id == payload.to_customer_id:
        raise HTTPException(status_code=422, detail="Choose two different customers")
    orders = (
        db.query(SalesOrder)
        .options(joinedload(SalesOrder.lines).joinedload(SalesOrderLine.release_lots))
        .filter(SalesOrder.plant_id.in_(accepted_persisted_plant_ids(plant_id)), SalesOrder.customer_id == payload.from_customer_id)
        .with_for_update(of=SalesOrder)
        .all()
    )
    released = sorted(
        order.order_no
        for order in orders
        if any(lot.job_card_id and str(lot.status or "").lower() != "cancelled" for line in (order.lines or []) for lot in (line.release_lots or []))
    )
    if released:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "CUSTOMER_IN_PRODUCTION",
                "message": f"Production already built job cards for orders {', '.join(released[:10])} under this customer; finish or close them, then merge.",
                "orders": released,
            },
        )
    result = {"moved": len(orders), "orders": sorted(order.order_no for order in orders), "dry_run": payload.dry_run}
    if payload.dry_run:
        db.rollback()
        return result
    for order in orders:
        order.customer_id = payload.to_customer_id
    db.commit()
    return result


@router.get("/delivery-calendar")
def get_delivery_calendar(
    date_from: date = Query(...),
    date_to: date = Query(...),
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(get_current_user),
):
    """Customer delivery commitments across open orders, by date, for the planner and purchase calendars.

    Each saved call-off is one row. A line with no call-off yet contributes its unscheduled balance
    on the line due date (source "LINE_DUE"), so nothing the customer expects is left off.
    """
    del current_user
    if (date_to - date_from).days > 400:
        raise HTTPException(status_code=422, detail="Choose at most 400 days")
    orders = (
        apply_plant_scope(db.query(SalesOrder), SalesOrder.plant_id, plant_scope)
        .options(joinedload(SalesOrder.lines).joinedload(SalesOrderLine.delivery_schedules), joinedload(SalesOrder.lines).joinedload(SalesOrderLine.release_lots))
        .filter(SalesOrder.status.notin_([SalesOrderStatus.DRAFT, SalesOrderStatus.CLOSED]))
        .all()
    )
    rows = []
    for order in orders:
        for line in order.lines or []:
            open_qty = max(0.0, float(line.qty or 0.0) - float(line.fulfilled_qty or 0.0) - float(line.hold_qty or 0.0))
            if open_qty <= 1e-6:
                continue
            base = {
                "order_id": str(order.id), "order_no": order.order_no, "customer_id": str(order.customer_id) if order.customer_id else None,
                "po_number": order.po_number, "line_id": str(line.id), "line_no": int(line.line_no or 1),
                "product_code": line.product_code, "size_label": getattr(line, "size_label", None),
                "parchment_color": line.parchment_color if getattr(line, "parchment_required", False) else None,
                "line_qty": float(line.qty or 0.0), "line_open_qty": round(open_qty, 2),
                "released_qty": round(sum(float(lot.released_qty or 0.0) for lot in (line.release_lots or []) if str(lot.status or "").lower() != "cancelled"), 2),
                "is_held": bool(getattr(order, "is_held", False)),
            }
            schedules = [row for row in (line.delivery_schedules or []) if str(row.status or "").lower() not in {"cancelled"}]
            scheduled_qty = 0.0
            for schedule in schedules:
                scheduled_qty += float(schedule.quantity or 0.0)
                if schedule.delivery_date and date_from <= schedule.delivery_date <= date_to:
                    rows.append({**base, "date": schedule.delivery_date.isoformat(), "qty": round(float(schedule.quantity or 0.0), 2),
                                 "status": schedule.status, "schedule_id": str(schedule.id), "source": "CALL_OFF"})
            unscheduled = max(0.0, float(line.qty or 0.0) - scheduled_qty - float(line.fulfilled_qty or 0.0))
            if unscheduled > 1e-6 and line.due_date and date_from <= line.due_date <= date_to:
                rows.append({**base, "date": line.due_date.isoformat(), "qty": round(unscheduled, 2), "status": "unscheduled",
                             "schedule_id": None, "source": "LINE_DUE"})
    rows.sort(key=lambda row: (row["date"], row["order_no"] or "", row["line_no"]))
    return {"date_from": date_from.isoformat(), "date_to": date_to.isoformat(), "items": rows}


@router.get("/last-rate")
def get_last_rate(
    customer_id: uuid.UUID = Query(...),
    approved_spec_id: Optional[uuid.UUID] = Query(None),
    size_label: Optional[str] = Query(None, max_length=160),
    exclude_order_id: Optional[uuid.UUID] = Query(None),
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(get_current_user),
):
    """The last rate this customer was charged for the same product (client 2026-10-28).

    Same product = same approved spec, else the same size. Draft, submitted and cancelled orders
    and lines without a rate are skipped. Only a suggestion: the screen shows it beside Rate / Pc with a "Use" button
    and never fills it in by itself. No history = ``found: false``.
    """
    size = (size_label or "").strip()
    if approved_spec_id is None and not size:
        return {"found": False}

    def newest(match_clause):
        query = apply_plant_scope(
            db.query(SalesOrderLine, SalesOrder).join(SalesOrder, SalesOrderLine.sales_order_id == SalesOrder.id),
            SalesOrder.plant_id,
            plant_scope,
        ).filter(
            SalesOrder.customer_id == customer_id,
            # Only rates the order was approved with: a draft may still be mistyped or dropped.
            SalesOrder.status.notin_([SalesOrderStatus.DRAFT, SalesOrderStatus.SUBMITTED]),
            or_(SalesOrder.closure_kind.is_(None), SalesOrder.closure_kind != CLOSURE_CANCELLED),
            SalesOrderLine.rate_per_pc.isnot(None),
            match_clause,
        )
        if exclude_order_id is not None:
            query = query.filter(SalesOrder.id != exclude_order_id)
        return query.order_by(SalesOrder.created_at.desc(), SalesOrderLine.line_no.asc()).first()

    match = "spec"
    row = newest(SalesOrderLine.approved_spec_id == approved_spec_id) if approved_spec_id is not None else None
    if row is None and size:
        match = "size"
        row = newest(func.lower(func.btrim(SalesOrderLine.size_label)) == size.lower())
    if row is None:
        return {"found": False}
    line, order = row
    order_date = order.po_date or order.internal_order_date or (order.created_at.date() if order.created_at else None)
    return {
        "found": True,
        "rate_per_pc": float(line.rate_per_pc),
        "order_id": str(order.id),
        "order_no": order.order_no,
        "po_number": order.po_number,
        "order_date": order_date.isoformat() if order_date else None,
        "line_no": int(line.line_no or 1),
        "size_label": line.size_label,
        "match": match,
    }


@router.get("/open-demand")
def list_open_demand(
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(get_current_user),
):
    """All in-scope open sales lines. Not the first page of /sales-orders."""
    return collect_open_demand(db, plant_scope)




@router.get("/{order_id}/timeline")
def get_sales_order_timeline(
    order_id: uuid.UUID,
    depth: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(get_current_user),
):
    query = apply_plant_scope(
        db.query(SalesOrder)
        .options(
            joinedload(SalesOrder.lines).joinedload(SalesOrderLine.release_lots),
            joinedload(SalesOrder.lines).joinedload(SalesOrderLine.dispatch_logs),
        )
        .filter(SalesOrder.id == order_id),
        SalesOrder.plant_id,
        plant_scope,
    )
    order = query.first()
    if not order:
        raise HTTPException(status_code=404, detail="Sales order not found")

    po_changes = list(getattr(order, "po_changes", None) or [])
    made_internal = awaiting_customer_po(order) or any(row.kind == PO_CHANGE_CONFIRMED for row in po_changes)
    events = [
        _timeline_event(
            event_id=f"{order.id}:created",
            event_type="SALES_ORDER_CREATED",
            title="Sales order created" + (" · internal order" if made_internal else ""),
            message=(
                "Made without a customer PO number — internal order, waiting for the customer PO."
                if made_internal
                else "Commercial demand entered into the queue."
            ),
            created_at=order.created_at,
            actor=order.created_by,
            metadata={
                "order_no": order.order_no,
                "status": order.status.value,
                "origin": getattr(order, "origin", None),
            },
        )
    ]
    warnings = []

    if order.approved_at:
        self_role = getattr(order, "self_approved_role", None)
        events.append(
            _timeline_event(
                event_id=f"{order.id}:approved",
                event_type="SALES_ORDER_APPROVED",
                title=f"Sales order approved by the same person ({self_role})" if self_role else "Sales order approved",
                message=(
                    f"Entered and approved by the same login. An {self_role} may approve an order they entered themselves."
                    if self_role
                    else "Commercial approval completed."
                ),
                created_at=order.approved_at,
                actor=order.approved_by,
                metadata={"order_no": order.order_no, "status": order.status.value, **({"approved_as": self_role} if self_role else {})},
            )
        )

    if order.released_at:
        events.append(
            _timeline_event(
                event_id=f"{order.id}:released",
                event_type="SALES_ORDER_RELEASED",
                title="Released to production",
                message="Order is eligible for planning sync and job-card creation.",
                created_at=order.released_at,
                actor=order.released_by,
                metadata={"order_no": order.order_no, "status": order.status.value},
            )
        )

    if getattr(order, "closure_at", None):
        cancelled = str(order.closure_kind or "").upper() == CLOSURE_CANCELLED
        dropped = sum(float(getattr(line, "short_closed_qty", 0.0) or 0.0) for line in order.lines)
        events.append(
            _timeline_event(
                event_id=f"{order.id}:closure",
                event_type="SALES_ORDER_CANCELLED" if cancelled else "SALES_ORDER_SHORT_CLOSED",
                title="Order cancelled" if cancelled else "Order short-closed",
                message=(
                    f"{order.closure_reason or order.closure_reason_code} ({order.closure_reason_code})"
                    + ("" if cancelled else f" · {dropped:,.0f} pcs not released were dropped")
                    + (f" · {order.closure_note}" if order.closure_note else "")
                ),
                created_at=order.closure_at,
                actor=order.closure_by,
                metadata={"order_no": order.order_no, "reason_code": order.closure_reason_code},
            )
        )

    for index, entry in enumerate(getattr(order, "hold_history", None) or []):
        events.append(_hold_history_event(order, index, entry))

    for row in po_changes:
        old_label = row.old_po_number or "no PO number"
        new_label = row.new_po_number or "no PO number"
        date_part = f" dated {row.new_po_date.strftime('%d %b %Y').lstrip('0')}" if row.new_po_date else ""
        if row.kind == PO_CHANGE_CONFIRMED:
            title = "Confirmed as a customer order"
            message = f"Customer PO {new_label}{date_part} added — the internal order is now a confirmed customer order."
            event_type = "SALES_ORDER_PO_CONFIRMED"
        elif row.old_po_number == row.new_po_number and row.old_po_date != row.new_po_date:
            title = "Customer PO date changed after release (one-time)" if row.after_release else "Customer PO date changed"
            old_date = row.old_po_date.strftime("%d %b %Y").lstrip("0") if row.old_po_date else "no date"
            new_date = row.new_po_date.strftime("%d %b %Y").lstrip("0") if row.new_po_date else "no date"
            message = f"PO {new_label} date {old_date} → {new_date}." + (
                " This was the one change allowed after release; the PO number is now locked." if row.after_release else ""
            )
            event_type = "SALES_ORDER_PO_CHANGED"
        else:
            title = "Customer PO changed after release (one-time)" if row.after_release else "Customer PO changed"
            message = f"PO {old_label} → {new_label}{date_part}." + (
                " This was the one change allowed after release; the PO number is now locked." if row.after_release else ""
            )
            event_type = "SALES_ORDER_PO_CHANGED"
        if row.after_release and row.kind == PO_CHANGE_CONFIRMED:
            message += " Added after release; the PO number is now locked."
        if row.note:
            message += f" Note: {row.note}"
        events.append(
            _timeline_event(
                event_id=f"{row.id}:po",
                event_type=event_type,
                title=title,
                message=message,
                created_at=row.changed_at,
                actor=row.changed_by,
                metadata={
                    "po_number": row.new_po_number,
                    "po_date": row.new_po_date.isoformat() if row.new_po_date else None,
                    "previous_po_number": row.old_po_number,
                    "after_release": bool(row.after_release),
                },
            )
        )

    if not order.lines:
        warnings.append("Sales order has no lines.")

    # Why each balance came back (owner decision 4): the master label of the force close and of every
    # stage short close still in force on that lot, else the old free text.
    return_why: dict[Any, list[str]] = {}
    for lot in (lot for line in order.lines for lot in (getattr(line, "release_lots", None) or [])):
        why = getattr(lot, "returned_reason_label", None) or getattr(lot, "returned_reason", None)
        if why:
            return_why.setdefault(lot.id, []).append(str(why))
    for row in (
        db.query(SalesOrderReleaseLotReturn)
        .filter(SalesOrderReleaseLotReturn.sales_order_id == order.id, SalesOrderReleaseLotReturn.status == "ACTIVE")
        .order_by(SalesOrderReleaseLotReturn.created_at)
        .all()
    ):
        why = row.reason_label or row.reason
        if why and str(why) not in return_why.get(row.release_lot_id, []):
            return_why.setdefault(row.release_lot_id, []).append(str(why))

    for line in sorted(order.lines, key=lambda item: int(item.line_no or 0)):
        events.append(
            _timeline_event(
                event_id=f"{line.id}:line",
                event_type="SALES_ORDER_LINE_CREATED",
                title=f"Line {int(line.line_no or 0)} entered",
                message=f"{round(float(line.qty or 0.0), 2)} pcs requested for {line.product_code or 'product'}.",
                created_at=order.created_at,
                actor=order.created_by,
                line_id=line.id,
                qty=line.qty,
                metadata={
                    "approved_spec_id": str(line.approved_spec_id),
                    "product_code": line.product_code,
                    "parchment_required": bool(getattr(line, "parchment_required", False)),
                    "parchment_color": line.parchment_color if getattr(line, "parchment_required", False) else None,
                    "due_date": line.due_date.isoformat() if line.due_date else "No date",
                },
            )
        )

        release_lots = [lot for lot in getattr(line, "release_lots", []) if str(lot.status or "").lower() != "cancelled"]
        released_qty = sum(float(lot.released_qty or 0.0) for lot in release_lots)
        if released_qty - float(line.qty or 0.0) > 0.001:
            warnings.append(f"Line {int(line.line_no or 0)} released qty exceeds order qty.")

        all_lots = sorted(getattr(line, "release_lots", []) or [], key=lambda item: item.created_at or datetime.min)
        for lot in all_lots:
            returned = float(getattr(lot, "returned_qty", 0.0) or 0.0)
            if returned > 0:
                events.append(
                    _timeline_event(
                        event_id=f"{lot.id}:returned",
                        event_type="SALES_ORDER_LOT_RETURNED",
                        title=f"Line {int(line.line_no or 0)} balance returned",
                        message=(
                            f"Job card force-closed: {round(returned, 2)} pcs {lot.parchment_color or ''} back to unreleased; "
                            f"{round(float(lot.released_qty or 0.0), 2)} pcs stay on the card."
                            + (f" — {'; '.join(return_why[lot.id])}" if return_why.get(lot.id) else "")
                        ).replace("  ", " "),
                        created_at=lot.released_at or lot.created_at,
                        actor=lot.released_by_identity or lot.released_by,
                        line_id=line.id,
                        qty=returned,
                        metadata={"release_lot_id": str(lot.id), "job_card_id": str(lot.job_card_id) if lot.job_card_id else None, "status": lot.status},
                    )
                )
        for lot in sorted(release_lots, key=lambda item: item.created_at or datetime.min):
            events.append(
                _timeline_event(
                    event_id=f"{lot.id}:release",
                    event_type="SALES_ORDER_LINE_RELEASED",
                    title=f"Line {int(line.line_no or 0)} released" + (f" · {lot.parchment_color}" if getattr(lot, "parchment_color", None) else ""),
                    message=f"{round(float(lot.released_qty or 0.0) + float(getattr(lot, 'returned_qty', 0.0) or 0.0), 2)} pcs released to planning.",
                    created_at=lot.released_at or lot.created_at,
                    actor=lot.released_by_identity or lot.released_by,
                    line_id=line.id,
                    qty=lot.released_qty,
                    metadata={
                        "release_lot_id": str(lot.id),
                        "job_card_id": str(lot.job_card_id) if lot.job_card_id else None,
                        "winder_machine_id": str(lot.winder_machine_id) if lot.winder_machine_id else None,
                        "product_code": lot.product_code,
                        "status": lot.status,
                    },
                )
            )

        if float(line.fulfilled_qty or 0.0) - float(line.qty or 0.0) > 0.001:
            warnings.append(f"Line {int(line.line_no or 0)} fulfilled qty exceeds order qty.")

        for log in sorted(getattr(line, "dispatch_logs", []), key=lambda item: item.created_at or datetime.min):
            events.append(
                _timeline_event(
                    event_id=f"{log.id}:dispatch",
                    event_type="SALES_ORDER_DISPATCH_RECORDED",
                    title=f"Line {int(line.line_no or 0)} dispatched",
                    message=f"{round(float(log.qty or 0.0), 2)} pcs recorded against dispatch {log.dispatch_line_ref}.",
                    created_at=log.created_at,
                    actor="dispatch",
                    line_id=line.id,
                    qty=log.qty,
                    metadata={"dispatch_line_ref": log.dispatch_line_ref},
                )
            )

    events = sorted(events, key=lambda event: event.get("created_at") or datetime.min)
    return {
        "order_id": str(order.id),
        "order_no": order.order_no,
        "plant_id": str(order.plant_id),
        "status": order.status.value,
        "depth": depth or "summary",
        "events": events,
        "items": events,
        "warnings": warnings,
    }


@router.get("/{order_id}", response_model=SalesOrderResponse)
def get_sales_order(
    order_id: uuid.UUID,
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(get_current_user),
):
    query = apply_plant_scope(
        db.query(SalesOrder)
        .options(
            joinedload(SalesOrder.lines).joinedload(SalesOrderLine.release_lots),
            joinedload(SalesOrder.lines).joinedload(SalesOrderLine.delivery_schedules),
        )
        .filter(SalesOrder.id == order_id),
        SalesOrder.plant_id,
        plant_scope,
    )
    order = query.first()
    if not order:
        raise HTTPException(status_code=404, detail="Sales order not found")
    return _serialize_order(order)


@router.put("/{order_id}", response_model=SalesOrderResponse)
def update_sales_order(
    order_id: uuid.UUID,
    payload: SalesOrderUpdate,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin", "Sales"])),
):
    order = (
        db.query(SalesOrder)
        .options(
            joinedload(SalesOrder.lines).joinedload(SalesOrderLine.release_lots),
            joinedload(SalesOrder.lines).joinedload(SalesOrderLine.delivery_schedules),
        )
        .filter(SalesOrder.id == order_id, SalesOrder.plant_id == plant_id)
        .first()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Sales order not found")

    if order.status in [
        SalesOrderStatus.APPROVED,
        SalesOrderStatus.RELEASED,
        SalesOrderStatus.PARTIALLY_RELEASED,
        SalesOrderStatus.PARTIALLY_DISPATCHED,
        SalesOrderStatus.CLOSED,
    ]:
        raise HTTPException(status_code=400, detail="Only draft/submitted orders can be edited; approved commercial terms are locked")

    proposed_customer_id = payload.customer_id if payload.customer_id is not None else order.customer_id
    proposed_origin = payload.origin if payload.origin is not None else order.origin
    if (
        payload.origin is None
        and (payload.po_number or "").strip()
        and str(order.origin or "").upper() == ORIGIN_INTERNAL
    ):
        # A customer PO number added to an internal order confirms it (client 2026-10-28); without
        # this the number was dropped silently because an internal order keeps no PO number.
        proposed_origin = ORIGIN_CUSTOMER_PO
    proposed_po_number = payload.po_number if payload.po_number is not None else order.po_number
    proposed_po_date = payload.po_date if payload.po_date is not None else order.po_date
    proposed_internal_date = (
        payload.internal_order_date if payload.internal_order_date is not None else order.internal_order_date
    )
    working_lines = payload.lines if payload.lines is not None else [
        SalesOrderLineInput(
            id=line.id,
            approved_spec_id=line.approved_spec_id,
            line_no=int(line.line_no or 0) or None,
            product_code=line.product_code,
            parchment_required=bool(getattr(line, "parchment_required", False)),
            parchment_color_id=getattr(line, "parchment_color_id", None),
            parchment_color=line.parchment_color,
            rate_per_pc=line.rate_per_pc,
            qty=line.qty,
            due_date=line.due_date,
        )
        for line in order.lines
    ]
    stored_schedules = [
        {"delivery_date": row.delivery_date, "line_no": getattr(line, "line_no", None)}
        for line in order.lines or []
        for row in getattr(line, "delivery_schedules", []) or []
    ]
    origin, po_number, po_date, internal_order_date = _validate_commercial_payload(
        origin=proposed_origin,
        customer_id=proposed_customer_id,
        po_number=proposed_po_number,
        po_date=proposed_po_date,
        internal_order_date=proposed_internal_date,
        lines=working_lines,
        delivery_schedules=payload.delivery_schedules if payload.delivery_schedules is not None else stored_schedules,
    )

    if payload.customer_id is not None:
        order.customer_id = payload.customer_id
    if payload.notes is not None:
        order.notes = payload.notes
    if payload.expiry_date is not None:
        order.expiry_date = payload.expiry_date

    if payload.status is not None:
        try:
            requested = SalesOrderStatus(payload.status)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid status")
        if requested not in [SalesOrderStatus.DRAFT, SalesOrderStatus.SUBMITTED]:
            raise HTTPException(status_code=400, detail="Only draft/submitted status can be set here")
        order.status = requested

    if payload.lines is not None:
        if order.status not in [SalesOrderStatus.DRAFT, SalesOrderStatus.SUBMITTED]:
            raise HTTPException(status_code=400, detail="Cannot edit lines after approval")
        _upsert_order_lines(order, payload.lines)

    # Before release the customer PO is freely editable; every change of the number is kept in
    # the order history, and adding one to an internal order confirms it (client 2026-10-28).
    was_waiting = awaiting_customer_po(order)
    previous_number, previous_date = (order.po_number or "").strip() or None, order.po_date
    number_changed = (po_number or None) != previous_number and bool(po_number or previous_number)
    # A date-only change of an existing customer PO is history too, the same as the PO dialog.
    date_changed = bool(po_number or previous_number) and po_date != previous_date
    if number_changed or date_changed:
        confirmed = was_waiting and bool(po_number) and origin == ORIGIN_CUSTOMER_PO
        order.po_changes.append(
            SalesOrderPoChange(
                kind=PO_CHANGE_CONFIRMED if confirmed else PO_CHANGE_EDITED,
                old_po_number=previous_number,
                new_po_number=po_number,
                old_po_date=previous_date,
                new_po_date=po_date,
                after_release=False,
                changed_by=current_user.get("sub", "unknown"),
                changed_at=datetime.utcnow(),
            )
        )
        if confirmed and internal_order_date is None:
            # Keep the date the internal order was made; the PO date now leads.
            internal_order_date = order.internal_order_date

    order.origin = origin
    order.origin_review_required = origin == ORIGIN_REVIEW
    order.po_number = po_number
    order.po_date = po_date
    order.internal_order_date = internal_order_date

    db.commit()
    db.refresh(order)
    return _serialize_order(order)


class CustomerPoPayload(BaseModel):
    """Add or change the customer PO number of an order (client 2026-10-28)."""

    po_number: str = Field(..., min_length=1, max_length=100)
    # Needed when the order has no PO date yet (an internal order being confirmed).
    po_date: Optional[date] = None
    note: Optional[str] = Field(default=None, max_length=500)


@router.post("/{order_id}/customer-po", response_model=SalesOrderResponse)
def set_customer_po(
    order_id: uuid.UUID,
    payload: CustomerPoPayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin", "Owner", "Sales"])),
):
    """Customer PO number: free before release, changeable ONCE after release (recorded with who
    and when), then locked. Adding it to an internal order turns it into a confirmed customer order."""
    _load_scoped_order(db, order_id, plant_id)
    db.query(SalesOrder).filter(SalesOrder.id == order_id).with_for_update().first()
    order = (
        db.query(SalesOrder)
        .options(
            joinedload(SalesOrder.lines).joinedload(SalesOrderLine.release_lots),
            joinedload(SalesOrder.lines).joinedload(SalesOrderLine.delivery_schedules),
        )
        .filter(SalesOrder.id == order_id, SalesOrder.plant_id == plant_id)
        .populate_existing()
        .first()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Sales order not found")
    options = po_change_options(order)
    if not options["allowed"]:
        raise HTTPException(status_code=409, detail=options["reason"])
    number = payload.po_number.strip()
    if not number:
        raise HTTPException(status_code=422, detail="Enter the customer PO number.")
    new_date = payload.po_date or order.po_date
    if new_date is None:
        raise HTTPException(status_code=422, detail="Enter the customer PO date.")
    if payload.po_date is not None and payload.po_date > plant_today():
        raise HTTPException(status_code=422, detail="The customer PO date cannot be later than today.")
    previous_number = (order.po_number or "").strip() or None
    if number == previous_number and new_date == order.po_date:
        raise HTTPException(status_code=400, detail="This is already the order's customer PO number and date.")
    after_release = options["mode"] == "once"
    if not after_release:
        # Before release the normal rule applies: a given delivery date must follow the PO date.
        try:
            validate_order_lines_delivery_dates(origin=ORIGIN_CUSTOMER_PO, customer_po_date=new_date, lines=order.lines or [])
        except SalesCommercialError as exc:
            raise _http_commercial(exc) from exc
    confirmed = awaiting_customer_po(order)
    note = (payload.note or "").strip() or None
    order.po_changes.append(
        SalesOrderPoChange(
            kind=PO_CHANGE_CONFIRMED if confirmed else PO_CHANGE_EDITED,
            old_po_number=previous_number,
            new_po_number=number,
            old_po_date=order.po_date,
            new_po_date=new_date,
            after_release=after_release,
            note=note,
            changed_by=current_user.get("sub", "unknown"),
            changed_at=datetime.utcnow(),
        )
    )
    order.origin = ORIGIN_CUSTOMER_PO
    order.origin_review_required = False
    order.po_number = number
    order.po_date = new_date
    db.commit()
    try:
        from ..utils.audit_client import emit_audit_event
        emit_audit_event(
            token=current_user.get("token", ""),
            event_type="sales_order_po_confirmed" if confirmed else "sales_order_po_changed",
            entity_type="sales_order",
            entity_id=str(order.id),
            plant_id=str(plant_id),
            actor_role=str((current_user.get("roles") or ["Sales"])[0]),
            actor_email=current_user.get("sub"),
            summary=(
                f"Sales order {order.order_no} confirmed with customer PO {number}"
                if confirmed
                else f"Sales order {order.order_no} customer PO {previous_number or '-'} → {number}"
                + (" (one-time change after release)" if after_release else "")
            ),
            payload={"order_no": order.order_no, "po_number": number, "previous_po_number": previous_number, "after_release": after_release},
        )
    except Exception:
        pass
    return _serialize_order(_load_scoped_order(db, order_id, plant_id))


class SalesOrderHoldPayload(BaseModel):
    """Customer hold closes the PO, so it asks for the same reason code as cancel / short close
    (client 2026-10-26): a code from Masters › Reason codes; a code meaning OTHER also needs a note."""
    reason_code: Optional[str] = Field(None, max_length=40)
    # The reason's name as shown in Masters › Reason codes (the BFF fills it from the master).
    # Ignored: the label is read from the master by the server (1 Nov 2026); kept so old callers still validate.
    reason_label: Optional[str] = Field(None, max_length=200)
    reason_note: Optional[str] = Field(None, max_length=1000)
    note: Optional[str] = Field(None, max_length=1000)
    # Older free-text reason: used as the note when a code is chosen; alone (no code) it is refused.
    reason: Optional[str] = Field(None, max_length=500)


class SalesOrderResumePayload(BaseModel):
    """Lifting a customer hold asks why too (category ORDER_RESUME, owner decision 4, 1 Nov 2026)."""
    reason_code: Optional[str] = Field(None, max_length=40)
    reason_note: Optional[str] = Field(None, max_length=1000)
    note: Optional[str] = Field(None, max_length=1000)
    reason: Optional[str] = Field(None, max_length=500)


HOLD_EVENT_TITLES = {
    "HOLD": "Customer hold — PO closed",
    "RESUME": "Customer hold lifted",
    "ENDED_BY_CANCEL": "Customer hold ended by cancel",
    "ENDED_BY_SHORT_CLOSE": "Customer hold ended by short close",
}


def append_hold_history(order: Any, action: str, *, by: Optional[str], code: Optional[str] = None, label: Optional[str] = None,
                        note: Optional[str] = None, qty: Optional[float] = None, at: Optional[datetime] = None) -> dict:
    """Keep every hold / resume with its reason on the order (the old hold columns are cleared on resume)."""
    entry = {
        "action": action,
        "reason_code": code,
        "reason_label": label,
        "reason_note": note or None,
        "by": by,
        "at": (at or datetime.utcnow()).isoformat(timespec="seconds"),
    }
    if qty is not None:
        entry["qty"] = round(float(qty), 4)
    order.hold_history = [*(list(getattr(order, "hold_history", None) or [])), entry]
    return entry


def _hold_history_event(order: Any, index: int, entry: dict) -> dict:
    action = str(entry.get("action") or "HOLD").upper()
    label = entry.get("reason_label") or entry.get("reason_code")
    parts = []
    if label:
        parts.append(f"{label} ({entry.get('reason_code')})" if entry.get("reason_code") and entry.get("reason_code") != label else str(label))
    if entry.get("reason_note"):
        parts.append(str(entry["reason_note"]))
    if action == "HOLD" and entry.get("qty") is not None:
        parts.append(f"{float(entry['qty']):,.0f} pcs held")
    try:
        at = datetime.fromisoformat(str(entry.get("at")))
    except (TypeError, ValueError):
        at = None
    return _timeline_event(
        event_id=f"{order.id}:hold:{index}",
        event_type=f"SALES_ORDER_HOLD_{action}",
        title=HOLD_EVENT_TITLES.get(action, "Customer hold"),
        message=" · ".join(parts) or "No reason recorded.",
        created_at=at,
        actor=entry.get("by"),
        qty=entry.get("qty"),
        metadata={"reason_code": entry.get("reason_code"), "reason_label": entry.get("reason_label")},
    )


def _load_scoped_order(db: Session, order_id: uuid.UUID, plant_id: str) -> SalesOrder:
    order = (
        db.query(SalesOrder)
        .options(
            joinedload(SalesOrder.lines).joinedload(SalesOrderLine.release_lots),
            joinedload(SalesOrder.lines).joinedload(SalesOrderLine.delivery_schedules),
        )
        .filter(SalesOrder.id == order_id, SalesOrder.plant_id == plant_id)
        .first()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Sales order not found")
    return order


@router.post("/{order_id}/hold", response_model=SalesOrderResponse)
def hold_sales_order(
    order_id: uuid.UUID,
    payload: SalesOrderHoldPayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin", "Sales"])),
):
    """Customer hold: freeze the undelivered balance as hold qty and close the PO.

    Used when a customer stops lifting material (typically 2–3 months). Delivered
    quantities and release lots are untouched; resume restores the prior status.
    """
    order = _load_scoped_order(db, order_id, plant_id)
    choice = resolve_reason(
        category="SO_CLOSE", code=payload.reason_code, note=payload.reason_note or payload.note or payload.reason,
        plant_id=order.plant_id, token=token_of(current_user), what="the customer hold",
    )
    code, note = choice.code, choice.note
    if order.held_at is not None:
        raise HTTPException(status_code=409, detail="This order is already on customer hold")
    if order.status == SalesOrderStatus.CLOSED:
        raise HTTPException(status_code=400, detail="Closed orders have no open balance to hold")
    held_total = 0.0
    for line in order.lines:
        balance = max(0.0, float(line.qty or 0.0) - float(line.fulfilled_qty or 0.0))
        line.hold_qty = round(balance, 4)
        held_total += balance
    if held_total <= 0:
        raise HTTPException(status_code=400, detail="Nothing is pending on this order, so there is nothing to hold")
    order.hold_prev_status = order.status.value
    order.hold_reason = hold_reason_text(choice.label, code, note)[:500]
    order.hold_reason_code = code
    order.held_at = datetime.utcnow()
    order.held_by = current_user.get("sub", "unknown")
    append_hold_history(order, "HOLD", by=order.held_by, code=code, label=choice.label, note=note, qty=held_total, at=order.held_at)
    order.status = SalesOrderStatus.CLOSED
    db.commit()
    try:
        from ..utils.audit_client import emit_audit_event
        emit_audit_event(
            token=current_user.get("token", ""),
            event_type="sales_order_customer_hold",
            entity_type="sales_order",
            entity_id=str(order.id),
            plant_id=str(plant_id),
            actor_role="Sales",
            actor_email=current_user.get("sub"),
            summary=f"Sales order {order.order_no} put on customer hold and closed ({held_total:,.0f} pcs held)",
            payload={"order_no": order.order_no, "hold_qty": held_total, "reason": order.hold_reason, "reason_code": order.hold_reason_code},
        )
    except Exception:
        pass
    return _serialize_order(_load_scoped_order(db, order_id, plant_id))


@router.post("/{order_id}/resume", response_model=SalesOrderResponse)
def resume_sales_order(
    order_id: uuid.UUID,
    payload: Optional[SalesOrderResumePayload] = None,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin", "Sales"])),
):
    """Lift a customer hold with a reason (ORDER_RESUME): clear hold qty and restore the status the order had.
    The hold and its reason stay in the order's hold history and timeline."""
    order = _load_scoped_order(db, order_id, plant_id)
    if order.held_at is None:
        raise HTTPException(status_code=409, detail="This order is not on customer hold")
    body = payload or SalesOrderResumePayload()
    choice = resolve_reason(
        category="ORDER_RESUME", code=body.reason_code, note=body.reason_note or body.note or body.reason,
        plant_id=order.plant_id, token=token_of(current_user), what="lifting the hold",
    )
    append_hold_history(order, "RESUME", by=current_user.get("sub", "unknown"), code=choice.code, label=choice.label, note=choice.note)
    for line in order.lines:
        line.hold_qty = 0.0
    try:
        order.status = SalesOrderStatus(order.hold_prev_status or SalesOrderStatus.APPROVED.value)
    except ValueError:
        order.status = SalesOrderStatus.APPROVED
    order.hold_reason = None
    order.hold_reason_code = None
    order.held_at = None
    order.held_by = None
    order.hold_prev_status = None
    db.commit()
    try:
        from ..utils.audit_client import emit_audit_event
        emit_audit_event(
            token=current_user.get("token", ""),
            event_type="sales_order_hold_lifted",
            entity_type="sales_order",
            entity_id=str(order.id),
            plant_id=str(plant_id),
            actor_role="Sales",
            actor_email=current_user.get("sub"),
            summary=f"Customer hold lifted on sales order {order.order_no} — {choice.text}",
            payload={"order_no": order.order_no, "reason_code": choice.code, "reason": choice.label, "note": choice.note},
        )
    except Exception:
        pass
    return _serialize_order(_load_scoped_order(db, order_id, plant_id))


class SalesOrderClosurePayload(BaseModel):
    reason_code: Optional[str] = Field(None, max_length=40)
    # Ignored: the server reads the label from the master (1 Nov 2026); kept so old callers still validate.
    reason_label: Optional[str] = Field(None, max_length=200)
    reason_note: Optional[str] = Field(None, max_length=1000)
    note: Optional[str] = Field(None, max_length=1000)


def _lock_order_for_closure(db: Session, order_id: uuid.UUID, plant_id: str) -> SalesOrder:
    """Lock the order and its lines (releases and dispatches lock the line), then read them fresh."""
    _load_scoped_order(db, order_id, plant_id)
    db.query(SalesOrder).filter(SalesOrder.id == order_id).with_for_update().first()
    db.query(SalesOrderLine).filter(SalesOrderLine.sales_order_id == order_id).with_for_update().all()
    order = (
        db.query(SalesOrder)
        .options(
            joinedload(SalesOrder.lines).joinedload(SalesOrderLine.release_lots),
            joinedload(SalesOrder.lines).joinedload(SalesOrderLine.delivery_schedules),
            joinedload(SalesOrder.lines).joinedload(SalesOrderLine.dispatch_logs),
        )
        .filter(SalesOrder.id == order_id, SalesOrder.plant_id == plant_id)
        .populate_existing()
        .first()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Sales order not found")
    return order


def _closure_reason(payload: SalesOrderClosurePayload, db: Session, order_id: uuid.UUID, plant_id: str, current_user: dict) -> tuple[str, str, str]:
    """The reason must be an active "Order cancel / short close" (SO_CLOSE) code of the order's plant; the
    label is read from the master now, not trusted from the caller (owner decision 4, 1 Nov 2026)."""
    order = _load_scoped_order(db, order_id, plant_id)
    choice = resolve_reason(
        category="SO_CLOSE", code=payload.reason_code, note=payload.reason_note or payload.note,
        plant_id=order.plant_id, token=token_of(current_user), what="closing the order",
    )
    return choice.code, choice.label, choice.note or ""


def _end_hold(order: SalesOrder, *, action: str = "ENDED_BY_CANCEL", by: Optional[str] = None,
              code: Optional[str] = None, label: Optional[str] = None, note: Optional[str] = None) -> None:
    """Cancel / short close also ends a customer hold: the hold qty is released back to the lines.
    The hold history keeps that the hold ended and why."""
    if order.held_at is None:
        return
    append_hold_history(order, action, by=by, code=code, label=label, note=note)
    for line in order.lines:
        line.hold_qty = 0.0
    try:
        order.status = SalesOrderStatus(order.hold_prev_status or SalesOrderStatus.APPROVED.value)
    except ValueError:
        order.status = SalesOrderStatus.APPROVED
    order.hold_reason = None
    order.hold_reason_code = None
    order.held_at = None
    order.held_by = None
    order.hold_prev_status = None


def _emit_closure_audit(current_user: dict, plant_id: str, order: SalesOrder, event_type: str, summary: str, payload: dict) -> None:
    try:
        from ..utils.audit_client import emit_audit_event
        emit_audit_event(
            token=current_user.get("token", ""),
            event_type=event_type,
            entity_type="sales_order",
            entity_id=str(order.id),
            plant_id=str(plant_id),
            actor_role=str((current_user.get("roles") or ["Sales"])[0]),
            actor_email=current_user.get("sub"),
            summary=summary,
            payload={"order_no": order.order_no, **payload},
        )
    except Exception:
        pass


@router.post("/{order_id}/cancel", response_model=SalesOrderResponse)
def cancel_sales_order(
    order_id: uuid.UUID,
    payload: SalesOrderClosurePayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(CLOSURE_ROLES)),
):
    """Cancel the whole order with a reason code. Only while nothing is released or dispatched."""
    code, label, note = _closure_reason(payload, db, order_id, plant_id, current_user)
    order = _lock_order_for_closure(db, order_id, plant_id)
    option = closure_options(order)["cancel"]
    if not option["allowed"]:
        raise HTTPException(status_code=409, detail=option["reason"])
    _end_hold(order, action="ENDED_BY_CANCEL", by=current_user.get("sub", "unknown"), code=code, label=label, note=note)
    # A lot whose job card was never made goes with the order, so a later sync cannot revive it.
    cancel_stuck_lots(order.lines, f"Order cancelled before its job card was made ({code})")
    for line in order.lines:
        for row in line.delivery_schedules or []:
            if str(row.status or "").lower() != "delivered":
                row.status = "cancelled"
                row.updated_at = datetime.utcnow()
    order.status = SalesOrderStatus.CLOSED
    order.closure_kind = CLOSURE_CANCELLED
    order.closure_reason_code = code
    order.closure_reason = label[:200]
    order.closure_note = note or None
    order.closure_by = current_user.get("sub", "unknown")
    order.closure_at = datetime.utcnow()
    db.commit()
    total = sum(float(line.qty or 0.0) for line in order.lines)
    _emit_closure_audit(
        current_user, plant_id, order, "sales_order_cancelled",
        f"Sales order {order.order_no} cancelled ({total:,.0f} pcs) — {code} {label}".strip(),
        {"reason_code": code, "reason": label, "note": note, "qty": total},
    )
    return _serialize_order(_load_scoped_order(db, order_id, plant_id))


@router.post("/{order_id}/short-close", response_model=SalesOrderResponse)
def short_close_sales_order(
    order_id: uuid.UUID,
    payload: SalesOrderClosurePayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(CLOSURE_ROLES)),
):
    """Drop the balance not yet released, with a reason code. Released job cards finish; the order then closes."""
    code, label, note = _closure_reason(payload, db, order_id, plant_id, current_user)
    order = _lock_order_for_closure(db, order_id, plant_id)
    option = closure_options(order)["short_close"]
    if not option["allowed"]:
        raise HTTPException(status_code=409, detail=option["reason"])
    _end_hold(order, action="ENDED_BY_SHORT_CLOSE", by=current_user.get("sub", "unknown"), code=code, label=label, note=note)
    dropped = _drop_unreleased_balance(order)
    order.closure_kind = CLOSURE_SHORT_CLOSED
    order.closure_reason_code = code
    order.closure_reason = label[:200]
    order.closure_note = note or None
    order.closure_by = current_user.get("sub", "unknown")
    order.closure_at = datetime.utcnow()
    order.notes = "\n".join(text_ for text_ in [order.notes, f"Short-closed: {dropped:,.0f} pcs not released were dropped ({code})."] if text_)
    db.commit()
    _emit_closure_audit(
        current_user, plant_id, order, "sales_order_short_closed",
        f"Sales order {order.order_no} short-closed: {dropped:,.0f} pcs dropped — {code} {label}".strip(),
        {"reason_code": code, "reason": label, "note": note, "dropped_qty": dropped},
    )
    return _serialize_order(_load_scoped_order(db, order_id, plant_id))


def _drop_unreleased_balance(order: SalesOrder) -> float:
    """Reduce every line to what is on job cards or dispatched; trim call-offs and colour splits to match.

    Then the order status follows: closed when everything left is dispatched.
    """
    # A lot whose job card was never made is not on a job card: it is dropped with the balance.
    cancel_stuck_lots(order.lines, "Order short-closed before its job card was made")
    dropped = 0.0
    for line, drop in lines_after_drop(order.lines):
        line.qty = round(float(line.qty or 0.0) - drop, 4)
        line.short_closed_qty = round(float(getattr(line, "short_closed_qty", 0.0) or 0.0) + drop, 4)
        dropped += drop
        trim_schedules(line, float(line.qty or 0.0))
        if bool(getattr(line, "parchment_required", False)):
            kept = shrink_colour_splits(line, _line_splits(line), released_by_color(line.release_lots or []))
            if kept is not None:
                _write_line_splits(line, kept)
    total = sum(float(line.qty or 0.0) for line in order.lines)
    fulfilled = sum(float(line.fulfilled_qty or 0.0) for line in order.lines)
    if total - fulfilled <= 1e-6:
        order.status = SalesOrderStatus.CLOSED
    else:
        _sync_release_status(order)
        _sync_order_status(order)
    return round(dropped, 4)


def self_approval_role(current_user: dict) -> Optional[str]:
    """The real role that lets this login approve its own order: "Owner" or "Admin", else None.

    Real roles are the assigned ones (``actual_roles`` on a switched-role session), never the role
    the session is acting as."""
    raw = current_user.get("actual_roles") or current_user.get("roles") or []
    real = {str(role).strip() for role in (raw if isinstance(raw, (list, tuple, set)) else [raw]) if str(role or "").strip()}
    if "Owner" in real:
        return "Owner"
    if "Admin" in real:
        return "Admin"
    return None


@router.post("/{order_id}/approve", response_model=ActionResponse)
def approve_sales_order(
    order_id: uuid.UUID,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin", "Sales", "Planner"])),
):
    order = (
        db.query(SalesOrder)
        .options(joinedload(SalesOrder.lines))
        .filter(SalesOrder.id == order_id, SalesOrder.plant_id == plant_id)
        .first()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Sales order not found")

    if order.status not in [SalesOrderStatus.DRAFT, SalesOrderStatus.SUBMITTED]:
        raise HTTPException(status_code=400, detail="Only draft/submitted orders can be approved")

    try:
        validate_persisted_order(order)
    except SalesCommercialError as exc:
        raise _http_commercial(exc) from exc

    actor = str(current_user.get("actual_sub") or current_user.get("sub") or "").strip().lower()
    self_role = None
    if str(order.created_by or "").strip().lower() == actor:
        # Maker-checker, except for an Owner or Admin (user decision 2026-10-30): they may approve an
        # order they entered themselves. Their real role decides; switching role does not change who you are.
        self_role = self_approval_role(current_user)
        if self_role is None:
            raise HTTPException(
                status_code=403,
                detail=(
                    f"This order was entered by {order.created_by}, so the same person cannot approve it — "
                    "switching role does not change who you are. Another Sales or Planner user, the Owner or an Admin approves it."
                ),
            )
    order.status = SalesOrderStatus.APPROVED
    order.approved_by = actor
    order.approved_at = datetime.utcnow()
    order.self_approved_role = self_role
    db.commit()

    try:
        from ..utils.audit_client import emit_audit_event
        emit_audit_event(
            token=current_user.get("token", ""),
            event_type="sales_order_approved",
            entity_type="sales_order",
            entity_id=str(order.id),
            plant_id=str(plant_id),
            actor_role=str((current_user.get("roles") or ["?"])[0]),
            actor_email=current_user.get("sub"),
            summary=f"Sales order {order.order_no} approved" + (f" by the same person ({self_role})" if self_role else ""),
        )
    except Exception:
        pass

    return {
        "message": "Sales order approved",
        "order_id": order.id,
        "status": order.status.value,
    }


@router.post("/{order_id}/release", response_model=ActionResponse)
def release_sales_order(
    order_id: uuid.UUID,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin", "Sales", "Planner"])),
):
    order = db.query(SalesOrder).filter(
        SalesOrder.id == order_id, SalesOrder.plant_id == plant_id
    ).first()
    if not order:
        raise HTTPException(status_code=404, detail="Sales order not found")

    if order.status != SalesOrderStatus.APPROVED:
        raise HTTPException(status_code=400, detail="Only approved orders can be released")
    # No order is "released" without its quantity actually standing in a winder queue:
    # every line goes through line release (one color + one winder per job card).
    pending_lines = [
        int(line.line_no or 0)
        for line in order.lines
        if float(line.qty or 0.0) - float(getattr(line, "hold_qty", 0.0) or 0.0) - _released_qty(line) > 1e-6
    ]
    if pending_lines:
        raise HTTPException(
            status_code=400,
            detail=(
                "Release each line with its color and winder queue first "
                f"(unreleased: line {', '.join(str(n) for n in pending_lines)})."
            ),
        )

    order.status = SalesOrderStatus.RELEASED
    order.released_by = current_user.get("sub")
    order.released_at = datetime.utcnow()
    db.commit()

    try:
        from ..utils.audit_client import emit_audit_event
        emit_audit_event(
            token=current_user.get("token", ""),
            event_type="sales_order_released",
            entity_type="sales_order",
            entity_id=str(order.id),
            plant_id=str(plant_id),
            actor_role=str((current_user.get("roles") or ["?"])[0]),
            actor_email=current_user.get("sub"),
            summary=f"Sales order {order.order_no} released",
        )
    except Exception:
        pass

    return {
        "message": "Sales order released",
        "order_id": order.id,
        "status": order.status.value,
    }


@router.get("/lines/{line_id}", response_model=SalesOrderLineResponse)
def get_sales_order_line(
    line_id: uuid.UUID,
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(get_current_user),
):
    query = apply_plant_scope(
        db.query(SalesOrderLine)
        .join(SalesOrder)
        .options(joinedload(SalesOrderLine.release_lots))
        .filter(SalesOrderLine.id == line_id),
        SalesOrder.plant_id,
        plant_scope,
    )
    line = query.first()
    if not line:
        raise HTTPException(status_code=404, detail="Sales order line not found")
    return _serialize_line(line)


@router.post("/lines/{line_id}/release", response_model=SalesOrderReleaseLotResponse)
def release_sales_order_line(
    line_id: uuid.UUID,
    payload: SalesOrderLineReleasePayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin", "Sales", "Planner"])),
):
    try:
        lot, order_id = _release_line_in_transaction(db, line_id, payload, plant_id, current_user)
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(lot)
    return _lot_payload(lot, order_id)


def _release_line_in_transaction(db: Session, line_id: uuid.UUID, payload: SalesOrderLineReleasePayload, plant_id: str, current_user: dict):
    """One release lot, flushed but not committed: the caller commits (a whole batch commits once)."""
    # Lock the quantity-owning line row for the duration of the transaction so
    # concurrent or retried releases serialize instead of each reading a stale
    # unreleased balance and inserting a lot (audit finding S04 — over-allocation).
    # FOR UPDATE OF sales_order_lines locks only the fulfillment row; a joinedload
    # of the nullable release_lots side would make PostgreSQL reject the lock.
    line = (
        db.query(SalesOrderLine)
        .join(SalesOrder)
        .options(joinedload(SalesOrderLine.sales_order))
        .filter(SalesOrderLine.id == line_id, SalesOrder.plant_id == plant_id)
        .with_for_update(of=SalesOrderLine)
        .first()
    )
    if not line:
        raise HTTPException(status_code=404, detail="Sales order line not found")

    order = line.sales_order
    if order.status not in [
        SalesOrderStatus.APPROVED,
        SalesOrderStatus.RELEASED,
        SalesOrderStatus.PARTIALLY_RELEASED,
        SalesOrderStatus.PARTIALLY_DISPATCHED,
    ]:
        raise HTTPException(status_code=400, detail="Only approved or released sales orders can release line quantities")

    if payload.release_qty <= 0:
        raise HTTPException(status_code=400, detail="Release quantity must be positive")

    release_lot_id = payload.release_lot_id or uuid.uuid4()
    existing_lot = db.query(SalesOrderReleaseLot).filter(SalesOrderReleaseLot.id == release_lot_id).first()
    if existing_lot:
        if existing_lot.sales_order_line_id != line.id:
            raise HTTPException(status_code=409, detail="Release lot id already belongs to another line")
        if abs(float(existing_lot.released_qty or 0.0) - float(payload.release_qty)) > 0.0001:
            raise HTTPException(status_code=409, detail="An existing release lot quantity cannot be changed")
        if existing_lot.job_card_id and existing_lot.winder_machine_id != payload.winder_machine_id:
            raise HTTPException(status_code=409, detail="A planner-linked release lot cannot change its winder")
        if not existing_lot.job_card_id:
            existing_lot.winder_machine_id = payload.winder_machine_id
            existing_lot.product_code = (payload.product_code or line.product_code or "").strip() or None
            if payload.release_remark is not None:
                existing_lot.release_remark = " ".join(str(payload.release_remark).split()).strip()[:240] or None
            if not (existing_lot.parchment_color or "").strip() and ((payload.parchment_color or "").strip() or payload.parchment_color_id):
                # A pending lot saved before parchment became compulsory gets its colour now,
                # so its job card can be made (client 2026-10-28).
                existing_lot.parchment_color, existing_lot.parchment_color_id = _resolve_release_color(
                    line,
                    payload.parchment_color,
                    payload.parchment_color_id,
                    float(existing_lot.released_qty or 0.0),
                    exclude_lot_id=existing_lot.id,
                )
            db.flush()
        return existing_lot, order.id

    # Re-read the already-released quantity from committed rows *inside* the locked
    # transaction (not from a possibly-stale relationship snapshot) before deciding
    # whether this new lot fits within the unreleased balance.
    already_released = (
        db.query(func.coalesce(func.sum(SalesOrderReleaseLot.released_qty), 0.0))
        .filter(
            SalesOrderReleaseLot.sales_order_line_id == line.id,
            func.lower(func.coalesce(SalesOrderReleaseLot.status, "")) != "cancelled",
        )
        .scalar()
    )
    unreleased_qty = max(0.0, float(line.qty or 0.0) - float(already_released or 0.0))
    if payload.release_qty > unreleased_qty + 1e-9:
        raise HTTPException(status_code=400, detail=f"Release qty exceeds unreleased balance ({round(unreleased_qty, 2)})")

    lot_color, lot_color_id = _resolve_release_color(line, payload.parchment_color, payload.parchment_color_id, payload.release_qty)

    lot = SalesOrderReleaseLot(
        id=release_lot_id,
        sales_order_id=order.id,
        sales_order_line_id=line.id,
        released_qty=payload.release_qty,
        winder_machine_id=payload.winder_machine_id,
        product_code=(payload.product_code or line.product_code or "").strip() or None,
        parchment_color=lot_color,
        parchment_color_id=lot_color_id,
        release_remark=" ".join(str(payload.release_remark or "").split()).strip()[:240] or None,
        status="released",
        released_by=current_user.get("sub", "unknown"),
        released_by_identity=current_user.get("sub"),
        released_at=datetime.utcnow(),
    )
    db.add(lot)
    db.flush()
    if lot not in list(line.release_lots or []):
        line.release_lots.append(lot)
    _sync_release_status(order)
    order.released_by = current_user.get("sub")
    order.released_at = order.released_at or datetime.utcnow()
    db.flush()
    return lot, order.id


@router.post("/release-lots/{release_lot_id}/sync-job-card", response_model=SalesOrderReleaseLotResponse)
def sync_release_lot_job_card(
    release_lot_id: uuid.UUID,
    payload: ReleaseLotJobCardSyncPayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin", "Sales", "Planner", "PlantManager"])),
):
    lot = (
        db.query(SalesOrderReleaseLot)
        .join(SalesOrderLine)
        .join(SalesOrder)
        .options(joinedload(SalesOrderReleaseLot.line).joinedload(SalesOrderLine.sales_order))
        .filter(SalesOrderReleaseLot.id == release_lot_id, SalesOrder.plant_id == plant_id)
        .first()
    )
    if not lot:
        raise HTTPException(status_code=404, detail="Release lot not found")
    if str(lot.status or "").lower() == "cancelled" and lot.job_card_id != payload.job_card_id:
        # Cancel / short close dropped this lot because its job card never came back.
        raise HTTPException(status_code=409, detail="This release lot was cancelled with its order; its job card cannot be linked")
    lot.job_card_id = payload.job_card_id
    db.commit()
    db.refresh(lot)
    return _lot_payload(lot, lot.line.sales_order_id)


@router.post("/release-lots/{release_lot_id}/reallocate-carry-forward", response_model=SalesOrderReleaseLotResponse)
def reallocate_release_lot_carry_forward(
    release_lot_id: uuid.UUID,
    payload: ReleaseLotReallocatePayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin", "Owner", "Sales", "Planner", "PlantManager"])),
):
    """Split a release lot so a carry-forward top-up job card owns the gap qty.

    Called server-to-server from production-service when a short-close carries the
    gap forward. Total released qty across the two lots stays constant: the original
    lot shrinks to the produced portion and a new lot is minted for the gap, pointed
    at the top-up job card.
    """
    requested_lot_id = payload.release_lot_id or uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"hariom:carry-release:{payload.carry_forward_job_card_id}",
    )
    original = (
        db.query(SalesOrderReleaseLot)
        .join(SalesOrderLine)
        .join(SalesOrder)
        .options(joinedload(SalesOrderReleaseLot.line).joinedload(SalesOrderLine.sales_order))
        .filter(SalesOrderReleaseLot.id == release_lot_id, SalesOrder.plant_id == plant_id)
        .first()
    )
    if not original:
        raise HTTPException(status_code=404, detail="Release lot not found")
    # Serialize every commercial adjustment on the same line as dispatch and
    # release. Reload after the lock to prevent stale quantities losing a split.
    _locked_line(db, original.sales_order_line_id, plant_id)
    db.refresh(original)
    existing = db.query(SalesOrderReleaseLot).filter(SalesOrderReleaseLot.id == requested_lot_id).first()
    if existing:
        if (existing.job_card_id != payload.carry_forward_job_card_id
                or existing.sales_order_line_id != original.sales_order_line_id
                or existing.sales_order_id != original.sales_order_id):
            raise HTTPException(status_code=409, detail="Carry-forward release lot id belongs to another source or job card")
        if abs(float(existing.released_qty or 0.0) - float(payload.gap_qty)) > 0.0001:
            raise HTTPException(status_code=409, detail="Carry-forward release lot was already used with a different quantity")
        if existing.source_release_lot_id is None:
            # Older V2 carry-forward IDs cryptographically bind the parent card
            # and gap. This proof permits recovery after a pre-upgrade Sales
            # commit; a same-line sibling or arbitrary historical split cannot
            # claim provenance merely by presenting the same child lot ID.
            expected_child = uuid.uuid5(uuid.NAMESPACE_URL,
                f"hariom:carry:{original.job_card_id}:{float(payload.gap_qty):.4f}")
            expected_lot = uuid.uuid5(uuid.NAMESPACE_URL, f"hariom:carry-release:{expected_child}")
            if (original.job_card_id is None or existing.job_card_id != expected_child
                    or existing.id != expected_lot):
                raise HTTPException(409, "Historical release-lot source cannot be verified for this replay")
            existing.source_release_lot_id = original.id
            db.commit()
            db.refresh(existing)
        elif existing.source_release_lot_id != release_lot_id:
            raise HTTPException(409, "Carry-forward release lot belongs to another source release lot")
        return _lot_payload(existing, existing.sales_order_id)
    if str(original.status or "").lower() in {"cancelled", "short_closed"}:
        raise HTTPException(409, "This release lot is already closed")
    if float(payload.gap_qty) > float(original.released_qty or 0) + 0.0001:
        raise HTTPException(409, "The carry-forward quantity exceeds the source release allocation")

    shrunk_qty, gap_qty = carry_forward_lot_split(original.released_qty, payload.gap_qty)
    original.released_qty = shrunk_qty

    new_lot = SalesOrderReleaseLot(
        id=requested_lot_id,
        source_release_lot_id=original.id,
        sales_order_id=original.sales_order_id,
        sales_order_line_id=original.sales_order_line_id,
        product_code=original.product_code,
        released_qty=gap_qty,
        winder_machine_id=original.winder_machine_id,
        job_card_id=payload.carry_forward_job_card_id,
        parchment_color=getattr(original, "parchment_color", None),
        parchment_color_id=getattr(original, "parchment_color_id", None),
        status="released",
        released_by=current_user.get("sub", "unknown"),
        released_by_identity=current_user.get("sub"),
        released_at=datetime.utcnow(),
    )
    db.add(new_lot)
    db.commit()
    db.refresh(new_lot)

    try:
        from ..utils.audit_client import emit_audit_event
        emit_audit_event(
            token=current_user.get("token", ""),
            event_type="release_lot_reallocated_carry_forward",
            entity_type="sales_order_release_lot",
            entity_id=str(new_lot.id),
            plant_id=str(plant_id),
            actor_role=str((current_user.get("roles") or ["?"])[0]),
            actor_email=current_user.get("sub"),
            summary=(
                f"Split release lot {release_lot_id} for carry-forward: "
                f"{round(gap_qty, 2)} pcs reallocated to job card "
                f"{payload.carry_forward_job_card_id} (new lot {new_lot.id})."
            ),
        )
    except Exception as exc:  # pragma: no cover - audit is best-effort
        logger.warning("Failed to emit release_lot_reallocated_carry_forward audit event: %s", exc)

    return _lot_payload(new_lot, original.sales_order_id)


def _emit_lot_audit(current_user: dict, plant_id: str, event_type: str, lot: SalesOrderReleaseLot, summary: str, payload: dict) -> None:
    try:
        from ..utils.audit_client import emit_audit_event
        emit_audit_event(
            token=current_user.get("token", ""),
            event_type=event_type,
            entity_type="sales_order_release_lot",
            entity_id=str(lot.id),
            plant_id=str(plant_id),
            actor_role=str((current_user.get("roles") or ["?"])[0]),
            actor_email=current_user.get("sub"),
            summary=summary,
            payload={**payload, "sales_order_id": str(lot.sales_order_id), "sales_order_line_id": str(lot.sales_order_line_id)},
        )
    except Exception as exc:  # pragma: no cover - audit is best-effort
        logger.warning("Failed to emit %s audit event: %s", event_type, exc)


def _locked_line(db: Session, line_id: uuid.UUID, plant_id: str) -> SalesOrderLine:
    line = (
        db.query(SalesOrderLine)
        .join(SalesOrder)
        .options(joinedload(SalesOrderLine.sales_order))
        .filter(SalesOrderLine.id == line_id, SalesOrder.plant_id == plant_id)
        .with_for_update(of=SalesOrderLine)
        .first()
    )
    if not line:
        raise HTTPException(status_code=404, detail="Sales order line not found")
    return line


@router.put("/lines/{line_id}/colors", response_model=SalesOrderLineResponse)
def update_line_colors(
    line_id: uuid.UUID,
    payload: LineColorsPayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin", "Sales", "Planner", "PlantManager"])),
):
    """Edit a line's color breakup at any time before close; never below what is released per color."""
    line = _locked_line(db, line_id, plant_id)
    order = line.sales_order
    if order.status == SalesOrderStatus.CLOSED:
        raise HTTPException(status_code=400, detail="Closed orders cannot change colors")
    if not bool(line.parchment_required):
        raise HTTPException(status_code=400, detail="This line has no parchment; there is no color to split")
    before = color_summary(line.qty, _line_splits(line), released_by_color(line.release_lots or []))
    try:
        splits = normalize_color_splits(payload.color_splits, line_qty=float(line.qty or 0.0), line_no=int(line.line_no or 0) or None)
        validate_splits_cover_releases(splits, released_by_color(line.release_lots or []), line_no=int(line.line_no or 0) or None)
    except ColorAllocationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _write_line_splits(line, splits)
    db.commit()
    db.refresh(line)
    try:
        from ..utils.audit_client import emit_audit_event
        emit_audit_event(
            token=current_user.get("token", ""),
            event_type="sales_order_line_colors_updated",
            entity_type="sales_order",
            entity_id=str(order.id),
            plant_id=str(plant_id),
            actor_role=str((current_user.get("roles") or ["?"])[0]),
            actor_email=current_user.get("sub"),
            summary=f"{order.order_no} line {int(line.line_no or 0)} colors: " + ", ".join(f"{split.color} {split.qty:,.0f}" for split in splits),
            payload={"line_id": str(line.id), "before": before, "after": [split.__dict__ | {"color_id": str(split.color_id) if split.color_id else None} for split in splits]},
        )
    except Exception:
        pass
    return _serialize_line(line)


@router.post("/release-lots/{release_lot_id}/amend", response_model=SalesOrderReleaseLotResponse)
def amend_release_lot(
    release_lot_id: uuid.UUID,
    payload: ReleaseLotAmendPayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin", "Planner", "PlantManager", "Sales"])),
):
    """Change qty/color of a release lot whose job card is still unscheduled (called by production)."""
    lot = db.query(SalesOrderReleaseLot).filter(SalesOrderReleaseLot.id == release_lot_id).first()
    if not lot:
        raise HTTPException(status_code=404, detail="Release lot not found")
    line = _locked_line(db, lot.sales_order_line_id, plant_id)
    if lot.job_card_id and lot.job_card_id != payload.job_card_id:
        raise HTTPException(status_code=409, detail="Release lot belongs to another job card")
    if str(lot.status or "").lower() == "cancelled":
        raise HTTPException(status_code=409, detail="Release lot is cancelled")
    new_qty = float(payload.release_qty if payload.release_qty is not None else lot.released_qty or 0.0)
    others = sum(float(row.released_qty or 0.0) for row in (line.release_lots or []) if row.id != lot.id and str(row.status or "").lower() != "cancelled")
    if new_qty > float(line.qty or 0.0) - others + 1e-6:
        raise HTTPException(
            status_code=400,
            detail=f"Only {max(0.0, float(line.qty or 0.0) - others):,.0f} pcs of this line are free to release",
        )
    before = {"release_qty": lot.released_qty, "parchment_color": lot.parchment_color}
    color_name = payload.parchment_color if payload.parchment_color is not None else lot.parchment_color
    color_id = payload.parchment_color_id if payload.parchment_color is not None else lot.parchment_color_id
    if (color_name or "").strip() or color_id is not None:
        lot.parchment_color, lot.parchment_color_id = _resolve_release_color(line, color_name, color_id, new_qty, exclude_lot_id=lot.id)
    # else: a card released before parchment became compulsory (28 Oct) has no colour. Changing
    # its quantity keeps it as it was released; the compulsory colour applies to new releases only.
    # The line's free quantity was already checked above.
    lot.released_qty = round(new_qty, 4)
    _sync_release_status(line.sales_order)
    db.commit()
    db.refresh(lot)
    _emit_lot_audit(
        current_user,
        plant_id,
        "release_lot_amended",
        lot,
        f"Job card lot changed: {before['release_qty']:,.0f} {before['parchment_color'] or ''} -> {lot.released_qty:,.0f} {lot.parchment_color or ''}".strip(),
        {"before": before, "after": {"release_qty": lot.released_qty, "parchment_color": lot.parchment_color}, "job_card_id": str(payload.job_card_id), "reason": payload.reason},
    )
    return _lot_payload(lot, lot.sales_order_id)


@router.post("/release-lots/{release_lot_id}/return-balance", response_model=SalesOrderReleaseLotResponse)
def return_release_lot_balance(
    release_lot_id: uuid.UUID,
    payload: ReleaseLotReturnPayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin", "Planner", "PlantManager"])),
):
    """Force-close: shrink the lot to what was made; the rest becomes unreleased on the line again.

    Idempotent per job card: replaying the same return is a no-op.
    """
    lot = db.query(SalesOrderReleaseLot).filter(SalesOrderReleaseLot.id == release_lot_id).first()
    if not lot:
        raise HTTPException(status_code=404, detail="Release lot not found")
    line = _locked_line(db, lot.sales_order_line_id, plant_id)
    if lot.job_card_id and lot.job_card_id != payload.job_card_id:
        raise HTTPException(status_code=409, detail="Release lot belongs to another job card")
    returned = round(float(payload.returned_qty or 0.0), 4)
    closed_order = str(getattr(line.sales_order, "closure_kind", "") or "").upper() in (CLOSURE_SHORT_CLOSED, CLOSURE_CANCELLED)
    if abs(float(lot.returned_qty or 0.0) - returned) <= 1e-6 and returned > 0:
        return {**_lot_payload(lot, lot.sales_order_id), "balance_dropped": closed_order}
    if float(lot.returned_qty or 0.0) > 0:
        raise HTTPException(status_code=409, detail="A different balance was already returned for this job card")
    if returned > float(lot.released_qty or 0.0) + 1e-6:
        raise HTTPException(status_code=400, detail="Cannot return more than the lot released")
    lot.released_qty = round(float(lot.released_qty or 0.0) - returned, 4)
    lot.returned_qty = returned
    lot.returned_reason = payload.reason
    lot.returned_reason_code = (payload.reason_code or "").strip().upper() or None
    lot.returned_reason_label = payload.reason_label
    lot.returned_reason_note = payload.reason_note
    lot.status = "cancelled" if lot.released_qty <= 1e-6 else "short_closed"
    order = line.sales_order
    if order.status in (SalesOrderStatus.RELEASED, SalesOrderStatus.PARTIALLY_RELEASED):
        if sum(_released_qty(row) for row in order.lines) <= 1e-6:
            order.status = SalesOrderStatus.APPROVED
        else:
            order.status = SalesOrderStatus.PARTIALLY_RELEASED
    if str(getattr(order, "closure_kind", "") or "").upper() == CLOSURE_SHORT_CLOSED:
        # The order was short-closed: the handed-back balance is dropped, not released again.
        _drop_unreleased_balance(order)
    db.commit()
    db.refresh(lot)
    _emit_lot_audit(
        current_user,
        plant_id,
        "release_lot_balance_returned",
        lot,
        f"Force-close returned {returned:,.0f} pcs {lot.parchment_color or ''} to the order; job card keeps {lot.released_qty:,.0f} pcs".strip()
        + (f" — {payload.reason_label}" if payload.reason_label else ""),
        {"returned_qty": returned, "kept_qty": lot.released_qty, "job_card_id": str(payload.job_card_id), "reason": payload.reason,
         "reason_code": lot.returned_reason_code, "reason_label": payload.reason_label, "reason_note": payload.reason_note},
    )
    return {**_lot_payload(lot, lot.sales_order_id), "balance_dropped": closed_order}


def _short_close_reason_text(code: str, label: Optional[str], note: Optional[str]) -> str:
    """"Label (CODE) — note" for the order notes line; just the code when production sent no label (older caller)."""
    label = (label or "").strip()
    note = (note or "").strip()
    text = f"{label} ({code})" if label else code
    return f"{text} — {note}" if note else text


@router.post("/lines/{line_id}/short-close", response_model=SalesOrderLineResponse)
def short_close_sales_order_line(
    line_id: uuid.UUID,
    payload: SalesOrderLineShortClosePayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin", "Owner", "Sales", "Planner", "PlantManager"])),
):
    """Reduce a sales line/release lot after production short-closes the gap."""
    line = _locked_line(db, line_id, plant_id)
    db.refresh(line)
    db.expire(line, ["release_lots"])

    reason = (payload.reason_code or "").strip().upper()
    if not reason:
        raise HTTPException(status_code=422, detail="reason_code is required")

    active_lots = [
        lot for lot in getattr(line, "release_lots", [])
        if str(lot.status or "").lower() != "cancelled"
    ]
    matched_lot = next((lot for lot in active_lots if str(lot.job_card_id) == str(payload.job_card_id)), None)
    if payload.expected_release_qty is not None:
        if matched_lot is None:
            raise HTTPException(409, "The job card's exact release lot was not found on this sales line")
        expected = float(payload.expected_release_qty)
        kept = float(payload.produced_qty)
        if kept >= expected or abs(expected - kept - float(payload.gap_qty)) > 0.0001:
            raise HTTPException(422, "The shortage must equal original allocation minus final QC accepted quantity")
        current = float(matched_lot.released_qty or 0)
        if str(matched_lot.status or "").lower() == "short_closed":
            if abs(current - kept) <= 0.0001:
                return _serialize_line(line)
            raise HTTPException(409, "This job card was already short-closed to a different quantity")
        if abs(current - expected) > 0.0001:
            raise HTTPException(409, "The source release allocation changed before short-close")
        matched_lot.released_qty = round(kept, 4)
        matched_lot.status = "short_closed"
    else:
        # Preserve the legacy stage-level short-close contract.
        if matched_lot is None and active_lots:
            matched_lot = sorted(active_lots, key=lambda lot: lot.created_at or datetime.min)[-1]
        if matched_lot is not None:
            matched_lot.released_qty = max(0.0, round(float(matched_lot.released_qty or 0.0) - float(payload.gap_qty or 0.0), 4))
            if matched_lot.released_qty <= 0.0001:
                matched_lot.status = "short_closed"

    released_after = sum(
        float(lot.released_qty or 0.0)
        for lot in active_lots
        if str(lot.status or "").lower() != "cancelled"
    )
    old_qty = float(line.qty or 0.0)
    requested_qty = max(0.0, old_qty - float(payload.gap_qty or 0.0))
    line.qty = round(max(float(line.fulfilled_qty or 0.0), released_after, requested_qty), 4)
    order = line.sales_order
    note = (
        f"Short-closed line {int(line.line_no or 0)} by {round(float(payload.gap_qty or 0.0), 2)} pcs "
        f"from job card {payload.job_card_id} ({_short_close_reason_text(reason, payload.reason_label, payload.reason_note)})."
    )
    extra_notes = payload.notes if (payload.notes or "").strip() != (payload.reason_note or "").strip() else None
    order.notes = "\n".join([text for text in [order.notes, note, extra_notes] if text])
    _sync_release_status(order)
    _sync_order_status(order)
    db.commit()
    db.refresh(line)

    try:
        from ..utils.audit_client import emit_audit_event
        emit_audit_event(
            token=current_user.get("token", ""),
            event_type="sales_order_line_short_closed",
            entity_type="sales_order_line",
            entity_id=str(line.id),
            plant_id=str(plant_id),
            actor_role=str((current_user.get("roles") or ["?"])[0]),
            actor_email=current_user.get("sub"),
            summary=note,
        )
    except Exception:
        pass

    return _serialize_line(line)


def _exact_dispatch_replay(db: Session, line: SalesOrderLine, ref: Optional[str], qty: float):
    if not ref:
        return None
    existing = db.query(SalesOrderDispatchLog).filter(SalesOrderDispatchLog.dispatch_line_ref == ref).first()
    if existing and (existing.line_id != line.id or not isclose(float(existing.qty), float(qty), rel_tol=0, abs_tol=1e-9)):
        raise HTTPException(status_code=409, detail="Dispatch reference was already used for another line or quantity")
    return existing


@router.post("/lines/{line_id}/validate-dispatch", response_model=DispatchValidationResponse)
def validate_dispatch_for_line(
    line_id: uuid.UUID,
    payload: DispatchValidationPayload,
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(get_current_user),
):
    line = apply_plant_scope(
        db.query(SalesOrderLine)
        .join(SalesOrder)
        .options(joinedload(SalesOrderLine.sales_order))
        .filter(SalesOrderLine.id == line_id),
        SalesOrder.plant_id,
        plant_scope,
    )
    line = line.first()
    if not line:
        raise HTTPException(status_code=404, detail="Sales order line not found")

    order = line.sales_order
    if payload.approved_spec_id and line.approved_spec_id != payload.approved_spec_id:
        raise HTTPException(status_code=400, detail="Spec mismatch for this sales order line")

    # A receiver may commit fulfillment and lose its response. Recognize the
    # exact immutable shipment before checking the now-reduced commercial balance.
    replay = _exact_dispatch_replay(db, line, payload.dispatch_line_ref, payload.qty)
    if replay:
        return {"order_id": order.id, "order_status": order.status.value,
                "line_id": line.id, "qty": payload.qty,
                "remaining_qty": max(0.0, line.qty - line.fulfilled_qty), "valid": True}
    if order.status not in [
        SalesOrderStatus.RELEASED,
        SalesOrderStatus.PARTIALLY_RELEASED,
        SalesOrderStatus.PARTIALLY_DISPATCHED,
    ]:
        raise HTTPException(status_code=400, detail="Sales order line not released for dispatch")

    remaining = max(0.0, line.qty - line.fulfilled_qty)
    if payload.qty > remaining:
        raise HTTPException(status_code=400, detail=f"Dispatch qty exceeds remaining qty ({remaining})")

    return {
        "order_id": order.id,
        "order_status": order.status.value,
        "line_id": line.id,
        "qty": payload.qty,
        "remaining_qty": remaining,
        "valid": True,
    }


@router.post("/lines/{line_id}/record-dispatch")
def record_dispatch_for_line(
    line_id: uuid.UUID,
    payload: RecordDispatchPayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin", "Owner", "Dispatch"])),
):
    # The reference is globally unique. Serialize even requests for different
    # lines so a collision becomes an explicit replay conflict, never a 500.
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
               {"key": "sales-dispatch-ref:" + payload.dispatch_line_ref})
    line = (
        db.query(SalesOrderLine)
        .join(SalesOrder)
        .filter(SalesOrderLine.id == line_id, SalesOrder.plant_id == plant_id)
        # Lock only the fulfillment row. Locking a joinedload-generated outer
        # join also tries to lock nullable dispatch-log rows, which PostgreSQL
        # rejects and would make every real dispatch fail after inventory posts.
        .with_for_update(of=SalesOrderLine)
        .first()
    )
    if not line:
        raise HTTPException(status_code=404, detail="Sales order line not found")

    existing_log = _exact_dispatch_replay(db, line, payload.dispatch_line_ref, payload.qty)
    if existing_log:
        return {
            "message": "Dispatch already recorded",
            "line_id": str(line.id),
            "dispatch_line_ref": payload.dispatch_line_ref,
            "fulfilled_qty": line.fulfilled_qty,
            "remaining_qty": max(0.0, line.qty - line.fulfilled_qty),
        }

    remaining = max(0.0, line.qty - line.fulfilled_qty)
    if payload.qty > remaining:
        raise HTTPException(status_code=400, detail=f"Dispatch qty exceeds remaining qty ({remaining})")

    line.fulfilled_qty = line.fulfilled_qty + payload.qty
    db.add(
        SalesOrderDispatchLog(
            line_id=line.id,
            dispatch_line_ref=payload.dispatch_line_ref,
            qty=payload.qty,
        )
    )

    _sync_order_status(line.sales_order)

    db.commit()
    db.refresh(line)
    db.refresh(line.sales_order)

    return {
        "message": "Dispatch recorded",
        "line_id": str(line.id),
        "dispatch_line_ref": payload.dispatch_line_ref,
        "fulfilled_qty": line.fulfilled_qty,
        "remaining_qty": max(0.0, line.qty - line.fulfilled_qty),
        "order_status": line.sales_order.status.value,
    }
