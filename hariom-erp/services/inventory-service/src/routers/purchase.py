from __future__ import annotations

import logging
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
from typing import Any, Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, or_
from sqlalchemy.orm import Session, object_session, selectinload
from sqlalchemy.orm.attributes import flag_modified

from ..database import get_db
from ..models import (
    DocumentSeries,
    ItemMaster,
    PurchaseLineSchedule,
    PurchaseOrder,
    PurchaseRequisition,
    PurchaseApprovalDecision,
    ProcurementPlanEntry,
    PurchaseOrderLine,
    PurchaseOrderRevision,
    PurchaseOrderRevisionLine,
    PurchaseDeliverySchedule,
    PurchaseReceipt,
    PurchaseReceiptLine,
    StockBatch,
)
from ..services.po_qualifier import parse_po_qualifier, qualifier_conflicts_item
from ..services.purchase_workbook import (
    commit_workbook,
    preview_workbook,
    resolve_po_issuer,
)
from ..services.supplier_schedule import (
    active_scheduled_qty,
    allocate_receipt_to_schedule,
    serialize_schedule,
)
from ..services.procurement import canonical_hash, po_number
from ..services.books import ist_today
from ..services.procurement_documents import render_purchase_order_pdf
from ..services import rm_calendar
from ..utils.plain_validation import PlainValidationRoute
from ..services.open_orders import fully_moved as open_po_fully_moved, moved_out_kg as open_po_moved_kg, po_status_words as open_po_words
from ..utils.audit_client import emit_audit_event
from ..reasons import reason_input, resolve_reason, token_of
from ..utils.auth import get_current_plant, get_current_user, is_actual_owner, require_role
from ..utils.people import people_names

_audit_logger = logging.getLogger(__name__)

router = APIRouter(prefix="/inventory/purchase", tags=["inventory-purchase"])


def _actor(current_user: dict) -> str:
    return str(
        current_user.get("actor_identity")
        or current_user.get("actual_sub")
        or current_user.get("sub")
        or "system"
    )


def _line_status(qty_ordered: float, qty_received: float, qty_rejected: float = 0.0) -> str:
    ordered = float(qty_ordered or 0.0)
    received = float(qty_received or 0.0)
    rejected = float(qty_rejected or 0.0)
    if received <= 0 and rejected <= 0:
        return "OPEN"
    accounted = received + rejected
    if rejected > 0 and received <= 0 and accounted + 1e-9 >= ordered:
        return "REJECTED"
    if accounted + 1e-9 >= ordered:
        return "CLOSED"
    return "PARTIAL"


def _po_status(line_statuses: list[str]) -> str:
    if line_statuses and all(status == "CLOSED" for status in line_statuses):
        return "RECEIVED"
    if any(status in {"PARTIAL", "CLOSED", "REJECTED"} for status in line_statuses):
        return "PARTIALLY_RECEIVED"
    return "APPROVED"


def _settle_line_status(line: Any) -> str:
    """A PO line's status from what it holds, with the receipt rule: received plus short-closed covers the order = CLOSED."""
    ordered = float(line.qty_ordered or 0.0)
    received = float(line.qty_received or 0.0)
    short = float(line.qty_short_closed or 0.0)
    rejected = float(getattr(line, "qty_rejected", 0.0) or 0.0)
    if received + short + 1e-9 >= ordered and (received > 0 or short > 0):
        return "CLOSED"
    if rejected > 0 and received <= 0 and rejected + short + 1e-9 >= ordered:
        return "REJECTED"
    if received > 0 or short > 0 or rejected > 0:
        return "PARTIAL"
    return "OPEN"


def _approved_po_status(order: Any) -> str:
    """Status of an approved PO from its lines (same rule as a GRN posting), so an approval after a
    revision that left nothing open does not leave the PO stuck at APPROVED."""
    lines = list(order.lines or [])
    for line in lines:
        line.line_status = _settle_line_status(line)
    if lines and all(line.line_status == "CLOSED" for line in lines):
        received_all = all(float(line.qty_received or 0) + 1e-9 >= float(line.qty_ordered or 0) for line in lines)
        return "RECEIVED" if received_all else "SHORT_CLOSED"
    return _po_status([line.line_status for line in lines])


def _receipt_status(qc_statuses: list[str]) -> str:
    statuses = [status.upper() for status in qc_statuses]
    if any(status == "HOLD" for status in statuses):
        return "QC_HOLD"
    if any(status == "PENDING" for status in statuses):
        return "QC_PENDING"
    if statuses and all(status in {"PASS", "NOT_REQUIRED"} for status in statuses):
        return "QC_CLEARED"
    return "POSTED"


def _next_doc_no(db: Session, model, plant_id: str, field_name: str, prefix: str) -> str:
    # Transaction-scoped lock + editable NumberSeriesConfig (PR / DN).
    from ..number_series import allocate_series_no

    series_key = {"PR": "PURCHASE_REQUISITION", "DN": "DEBIT_NOTE"}.get(str(prefix or "").strip().upper())
    if series_key:
        return allocate_series_no(
            db,
            str(plant_id),
            series_key,
            exists_fn=lambda cand: db.query(model)
            .filter(model.plant_id == plant_id, getattr(model, field_name) == cand)
            .first()
            is not None,
        )

    from sqlalchemy import text
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": f"document:{plant_id}:{prefix}"})
    from zoneinfo import ZoneInfo
    date_part = datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%y%m%d")
    base = f"{prefix}-{date_part}"
    for seq in range(1, 10000):
        candidate = f"{base}-{seq:03d}"
        exists = db.query(model).filter(
            model.plant_id == plant_id,
            getattr(model, field_name) == candidate,
        ).first()
        if not exists:
            return candidate
    raise HTTPException(status_code=500, detail=f"Unable to generate {prefix} number")


def _next_purchase_order_no(db: Session, plant_id: str, category: str) -> str:
    from ..number_series import allocate_series_no

    normalized = category.strip().upper()
    series_key = "PO_RM_PM" if normalized == "RM_PM" else "PO_OTHER"
    return allocate_series_no(
        db,
        str(plant_id),
        series_key,
        exists_fn=lambda cand: db.query(PurchaseOrder.id)
        .filter(PurchaseOrder.plant_id == plant_id, PurchaseOrder.po_no == cand)
        .first()
        is not None,
    )


def _revision_snapshot(order: PurchaseOrder, lines: list[PurchaseOrderLine]) -> dict[str, Any]:
    metadata = dict(order.metadata_json or {})
    return {
        "po_no": order.po_no,
        "category": order.category,
        "supplier_id": str(order.supplier_id),
        "supplier_name": order.supplier_name_snapshot,
        "expected_date": order.expected_date.isoformat() if order.expected_date else None,
        "notes": order.notes,
        "metadata": metadata,
        "lines": [
            {
                "logical_line_id": str(line.logical_line_id),
                "source_order_line_id": str(line.id),
                "item_id": str(line.item_id),
                "qty_ordered": str(line.qty_ordered),
                "unit_rate": str(line.unit_cost),
                "uom": line.uom,
                "expected_unit_count": line.expected_unit_count,
                "received_unit_count": line.received_unit_count,
                "count_basis": line.count_basis,
                "specification": dict(line.metadata_json or {}),
            }
            for line in lines
        ],
    }


def _persist_revision(
    db: Session,
    order: PurchaseOrder,
    lines: list[PurchaseOrderLine],
    *,
    revision_no: int,
    request_id: uuid.UUID,
    actor: str,
    change_reason: Optional[str] = None,
) -> PurchaseOrderRevision:
    snapshot = _revision_snapshot(order, lines)
    revision = PurchaseOrderRevision(
        purchase_order_id=order.id,
        revision_no=revision_no,
        request_id=request_id,
        approval_state="DRAFT",
        content_hash=canonical_hash(snapshot),
        snapshot_json=snapshot,
        change_reason=change_reason,
        created_by=actor,
    )
    db.add(revision)
    db.flush()
    for line in lines:
        db.add(
            PurchaseOrderRevisionLine(
                revision_id=revision.id,
                logical_line_id=line.logical_line_id,
                source_order_line_id=line.id,
                item_id=line.item_id,
                qty_ordered=line.qty_ordered,
                unit_rate=line.unit_cost,
                uom=line.uom,
                expected_unit_count=line.expected_unit_count,
                count_basis=line.count_basis,
                specification_json=dict(line.metadata_json or {}),
                delivery_date=order.expected_date,
            )
        )
    return revision


def _current_revision(db: Session, order: PurchaseOrder, *, lock: bool = False) -> PurchaseOrderRevision:
    query = db.query(PurchaseOrderRevision).filter(
        PurchaseOrderRevision.purchase_order_id == order.id,
        PurchaseOrderRevision.revision_no == order.current_revision_no,
    )
    if lock:
        query = query.with_for_update()
    revision = query.first()
    if not revision:
        # Existing historical POs remain readable, but cannot pass a new
        # decision without a migrated evidence snapshot.
        raise HTTPException(status_code=409, detail="Purchase order revision history is unavailable; run the procurement backfill")
    return revision


class PurchaseOrderLineCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    item_id: uuid.UUID
    logical_line_id: Optional[uuid.UUID] = None
    qty_ordered: float = Field(gt=0)
    unit_cost: float = Field(ge=0)
    uom: str = Field(default="KG", pattern="^(KG|PCS|L)$")
    expected_unit_count: Optional[int] = Field(default=None, gt=0)
    count_basis: Optional[str] = Field(default=None, pattern="^(ESTIMATED|CONTRACTUAL)$")
    # Accepted for old callers but ignored: the server always stores true (C2, 30 Oct).
    incoming_qc_required: bool = True
    notes: Optional[str] = Field(default=None, max_length=500)
    description: Optional[str] = Field(default=None, max_length=500)
    width_mm: Optional[float] = Field(default=None, ge=0)
    width_tolerance_mm: Optional[float] = Field(default=None, ge=0)
    gsm: Optional[float] = Field(default=None, ge=0)
    plybond: Optional[float] = Field(default=None, ge=0)
    bulk: Optional[float] = Field(default=None, ge=0)
    cobb: Optional[str] = Field(default=None, max_length=120)
    # Reel spec on the PO line (R2, client sample PO): reel diameter (inch), BF and slitted width.
    diameter_in: Optional[float] = Field(default=None, ge=0)
    bf: Optional[float] = Field(default=None, ge=0)
    slitted_width_mm: Optional[float] = Field(default=None, ge=0)
    qualifiers: Optional[list[str]] = None
    metadata_json: Optional[dict[str, Any]] = None


SPEC_LINE_FIELDS = ("description", "width_mm", "width_tolerance_mm", "gsm", "plybond", "bulk", "cobb", "diameter_in", "bf", "slitted_width_mm")


def _line_spec(line: Any) -> dict[str, Any]:
    return {key: getattr(line, key, None) for key in SPEC_LINE_FIELDS}


class PurchaseOrderCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    po_no: Optional[str] = Field(default=None, max_length=80)
    request_id: uuid.UUID
    requisition_id: Optional[uuid.UUID] = None
    category: str = Field(default="RM_PM", pattern="^(RM_PM|OT)$")
    po_date: Optional[date] = None
    supplier_id: uuid.UUID
    supplier_name: str = Field(min_length=1, max_length=200)
    supplier_contact: Optional[str] = Field(default=None, max_length=200)
    supplier_address: Optional[str] = Field(default=None, max_length=500)
    supplier_gst_no: Optional[str] = Field(default=None, max_length=40)
    expected_date: Optional[date] = None
    notes: Optional[str] = Field(default=None, max_length=500)
    freight_terms: Optional[str] = Field(default=None, max_length=300)
    tax_terms: Optional[str] = Field(default=None, max_length=300)
    payment_terms: Optional[str] = Field(default=None, max_length=300)
    delivery_terms: Optional[str] = Field(default=None, max_length=300)
    test_report_terms: Optional[str] = Field(default=None, max_length=500)
    special_instruction: Optional[str] = Field(default=None, max_length=500)
    legal_entity: Optional[str] = Field(default=None, max_length=200)
    metadata_json: Optional[dict[str, Any]] = None
    lines: list[PurchaseOrderLineCreate] = Field(min_length=1)

    @field_validator("supplier_name")
    @classmethod
    def normalize_supplier_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("vendor is required")
        return cleaned

    @field_validator("po_no")
    @classmethod
    def reject_manual_po_number(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and value.strip():
            raise ValueError("PO number is assigned automatically by the server")
        return None


class PurchaseOrderResponse(BaseModel):
    id: uuid.UUID
    po_no: str
    category: str
    current_revision_no: int
    version: int
    po_date: Optional[str] = None
    supplier_id: uuid.UUID
    supplier_name: str
    supplier_contact: Optional[str] = None
    supplier_address: Optional[str] = None
    supplier_gst_no: Optional[str] = None
    expected_date: Optional[date]
    status: str
    notes: Optional[str]
    freight_terms: Optional[str] = None
    tax_terms: Optional[str] = None
    payment_terms: Optional[str] = None
    delivery_terms: Optional[str] = None
    test_report_terms: Optional[str] = None
    special_instruction: Optional[str] = None
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    lines: list[dict[str, Any]]
    # RM inward calendar (spec 3): where the PO came from, who scheduled / approved / sent it.
    source: str = "MANUAL"
    scheduled_by: Optional[str] = None
    scheduled_at: Optional[datetime] = None
    schedule_week: Optional[str] = None
    approved_by: Optional[str] = None
    approved_at: Optional[datetime] = None
    approval_source: Optional[str] = None
    submitted_by: Optional[str] = None
    sent_at: Optional[datetime] = None
    sent_by: Optional[str] = None
    sent_channel: Optional[str] = None
    vendor_confirmed_at: Optional[datetime] = None
    vendor_confirmed_by: Optional[str] = None
    send_check: dict[str, Any] = Field(default_factory=dict)
    # Maker-checker facts for the revision waiting for the Owner (pages hide what the server refuses).
    revision_makers: list[str] = Field(default_factory=list)
    owner_may_decide_own: bool = False
    # Dated PO (R2): the open PO it calls off, its delivery date and whether it was booked at the gate.
    open_order_id: Optional[str] = None
    open_order_no: Optional[str] = None
    delivery_date: Optional[str] = None
    unscheduled: bool = False
    # Pull next delivery (one truck): the dated POs this one's open kg were moved into.
    moved_into: list[str] = Field(default_factory=list)
    # Review N-D: "Moved into <PO>" (not "Short-closed") wherever the status shows; a fully moved PO has no amount.
    status_words: Optional[str] = None
    fully_moved: bool = False


class RevisionActionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(gt=0)
    content_hash: Optional[str] = Field(default=None, min_length=64, max_length=64)
    reason: Optional[str] = Field(default=None, max_length=1000)
    # Reject / cancel pick a code from Masters › Reason codes (owner decision 4, 1 Nov 2026).
    reason_code: Optional[str] = Field(default=None, max_length=80)
    reason_note: Optional[str] = Field(default=None, max_length=1000)


class ShortCloseLine(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    po_line_id: uuid.UUID
    qty: Optional[float] = Field(default=None, gt=0)


class ShortClosePayload(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    expected_version: int = Field(gt=0)
    reason: Optional[str] = Field(default=None, max_length=1000)
    reason_code: Optional[str] = Field(default=None, max_length=80)
    reason_note: Optional[str] = Field(default=None, max_length=1000)
    lines: list[ShortCloseLine] = Field(default_factory=list)


class PurchaseRevisionCreate(PurchaseOrderCreate):
    change_reason: Optional[str] = Field(default=None, max_length=1000)
    reason_code: Optional[str] = Field(default=None, max_length=80)
    reason_note: Optional[str] = Field(default=None, max_length=1000)
    expected_version: int = Field(gt=0)


class ReceiptQcPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    status: str = "PASS"
    notes: Optional[str] = Field(default=None, max_length=500)

    @field_validator("status")
    @classmethod
    def validate_status(cls, value: str) -> str:
        normalized = value.strip().upper()
        if normalized not in {"PASS", "HOLD"}:
            raise ValueError("status must be PASS or HOLD")
        return normalized


class SupplierScheduleRowIn(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    purchase_order_line_id: uuid.UUID
    scheduled_qty: float = Field(gt=0)
    promised_date: date
    current_date: Optional[date] = None
    confirmation_status: str = "TENTATIVE"
    notes: Optional[str] = Field(default=None, max_length=500)

    @field_validator("confirmation_status")
    @classmethod
    def validate_confirmation(cls, value: str) -> str:
        normalized = value.strip().upper()
        if normalized not in {"TENTATIVE", "CONFIRMED"}:
            raise ValueError("confirmation_status must be TENTATIVE or CONFIRMED")
        return normalized


class SupplierScheduleCommit(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    rows: list[SupplierScheduleRowIn] = Field(min_length=1)


class ReceiptScheduleAllocate(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    schedule_id: uuid.UUID
    allocated_qty: Optional[float] = Field(default=None, gt=0)


class WorkbookImportPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    source_name: str = Field(default="SEP 2026", min_length=1, max_length=120)
    sheet_name: str = Field(default="SEP 2026", min_length=1, max_length=120)
    rows: list[dict[str, Any]] = Field(default_factory=list)


class ReceiptEvidenceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str = Field(min_length=1, max_length=40)
    filename: str = Field(min_length=1, max_length=200)
    sha256: str = Field(min_length=16, max_length=128)
    content_type: Optional[str] = Field(default=None, max_length=120)
    batch_id: uuid.UUID


class RejectRemainderPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    qty_rejected: float = Field(gt=0)
    disposition: str = "REJECT"
    replacement_qty: Optional[float] = Field(default=None, gt=0)

    @field_validator("disposition")
    @classmethod
    def validate_disposition(cls, value: str) -> str:
        normalized = value.strip().upper()
        if normalized not in {"REJECT", "REPLACE"}:
            raise ValueError("disposition must be REJECT or REPLACE")
        return normalized

    # Optional RM_ISSUE reason code (owner decision 4): checked and stored when sent.
    reason_code: Optional[str] = Field(default=None, max_length=80)
    reason_note: Optional[str] = Field(default=None, max_length=1000)


def _reason_choice(payload: Any, category: str, plant_id: Any, current_user: dict, what: str, *, required: bool = True):
    """The reason picked from Masters › Reason codes (owner decision 4, 1 Nov 2026); free text alone is refused."""
    code, note = reason_input(payload)
    return resolve_reason(category=category, code=code, note=note, plant_id=plant_id,
                          token=token_of(current_user), required=required, what=what)


def _order_for_plant(db: Session, po_id: uuid.UUID, plant_id: str) -> PurchaseOrder:
    order = (
        db.query(PurchaseOrder)
        .filter(PurchaseOrder.id == po_id, PurchaseOrder.plant_id == plant_id)
        .first()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Purchase order not found")
    return order


def _po_decider_role(current_user: dict) -> Optional[str]:
    """"Owner" or "Admin" when this login may decide (approve / reject) a PO revision, else None.

    The Owner and an Admin decide POs, and may decide a revision they made or submitted themselves
    (user decision 2026-10-30). Both the real (assigned) role and the role the session acts as must be
    Owner or Admin: switching role does not change who you are."""
    def _set(raw: Any) -> set[str]:
        return {str(role).strip() for role in (raw if isinstance(raw, (list, tuple, set)) else [raw]) if str(role or "").strip()}

    real = _set(current_user.get("actual_roles") or current_user.get("roles") or [])
    acting = _set(current_user.get("roles") or [])
    if not ({"Owner", "Admin"} & acting):
        return None
    if "Owner" in real:
        return "Owner"
    if "Admin" in real:
        return "Admin"
    return None


def _owner_may_decide_own(order: PurchaseOrder) -> bool:
    """A scheduled PO is the Owner's own decision from the RM inward calendar: he may approve or reject
    a revision of it that he made or submitted himself (checker 2026-10-28: the only Owner filled a
    missing rate and nobody could then approve it). Hand-made POs keep maker-checker."""
    return order.source == "SCHEDULE"


def _decision_facts(order: PurchaseOrder) -> dict[str, Any]:
    """Who prepared and who submitted the revision waiting for the Owner, so a page never offers
    Approve / Reject to someone the server will refuse."""
    makers: list[str] = []
    if order.status == "SUBMITTED":
        session = object_session(order)
        revision = session.query(PurchaseOrderRevision).filter(
            PurchaseOrderRevision.purchase_order_id == order.id,
            PurchaseOrderRevision.revision_no == order.current_revision_no,
        ).first() if session is not None else None
        if revision is not None:
            makers = [value for value in dict.fromkeys([revision.created_by, revision.submitted_by]) if value]
    return {"revision_makers": makers, "owner_may_decide_own": _owner_may_decide_own(order)}


def _serialize_order(order: PurchaseOrder) -> dict[str, Any]:
    metadata = order.metadata_json or {}
    return {
        "id": order.id,
        "po_no": order.po_no,
        "category": order.category or "RM_PM",
        "current_revision_no": int(order.current_revision_no or 1),
        "version": int(order.version or 1),
        "po_date": metadata.get("po_date"),
        "supplier_id": order.supplier_id,
        "supplier_name": order.supplier_name_snapshot,
        "supplier_contact": metadata.get("supplier_contact"),
        "supplier_address": metadata.get("supplier_address"),
        "supplier_gst_no": metadata.get("supplier_gst_no"),
        "expected_date": order.expected_date,
        "status": order.status,
        "notes": order.notes,
        "freight_terms": metadata.get("freight_terms"),
        "tax_terms": metadata.get("tax_terms"),
        "payment_terms": metadata.get("payment_terms"),
        "delivery_terms": metadata.get("delivery_terms"),
        "test_report_terms": metadata.get("test_report_terms"),
        "special_instruction": metadata.get("special_instruction"),
        "legal_entity": metadata.get("legal_entity") or metadata.get("legal_name"),
        "metadata_json": metadata,
        "source": order.source or "MANUAL",
        "scheduled_by": order.scheduled_by,
        "scheduled_at": order.scheduled_at,
        "schedule_week": metadata.get("schedule_week"),
        "approved_by": order.approved_by,
        "approved_at": order.approved_at,
        "approval_source": order.approval_source,
        "submitted_by": order.submitted_by,
        "sent_at": order.sent_at,
        "sent_by": order.sent_by,
        "sent_channel": order.sent_channel,
        "vendor_confirmed_at": order.vendor_confirmed_at,
        "vendor_confirmed_by": order.vendor_confirmed_by,
        "send_check": rm_calendar.send_check(order),
        **_decision_facts(order),
        "open_order_id": str(order.open_order_id) if getattr(order, "open_order_id", None) else None,
        "open_order_no": metadata.get("open_order_no"),
        # One delivery date: a dated PO's is its expected_date (revisions, moves, print, planner and report all read it).
        "delivery_date": (order.expected_date.isoformat() if order.expected_date else metadata.get("delivery_date")) if getattr(order, "open_order_id", None)
        else metadata.get("delivery_date"),
        "moved_into": [str(row.get("to_po_no")) for row in metadata.get("moved_out") or [] if isinstance(row, dict) and row.get("to_po_no")],
        "status_words": open_po_words(order),
        "fully_moved": bool(open_po_fully_moved(order)) if order.status == "SHORT_CLOSED" else False,
        "unscheduled": bool(metadata.get("unscheduled")),
        "lines": [
            {
                "id": str(line.id),
                "logical_line_id": str(line.logical_line_id),
                "item_id": str(line.item_id),
                "item_code": line.item.item_code if line.item else None,
                "item_name": line.item.name if line.item else None,
                "item_type": (line.item.type.value if line.item and hasattr(line.item.type, "value") else (str(line.item.type) if line.item else None)),
                "qty_ordered": float(line.qty_ordered or 0.0),
                "qty_received": float(line.qty_received or 0.0),
                "qty_rejected": float(getattr(line, "qty_rejected", 0.0) or 0.0),
                "qty_open": round(
                    max(
                        0.0,
                        float(line.qty_ordered or 0.0)
                        - float(line.qty_received or 0.0)
                        - float(getattr(line, "qty_rejected", 0.0) or 0.0),
                    ),
                    6,
                ),
                "qty_short_closed": float(line.qty_short_closed or 0.0),
                # Kg moved into another dated PO (pull next): part of qty_short_closed, never a commercial short close.
                "qty_moved": float(open_po_moved_kg(line)),
                "uom": line.uom or "KG",
                "expected_unit_count": line.expected_unit_count,
                "received_unit_count": line.received_unit_count,
                "count_basis": line.count_basis,
                "unit_cost": float(line.unit_cost or 0.0),
                # Incoming QC is the only gate for issue: every PO line needs it (old false lines too).
                "incoming_qc_required": True,
                "line_status": line.line_status,
                "notes": line.notes,
                "description": (line.metadata_json or {}).get("description"),
                "width_mm": (line.metadata_json or {}).get("width_mm"),
                "width_tolerance_mm": (line.metadata_json or {}).get("width_tolerance_mm"),
                "gsm": (line.metadata_json or {}).get("gsm"),
                "plybond": (line.metadata_json or {}).get("plybond"),
                "bulk": (line.metadata_json or {}).get("bulk"),
                "cobb": (line.metadata_json or {}).get("cobb"),
                "diameter_in": (line.metadata_json or {}).get("diameter_in"),
                "bf": (line.metadata_json or {}).get("bf"),
                "slitted_width_mm": (line.metadata_json or {}).get("slitted_width_mm"),
                "open_order_line_id": str(line.open_order_line_id) if getattr(line, "open_order_line_id", None) else None,
                "qualifiers": (line.metadata_json or {}).get("qualifiers"),
                "qualifier_conflicts": (line.metadata_json or {}).get("qualifier_conflicts") or [],
                "requires_review": bool((line.metadata_json or {}).get("requires_review")),
                "amount": round(float(line.qty_ordered or 0.0) * float(line.unit_cost or 0.0), 2),
                "metadata_json": line.metadata_json or {},
                "rate_needed": float(line.unit_cost or 0.0) <= 0,
                "rate_source": (line.metadata_json or {}).get("rate_source"),
                "schedules": [
                    {
                        "id": str(schedule.id),
                        "scheduled_qty": float(schedule.scheduled_qty or 0.0),
                        "allocated_qty": round(sum(float(row.allocated_qty or 0.0) for row in (schedule.allocations or [])), 6),
                        "cancelled_qty": float(schedule.cancelled_qty or 0.0),
                        "open_qty": round(max(0.0, float(schedule.scheduled_qty or 0.0) - float(schedule.cancelled_qty or 0.0)
                                              - sum(float(row.allocated_qty or 0.0) for row in (schedule.allocations or []))), 6),
                        "promised_date": schedule.promised_date.isoformat() if schedule.promised_date else None,
                        "current_date": schedule.current_date.isoformat() if schedule.current_date else None,
                        "confirmation_status": schedule.confirmation_status,
                        "from_calendar": bool(schedule.source_plan_entry_id),
                        "version": int(schedule.version or 1),
                        "change_history": schedule.change_history or [],
                    }
                    for schedule in sorted(line.schedules or [], key=lambda row: (row.current_date, row.created_at or datetime.min))
                    if schedule.confirmation_status != "CANCELLED"
                ],
            }
            for line in (order.lines or [])
        ],
    }


@router.get("/orders")
def list_purchase_orders(
    status: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None, max_length=200),
    source: Optional[str] = Query(default=None, pattern="^(MANUAL|SCHEDULE|REQUISITION|PLAN|WORKBOOK)$"),
    # Purchase queue tabs (spec 3): scheduled drafts to send, waiting approval, approved not sent,
    # sent and waiting delivery.
    queue: Optional[str] = Query(default=None, pattern="^(scheduled|waiting|returned|unsent|sent|all)$"),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(get_current_user),
):
    base = db.query(PurchaseOrder).filter(PurchaseOrder.plant_id == plant_id)
    # "Approved – not sent" is what the desk still has to send: never sent, or a revision that must go
    # again. An old PO approved before sends were recorded whose goods already came is plainly with
    # the vendor, so it counts as sent (checker 2026-10-28: the tab never emptied).
    open_order = PurchaseOrder.status.in_(["APPROVED", "PARTIALLY_RECEIVED"])
    must_send = (PurchaseOrder.sent_at.is_(None)) & (
        ~PurchaseOrder.lines.any(PurchaseOrderLine.qty_received > 0)
        | PurchaseOrder.metadata_json["resend_reason"].as_string().isnot(None)
    )
    queue_filters = {
        "scheduled": [PurchaseOrder.source == "SCHEDULE", PurchaseOrder.status == "DRAFT"],
        "waiting": [PurchaseOrder.status == "SUBMITTED"],
        "returned": [PurchaseOrder.status.in_(["REJECTED", "REVISION_REQUIRED"])],
        "unsent": [open_order, must_send],
        "sent": [open_order, ~must_send],
    }
    queue_counts = {key: base.filter(*filters).count() for key, filters in queue_filters.items()}
    query = base
    if queue and queue in queue_filters:
        query = query.filter(*queue_filters[queue])
    if source:
        query = query.filter(PurchaseOrder.source == source)
    if status:
        query = query.filter(PurchaseOrder.status == status.strip().upper())
    if q and q.strip():
        needle = "%" + q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        query = query.filter(or_(
            PurchaseOrder.po_no.ilike(needle, escape="\\"),
            PurchaseOrder.supplier_name_snapshot.ilike(needle, escape="\\"),
            PurchaseOrder.lines.any(PurchaseOrderLine.item.has(or_(
                ItemMaster.item_code.ilike(needle, escape="\\"),
                ItemMaster.name.ilike(needle, escape="\\"),
            ))),
        ))
    total = query.count()
    counts = dict(query.with_entities(PurchaseOrder.status, func.count(PurchaseOrder.id)).group_by(PurchaseOrder.status).all())
    matching_ids = query.with_entities(PurchaseOrder.id).filter(PurchaseOrder.status.notin_(["CANCELLED", "REJECTED"]))
    balances = db.query(
        PurchaseOrderLine.uom,
        func.sum(func.greatest(0, PurchaseOrderLine.qty_ordered - func.coalesce(PurchaseOrderLine.qty_received, 0) - func.coalesce(PurchaseOrderLine.qty_short_closed, 0))),
    ).filter(PurchaseOrderLine.purchase_order_id.in_(matching_ids)).group_by(PurchaseOrderLine.uom).all()
    rows = query.options(
        selectinload(PurchaseOrder.lines).selectinload(PurchaseOrderLine.item),
        selectinload(PurchaseOrder.lines).selectinload(PurchaseOrderLine.schedules).selectinload(PurchaseLineSchedule.allocations),
    ).order_by(PurchaseOrder.created_at.desc(), PurchaseOrder.id.desc()).offset(offset).limit(limit).all()
    return {
        "items": [_serialize_order(row) for row in rows], "limit": limit, "offset": offset, "total": total,
        "summary": {
            "awaiting_approval": counts.get("SUBMITTED", 0),
            "receivable": counts.get("APPROVED", 0) + counts.get("PARTIALLY_RECEIVED", 0),
            "open_by_uom": {uom or "KG": round(float(qty or 0), 6) for uom, qty in balances},
            "queues": queue_counts,
        },
    }



@router.get("/orders/{po_id}", response_model=PurchaseOrderResponse)
def get_purchase_order(
    po_id: uuid.UUID,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(get_current_user),
):
    """Load one saved PO directly so deep links never depend on list pagination."""
    order = db.query(PurchaseOrder).filter(
        PurchaseOrder.id == po_id,
        PurchaseOrder.plant_id == plant_id,
    ).first()
    if not order:
        raise HTTPException(status_code=404, detail="Purchase order not found")
    return _serialize_order(order)


def _people_names(token: str) -> dict[str, str]:
    """Login -> display name from the auth people directory (utils/people.py; best effort, cached briefly)."""
    return people_names(token)


def _plant_master(token: str, plant_id: str) -> dict:
    """This plant's row from the plant master (name, legal name, address, GSTIN) for the buyer block of
    the PO print. Best effort like ``_people_names``: the PDF still prints without it."""
    if not token:
        return {}
    try:
        import requests

        from ..utils.audit_client import AUTH_SERVICE_URL

        response = requests.get(f"{AUTH_SERVICE_URL}/plants", headers={"Authorization": f"Bearer {token}", "X-Plant-ID": str(plant_id)}, timeout=2.0)
        if response.status_code >= 300:
            return {}
        rows = response.json() or []
        if isinstance(rows, dict):
            rows = rows.get("items") or []
        wanted = str(plant_id)
        return next((row for row in rows if isinstance(row, dict) and wanted in {str(row.get("id")), str(row.get("code"))}), {})
    except Exception as exc:  # pragma: no cover - the buyer block is a nicety, never a failure
        _audit_logger.warning("plant master unavailable for PO PDF: %s", exc)
        return {}


@router.get("/orders/{po_id}/pdf")
def purchase_order_pdf(
    po_id: uuid.UUID,
    revision_no: Optional[int] = Query(default=None, ge=1),
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(get_current_user),
):
    order = db.query(PurchaseOrder).filter(
        PurchaseOrder.id == po_id,
        PurchaseOrder.plant_id == plant_id,
    ).first()
    if not order:
        raise HTTPException(status_code=404, detail="Purchase order not found")
    selected_revision = revision_no or int(order.current_revision_no or 1)
    revision = db.query(PurchaseOrderRevision).filter(
        PurchaseOrderRevision.purchase_order_id == order.id,
        PurchaseOrderRevision.revision_no == selected_revision,
    ).first()
    if not revision:
        raise HTTPException(status_code=404, detail="Purchase order revision not found")
    # Delivery rows belong to the PO line, so every revision prints the current dates (rows made by
    # the supplier-deliveries desk carry no revision line). The old read of a missing
    # ``vendor_confirmation`` attribute made this a 500 for calendar POs.
    schedule_rows = _schedule_rows_for(db, revision)
    from ..services.open_orders import plant_settings

    pdf_bytes = render_purchase_order_pdf(order, revision, schedule_rows, names=_people_names(current_user.get("token", "")),
                                           buyer=_plant_master(current_user.get("token", ""), plant_id), settings=plant_settings(db, plant_id))
    filename = f"{order.po_no.replace('/', '-')}-R{selected_revision}.pdf"
    return StreamingResponse(
        BytesIO(pdf_bytes),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _schedule_rows_for(db: Session, revision: PurchaseOrderRevision) -> list[dict[str, Any]]:
    """The delivery rows a PO revision prints (every revision prints the line's current dates)."""
    revision_lines = {line.source_order_line_id: line for line in revision.lines or [] if line.source_order_line_id}
    rows: list[dict[str, Any]] = []
    if not revision_lines:
        return rows
    schedules = db.query(PurchaseDeliverySchedule).filter(
        PurchaseDeliverySchedule.purchase_order_line_id.in_(list(revision_lines)),
        PurchaseDeliverySchedule.confirmation_status != "CANCELLED",
    ).order_by(PurchaseDeliverySchedule.delivery_date, PurchaseDeliverySchedule.created_at).all()
    for schedule in schedules:
        line = revision_lines.get(schedule.purchase_order_line_id)
        planned = Decimal(str(schedule.planned_qty or 0))
        received = Decimal(str(schedule.received_qty or 0))
        cancelled = Decimal(str(schedule.cancelled_qty or 0))
        rows.append({
            "delivery_date": schedule.delivery_date,
            "item_code": line.item.item_code if line and line.item else str(line.item_id) if line else "-",
            "item_name": (dict(line.specification_json or {}).get("description") or (line.item.name if line.item else None)) if line else None,
            "uom": line.uom if line else "", "planned_qty": planned, "received_qty": received, "cancelled_qty": cancelled,
            "open_qty": max(planned - received - cancelled, Decimal("0")),
            "confirmation": "Confirmed" if schedule.confirmation_status == "CONFIRMED" else "To confirm",
        })
    return rows


@router.post("/orders", response_model=PurchaseOrderResponse)
def create_purchase_order(
    payload: PurchaseOrderCreate,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin", "Store", "PlantManager", "Owner"])),
):
    return _create_purchase_order(payload, db, plant_id, current_user)


def _create_purchase_order(payload: PurchaseOrderCreate, db: Session, plant_id: str, current_user: dict, *,
                           po_no: Optional[str] = None, open_order_id: Any = None, line_links: Optional[list[Any]] = None,
                           commit: bool = True, after_save: Any = None):
    """Make a PO. A normal PO always takes the next RP-PM / OT number (a typed number is refused by the
    payload). A dated PO (R2) comes from ``routers/purchase_open.py`` with its ``<open_po_no>/<NN>`` number,
    its open PO and the open PO line of each line; ``after_save(order, revision)`` runs before the commit."""
    fingerprint = canonical_hash(payload.model_dump(mode="json", exclude={"request_id", "po_no"}))
    existing_request = db.query(PurchaseOrder).filter(
        PurchaseOrder.plant_id == plant_id, PurchaseOrder.request_id == payload.request_id,
    ).first()
    if existing_request:
        if existing_request.request_fingerprint != fingerprint:
            raise HTTPException(status_code=409, detail="This PO request key already exists with different details")
        return _serialize_order(existing_request)
    requested_items = db.query(ItemMaster).filter(ItemMaster.id.in_([line.item_id for line in payload.lines]), ItemMaster.plant_id == plant_id).all()
    needs_requisition = payload.category == "OT" or any(str(getattr(item.type, "value", item.type)) in {"TOOL", "OTHER"} for item in requested_items)
    requisition = None
    if needs_requisition and not payload.requisition_id:
        raise HTTPException(422, "Tools and other purchases require an Owner-approved requisition before PO creation")
    if payload.requisition_id:
        requisition = db.query(PurchaseRequisition).filter_by(id=payload.requisition_id, plant_id=plant_id).with_for_update().first()
        if not requisition or requisition.status != "APPROVED" or requisition.purchase_order_id:
            raise HTTPException(409, "Select an approved requisition that has not already become a PO")
        if len(payload.lines) != 1 or payload.lines[0].item_id != requisition.item_id or payload.lines[0].uom != requisition.uom or abs(payload.lines[0].qty_ordered - float(requisition.quantity)) > 0.000001:
            raise HTTPException(422, "PO material, unit and quantity must match the approved requisition")
    po_no = po_no or _next_purchase_order_no(db, plant_id, payload.category)

    order = PurchaseOrder(
        plant_id=plant_id,
        po_no=po_no,
        request_id=payload.request_id,
        request_fingerprint=fingerprint,
        category=payload.category,
        current_revision_no=1,
        version=1,
        supplier_id=payload.supplier_id,
        supplier_name_snapshot=payload.supplier_name,
        expected_date=payload.expected_date,
        notes=payload.notes,
        metadata_json={
            **dict(payload.metadata_json or {}),
            "requisition_id": str(requisition.id) if requisition else None,
            "pr_no": requisition.pr_no if requisition else None,
            "requested_by": requisition.requested_by if requisition else None,
            "po_date": (payload.po_date or date.today()).isoformat(),
            "supplier_contact": payload.supplier_contact,
            "supplier_address": payload.supplier_address,
            "supplier_gst_no": payload.supplier_gst_no,
            "freight_terms": payload.freight_terms,
            "tax_terms": payload.tax_terms,
            "payment_terms": payload.payment_terms,
            "delivery_terms": payload.delivery_terms,
            "test_report_terms": payload.test_report_terms,
            "special_instruction": payload.special_instruction,
            "legal_entity": (payload.legal_entity or "").strip() or (payload.metadata_json or {}).get("legal_entity"),
        },
        created_by=_actor(current_user),
        open_order_id=open_order_id,
    )
    db.add(order)
    db.flush()

    saved_lines: list[PurchaseOrderLine] = []
    for idx, line in enumerate(payload.lines, start=1):
        item = db.query(ItemMaster).filter(ItemMaster.id == line.item_id, ItemMaster.plant_id == plant_id).first()
        if not item:
            raise HTTPException(status_code=404, detail=f"Item not found for PO line {idx}")
        if str(getattr(item, "active", "true")).lower() != "true":
            raise HTTPException(status_code=409, detail=f"PO line {idx}: {getattr(item, 'name', 'Material')} is disabled in masters and cannot be added to a new PO")
        if line.uom != str(getattr(item.uom, "value", item.uom)):
            raise HTTPException(422, f"PO line {idx} unit must match the material master")
        live_profile = dict(item.quality_profile) if isinstance(item.quality_profile, dict) else None
        raw_qualifiers = [str(value).strip() for value in (line.qualifiers or []) if str(value).strip()]
        if line.cobb and str(line.cobb).strip() not in raw_qualifiers:
            raw_qualifiers.append(str(line.cobb).strip())
        parsed_qualifiers = [parse_po_qualifier(value) for value in raw_qualifiers]
        conflicts = []
        for parsed in parsed_qualifiers:
            conflict = qualifier_conflicts_item(parsed, live_profile)
            if conflict:
                conflicts.append(conflict)
        if item.type == "RAW_PAPER" or getattr(item.type, "value", item.type) == "RAW_PAPER":
            if line.uom != "KG":
                raise HTTPException(status_code=422, detail=f"Paper PO line {idx} must use KG")
        from ..services.receipt_quality import item_requires_incoming_qc

        saved_line = PurchaseOrderLine(
                purchase_order_id=order.id,
                item_id=item.id,
                logical_line_id=uuid.uuid4(),
                qty_ordered=line.qty_ordered,
                uom=line.uom,
                expected_unit_count=line.expected_unit_count,
                count_basis=line.count_basis,
                unit_cost=line.unit_cost,
                incoming_qc_required=item_requires_incoming_qc(item),
                line_status="OPEN",
                notes=line.notes,
                open_order_line_id=(line_links[idx - 1] if line_links else None),
                metadata_json={
                    **dict(line.metadata_json or {}),
                    **_line_spec(line),
                    "qualifiers_raw": raw_qualifiers,
                    "qualifiers": parsed_qualifiers,
                    "qualifier_conflicts": conflicts,
                    "requires_review": bool(conflicts),
                    "item_profile_untouched": True,
                },
            )
        db.add(saved_line)
        saved_lines.append(saved_line)
    db.flush()
    revision = _persist_revision(db, order, saved_lines, revision_no=1, request_id=payload.request_id, actor=_actor(current_user))
    db.flush()
    # Every PO gets dated arrivals (spec 3): one TENTATIVE row per line on the line's own date, else
    # the PO's expected date. They feed the RM inward calendar and Expected arrivals.
    revision_lines = {row.source_order_line_id: row.id for row in db.query(PurchaseOrderRevisionLine).filter(PurchaseOrderRevisionLine.revision_id == revision.id).all()}
    for saved_line, requested in zip(saved_lines, payload.lines):
        raw = (requested.metadata_json or {}).get("delivery_date")
        try:
            line_date = date.fromisoformat(str(raw)[:10]) if raw else None
        except ValueError:
            line_date = None
        delivery = line_date or payload.expected_date
        if not delivery:
            continue
        db.add(PurchaseLineSchedule(plant_id=plant_id, purchase_order_line_id=saved_line.id, scheduled_qty=float(saved_line.qty_ordered),
            promised_date=delivery, current_date=delivery, confirmation_status="TENTATIVE", notes=DEFAULT_ROW_NOTE,
            created_by=_actor(current_user), revision_line_id=revision_lines.get(saved_line.id), cancelled_qty=0, version=1, change_history=[]))
    if requisition:
        requisition.status = "CONVERTED"; requisition.purchase_order_id = order.id; requisition.version += 1
        requisition.history = [*(requisition.history or []), {"action": "CONVERTED", "actor": _actor(current_user), "at": datetime.utcnow().isoformat(), "po_no": order.po_no}]
    if after_save is not None:
        after_save(order, revision)
    if not commit:
        db.flush()
        return order
    db.commit()
    db.refresh(order)
    try:
        emit_audit_event(
            token=current_user.get("token", ""),
            event_type="purchase_order_created",
            entity_type="purchase_order",
            entity_id=str(order.id),
            plant_id=str(plant_id),
            actor_role=str((current_user.get("roles") or ["?"])[0]),
            actor_email=current_user.get("sub"),
            summary=f"Purchase order {order.po_no} created with {len(payload.lines)} line(s) for {payload.supplier_name}",
            payload={
                "po_no": order.po_no,
                "supplier_id": str(payload.supplier_id),
                "supplier_name": payload.supplier_name,
                "line_count": len(payload.lines),
                "expected_date": payload.expected_date.isoformat() if payload.expected_date else None,
            },
        )
    except Exception as exc:
        _audit_logger.warning("audit emit failed for purchase_order_created %s: %s", order.id, exc)
    return _serialize_order(order)


@router.post("/orders/{po_id}/submit", response_model=PurchaseOrderResponse)
def submit_purchase_order(
    po_id: uuid.UUID,
    payload: RevisionActionPayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Store", "Planner", "PlantManager"])),
):
    order = db.query(PurchaseOrder).filter(
        PurchaseOrder.id == po_id,
        PurchaseOrder.plant_id == plant_id,
    ).with_for_update().first()
    if not order:
        raise HTTPException(status_code=404, detail="Purchase order not found")
    if order.version != payload.expected_version:
        raise HTTPException(status_code=409, detail="Purchase order changed; reload before submitting")
    if order.status != "DRAFT":
        raise HTTPException(status_code=409, detail="Only a draft purchase order can be submitted")
    revision = _current_revision(db, order, lock=True)
    if payload.content_hash and payload.content_hash != revision.content_hash:
        raise HTTPException(status_code=409, detail="Purchase order content changed; reload before submitting")
    revision.approval_state = "SUBMITTED"
    revision.submitted_by = _actor(current_user)
    revision.submitted_at = datetime.utcnow()
    revision.version += 1
    order.status = "SUBMITTED"
    order.submitted_by = revision.submitted_by
    order.submitted_at = revision.submitted_at
    order.version += 1
    db.add(PurchaseApprovalDecision(
        revision_id=revision.id,
        decision="SUBMITTED",
        reason=payload.reason,
        content_hash=revision.content_hash,
        actor=_actor(current_user),
        actor_role=str((current_user.get("roles") or [""])[0]),
    ))
    db.commit()
    db.refresh(order)
    return _serialize_order(order)


def create_purchase_order_revision(
    po_id: uuid.UUID,
    payload: PurchaseRevisionCreate,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Store", "Planner", "PlantManager"])),
):
    order = db.query(PurchaseOrder).filter(PurchaseOrder.id == po_id, PurchaseOrder.plant_id == plant_id).with_for_update().first()
    if not order:
        raise HTTPException(status_code=404, detail="Purchase order not found")
    if order.version != payload.expected_version:
        raise HTTPException(status_code=409, detail="Purchase order changed; reload before revising")
    if order.status in {"CANCELLED", "RECEIVED", "SHORT_CLOSED"}:
        raise HTTPException(status_code=409, detail="Closed purchase orders cannot be revised")
    if payload.category != order.category:
        raise HTTPException(status_code=422, detail="A PO category cannot change after its automatic series number is assigned")
    if order.receipts and payload.supplier_id != order.supplier_id:
        raise HTTPException(status_code=409, detail="Vendor cannot change after an inward exists; short-close the balance and create a new PO")
    dated_open_order = _dated_revision_guard(db, order, payload) if getattr(order, "open_order_id", None) else None
    pr_id = (order.metadata_json or {}).get("requisition_id")
    if pr_id:
        pr = db.query(PurchaseRequisition).filter_by(id=pr_id, plant_id=plant_id).first()
        if not pr or len(payload.lines) != 1 or payload.lines[0].item_id != pr.item_id or payload.lines[0].uom != pr.uom or abs(payload.lines[0].qty_ordered - float(pr.quantity)) > 0.000001:
            raise HTTPException(422, "An approved requisition fixes the PO material, unit and quantity")
    # A draft that was never approved is just being edited: nothing asks why (the web sends no code).
    # Any later revision needs a PO_REVISION code from the master (owner decision 4, 1 Nov 2026).
    draft_only = order.status == "DRAFT" and not order.approved_at and db.query(PurchaseOrderRevision.id).filter(
        PurchaseOrderRevision.purchase_order_id == order.id, PurchaseOrderRevision.approval_state == "APPROVED").first() is None
    change = _reason_choice(payload, "PO_REVISION", order.plant_id or plant_id, current_user, "the PO change", required=not draft_only)
    change_text = change.text if change else "Draft changed before approval"
    existing_by_logical = {str(line.logical_line_id): line for line in order.lines or []}
    # A dated PO (R2): what it calls off before this revision, per open PO line (a rejected one held nothing).
    called_before: dict[str, float] = {}
    for line in order.lines or []:
        if getattr(line, "open_order_line_id", None) and order.status != "REJECTED":
            key = str(line.open_order_line_id)
            called_before[key] = called_before.get(key, 0.0) + max(0.0, float(line.qty_ordered or 0) - float(line.qty_short_closed or 0),
                                                                    float(line.qty_received or 0))
    open_lines_by_item = {str(line.item_id): line for line in (dated_open_order.lines if dated_open_order is not None else [])}
    previous_date = order.expected_date
    touched: set[str] = set()
    revised_lines: list[PurchaseOrderLine] = []
    for index, requested in enumerate(payload.lines, start=1):
        item = db.query(ItemMaster).filter(ItemMaster.id == requested.item_id, ItemMaster.plant_id == plant_id).first()
        if not item:
            raise HTTPException(status_code=404, detail=f"Item not found for revision line {index}")
        if getattr(item.type, "value", item.type) == "RAW_PAPER" and requested.uom != "KG":
            raise HTTPException(status_code=422, detail=f"Paper revision line {index} must use KG")
        if requested.uom != str(getattr(item.uom, "value", item.uom)):
            raise HTTPException(422, f"Revision line {index} unit must match the material master")
        logical_id = str(requested.logical_line_id) if requested.logical_line_id else ""
        line = existing_by_logical.get(logical_id)
        if str(getattr(item, "active", "true")).lower() != "true" and (line is None or line.item_id != requested.item_id):
            raise HTTPException(status_code=409, detail=f"Revision line {index}: {getattr(item, 'name', 'Material')} is disabled in masters and cannot be selected")
        if line:
            if line.item_id != requested.item_id and float(line.qty_received or 0) > 0:
                raise HTTPException(status_code=409, detail=f"Received line {index} cannot change material")
            if requested.qty_ordered + 1e-9 < float(line.qty_received or 0):
                raise HTTPException(status_code=409, detail=f"Revision line {index} quantity is below received kg")
            previous_meta = dict(line.metadata_json or {})
            rate_changed = abs(float(line.unit_cost or 0) - float(requested.unit_cost or 0)) > 1e-9
            if getattr(line, "open_order_line_id", None):
                if rate_changed and not is_actual_owner(current_user):
                    raise HTTPException(403, "The rate of a dated PO comes from its open PO; only the Owner changes it here. Or amend the open PO and book a new delivery.")
                if line.item_id != requested.item_id:
                    raise HTTPException(409, "A dated PO line keeps the material of its open PO line.")
            line.item_id = requested.item_id
            line.qty_ordered = requested.qty_ordered
            line.unit_cost = requested.unit_cost
            line.uom = requested.uom
            line.expected_unit_count = requested.expected_unit_count
            line.count_basis = requested.count_basis
            line.incoming_qc_required = True
            line.notes = requested.notes
            # Keep what the line already knew (calendar source, rate source) unless this revision says otherwise.
            line.metadata_json = {
                **previous_meta, **dict(requested.metadata_json or {}), **_line_spec(requested),
                **({"rate_source": "DESK", "rate_needed": float(requested.unit_cost or 0) <= 0} if rate_changed else {}),
            }
            line.line_status = _settle_line_status(line)
        else:
            open_line = None
            if dated_open_order is not None:
                # Every line of a dated PO is a grade of its open PO, at the open PO rate (the Owner may set another).
                open_line = open_lines_by_item.get(str(requested.item_id))
                if open_line is None:
                    raise HTTPException(422, f"{item.item_code} · {item.name} is not on open PO {dated_open_order.open_po_no}. Amend the open PO to add it, "
                                             "or buy it on a separate PO.")
                agreed = float(open_line.rate) if open_line.rate is not None else 0.0
                if abs(float(requested.unit_cost or 0) - agreed) > 1e-9 and not is_actual_owner(current_user):
                    raise HTTPException(403, "The rate of a dated PO comes from its open PO; only the Owner changes it here.")
            line = PurchaseOrderLine(
                purchase_order_id=order.id, item_id=requested.item_id, logical_line_id=requested.logical_line_id or uuid.uuid4(),
                qty_ordered=requested.qty_ordered, qty_received=0, unit_cost=requested.unit_cost, uom=requested.uom,
                expected_unit_count=requested.expected_unit_count, count_basis=requested.count_basis,
                incoming_qc_required=True, line_status="OPEN", notes=requested.notes,
                open_order_line_id=open_line.id if open_line is not None else None,
                metadata_json={**dict(requested.metadata_json or {}), **_line_spec(requested),
                               **({"open_order_no": dated_open_order.open_po_no, "rate_source": "OPEN_PO"} if open_line is not None else {})},
            )
            db.add(line)
        touched.add(str(line.logical_line_id))
        revised_lines.append(line)
    omitted = [line for key, line in existing_by_logical.items() if key not in touched]
    if omitted:
        raise HTTPException(status_code=422, detail="Revision must include every existing logical PO line; use short-close for an unwanted balance")
    if dated_open_order is not None:
        _check_dated_revision(db, order, revised_lines, called_before, current_user, open_order=dated_open_order, has_reason=change is not None)
    vendor_changed = str(payload.supplier_id) != str(order.supplier_id)
    # The revision keeps what the PO already knew (calendar week, vendor master facts, requisition)
    # and overlays what the form sends; a new vendor drops the old vendor's facts.
    previous = dict(order.metadata_json or {})
    kept = {key: value for key, value in previous.items()
            if not (vendor_changed and (key.startswith("supplier_") or key == "payment_terms"))
            and key not in {"resend_reason", "auto_revision"}}
    explicit = {
        "supplier_contact": payload.supplier_contact, "supplier_address": payload.supplier_address,
        "supplier_gst_no": payload.supplier_gst_no, "freight_terms": payload.freight_terms,
        "tax_terms": payload.tax_terms, "payment_terms": payload.payment_terms,
        "delivery_terms": payload.delivery_terms, "test_report_terms": payload.test_report_terms,
        "special_instruction": payload.special_instruction,
    }
    order.supplier_id = payload.supplier_id
    order.supplier_name_snapshot = payload.supplier_name
    order.expected_date = payload.expected_date
    order.notes = payload.notes
    order.category = payload.category
    order.metadata_json = {
        **kept,
        **dict(payload.metadata_json or {}),
        **{key: previous.get(key) for key in ("requisition_id", "pr_no", "requested_by")},
        "po_date": (payload.po_date or date.today()).isoformat(),
        **{key: value if value is not None else kept.get(key) for key, value in explicit.items()},
    }
    valid_warning = None
    if dated_open_order is not None:
        # A dated PO prints its open PO's terms and contact, and one delivery date (expected_date) everywhere.
        from .purchase_open import after_valid_till

        valid_warning = after_valid_till(dated_open_order, order.expected_date)
        protected = {key: previous[key] for key in previous if key in DATED_PROTECTED_KEYS or key.startswith("supplier_")}
        order.metadata_json = {**order.metadata_json, **protected, "delivery_date": order.expected_date.isoformat(),
                               "after_valid_till": bool(valid_warning)}
        order.supplier_name_snapshot = dated_open_order.supplier_name_snapshot or order.supplier_name_snapshot
    next_revision = int(order.current_revision_no or 1) + 1
    if order.sent_at:
        # The vendor has the old revision: this one must go to them again once approved.
        order.metadata_json = {**order.metadata_json,
            "send_history": [*(previous.get("send_history") or []), {"sent_at": order.sent_at.isoformat(), "sent_by": order.sent_by,
                "channel": order.sent_channel, "revision_no": int(order.current_revision_no or 1)}],
            "resend_reason": f"Revision {next_revision}: {change_text}"}
        order.sent_at = order.sent_by = order.sent_channel = None
        order.vendor_confirmed_at = order.vendor_confirmed_by = None
    order.current_revision_no = next_revision
    order.status = "DRAFT"
    order.approved_by = None
    order.approved_at = None
    order.approval_source = None
    order.version += 1
    db.flush()
    revision = _persist_revision(db, order, revised_lines, revision_no=order.current_revision_no, request_id=payload.request_id, actor=_actor(current_user), change_reason=change_text)
    if change is not None:
        revision.change_reason_code, revision.change_reason_label, revision.change_reason_note = change.code, change.label, change.note
    db.flush()
    # Delivery rows follow the revised quantities (calendar cover, Expected arrivals, vendor PDF).
    revision_lines = {row.source_order_line_id: row.id for row in db.query(PurchaseOrderRevisionLine).filter(PurchaseOrderRevisionLine.revision_id == revision.id).all()}
    rm_calendar.sync_rows_to_lines(db, order, _actor(current_user), revision_no=order.current_revision_no, default_note=DEFAULT_ROW_NOTE,
                                   revision_lines=revision_lines, vendor_changed=vendor_changed, lines=revised_lines)
    if dated_open_order is not None and previous_date != order.expected_date:
        # The new date moves every open delivery row too, so the planner, Expected arrivals and the print agree.
        from ..services import open_orders as open_po
        from .purchase_open import move_open_rows

        move_open_rows(db, order, order.expected_date, _actor(current_user), f"Revision {order.current_revision_no}: {change_text}")
        open_po.record_event(db, dated_open_order, "RESCHEDULED", current_user, reason=change, purchase_order_id=order.id,
                             before={"po_no": order.po_no, "delivery_date": previous_date.isoformat() if previous_date else None},
                             after={"po_no": order.po_no, "delivery_date": order.expected_date.isoformat(), "after_valid_till": bool(valid_warning)})
    if order.source == "SCHEDULE" and is_actual_owner(current_user):
        # The Owner changed his own scheduled PO (e.g. filled a missing rate): his change is his
        # approval, so the desk sends it on the schedule approval without a second Owner (there is
        # often only one). Checker 2026-10-28: otherwise nobody could approve it.
        rm_calendar.stamp_approved(db, order, _actor(current_user))
    db.commit()
    db.refresh(order)
    return _serialize_order(order)


# Registered with plain validation answers (review N-G): a raw NaN or Infinity in a revision is a 422 sentence
# ("Rate (line 1): must be a plain number."), never a 500 while echoing the input back.
router.add_api_route("/orders/{po_id}/revisions", create_purchase_order_revision, methods=["POST"], response_model=PurchaseOrderResponse,
                     route_class_override=PlainValidationRoute)


# Facts of a dated PO that come from its open PO (and every supplier_* fact): a revision keeps them whatever the form sends.
DATED_PROTECTED_KEYS = ("terms", "contact_person", "open_order_id", "open_order_no", "call_off_no", "unscheduled", "over_release", "rate_change")


def _dated_revision_guard(db: Session, order: PurchaseOrder, payload: Any):
    """A dated PO stays on its open PO: same vendor, a delivery date in the sane window. Locks the open PO row
    (``FOR UPDATE``) so a booking or another revision cannot pass the +10% cap at the same time."""
    from ..models import PurchaseOpenOrder
    from .purchase_open import delivery_window

    open_order = db.query(PurchaseOpenOrder).filter(PurchaseOpenOrder.id == order.open_order_id).with_for_update().first()
    if open_order is None:
        return None
    if str(payload.supplier_id) != str(order.supplier_id):
        raise HTTPException(409, f"A dated PO keeps the vendor of its open PO {open_order.open_po_no} ({open_order.supplier_name_snapshot}). "
                                 "To buy from another vendor, short close what is not needed here and make a PO for them.")
    if payload.expected_date is None:
        raise HTTPException(422, "A dated PO needs its delivery date.")
    if payload.expected_date != order.expected_date:
        delivery_window(payload.expected_date)
    # Review R2 nits (29 Nov 2026): the open PO's 2-decimal rate rule holds on its dated POs too, and a dated PO
    # prints no payment terms of its own (the open PO's terms govern), so a sent payment_terms is ignored.
    for index, line in enumerate(payload.lines, start=1):
        if Decimal(str(line.unit_cost)).as_tuple().exponent < -2:
            raise HTTPException(422, f"Rate (line {index}): use at most 2 decimal places.")
    payload.payment_terms = (order.metadata_json or {}).get("payment_terms")
    return open_order


def _check_dated_revision(db: Session, order: PurchaseOrder, lines: list[PurchaseOrderLine], called_before: dict[str, float],
                          current_user: dict, *, open_order: Any = None, has_reason: bool = True) -> None:
    """A dated PO's revision may not take it past its open PO: every quantity rise goes through the booking rules
    (the Owner up to +10% with a reason, anyone else 409), and nothing grows once the open PO is closed (R2)."""
    from ..models import PurchaseOpenOrder
    from ..services import open_orders as open_po

    if open_order is None:
        open_order = db.query(PurchaseOpenOrder).filter(PurchaseOpenOrder.id == order.open_order_id).with_for_update().first()
    if open_order is None:
        return
    requested: dict[str, Decimal] = {}
    for line in lines:
        if not getattr(line, "open_order_line_id", None):
            raise HTTPException(422, f"Every line of dated PO {order.po_no} must be a grade of open PO {open_order.open_po_no}.")
        key = str(line.open_order_line_id)
        requested[key] = requested.get(key, Decimal(0)) + open_po.line_called_off(line)
    grows = any(float(value) > called_before.get(key, 0.0) + 1e-6 for key, value in requested.items())
    if not grows:
        return
    if open_order.status != "ACTIVE":
        raise HTTPException(409, f"{open_order.open_po_no} is {open_order.status.lower()}: a dated PO from it cannot grow. Lower the quantity, or book from another open PO.")
    balances = open_po.balances_from(open_po.linked_lines(db, [open_order.id]), exclude_po_id=order.id)
    owner = is_actual_owner(current_user)
    check = open_po.release_check(open_order, balances, requested, is_owner=owner)
    # The Owner's PO_REVISION reason is his reason for going up to +10% over (a never-approved draft has none: he picks one).
    open_po.assert_release_allowed(check, is_owner=owner, has_reason=has_reason)


class SendToVendorPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(gt=0)
    channel: str = Field(pattern="^(WHATSAPP|EMAIL|PDF|PRINT)$")
    note: Optional[str] = Field(default=None, max_length=500)


class VendorConfirmRow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schedule_id: uuid.UUID
    confirmed_date: Optional[date] = None


class VendorConfirmPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(gt=0)
    rows: list[VendorConfirmRow] = Field(min_length=1, max_length=200)
    note: Optional[str] = Field(default=None, max_length=500)


# Purchase desk (spec 2.8): Store, Planner, PlantManager and the Owner send and record confirmations
# (Admin alone is not on the desk).
PURCHASE_DESK = rm_calendar.PURCHASE_DESK
purchase_desk = rm_calendar.desk_role(PURCHASE_DESK, "Only the purchase desk (Store, Planner, plant head) or the Owner can send a PO or record the vendor's dates.")


@router.post("/orders/{po_id}/send", response_model=PurchaseOrderResponse)
def send_purchase_order(
    po_id: uuid.UUID,
    payload: SendToVendorPayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(purchase_desk),
):
    """Send to vendor. An unchanged scheduled draft becomes APPROVED on the Owner's schedule approval,
    then SENT; a changed one is refused (409 NEEDS_APPROVAL) and goes Submit → Owner → Send."""
    order = db.query(PurchaseOrder).filter(PurchaseOrder.id == po_id, PurchaseOrder.plant_id == plant_id).with_for_update().first()
    if not order:
        raise HTTPException(status_code=404, detail="Purchase order not found")
    if order.version != payload.expected_version:
        raise HTTPException(status_code=409, detail="Purchase order changed; reload before sending")
    rm_calendar.send_order(db, order, channel=payload.channel, actor=_actor(current_user),
                           actor_role=str((current_user.get("roles") or [""])[0]), note=payload.note)
    db.commit()
    db.refresh(order)
    try:
        emit_audit_event(token=current_user.get("token", ""), event_type="purchase_order_sent", entity_type="purchase_order",
            entity_id=str(order.id), plant_id=str(plant_id), actor_role=str((current_user.get("roles") or ["?"])[0]),
            actor_email=current_user.get("sub"), summary=f"Purchase order {order.po_no} sent to {order.supplier_name_snapshot} by {payload.channel.lower()}",
            payload={"po_no": order.po_no, "channel": payload.channel, "approval_source": order.approval_source})
    except Exception as exc:
        _audit_logger.warning("audit emit failed for purchase_order_sent %s: %s", order.id, exc)
    return _serialize_order(order)


@router.post("/orders/{po_id}/vendor-confirm", response_model=PurchaseOrderResponse)
def vendor_confirm_purchase_order(
    po_id: uuid.UUID,
    payload: VendorConfirmPayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(purchase_desk),
):
    """The vendor confirmed: the desk records the date per delivery row (rows become CONFIRMED)."""
    order = db.query(PurchaseOrder).filter(PurchaseOrder.id == po_id, PurchaseOrder.plant_id == plant_id).with_for_update().first()
    if not order:
        raise HTTPException(status_code=404, detail="Purchase order not found")
    if order.version != payload.expected_version:
        raise HTTPException(status_code=409, detail="Purchase order changed; reload before confirming")
    rm_calendar.confirm_vendor_dates(db, order, [row.model_dump() for row in payload.rows], _actor(current_user), payload.note)
    db.commit()
    db.refresh(order)
    return _serialize_order(order)


@router.get("/orders/{po_id}/history")
def purchase_order_history(
    po_id: uuid.UUID,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(get_current_user),
):
    order = db.query(PurchaseOrder).filter(PurchaseOrder.id == po_id, PurchaseOrder.plant_id == plant_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="Purchase order not found")
    revisions = db.query(PurchaseOrderRevision).filter(PurchaseOrderRevision.purchase_order_id == order.id).order_by(PurchaseOrderRevision.revision_no.desc()).all()
    # Who approved each revision, as which role; an approval by its own maker or submitter (Owner / Admin,
    # user decision 2026-10-30) reads "approved by the same person (Owner)".
    approvals: dict[Any, PurchaseApprovalDecision] = {}
    if revisions:
        for decision in db.query(PurchaseApprovalDecision).filter(
            PurchaseApprovalDecision.revision_id.in_([revision.id for revision in revisions]),
            PurchaseApprovalDecision.decision == "APPROVED",
        ).order_by(PurchaseApprovalDecision.decided_at.asc()).all():
            approvals[decision.revision_id] = decision

    def _same_person(revision: PurchaseOrderRevision) -> bool:
        approver = str(revision.approved_by or "").strip().lower()
        return bool(approver) and approver in {str(revision.created_by or "").strip().lower(), str(revision.submitted_by or "").strip().lower()}

    def _approved_as(revision: PurchaseOrderRevision) -> Optional[str]:
        decision = approvals.get(revision.id)
        role = str(getattr(decision, "actor_role", "") or "").strip()
        return role if role in {"Owner", "Admin"} else None

    return {"po_id": str(order.id), "po_no": order.po_no, "items": [{
        "id": str(revision.id), "revision_no": revision.revision_no, "approval_state": revision.approval_state,
        "content_hash": revision.content_hash, "change_reason": revision.change_reason, "version": revision.version,
        "change_reason_code": revision.change_reason_code, "change_reason_label": revision.change_reason_label,
        "created_by": revision.created_by, "created_at": revision.created_at.isoformat() if revision.created_at else None,
        "submitted_by": revision.submitted_by,
        "submitted_at": revision.submitted_at.isoformat() if revision.submitted_at else None,
        "approved_by": revision.approved_by, "approved_at": revision.approved_at.isoformat() if revision.approved_at else None,
        "approved_by_same_person": _same_person(revision), "approved_as": _approved_as(revision),
        "rejected_by": revision.rejected_by, "rejected_at": revision.rejected_at.isoformat() if revision.rejected_at else None,
        "rejection_reason": revision.rejection_reason, "snapshot": revision.snapshot_json,
        "rejection_reason_code": revision.rejection_reason_code, "rejection_reason_label": revision.rejection_reason_label,
    } for revision in revisions]}


@router.post("/orders/{po_id}/approve", response_model=PurchaseOrderResponse)
def approve_purchase_order(
    po_id: uuid.UUID,
    payload: RevisionActionPayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin", "PlantManager", "Owner"])),
):
    decider_role = _po_decider_role(current_user)
    if decider_role is None:
        raise HTTPException(status_code=403, detail="Only the Owner or an Admin may decide purchase order approval")
    order = db.query(PurchaseOrder).filter(
        PurchaseOrder.id == po_id,
        PurchaseOrder.plant_id == plant_id,
    ).with_for_update().first()
    if not order:
        raise HTTPException(status_code=404, detail="Purchase order not found")
    if order.version != payload.expected_version:
        raise HTTPException(status_code=409, detail="Purchase order changed; reload before approving")
    # A scheduled draft the desk changed goes straight to the Owner: he approves it from the PO page
    # without a Submit step (the arrivals were his decision in the first place).
    direct = order.status == "DRAFT" and _owner_may_decide_own(order)
    if order.status != "SUBMITTED" and not direct:
        raise HTTPException(status_code=409, detail="Only submitted purchase orders can be approved")
    revision = _current_revision(db, order, lock=True)
    if revision.approval_state != ("DRAFT" if direct else "SUBMITTED"):
        raise HTTPException(status_code=409, detail="Current purchase revision is not awaiting approval")
    if payload.content_hash and payload.content_hash != revision.content_hash:
        raise HTTPException(status_code=409, detail="Purchase order content changed; reload before approving")
    # No PO of any source is approved with a zero or blank rate on a line (R2; before, only scheduled POs were checked).
    missing = [rm_calendar.material_name(line) for line in order.lines or [] if float(line.unit_cost or 0) <= 0]
    if missing:
        raise HTTPException(status_code=422, detail=f"Fill the rate for {', '.join(missing)} first (Edit / vendor change).")
    actor = _actor(current_user).strip().lower()
    makers = {str(revision.created_by or "").strip().lower(), str(revision.submitted_by or "").strip().lower()}
    # The Owner and an Admin may approve a revision they made or submitted (user decision 2026-10-30);
    # the history records it as approved by the same person.
    same_person = actor in makers
    # Not always APPROVED: a revision may have left every line received or closed.
    order.status = _approved_po_status(order)
    order.approved_by = _actor(current_user)
    order.approved_at = datetime.utcnow()
    order.approval_source = "OWNER"
    order.version += 1
    revision.approval_state = "APPROVED"
    revision.approved_by = order.approved_by
    revision.approved_at = order.approved_at
    revision.version += 1
    db.add(PurchaseApprovalDecision(
        revision_id=revision.id, decision="APPROVED", reason=payload.reason,
        content_hash=revision.content_hash, actor=_actor(current_user),
        actor_role=decider_role,
    ))
    db.commit()
    db.refresh(order)
    try:
        emit_audit_event(
            token=current_user.get("token", ""),
            event_type="purchase_order_approved",
            entity_type="purchase_order",
            entity_id=str(order.id),
            plant_id=str(plant_id),
            actor_role=decider_role,
            actor_email=current_user.get("sub"),
            summary=f"Purchase order {order.po_no} approved" + (f" by the same person ({decider_role})" if same_person else ""),
            payload={
                "po_no": order.po_no,
                "supplier_id": str(order.supplier_id),
                "supplier_name": order.supplier_name_snapshot,
                "approved_by": _actor(current_user),
                "approved_by_same_person": same_person,
                "approved_as": decider_role,
            },
        )
    except Exception as exc:
        _audit_logger.warning("audit emit failed for purchase_order_approved %s: %s", order.id, exc)
    return _serialize_order(order)


@router.post("/orders/{po_id}/reject", response_model=PurchaseOrderResponse)
def reject_purchase_order(
    po_id: uuid.UUID,
    payload: RevisionActionPayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin", "PlantManager", "Owner"])),
):
    decider_role = _po_decider_role(current_user)
    if decider_role is None:
        raise HTTPException(status_code=403, detail="Only the Owner or an Admin may decide purchase order approval")
    choice = _reason_choice(payload, "PURCHASE_REJECT", plant_id, current_user, "rejecting this PO")
    order = db.query(PurchaseOrder).filter(PurchaseOrder.id == po_id, PurchaseOrder.plant_id == plant_id).with_for_update().first()
    if not order:
        raise HTTPException(status_code=404, detail="Purchase order not found")
    if order.version != payload.expected_version or order.status != "SUBMITTED":
        raise HTTPException(status_code=409, detail="Purchase order changed or is no longer awaiting review")
    revision = _current_revision(db, order, lock=True)
    if payload.content_hash and payload.content_hash != revision.content_hash:
        raise HTTPException(status_code=409, detail="Purchase order content changed; reload before rejecting")
    actor = _actor(current_user)
    # The Owner or an Admin may also send back a revision they made themselves (user decision 2026-10-30).
    revision.approval_state = "REJECTED"
    revision.rejected_by = actor
    revision.rejected_at = datetime.utcnow()
    revision.rejection_reason = choice.text
    revision.rejection_reason_code, revision.rejection_reason_label, revision.rejection_reason_note = choice.code, choice.label, choice.note
    revision.version += 1
    order.status = "REJECTED"
    order.version += 1
    order.metadata_json = {**(order.metadata_json or {}), "rejection_reason": choice.text, "rejection_reason_code": choice.code,
        "rejection_reason_label": choice.label, "rejection_reason_note": choice.note}
    db.add(PurchaseApprovalDecision(revision_id=revision.id, decision="REJECTED", reason=choice.text,
        content_hash=revision.content_hash, actor=actor, actor_role=decider_role))
    db.commit()
    db.refresh(order)
    return _serialize_order(order)


@router.post("/orders/{po_id}/short-close", response_model=PurchaseOrderResponse)
def short_close_purchase_order(
    po_id: uuid.UUID,
    payload: ShortClosePayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["PlantManager", "Owner"])),
):
    order = db.query(PurchaseOrder).filter(PurchaseOrder.id == po_id, PurchaseOrder.plant_id == plant_id).with_for_update().first()
    if not order:
        raise HTTPException(status_code=404, detail="Purchase order not found")
    if order.version != payload.expected_version:
        raise HTTPException(status_code=409, detail="Purchase order changed; reload before short-closing")
    if order.status not in {"APPROVED", "PARTIALLY_RECEIVED"}:
        raise HTTPException(status_code=409, detail="Only an approved open purchase order can be short-closed")
    if all(float(line.qty_ordered or 0) - float(line.qty_received or 0) - float(line.qty_short_closed or 0) <= 1e-9 for line in order.lines or []):
        # Nothing is left open (e.g. a revision set the quantity to what came): close it as its lines say.
        order.status = _approved_po_status(order)
        order.version += 1
        db.commit()
        db.refresh(order)
        return _serialize_order(order)
    choice = _reason_choice(payload, "PO_CLOSE", order.plant_id or plant_id, current_user, "the short close")
    requested = {row.po_line_id: row.qty for row in payload.lines}
    if len(requested) != len(payload.lines):
        raise HTTPException(status_code=422, detail="A PO line may appear only once")
    if requested and not set(requested).issubset({line.id for line in order.lines or []}):
        raise HTTPException(status_code=422, detail="Short-close line is not part of this purchase order")
    closed_any = False
    for line in order.lines or []:
        open_qty = max(float(line.qty_ordered) - float(line.qty_received) - float(line.qty_short_closed or 0), 0)
        if open_qty <= 1e-9 or (requested and line.id not in requested):
            continue
        close_qty = open_qty if requested.get(line.id) is None else float(requested[line.id] or 0)
        if close_qty > open_qty + 1e-9:
            raise HTTPException(status_code=422, detail=f"Short-close quantity exceeds open balance for line {line.id}")
        line.qty_short_closed = float(line.qty_short_closed or 0) + close_qty
        line.line_status = "CLOSED" if line.qty_received + line.qty_short_closed + 1e-9 >= line.qty_ordered else "PARTIAL"
        remaining_close = Decimal(str(close_qty))
        # Delivery rows belong to the PO line (rows made before a revision keep an older revision link).
        schedules = db.query(PurchaseDeliverySchedule).filter(
            PurchaseDeliverySchedule.purchase_order_line_id == line.id,
            PurchaseDeliverySchedule.confirmation_status != "CANCELLED",
        ).order_by(PurchaseDeliverySchedule.delivery_date, PurchaseDeliverySchedule.created_at).with_for_update().all()
        for schedule in schedules:
            schedule_open = Decimal(str(schedule.planned_qty)) - Decimal(str(schedule.received_qty or 0)) - Decimal(str(schedule.cancelled_qty or 0))
            if schedule_open <= 0 or remaining_close <= 0:
                continue
            applied = min(schedule_open, remaining_close)
            schedule.cancelled_qty = float(Decimal(str(schedule.cancelled_qty or 0)) + applied)
            if Decimal(str(schedule.received_qty or 0)) <= 0 and Decimal(str(schedule.planned_qty)) - Decimal(str(schedule.cancelled_qty)) <= Decimal("0.0005"):
                schedule.confirmation_status = "CANCELLED"
                schedule.cancelled_at = datetime.utcnow()
            schedule.version += 1
            remaining_close -= applied
        closed_any = True
    if not closed_any:
        raise HTTPException(status_code=409, detail="No open quantity was selected for short-close")
    order.status = "SHORT_CLOSED" if all(_settle_line_status(line) == "CLOSED" for line in order.lines or []) else "PARTIALLY_RECEIVED"
    order.metadata_json = {**(order.metadata_json or {}), "short_close_reason": choice.text,
        "short_close_reason_code": choice.code, "short_close_reason_label": choice.label, "short_close_reason_note": choice.note,
        "short_closed_by": _actor(current_user), "short_closed_at": datetime.utcnow().isoformat()}
    order.version += 1
    db.commit()
    db.refresh(order)
    return _serialize_order(order)


@router.post("/orders/{po_id}/cancel", response_model=PurchaseOrderResponse)
def cancel_purchase_order(
    po_id: uuid.UUID,
    payload: RevisionActionPayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["PlantManager", "Owner"])),
):
    order = db.query(PurchaseOrder).filter(PurchaseOrder.id == po_id, PurchaseOrder.plant_id == plant_id).with_for_update().first()
    if not order:
        raise HTTPException(status_code=404, detail="Purchase order not found")
    if order.version != payload.expected_version:
        raise HTTPException(status_code=409, detail="Purchase order changed; reload before cancelling")
    if order.status in {"RECEIVED", "SHORT_CLOSED", "CANCELLED"} or any(float(line.qty_received or 0) > 0 for line in order.lines or []):
        raise HTTPException(status_code=409, detail="A PO with received quantity cannot be cancelled; use short-close (it also closes a PO with nothing open) or a controlled return")
    choice = _reason_choice(payload, "PO_CLOSE", order.plant_id or plant_id, current_user, "cancelling this PO")
    order.status = "CANCELLED"
    line_ids = [line.id for line in order.lines or []]
    schedules = db.query(PurchaseDeliverySchedule).filter(
        PurchaseDeliverySchedule.purchase_order_line_id.in_(line_ids),
        PurchaseDeliverySchedule.confirmation_status != "CANCELLED",
    ).with_for_update().all() if line_ids else []
    for schedule in schedules:
        remaining = Decimal(str(schedule.planned_qty)) - Decimal(str(schedule.received_qty or 0)) - Decimal(str(schedule.cancelled_qty or 0))
        if remaining > 0:
            schedule.cancelled_qty = float(Decimal(str(schedule.cancelled_qty or 0)) + remaining)
            schedule.confirmation_status = "CANCELLED"
            schedule.cancelled_at = datetime.utcnow()
            schedule.version += 1
    order.metadata_json = {**(order.metadata_json or {}), "cancellation_reason": choice.text,
        "cancellation_reason_code": choice.code, "cancellation_reason_label": choice.label, "cancellation_reason_note": choice.note,
        "cancelled_by": _actor(current_user), "cancelled_at": datetime.utcnow().isoformat()}
    order.version += 1
    db.commit()
    db.refresh(order)
    return _serialize_order(order)


@router.post("/orders/{po_id}/lines/{line_id}/reject-remainder")
def reject_purchase_remainder(
    po_id: uuid.UUID,
    line_id: uuid.UUID,
    payload: RejectRemainderPayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin", "Store", "PlantManager"])),
):
    order = (
        db.query(PurchaseOrder)
        .filter(PurchaseOrder.id == po_id, PurchaseOrder.plant_id == plant_id)
        .with_for_update()
        .first()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Purchase order not found")
    if order.status not in {"APPROVED", "PARTIALLY_RECEIVED"}:
        raise HTTPException(status_code=400, detail="Only approved purchase orders can record a rejected remainder")
    po_line = next((line for line in (order.lines or []) if line.id == line_id), None)
    if po_line is None:
        raise HTTPException(status_code=404, detail="Purchase order line not found")
    remaining = (
        float(po_line.qty_ordered or 0.0)
        - float(po_line.qty_received or 0.0)
        - float(getattr(po_line, "qty_rejected", 0.0) or 0.0)
    )
    if payload.qty_rejected - remaining > 1e-9:
        raise HTTPException(status_code=400, detail="Rejected quantity exceeds open PO remainder")
    if payload.disposition == "REPLACE" and not payload.replacement_qty:
        raise HTTPException(status_code=400, detail="Replacement disposition requires replacement_qty")
    remainder_reason = _reason_choice(payload, "RM_ISSUE", order.plant_id or plant_id, current_user, "the rejected remainder", required=False)
    usable_before = None
    try:
        from ..services.stock_calc import get_usable_item_qty

        usable_before = get_usable_item_qty(str(po_line.item_id), db)
    except Exception:
        usable_before = None
    po_line.qty_rejected = float(getattr(po_line, "qty_rejected", 0.0) or 0.0) + float(payload.qty_rejected)
    po_line.line_status = _line_status(po_line.qty_ordered, po_line.qty_received, po_line.qty_rejected)
    metadata = dict(po_line.metadata_json or {})
    metadata["rejected_remainder"] = {
        "qty": float(po_line.qty_rejected or 0.0),
        "disposition": payload.disposition,
        "actor": _actor(current_user),
        **({"reason": remainder_reason.text, "reason_code": remainder_reason.code, "reason_label": remainder_reason.label,
            "reason_note": remainder_reason.note} if remainder_reason else {}),
    }
    po_line.metadata_json = metadata
    flag_modified(po_line, "metadata_json")
    open_after = (
        float(po_line.qty_ordered or 0.0)
        - float(po_line.qty_received or 0.0)
        - float(po_line.qty_rejected or 0.0)
    )
    for schedule in list(po_line.schedules or []):
        if str(schedule.confirmation_status or "").upper() == "CANCELLED":
            continue
        allocated = round(sum(float(row.allocated_qty or 0.0) for row in (schedule.allocations or [])), 6)
        leftover = max(0.0, float(schedule.scheduled_qty or 0.0) - allocated)
        if leftover > 1e-9 and open_after <= 1e-9:
            schedule.confirmation_status = "CANCELLED"
            schedule.cancelled_at = datetime.utcnow()
            schedule.notes = (schedule.notes or "") + " | remainder rejected"
    replacement_line_id = None
    if payload.disposition == "REPLACE":
        replacement = PurchaseOrderLine(
            purchase_order_id=order.id,
            item_id=po_line.item_id,
            qty_ordered=float(payload.replacement_qty),
            qty_received=0.0,
            qty_rejected=0.0,
            unit_cost=po_line.unit_cost,
            incoming_qc_required=True,
            line_status="OPEN",
            notes=f"Replacement for rejected remainder of line {po_line.id}",
            metadata_json={"replacement_of_line_id": str(po_line.id), "not_stock": True},
        )
        db.add(replacement)
        db.flush()
        replacement_line_id = str(replacement.id)
    order.status = _po_status([line.line_status for line in order.lines or []])
    db.commit()
    db.refresh(order)
    usable_after = usable_before
    try:
        from ..services.stock_calc import get_usable_item_qty

        usable_after = get_usable_item_qty(str(po_line.item_id), db)
    except Exception:
        pass
    return {
        **_serialize_order(order),
        "rejected_line_id": str(po_line.id),
        "qty_rejected": float(po_line.qty_rejected or 0.0),
        "qty_received": float(po_line.qty_received or 0.0),
        "qty_open": round(max(0.0, open_after), 6),
        "replacement_line_id": replacement_line_id,
        "usable_stock_unchanged": usable_before is None or abs(float(usable_before) - float(usable_after or 0.0)) < 1e-9,
    }


@router.get("/receipts")
def list_purchase_receipts(
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(get_current_user),
):
    rows = (
        db.query(PurchaseReceipt)
        # Batch-load relations instead of one query per receipt/line.
        .options(
            selectinload(PurchaseReceipt.order),
            selectinload(PurchaseReceipt.lines).selectinload(PurchaseReceiptLine.item),
            selectinload(PurchaseReceipt.lines).selectinload(PurchaseReceiptLine.batch),
        )
        .filter(PurchaseReceipt.plant_id == plant_id)
        .order_by(PurchaseReceipt.created_at.desc())
        .limit(limit)
        .all()
    )
    return {
        "items": [
            {
                "id": str(receipt.id),
                "purchase_order_id": str(receipt.purchase_order_id),
                "po_no": receipt.order.po_no if receipt.order else None,
                "grn_no": receipt.grn_no,
                "received_date": receipt.received_date.isoformat(),
                "status": receipt.status,
                "lines": [
                    {
                        "id": str(line.id),
                        "po_line_id": str(line.purchase_order_line_id),
                        "item_id": str(line.item_id),
                        "item_code": line.item.item_code if line.item else None,
                        "item_name": line.item.name if line.item else None,
                        "batch_id": str(line.batch_id) if line.batch_id else None,
                        "batch_no": line.batch.batch_no if line.batch else None,
                        "qty_received": float(line.qty_received or 0.0),
                        "unit_cost": float(line.unit_cost or 0.0),
                        "qc_status": line.qc_status,
                        "schedule_allocation": (
                            {
                                "id": str(line.schedule_allocations[0].id),
                                "schedule_id": str(line.schedule_allocations[0].schedule_id),
                                "allocated_qty": float(line.schedule_allocations[0].allocated_qty),
                            }
                            if line.schedule_allocations
                            else None
                        ),
                    }
                    for line in (receipt.lines or [])
                ],
            }
            for receipt in rows
        ]
    }


@router.post("/receipt-lines/{line_id}/qc")
def update_receipt_line_qc(
    line_id: uuid.UUID,
    payload: ReceiptQcPayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin", "Store", "PlantManager", "QC", "InwardQC"])),
):
    line = (
        db.query(PurchaseReceiptLine)
        .join(PurchaseReceipt, PurchaseReceiptLine.receipt_id == PurchaseReceipt.id)
        .filter(PurchaseReceiptLine.id == line_id, PurchaseReceipt.plant_id == plant_id)
        .first()
    )
    if not line:
        raise HTTPException(status_code=404, detail="Receipt line not found")
    raise HTTPException(
        status_code=403,
        detail=(
            "Incoming QC PASS/UNRESTRICTED verdicts belong to QC/inventory, not the purchase desk. "
            "This purchase path does not set receipt QC status."
        ),
    )


@router.get("/schedules")
def list_supplier_schedules(
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(get_current_user),
):
    rows = (
        db.query(PurchaseLineSchedule)
        .filter(PurchaseLineSchedule.plant_id == plant_id)
        .order_by(PurchaseLineSchedule.current_date.asc(), PurchaseLineSchedule.created_at.asc())
        .all()
    )
    return {
        "ledger": False,
        "items": [serialize_schedule(row, db) for row in rows],
    }


@router.post("/orders/{po_id}/schedules")
def commit_supplier_schedules(
    po_id: uuid.UUID,
    payload: SupplierScheduleCommit,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    # Dated deliveries are the purchase desk's (spec 2.8: same roles as vendor-confirm).
    current_user: dict = Depends(purchase_desk),
):
    order = db.query(PurchaseOrder).filter(PurchaseOrder.id == po_id, PurchaseOrder.plant_id == plant_id).with_for_update().first()
    if not order:
        raise HTTPException(status_code=404, detail="Purchase order not found")
    if order.status in {"CANCELLED", "SHORT_CLOSED", "RECEIVED"}:
        raise HTTPException(409, "Closed purchase orders cannot receive new delivery commitments")
    lines_by_id = {line.id: line for line in order.lines or []}
    created = []
    for idx, row in enumerate(payload.rows, start=1):
        po_line = lines_by_id.get(row.purchase_order_line_id)
        if not po_line:
            raise HTTPException(status_code=404, detail=f"Purchase line not found for schedule row {idx}")
        remainder = max(0, float(po_line.qty_ordered or 0) - float(po_line.qty_received or 0) - float(po_line.qty_short_closed or 0))
        # Dated commitments the desk enters replace the line's PO-date placeholder row; any quantity
        # they leave undated shows as "no dated row" again until it gets its own date.
        _yield_default_rows(db, po_line, float("inf"), _actor(current_user))
        next_total = active_scheduled_qty(db, po_line.id) + float(row.scheduled_qty)
        if next_total > remainder + 1e-9:
            raise HTTPException(
                status_code=400,
                detail=f"Scheduled quantity for line {idx} exceeds unordered remainder of the PO line",
            )
        current_date = row.current_date or row.promised_date
        schedule = PurchaseLineSchedule(
            plant_id=plant_id,
            purchase_order_line_id=po_line.id,
            scheduled_qty=row.scheduled_qty,
            promised_date=row.promised_date,
            current_date=current_date,
            confirmation_status=row.confirmation_status,
            notes=row.notes,
            created_by=_actor(current_user),
        )
        db.add(schedule)
        db.flush()
        created.append(serialize_schedule(schedule, db))
    db.commit()
    return {"purchase_order_id": str(order.id), "po_no": order.po_no, "ledger": False, "items": created}


DEFAULT_ROW_NOTE = "Expected date on the PO"


def _yield_default_rows(db: Session, po_line: PurchaseOrderLine, needed: float, actor: str) -> None:
    """Free ``needed`` qty from the line's automatic PO-date rows (latest first, never a received
    part): partly cancelled, or cancelled whole, with the change kept in their history."""
    rows = db.query(PurchaseLineSchedule).filter(
        PurchaseLineSchedule.purchase_order_line_id == po_line.id,
        PurchaseLineSchedule.confirmation_status != "CANCELLED",
        PurchaseLineSchedule.notes == DEFAULT_ROW_NOTE,
        PurchaseLineSchedule.source_plan_entry_id.is_(None),
    ).order_by(PurchaseLineSchedule.current_date.desc()).with_for_update().all()
    for row in rows:
        if needed <= 1e-9:
            break
        free = max(0.0, float(row.scheduled_qty or 0) - float(row.cancelled_qty or 0) - float(row.received_qty or 0))
        take = min(free, needed)
        if take <= 0:
            continue
        row.cancelled_qty = float(row.cancelled_qty or 0) + take
        whole = float(row.scheduled_qty or 0) - float(row.cancelled_qty or 0) - float(row.received_qty or 0) <= 1e-9
        row.change_history = [*(row.change_history or []), {
            "version": int(row.version or 1) + 1, "previous_date": row.current_date.isoformat(), "current_date": row.current_date.isoformat(),
            "previous_status": row.confirmation_status, "status": "CANCELLED" if whole and float(row.received_qty or 0) <= 0 else row.confirmation_status,
            "reason": "Replaced by dated delivery commitments", "actor": actor, "changed_at": datetime.utcnow().isoformat() + "Z",
        }]
        if whole and float(row.received_qty or 0) <= 0:
            row.confirmation_status = "CANCELLED"
            row.cancelled_at = datetime.utcnow()
        row.version = int(row.version or 1) + 1
        needed -= take
    db.flush()


class SupplierScheduleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    expected_version: int = Field(ge=1)
    current_date: date
    confirmation_status: str = Field(pattern="^(TENTATIVE|CONFIRMED|CANCELLED)$")
    reason: Optional[str] = Field(default=None, max_length=500)
    reason_code: Optional[str] = Field(default=None, max_length=80)
    reason_note: Optional[str] = Field(default=None, max_length=500)


@router.patch("/schedules/{schedule_id}")
def update_supplier_schedule(schedule_id: uuid.UUID, payload: SupplierScheduleUpdate,
    db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(purchase_desk)):
    # Confirming or moving a vendor date is vendor-confirm work (spec 2.8: the purchase desk and the Owner).
    row = db.query(PurchaseLineSchedule).filter_by(id=schedule_id, plant_id=plant_id).with_for_update().first()
    if not row:
        raise HTTPException(404, "Supplier schedule not found")
    if row.version != payload.expected_version:
        raise HTTPException(409, "Supplier schedule changed; refresh before editing")
    if row.confirmation_status == "CANCELLED":
        raise HTTPException(409, "Cancelled commitments remain in history; create a new schedule for remaining quantity")
    if row.order_line.order.status in {"CANCELLED", "SHORT_CLOSED"}:
        raise HTTPException(409, "This purchase order is closed")
    # Moving or cancelling a delivery picks a SUPPLIER_SCHEDULE code (owner decision 4, 1 Nov 2026); a vendor
    # confirming the same date is not a change and needs none (a code that is sent is still checked).
    is_change = payload.current_date != row.current_date or payload.confirmation_status == "CANCELLED"
    choice = _reason_choice(payload, "SUPPLIER_SCHEDULE", plant_id, current_user, "the schedule change", required=is_change)
    reason_text = choice.text if choice else (str(payload.reason_note or payload.reason or "").strip() or "Vendor confirmed")
    if payload.confirmation_status != "CANCELLED" and payload.current_date < ist_today() and (
            payload.current_date != row.current_date or payload.confirmation_status == "CONFIRMED"):
        # Same rule as vendor-confirm and the calendar: a vendor's date is today or later.
        raise HTTPException(422, f"{rm_calendar.indian_date(payload.current_date)} has passed. Pick today or a later day.")
    row.change_history = [*(row.change_history or []), {
        "version": row.version + 1, "previous_date": row.current_date.isoformat(),
        "current_date": payload.current_date.isoformat(), "previous_status": row.confirmation_status,
        "status": payload.confirmation_status, "reason": reason_text,
        **({"reason_code": choice.code, "reason_label": choice.label, "reason_note": choice.note} if choice else {}),
        "actor": _actor(current_user), "changed_at": datetime.utcnow().isoformat() + "Z",
    }]
    row.current_date = payload.current_date
    row.confirmation_status = payload.confirmation_status
    row.notes = reason_text[:500]
    row.version += 1
    if payload.confirmation_status == "CANCELLED":
        row.cancelled_qty = max(0, row.scheduled_qty - row.received_qty)
        row.cancelled_at = datetime.utcnow()
    # The calendar arrival follows its delivery row; a confirmation is the vendor's (spec 3).
    for entry in db.query(ProcurementPlanEntry).filter(ProcurementPlanEntry.schedule_row_id == row.id).all():
        entry.entry_date = payload.current_date
        entry.updated_by, entry.updated_at = _actor(current_user), datetime.utcnow()
    if payload.confirmation_status == "CONFIRMED":
        order = row.order_line.order
        order.vendor_confirmed_at, order.vendor_confirmed_by = datetime.utcnow(), _actor(current_user)
    db.commit()
    return serialize_schedule(row, db)


@router.post("/receipt-lines/{line_id}/allocate-schedule")
def allocate_receipt_line_schedule(
    line_id: uuid.UUID,
    payload: ReceiptScheduleAllocate,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin", "Store", "PlantManager", "GRN"])),
):
    receipt_line = (
        db.query(PurchaseReceiptLine)
        .join(PurchaseReceipt, PurchaseReceiptLine.receipt_id == PurchaseReceipt.id)
        .filter(PurchaseReceiptLine.id == line_id, PurchaseReceipt.plant_id == plant_id)
        .with_for_update()
        .first()
    )
    if not receipt_line:
        raise HTTPException(status_code=404, detail="Receipt line not found")
    schedule = db.query(PurchaseLineSchedule).filter(
        PurchaseLineSchedule.id == payload.schedule_id,
        PurchaseLineSchedule.plant_id == plant_id,
    ).with_for_update().first()
    if not schedule:
        raise HTTPException(status_code=404, detail="Supplier schedule not found")
    qty = float(payload.allocated_qty if payload.allocated_qty is not None else receipt_line.qty_received)
    allocation, replayed = allocate_receipt_to_schedule(
        db,
        plant_id=plant_id,
        receipt_line=receipt_line,
        schedule=schedule,
        qty=qty,
    )
    db.commit()
    return {
        "id": str(allocation.id),
        "receipt_line_id": str(receipt_line.id),
        "schedule_id": str(schedule.id),
        "allocated_qty": float(allocation.allocated_qty),
        "idempotent": replayed,
        "ledger": False,
        "schedule": serialize_schedule(schedule, db),
    }


@router.post("/workbook/preview")
def preview_purchase_workbook(
    payload: WorkbookImportPayload,
    current_user: dict = Depends(require_role(["Admin", "Store", "PlantManager", "Owner"])),
):
    del current_user
    return preview_workbook(sheet_name=payload.sheet_name, rows=payload.rows)


@router.post("/workbook/commit")
def commit_purchase_workbook(
    payload: WorkbookImportPayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin", "Store", "PlantManager", "Owner"])),
):
    return commit_workbook(
        db,
        plant_id=plant_id,
        source_name=payload.source_name,
        sheet_name=payload.sheet_name,
        rows=payload.rows,
        current_user=current_user,
        create_purchase_order=create_purchase_order,
        purchase_order_create_cls=PurchaseOrderCreate,
        purchase_order_line_create_cls=PurchaseOrderLineCreate,
    )


@router.get("/orders/{po_id}/print")
def print_purchase_order(
    po_id: uuid.UUID,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(get_current_user),
):
    from ..services.open_orders import plant_settings
    from ..services.po_print import revision_document

    order = _order_for_plant(db, po_id, plant_id)
    serialized = _serialize_order(order)
    issuer = resolve_po_issuer(order.metadata_json or {})
    revision = db.query(PurchaseOrderRevision).filter(PurchaseOrderRevision.purchase_order_id == order.id,
                                                      PurchaseOrderRevision.revision_no == order.current_revision_no).first()
    # The same document the PDF prints (client format, R2), so the page and the PDF say the same thing.
    document = revision_document(order, revision, _schedule_rows_for(db, revision), plant=_plant_master(current_user.get("token", ""), plant_id),
                                 settings=plant_settings(db, plant_id), names=_people_names(current_user.get("token", ""))) if revision else None
    return {
        **serialized,
        **issuer,
        "document": document,
        "letterhead": {
            "issuer_name": issuer.get("issuer_name"),
            "issuer_status": issuer.get("issuer_status"),
            "tax_terms": serialized.get("tax_terms"),
            "payment_terms": serialized.get("payment_terms"),
            "freight_terms": serialized.get("freight_terms"),
            "delivery_terms": serialized.get("delivery_terms"),
            "test_report_terms": serialized.get("test_report_terms"),
            "special_instruction": serialized.get("special_instruction"),
        },
    }


@router.post("/receipts/{receipt_id}/evidence")
def attach_receipt_evidence(
    receipt_id: uuid.UUID,
    payload: ReceiptEvidenceCreate,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin", "Store", "PlantManager", "Owner", "QC", "GRN", "InwardQC"])),
):
    kind = payload.kind.strip().upper()
    if kind not in {"TEST_REPORT", "CHALLAN"}:
        raise HTTPException(status_code=400, detail="Evidence kind must be TEST_REPORT or CHALLAN")
    receipt = (
        db.query(PurchaseReceipt)
        .filter(PurchaseReceipt.id == receipt_id, PurchaseReceipt.plant_id == plant_id)
        .first()
    )
    if not receipt:
        raise HTTPException(status_code=404, detail="Receipt not found")
    line = next((row for row in (receipt.lines or []) if row.batch_id == payload.batch_id), None)
    if line is None:
        raise HTTPException(status_code=409, detail="Evidence batch is not on this receipt")
    batch = (
        db.query(StockBatch)
        .filter(StockBatch.id == payload.batch_id, StockBatch.plant_id == plant_id)
        .first()
    )
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found")
    metadata = dict(batch.inward_metadata or {})
    evidence = list(metadata.get("receipt_evidence") or [])
    entry = {
        "kind": kind,
        "filename": payload.filename,
        "sha256": payload.sha256,
        "content_type": payload.content_type,
        "receipt_id": str(receipt.id),
        "receipt_line_id": str(line.id),
        "batch_id": str(batch.id),
        "grn_no": receipt.grn_no,
        "attached_by": _actor(current_user),
        "attached_at": datetime.utcnow().isoformat(),
    }
    evidence.append(entry)
    metadata["receipt_evidence"] = evidence
    batch.inward_metadata = metadata
    flag_modified(batch, "inward_metadata")
    db.commit()
    db.refresh(batch)
    return {
        "receipt_id": str(receipt.id),
        "batch_id": str(batch.id),
        "linked": True,
        "evidence": evidence,
    }
