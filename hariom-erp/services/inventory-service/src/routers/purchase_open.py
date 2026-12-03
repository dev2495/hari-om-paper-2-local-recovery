"""Open POs, dated POs, the purchase planner supply, purchase print settings and the vendor on-time report
(R2, 29 Nov 2026). Rules live in ``services/open_orders.py``; dated POs are made by the normal PO code
(``routers/purchase._create_purchase_order``) so everything downstream treats them as ordinary POs."""
from __future__ import annotations

import logging
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from io import BytesIO
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import or_
from sqlalchemy import text as sql_text
from sqlalchemy.orm import Session, selectinload

from ..database import get_db
from ..models import (
    ItemMaster,
    PurchaseApprovalDecision,
    PurchaseLineSchedule,
    PurchaseOpenOrder,
    PurchaseOpenOrderLine,
    PurchaseOrder,
    PurchaseOrderLine,
    PurchaseOrderRevision,
    PurchaseOrderRevisionLine,
)
from ..models_weight import PlantSetting
from ..services import open_orders as svc
from ..services import rm_calendar
from ..services.books import ist_today
from ..services.procurement import canonical_hash
from ..utils.audit_client import emit_audit_event
from ..utils.auth import authorized_plant_ids, get_current_plant, get_current_plant_scope, get_current_user, is_actual_owner, require_role
from ..utils.people import actor_name
from ..utils.plain_validation import PlainValidationRoute
from . import purchase as po_router

_log = logging.getLogger(__name__)
# Validation answers are plain sentences (never the input echoed back), so a raw NaN is a 422, not a 500.
router = APIRouter(prefix="/inventory/purchase", tags=["inventory-purchase-open"], route_class=PlainValidationRoute)

MAKER_ROLES = ["Store", "Planner", "PlantManager", "Owner"]
CLOSER_ROLES = ["PlantManager", "Owner"]
VIEWER_ROLES = ["Store", "Planner", "PlantManager", "Owner", "GRN", "Accounts"]
# Purchase print settings and the release check: the purchase desk (and GRN, which books at the gate), Owner, Admin.
PURCHASE_ROLES = ["Store", "Planner", "PlantManager", "GRN", "Accounts", "Owner"]
KG = Decimal("0.001")
MAX_FUTURE_DAYS = 366       # a delivery or a move is at most a year ahead
MAX_VALID_DAYS = 5 * 366    # an open PO is valid for at most about five years
MAX_BACK_DAYS = 366         # an open PO is dated at most a year back
BOOKING_DESK = {"Store", "Planner", "PlantManager"}
PULL_ROLES = {"Store", "Planner", "PlantManager", "GRN"}


def _audit(current_user: dict, plant_id: str, event_type: str, entity_id: Any, summary: str, payload: dict[str, Any]) -> None:
    try:
        emit_audit_event(token=current_user.get("token", ""), event_type=event_type, entity_type="purchase_open_order",
                         entity_id=str(entity_id), plant_id=str(plant_id), actor_role=svc.role_of(current_user),
                         actor_email=current_user.get("sub"), summary=summary, payload=payload)
    except Exception as exc:  # pragma: no cover - audit is best effort, as for POs
        _log.warning("audit emit failed for %s %s: %s", event_type, entity_id, exc)


def _decider(current_user: dict) -> str:
    role = po_router._po_decider_role(current_user)
    if role is None:
        raise HTTPException(403, "Only the Owner or an Admin decides open POs.")
    return role


def _load(db: Session, plant_id: str, open_order_id: uuid.UUID, *, lock: bool = False) -> PurchaseOpenOrder:
    query = db.query(PurchaseOpenOrder).filter(PurchaseOpenOrder.id == open_order_id, PurchaseOpenOrder.plant_id == plant_id)
    if lock:
        query = query.with_for_update()
    order = query.first()
    if order is None:
        raise HTTPException(404, "Open PO not found")
    return order


def _check_version(order: Any, expected: int, what: str) -> None:
    if int(order.version or 1) != int(expected):
        raise HTTPException(409, f"This open PO changed; reload before {what}.")


def _detail(db: Session, order: PurchaseOpenOrder, current_user: dict) -> dict[str, Any]:
    db.refresh(order)
    return svc.detail(db, order, owner_may_decide=po_router._po_decider_role(current_user) is not None,
                      names=po_router._people_names(str(current_user.get("token") or "")))


def _reason(payload: Any, category: str, plant_id: str, current_user: dict, what: str, *, required: bool = True):
    return po_router._reason_choice(payload, category, plant_id, current_user, what, required=required)


# ---------------------------------------------------------------- settings (System › Plants)


class LetterheadIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tagline: Optional[str] = Field(default=None, max_length=120)
    email: Optional[str] = Field(default=None, max_length=200)
    phone: Optional[str] = Field(default=None, max_length=120)


class PurchaseSettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(ge=0)
    open_po_prefix: str = Field(min_length=1, max_length=30)
    terms: list[str] = Field(default_factory=list, max_length=20)
    letterhead: LetterheadIn = Field(default_factory=LetterheadIn)


@router.get("/settings")
def get_purchase_settings(db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                          current_user: dict = Depends(require_role(PURCHASE_ROLES))):
    return svc.plant_settings(db, plant_id)


@router.put("/settings")
def update_purchase_settings(payload: PurchaseSettingsIn, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                             current_user: dict = Depends(require_role(["Owner"]))):
    """Owner / Admin set the open PO prefix, the terms new open POs start with and the letterhead lines."""
    prefix = svc.clean_prefix(payload.open_po_prefix)
    terms = [" ".join(str(term).split()) for term in payload.terms if str(term or "").strip()]
    if any(len(term) > 300 for term in terms):
        raise HTTPException(422, "Keep each term under 300 characters.")
    row = db.query(PlantSetting).filter(PlantSetting.plant_id == plant_id).with_for_update().first()
    current = int(getattr(row, "purchase_settings_version", 0) or 0) if row is not None else 0
    if payload.expected_version != current:
        raise HTTPException(409, "The purchase print settings changed; reload before saving.")
    if row is None:
        row = PlantSetting(plant_id=plant_id, version=1, purchase_settings_version=0)
        db.add(row)
    before = svc.settings_payload(plant_id, row)
    row.open_po_prefix = prefix
    row.po_terms = terms or None
    row.po_letterhead = {key: (value or "").strip() for key, value in payload.letterhead.model_dump().items()}
    row.purchase_settings_version = current + 1
    row.updated_by = svc.actor_of(current_user)
    row.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(row)
    after = svc.settings_payload(plant_id, row)
    _audit(current_user, plant_id, "purchase_settings_changed", plant_id, f"Purchase print settings changed (open PO prefix {prefix})",
           {"before": before, "after": after})
    return after


# ---------------------------------------------------------------- payloads


# INR rates are typed to the paisa (2 places), kg to the gram (3 places), so rate × qty prints as the amount.
Rate = Field(default=None, ge=0, le=1000000, decimal_places=2)
LineKg = Field(default=None, ge=KG, le=100000000, decimal_places=3)


def _rate_blank_not_zero(value: Optional[Decimal]) -> Optional[Decimal]:
    """Rates are optional on an open PO and blank means "rate not agreed" (review N-H): an explicit ₹0 is refused,
    so a ₹0 line is never approved as a price nor ranked as the cheapest carrier."""
    if value is not None and value == 0:
        raise ValueError("Leave the rate blank if it isn't agreed yet")
    return value


class OpenLineIn(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    item_id: uuid.UUID
    rate: Optional[Decimal] = Rate
    qty_kg: Optional[Decimal] = LineKg
    width_mm: Optional[Decimal] = Field(default=None, ge=0, le=100000)
    diameter_in: Optional[Decimal] = Field(default=None, ge=0, le=1000)
    cobb: Optional[str] = Field(default=None, max_length=40)
    notes: Optional[str] = Field(default=None, max_length=500)

    @field_validator("rate")
    @classmethod
    def rate_blank_not_zero(cls, value: Optional[Decimal]) -> Optional[Decimal]:
        return _rate_blank_not_zero(value)


class OpenOrderFields(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    supplier_id: uuid.UUID
    # Accepted for old callers but ignored: inventory reads the vendor's name and facts from the vendor master.
    supplier_name: Optional[str] = Field(default=None, max_length=200)
    vendor_snapshot: Optional[dict[str, Any]] = None
    po_date: Optional[date] = None
    contact_person: Optional[str] = Field(default=None, max_length=200)
    total_qty_kg: Decimal = Field(ge=KG, le=100000000, decimal_places=3)
    valid_till: Optional[date] = None
    terms: Optional[list[str]] = Field(default=None, max_length=20)
    special_instruction: Optional[str] = Field(default=None, max_length=1000)
    notes: Optional[str] = Field(default=None, max_length=1000)
    lines: list[OpenLineIn] = Field(min_length=1, max_length=60)



class OpenOrderCreate(OpenOrderFields):
    request_id: uuid.UUID


class OpenOrderEdit(OpenOrderFields):
    expected_version: int = Field(gt=0)


class VersionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(gt=0)
    reason_code: Optional[str] = Field(default=None, max_length=80)
    reason_note: Optional[str] = Field(default=None, max_length=1000)


class AmendLine(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    line_id: uuid.UUID
    rate: Optional[Decimal] = Rate
    qty_kg: Optional[Decimal] = LineKg
    width_mm: Optional[Decimal] = Field(default=None, ge=0, le=100000)
    diameter_in: Optional[Decimal] = Field(default=None, ge=0, le=1000)
    cobb: Optional[str] = Field(default=None, max_length=40)

    @field_validator("rate")
    @classmethod
    def rate_blank_not_zero(cls, value: Optional[Decimal]) -> Optional[Decimal]:
        return _rate_blank_not_zero(value)


class AmendPayload(VersionPayload):
    lines: list[AmendLine] = Field(default_factory=list, max_length=60)
    add_lines: list[OpenLineIn] = Field(default_factory=list, max_length=60)
    total_qty_kg: Optional[Decimal] = LineKg
    valid_till: Optional[date] = None
    contact_person: Optional[str] = Field(default=None, max_length=200)
    terms: Optional[list[str]] = Field(default=None, max_length=20)
    special_instruction: Optional[str] = Field(default=None, max_length=1000)


class ReleaseLine(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    open_order_line_id: uuid.UUID
    qty_kg: Decimal = Field(ge=KG, le=100000000, decimal_places=3)


class ReleaseCheckIn(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    lines: list[ReleaseLine] = Field(min_length=1, max_length=60)
    exclude_po_id: Optional[uuid.UUID] = None


class DatedLineIn(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    open_order_line_id: uuid.UUID
    qty_kg: Decimal = Field(ge=KG, le=100000000, decimal_places=3)
    width_mm: Optional[float] = Field(default=None, ge=0, le=100000)
    diameter_in: Optional[float] = Field(default=None, ge=0, le=1000)
    slitted_width_mm: Optional[float] = Field(default=None, ge=0, le=100000)
    gsm: Optional[float] = Field(default=None, ge=0, le=10000)
    bf: Optional[float] = Field(default=None, ge=0, le=1000)
    plybond: Optional[float] = Field(default=None, ge=0, le=100000)
    bulk: Optional[float] = Field(default=None, ge=0, le=100)
    cobb: Optional[str] = Field(default=None, max_length=120)
    rate: Optional[Decimal] = Rate
    notes: Optional[str] = Field(default=None, max_length=500)


class DatedOrderIn(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    request_id: uuid.UUID
    delivery_date: date
    unscheduled: bool = False
    notes: Optional[str] = Field(default=None, max_length=500)
    over_release_reason_code: Optional[str] = Field(default=None, max_length=80)
    over_release_reason_note: Optional[str] = Field(default=None, max_length=1000)
    # The Owner's rate that differs from the open PO line needs an OPEN_PO_AMEND reason (falls back to the over-release one).
    rate_reason_code: Optional[str] = Field(default=None, max_length=80)
    rate_reason_note: Optional[str] = Field(default=None, max_length=1000)
    lines: list[DatedLineIn] = Field(min_length=1, max_length=60)


class ReschedulePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(gt=0)
    delivery_date: date
    reason_code: Optional[str] = Field(default=None, max_length=80)
    reason_note: Optional[str] = Field(default=None, max_length=1000)


class PullNextPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(gt=0)
    open_order_line_id: Optional[uuid.UUID] = None
    reason_code: Optional[str] = Field(default=None, max_length=80)
    reason_note: Optional[str] = Field(default=None, max_length=1000)


# ---------------------------------------------------------------- helpers


def _clean_terms(terms: Optional[list[str]], plant_id: str, db: Session) -> list[str]:
    if terms is None:
        return list(svc.plant_settings(db, plant_id)["terms"])
    cleaned = [" ".join(str(term).split()) for term in terms if str(term or "").strip()]
    if any(len(term) > 300 for term in cleaned):
        raise HTTPException(422, "Keep each term under 300 characters.")
    return cleaned


def _items_for(db: Session, plant_id: str, lines: list[OpenLineIn]) -> dict[str, ItemMaster]:
    ids = [line.item_id for line in lines]
    if len(set(ids)) != len(ids):
        raise HTTPException(422, "Each material appears once on an open PO; put its whole quantity on one line.")
    items = {str(item.id): item for item in db.query(ItemMaster).filter(ItemMaster.id.in_(ids), ItemMaster.plant_id == plant_id).all()}
    for index, line in enumerate(lines, start=1):
        item = items.get(str(line.item_id))
        if item is None:
            raise HTTPException(404, f"Line {index}: the material is not in this plant's materials list.")
        if str(getattr(item, "active", "true")).lower() != "true":
            raise HTTPException(409, f"Line {index}: {getattr(item, 'name', 'Material')} is disabled in masters and cannot go on an open PO.")
        if svc._enum(item.type) not in svc.OPEN_PO_ITEM_TYPES or svc._enum(item.uom) != "KG":
            raise HTTPException(422, f"Line {index}: {item.name} cannot go on an open PO. Open POs carry paper and other materials bought by the kg.")
    return items


def _make_line(order: PurchaseOpenOrder, line_no: int, line: OpenLineIn, item: ItemMaster) -> PurchaseOpenOrderLine:
    return PurchaseOpenOrderLine(
        open_order_id=order.id, plant_id=order.plant_id, line_no=line_no, item_id=item.id, item_code_snapshot=item.item_code,
        item_name_snapshot=item.name, uom="KG", rate=line.rate, qty_kg=line.qty_kg, width_mm=line.width_mm,
        diameter_in=line.diameter_in, cobb=(line.cobb or "").strip() or None, spec_json=svc.master_spec(item),
        notes=(line.notes or "").strip() or None,
    )


def _check_dates(po_date: date, valid_till: Optional[date]) -> None:
    today = ist_today()
    if po_date < today - timedelta(days=MAX_BACK_DAYS) or po_date > today + timedelta(days=31):
        raise HTTPException(422, f"Pick an open PO date between {rm_calendar.indian_date(today - timedelta(days=MAX_BACK_DAYS))} and "
                                 f"{rm_calendar.indian_date(today + timedelta(days=31))}.")
    if valid_till and valid_till < po_date:
        raise HTTPException(422, "Valid till is before the open PO date.")
    if valid_till and valid_till > today + timedelta(days=MAX_VALID_DAYS):
        raise HTTPException(422, f"Valid till can be at most five years ahead ({rm_calendar.indian_date(today + timedelta(days=MAX_VALID_DAYS))}).")


def delivery_window(day: date, what: str = "the delivery date") -> None:
    """A delivery (booking, move or a dated PO revision) is today or later, and at most a year ahead."""
    today = ist_today()
    if day < today:
        raise HTTPException(422, f"{rm_calendar.indian_date(day)} has passed. Pick today or a later day for {what}.")
    if day > today + timedelta(days=MAX_FUTURE_DAYS):
        raise HTTPException(422, f"Pick {what} within a year, by {rm_calendar.indian_date(today + timedelta(days=MAX_FUTURE_DAYS))}.")


def after_valid_till(open_order: Any, day: Optional[date]) -> Optional[str]:
    """A warning (never a refusal) when a delivery falls after the open PO's valid-till date; the Owner may extend it."""
    if open_order is None or not open_order.valid_till or not day or day <= open_order.valid_till:
        return None
    return (f"{rm_calendar.indian_date(day)} is after {open_order.open_po_no}'s valid-till date ({rm_calendar.indian_date(open_order.valid_till)}). "
            "It is booked and flagged; the Owner can extend the date by amending the open PO.")


def request_lock(db: Session, kind: str, plant_id: str, request_id: Any) -> None:
    """Serialise retries of one request key, so a double click or a retry returns the saved record (never a 500)."""
    db.execute(sql_text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": f"{kind}:{plant_id}:{request_id}"})


def apply_vendor(order: PurchaseOpenOrder, current_user: dict, plant_id: str, supplier_id: Any, contact_person: Optional[str]) -> None:
    """Vendor name and facts from this plant's vendor master (whatever the caller sent is ignored)."""
    from ..services.vendor_master import checked_vendor

    name, facts, contact = checked_vendor(str(current_user.get("token") or ""), plant_id, supplier_id)
    order.supplier_id = supplier_id
    order.supplier_name_snapshot = name
    order.vendor_snapshot = facts
    order.contact_person = (contact_person or "").strip() or contact


def _assert_vendor_active(order: PurchaseOpenOrder, current_user: dict, plant_id: str, *, unscheduled: bool = False) -> None:
    """No new delivery is booked from a vendor switched off in the vendor master (review R2). Goods that already came
    (unscheduled, at the gate) are never held up only because the vendor master cannot be read just now."""
    from ..services.vendor_master import checked_vendor

    try:
        checked_vendor(str(current_user.get("token") or ""), plant_id, order.supplier_id)
    except HTTPException as exc:
        if exc.status_code == 503 and unscheduled:
            _log.warning("vendor master unavailable while booking unscheduled goods on %s", order.open_po_no)
            return
        if exc.status_code == 422:
            raise HTTPException(422, f"{order.supplier_name_snapshot or 'This vendor'} is switched off in the vendor master (or no longer on this "
                                     f"plant's list), so no delivery can be booked on {order.open_po_no}. Switch the vendor on in Masters › Vendors, "
                                     "or book from another open PO.") from exc
        raise


def _snapshot(order: PurchaseOpenOrder) -> dict[str, Any]:
    return {
        "total_qty_kg": float(order.total_qty_kg), "valid_till": order.valid_till.isoformat() if order.valid_till else None,
        "contact_person": order.contact_person, "terms": list(order.terms or []), "special_instruction": order.special_instruction,
        "lines": [{"line_id": str(line.id), "item_code": line.item_code_snapshot, "rate": float(line.rate) if line.rate is not None else None,
                   "qty_kg": float(line.qty_kg) if line.qty_kg is not None else None,
                   "width_mm": float(line.width_mm) if line.width_mm is not None else None,
                   "diameter_in": float(line.diameter_in) if line.diameter_in is not None else None, "cobb": line.cobb}
                  for line in order.lines or []],
    }


def _activate(order: PurchaseOpenOrder, current_user: dict, role: str) -> None:
    order.status = "ACTIVE"
    order.approval_state = "APPROVED"
    order.approved_by = svc.actor_of(current_user)
    order.approved_at = datetime.utcnow()
    order.approval_role = role


# ---------------------------------------------------------------- list, create, read


@router.get("/open-orders")
def list_open_orders(
    status: Optional[str] = Query(default=None, pattern="^(DRAFT|PENDING|ACTIVE|CLOSED|CANCELLED|ALL)$"),
    q: Optional[str] = Query(default=None, max_length=200),
    supplier_id: Optional[uuid.UUID] = Query(default=None),
    item_id: Optional[uuid.UUID] = Query(default=None),
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(require_role(VIEWER_ROLES)),
):
    # "All plants" lists across the plants this login may see (read-only, Owner / Admin), as other registers do.
    base = db.query(PurchaseOpenOrder).filter(PurchaseOpenOrder.plant_id.in_(authorized_plant_ids(plant_scope)))
    if supplier_id:
        base = base.filter(PurchaseOpenOrder.supplier_id == supplier_id)
    if item_id:
        base = base.filter(PurchaseOpenOrder.lines.any(PurchaseOpenOrderLine.item_id == item_id))
    if q and q.strip():
        needle = "%" + q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        base = base.filter(or_(PurchaseOpenOrder.open_po_no.ilike(needle, escape="\\"), PurchaseOpenOrder.supplier_name_snapshot.ilike(needle, escape="\\"),
                               PurchaseOpenOrder.lines.any(or_(PurchaseOpenOrderLine.item_code_snapshot.ilike(needle, escape="\\"),
                                                               PurchaseOpenOrderLine.item_name_snapshot.ilike(needle, escape="\\")))))
    counts = {key: 0 for key in ("DRAFT", "PENDING", "ACTIVE", "CLOSED", "CANCELLED")}
    for row_status, approval in base.with_entities(PurchaseOpenOrder.status, PurchaseOpenOrder.approval_state).all():
        counts[row_status] = counts.get(row_status, 0) + 1
        if row_status == "DRAFT" and approval == "PENDING":
            counts["PENDING"] += 1
    counts["ALL"] = sum(counts[key] for key in ("DRAFT", "ACTIVE", "CLOSED", "CANCELLED"))
    query = base
    if status == "PENDING":
        query = query.filter(PurchaseOpenOrder.status == "DRAFT", PurchaseOpenOrder.approval_state == "PENDING")
    elif status and status != "ALL":
        query = query.filter(PurchaseOpenOrder.status == status)
    total = query.count()
    rows = query.options(selectinload(PurchaseOpenOrder.lines).selectinload(PurchaseOpenOrderLine.item)).order_by(
        PurchaseOpenOrder.created_at.desc()).offset(offset).limit(limit).all()
    linked = svc.linked_lines(db, [row.id for row in rows])
    balances = svc.balances_from(linked)
    dated: dict[str, list[dict[str, Any]]] = {}
    seen: set[str] = set()
    for _, order in linked:
        if str(order.id) in seen:
            continue
        seen.add(str(order.id))
        dated.setdefault(str(order.open_order_id), []).append({"delivery_date": order.expected_date.isoformat() if order.expected_date else None,
                                                               "status": order.status})
    today = ist_today()
    return {"items": [svc.summary(row, balances, dated=dated.get(str(row.id), []), today=today) for row in rows],
            "total": total, "counts": counts, "limit": limit, "offset": offset}


@router.post("/open-orders")
def create_open_order(payload: OpenOrderCreate, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                      current_user: dict = Depends(require_role(MAKER_ROLES))):
    fingerprint = canonical_hash(payload.model_dump(mode="json", exclude={"request_id", "supplier_name", "vendor_snapshot"}))
    # Retries of one request key wait for the first and get its record back (no unique-key 500).
    request_lock(db, "open-po-request", plant_id, payload.request_id)
    existing = db.query(PurchaseOpenOrder).filter(PurchaseOpenOrder.plant_id == plant_id, PurchaseOpenOrder.request_id == payload.request_id).first()
    if existing is not None:
        if existing.request_fingerprint != fingerprint:
            raise HTTPException(409, "This open PO request key already exists with different details")
        return _detail(db, existing, current_user)
    po_date = payload.po_date or ist_today()
    _check_dates(po_date, payload.valid_till)
    items = _items_for(db, plant_id, payload.lines)
    settings = svc.plant_settings(db, plant_id)
    order = PurchaseOpenOrder(
        plant_id=plant_id, request_id=payload.request_id, request_fingerprint=fingerprint,
        po_date=po_date, total_qty_kg=payload.total_qty_kg,
        valid_till=payload.valid_till, terms=_clean_terms(payload.terms, plant_id, db),
        special_instruction=(payload.special_instruction or "").strip() or None, notes=(payload.notes or "").strip() or None,
        status="DRAFT", approval_state="PENDING", revision_no=1, version=1, next_call_off_no=1,
        created_by=svc.actor_of(current_user), created_at=datetime.utcnow(),
    )
    apply_vendor(order, current_user, plant_id, payload.supplier_id, payload.contact_person)
    order.open_po_no = svc.next_open_po_no(db, plant_id, settings["open_po_prefix"])
    db.add(order)
    db.flush()
    for index, line in enumerate(payload.lines, start=1):
        order.lines.append(_make_line(order, index, line, items[str(line.item_id)]))
    svc.record_event(db, order, "CREATED", current_user, after=_snapshot(order))
    if is_actual_owner(current_user):
        # The Owner's own open PO is his agreement: active at once (plan R2 step 1).
        _activate(order, current_user, "Owner")
        svc.record_event(db, order, "APPROVED", current_user, after={"status": "ACTIVE", "note": "Raised by the Owner, active at once"})
    else:
        order.submitted_by, order.submitted_at = svc.actor_of(current_user), datetime.utcnow()
        svc.record_event(db, order, "SUBMITTED", current_user)
    db.commit()
    _audit(current_user, plant_id, "purchase_open_order_created", order.id,
           f"Open PO {order.open_po_no} raised for {order.supplier_name_snapshot} ({svc.kg_words(order.total_qty_kg)})",
           {"open_po_no": order.open_po_no, "status": order.status, "lines": len(payload.lines)})
    return _detail(db, order, current_user)


@router.get("/open-orders/planner")
def open_order_planner_supply(start: Optional[date] = Query(default=None), end: Optional[date] = Query(default=None),
                              db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                              current_user: dict = Depends(require_role(rm_calendar.CALENDAR_VIEWERS))):
    """Open PO balances, which open POs carry each grade at what rate, and the PO delivery chips of the window."""
    today = ist_today()
    first = start or today.replace(day=1)
    if abs((first - today).days) > 3 * 366:
        raise HTTPException(422, "Pick a start date within three years of today.")
    last = end or (first.replace(day=28) + timedelta(days=40))
    if last < first or (last - first).days > 190:
        raise HTTPException(422, "Pick a window of up to six months.")
    return svc.planner_supply(db, plant_id, first, last)


@router.get("/open-orders/reports/vendor-on-time")
def vendor_on_time_report(month_from: str = Query(alias="from", pattern=r"^\d{4}-\d{2}$"), month_to: str = Query(alias="to", pattern=r"^\d{4}-\d{2}$"),
                          supplier_id: Optional[uuid.UUID] = Query(default=None), db: Session = Depends(get_db),
                          plant_id: str = Depends(get_current_plant),
                          current_user: dict = Depends(require_role(["Store", "Planner", "PlantManager", "Owner", "Accounts"]))):
    return svc.vendor_on_time(db, plant_id, month_from, month_to, str(supplier_id) if supplier_id else None)


@router.post("/open-orders/dated/{po_id}/reschedule")
def reschedule_dated_order(po_id: uuid.UUID, payload: ReschedulePayload, db: Session = Depends(get_db),
                           plant_id: str = Depends(get_current_plant), current_user: dict = Depends(po_router.purchase_desk)):
    """Move a delivery that has not arrived to another day (planner drag). Every open row of the PO moves; a
    row partly received keeps what came on its day and the rest moves. An approved PO gets a date-only
    revision (qty and rates as approved) and must be sent to the vendor again."""
    order = db.query(PurchaseOrder).filter(PurchaseOrder.id == po_id, PurchaseOrder.plant_id == plant_id).with_for_update().first()
    if order is None:
        raise HTTPException(404, "Purchase order not found")
    if int(order.version or 1) != payload.expected_version:
        raise HTTPException(409, "Purchase order changed; reload before moving it")
    if order.status in {"RECEIVED", "SHORT_CLOSED", "CANCELLED"}:
        raise HTTPException(409, f"{order.po_no} is closed; nothing is left to move.")
    delivery_window(payload.delivery_date, "the new delivery date")
    choice = _reason(payload, "SUPPLIER_SCHEDULE", plant_id, current_user, "moving the delivery")
    actor = svc.actor_of(current_user)
    previous = order.expected_date
    moved = move_open_rows(db, order, payload.delivery_date, actor, choice.text)
    if moved <= 0 and order.expected_date == payload.delivery_date:
        raise HTTPException(409, f"{order.po_no} is already due on {rm_calendar.indian_date(payload.delivery_date)}.")
    open_order = db.query(PurchaseOpenOrder).filter(PurchaseOpenOrder.id == order.open_order_id).first() if order.open_order_id else None
    warning = after_valid_till(open_order, payload.delivery_date)
    order.expected_date = payload.delivery_date
    metadata = dict(order.metadata_json or {})
    if metadata.get("delivery_date") or order.open_order_id:
        # One delivery date: expected_date; the copy in metadata follows it (print, planner, report read the same day).
        metadata["delivery_date"] = payload.delivery_date.isoformat()
    if order.open_order_id:
        metadata["after_valid_till"] = bool(warning)
    order.metadata_json = metadata
    db.flush()
    _refresh_revision_after_change(db, order, actor, svc.role_of(current_user), f"Delivery moved to {rm_calendar.indian_date(payload.delivery_date)}: {choice.text}",
                                   kind="RESCHEDULE", actor_label=actor_name(current_user))
    order.version = int(order.version or 1) + 1
    if open_order is not None:
        svc.record_event(db, open_order, "RESCHEDULED", current_user, reason=choice, purchase_order_id=order.id,
                         before={"po_no": order.po_no, "delivery_date": previous.isoformat() if previous else None},
                         after={"po_no": order.po_no, "delivery_date": payload.delivery_date.isoformat(), "after_valid_till": bool(warning)})
    db.commit()
    db.refresh(order)
    return {**po_router._serialize_order(order), "warnings": [warning] if warning else []}


def move_open_rows(db: Session, order: PurchaseOrder, new_date: date, actor: str, reason: str) -> Decimal:
    """Move every open delivery row of a PO to ``new_date``; a row partly received keeps what came on its day and
    its open rest moves to a new row. Returns the kg moved."""
    moved = Decimal(0)
    for row in rm_calendar._order_rows(db, order):
        if row.confirmation_status == "CANCELLED":
            continue
        open_qty = Decimal(str(row.scheduled_qty or 0)) - Decimal(str(row.cancelled_qty or 0)) - Decimal(str(row.received_qty or 0))
        if open_qty <= Decimal("0.0005") or row.current_date == new_date:
            continue
        if Decimal(str(row.received_qty or 0)) > 0:
            rm_calendar._row_change(row, actor, f"{reason}: {rm_calendar.qty_words(open_qty, 'KG')} moved to {rm_calendar.indian_date(new_date)}")
            row.cancelled_qty = float(Decimal(str(row.cancelled_qty or 0)) + open_qty)
            db.add(PurchaseLineSchedule(plant_id=order.plant_id, purchase_order_line_id=row.purchase_order_line_id, scheduled_qty=float(open_qty),
                                        promised_date=new_date, current_date=new_date, confirmation_status="TENTATIVE",
                                        notes=reason[:500], created_by=actor, revision_line_id=row.revision_line_id, cancelled_qty=0, version=1,
                                        change_history=[{"version": 1, "previous_date": row.current_date.isoformat(), "current_date": new_date.isoformat(),
                                                         "reason": reason, "actor": actor, "changed_at": datetime.utcnow().isoformat() + "Z"}]))
        else:
            rm_calendar._move_row(row, new_date, actor, reason)
        moved += open_qty
    db.flush()
    return moved


def _refresh_revision_after_change(db: Session, order: PurchaseOrder, actor: str, actor_role: str, reason: str, *,
                                   kind: str = "RESCHEDULE", actor_label: Optional[str] = None) -> None:
    """Keep the printable revision in step with a date or quantity move the desk made.

    A draft revision is rewritten in place; a submitted one has its snapshot refreshed (the Owner approves what
    it now says); an approved PO gets a new *automatic* revision: it keeps the approval of the revision before it
    (qty and rates as already approved across the two POs or the same PO), records who moved it, and must be sent
    to the vendor again. The print says "moved by <name>, approved as part of the open PO", not a fresh approval."""
    revision = db.query(PurchaseOrderRevision).filter(PurchaseOrderRevision.purchase_order_id == order.id,
                                                      PurchaseOrderRevision.revision_no == order.current_revision_no).with_for_update().first()
    lines = list(order.lines or [])
    # An earlier automatic revision's note never rides on a draft or a submitted one.
    order.metadata_json = {key: value for key, value in dict(order.metadata_json or {}).items() if key != "auto_revision"}
    if revision is not None and revision.approval_state == "DRAFT":
        rm_calendar.refresh_draft_revision(db, order, actor)
        return
    if revision is not None and revision.approval_state == "SUBMITTED":
        snapshot = po_router._revision_snapshot(order, lines)
        revision.snapshot_json = snapshot
        revision.content_hash = canonical_hash(snapshot)
        for row in revision.lines or []:
            source = next((line for line in lines if line.id == row.source_order_line_id), None)
            if source is not None:
                row.qty_ordered = source.qty_ordered
                row.specification_json = dict(source.metadata_json or {})
            row.delivery_date = order.expected_date
        revision.version = int(revision.version or 1) + 1
        return
    previous_no = int(order.current_revision_no or 1)
    order.current_revision_no = previous_no + 1
    approver = getattr(revision, "approved_by", None) or order.approved_by
    approved_at = getattr(revision, "approved_at", None) or order.approved_at
    # The snapshot says this revision is automatic, so the print and history never claim a normal approval.
    order.metadata_json = {**dict(order.metadata_json or {}), "auto_revision": {
        "kind": kind, "by": actor, "by_name": actor_label, "at": datetime.utcnow().isoformat() + "Z", "reason": reason,
        "approved_revision_no": previous_no, "approved_by": approver, "approved_at": approved_at.isoformat() if approved_at else None}}
    new_revision = po_router._persist_revision(db, order, lines, revision_no=order.current_revision_no, request_id=uuid.uuid4(),
                                               actor=actor, change_reason=f"Automatic revision: {reason}")
    new_revision.approval_state = "APPROVED"
    new_revision.approved_by, new_revision.approved_at = approver or actor, approved_at or datetime.utcnow()
    db.add(PurchaseApprovalDecision(revision_id=new_revision.id, decision="APPROVED", content_hash=new_revision.content_hash, actor=actor,
                                    actor_role=actor_role, reason=(f"Automatic revision: {reason}. Moved by {actor_label or actor}, approved as part of the open PO "
                                                                   f"(qty and rates as approved in revision {previous_no}).")))
    db.flush()
    revision_lines = {row.source_order_line_id: row.id for row in db.query(PurchaseOrderRevisionLine).filter(
        PurchaseOrderRevisionLine.revision_id == new_revision.id).all()}
    for row in rm_calendar._order_rows(db, order):
        if row.confirmation_status != "CANCELLED" and revision_lines.get(row.purchase_order_line_id):
            row.revision_line_id = revision_lines[row.purchase_order_line_id]
    metadata = dict(order.metadata_json or {})
    if order.sent_at:
        metadata["send_history"] = [*(metadata.get("send_history") or []), {"sent_at": order.sent_at.isoformat(), "sent_by": order.sent_by,
                                                                             "channel": order.sent_channel, "revision_no": previous_no}]
        metadata["resend_reason"] = f"Revision {order.current_revision_no}: {reason}"
        order.sent_at = order.sent_by = order.sent_channel = None
        order.vendor_confirmed_at = order.vendor_confirmed_by = None
    order.metadata_json = metadata


@router.post("/open-orders/dated/{po_id}/pull-next")
def pull_next_delivery(po_id: uuid.UUID, payload: PullNextPayload, db: Session = Depends(get_db),
                       plant_id: str = Depends(get_current_plant), current_user: dict = Depends(get_current_user)):
    """One truck brought two dates' deliveries (GRN quick action): the next dated PO of the same open PO moves
    its open kg of the same grade(s) into this PO, so the GRN takes one PO without an over-receipt. Both POs get
    a revision with the reason; the open PO's called off does not change."""
    roles = set(current_user.get("roles") or [])
    if not (is_actual_owner(current_user) or roles & PULL_ROLES):
        raise HTTPException(403, "Only the store, GRN or purchase desk, the plant head or the Owner can pull a delivery in.")
    order = db.query(PurchaseOrder).filter(PurchaseOrder.id == po_id, PurchaseOrder.plant_id == plant_id).with_for_update().first()
    if order is None:
        raise HTTPException(404, "Purchase order not found")
    if int(order.version or 1) != payload.expected_version:
        raise HTTPException(409, "Purchase order changed; reload before pulling the next delivery in")
    if not order.open_order_id:
        raise HTTPException(409, f"{order.po_no} is not booked from an open PO.")
    if order.status not in svc.RECEIVABLE_PO_STATUSES:
        raise HTTPException(409, f"{order.po_no} is not open for receiving.")
    choice = _reason(payload, "PO_REVISION", plant_id, current_user, "pulling the next delivery in")
    wanted = {str(line.open_order_line_id) for line in order.lines or [] if line.open_order_line_id
              and (payload.open_order_line_id is None or line.open_order_line_id == payload.open_order_line_id)}
    if not wanted:
        raise HTTPException(409, "This PO has no line of that open PO grade.")
    candidates = db.query(PurchaseOrder).filter(
        PurchaseOrder.plant_id == plant_id, PurchaseOrder.open_order_id == order.open_order_id, PurchaseOrder.id != order.id,
        PurchaseOrder.status.in_(list(svc.RECEIVABLE_PO_STATUSES)),
    ).order_by(PurchaseOrder.expected_date.asc().nullslast(), PurchaseOrder.po_no.asc()).with_for_update().all()
    source = None
    for candidate in candidates:
        if order.expected_date and candidate.expected_date and candidate.expected_date < order.expected_date:
            continue
        if any(str(line.open_order_line_id) in wanted and float(line.qty_ordered or 0) - float(line.qty_received or 0) - float(line.qty_short_closed or 0) > 1e-6
               for line in candidate.lines or []):
            source = candidate
            break
    if source is None:
        raise HTTPException(409, "No later delivery of this open PO carries that grade.")
    actor = svc.actor_of(current_user)
    moved: list[dict[str, Any]] = []
    target_lines = {str(line.open_order_line_id): line for line in order.lines or [] if line.open_order_line_id}
    for line in source.lines or []:
        key = str(line.open_order_line_id) if line.open_order_line_id else None
        if key not in wanted:
            continue
        open_qty = Decimal(str(line.qty_ordered or 0)) - Decimal(str(line.qty_received or 0)) - Decimal(str(line.qty_short_closed or 0))
        if open_qty <= Decimal("0.0005"):
            continue
        # The next PO gives up its open kg: its line now orders what came (or, when nothing came, the moved kg are
        # closed on it and marked "moved", which is not a commercial short close and never counts against the vendor).
        kept = Decimal(str(line.qty_received or 0)) + Decimal(str(line.qty_short_closed or 0))
        line_meta = dict(line.metadata_json or {})
        if kept > 0:
            line.qty_ordered = float(kept)
            line_meta["moved_out_reduced_kg"] = float(Decimal(str(line_meta.get("moved_out_reduced_kg") or 0)) + open_qty)
        else:
            line.qty_short_closed = float(Decimal(str(line.qty_short_closed or 0)) + open_qty)
            line_meta["moved_out_kg"] = float(Decimal(str(line_meta.get("moved_out_kg") or 0)) + open_qty)
        line_meta["moved_into"] = [*(line_meta.get("moved_into") or []), {"po_no": order.po_no, "po_id": str(order.id), "qty_kg": float(open_qty)}]
        line.metadata_json = line_meta
        line.line_status = po_router._settle_line_status(line)
        remaining = open_qty
        for row in db.query(PurchaseLineSchedule).filter(PurchaseLineSchedule.purchase_order_line_id == line.id,
                                                         PurchaseLineSchedule.confirmation_status != "CANCELLED").with_for_update().all():
            row_open = Decimal(str(row.scheduled_qty or 0)) - Decimal(str(row.cancelled_qty or 0)) - Decimal(str(row.received_qty or 0))
            if row_open <= 0 or remaining <= 0:
                continue
            take = min(row_open, remaining)
            rm_calendar._row_change(row, actor, f"Moved into {order.po_no}: {choice.text}",
                                    status="CANCELLED" if Decimal(str(row.received_qty or 0)) <= 0 and take >= row_open else None)
            row.cancelled_qty = float(Decimal(str(row.cancelled_qty or 0)) + take)
            if Decimal(str(row.received_qty or 0)) <= 0 and Decimal(str(row.scheduled_qty or 0)) - Decimal(str(row.cancelled_qty or 0)) <= Decimal("0.0005"):
                row.confirmation_status, row.cancelled_at = "CANCELLED", datetime.utcnow()
            remaining -= take
        target = target_lines[key]
        target.qty_ordered = float(Decimal(str(target.qty_ordered or 0)) + open_qty)
        target.line_status = po_router._settle_line_status(target)
        moved.append({"from_po_id": str(source.id), "from_po_no": source.po_no, "item_code": line.item.item_code if line.item else None,
                      "qty_kg": float(open_qty)})
    if not moved:
        raise HTTPException(409, "No later delivery of this open PO carries that grade.")
    db.flush()
    # Lock the open PO last (after both POs), so a revision or booking running at the same time cannot deadlock with this.
    open_order = db.query(PurchaseOpenOrder).filter(PurchaseOpenOrder.id == order.open_order_id).with_for_update().first()
    note = f"{choice.text} · " + ", ".join(f"{svc.kg_words(row['qty_kg'])} {row['item_code'] or ''}".strip() for row in moved)
    who = actor_name(current_user)
    source.metadata_json = {**dict(source.metadata_json or {}), "moved_out": [*((source.metadata_json or {}).get("moved_out") or []),
                                                                              {"to_po_no": order.po_no, "to_po_id": str(order.id), "lines": moved,
                                                                               "at": datetime.utcnow().isoformat() + "Z", "by": actor, "by_name": who,
                                                                               "reason_code": choice.code, "reason": choice.text}]}
    source.status = po_router._approved_po_status(source)
    _refresh_revision_after_change(db, source, actor, svc.role_of(current_user), f"Moved into {order.po_no} (one truck): {note}",
                                   kind="PULL_NEXT", actor_label=who)
    source.version = int(source.version or 1) + 1
    order.metadata_json = {**dict(order.metadata_json or {}), "pulled_in": [*((order.metadata_json or {}).get("pulled_in") or []),
                                                                            {"from_po_no": source.po_no, "lines": moved, "at": datetime.utcnow().isoformat(), "by": actor}]}
    rm_calendar.sync_rows_to_lines(db, order, actor, revision_no=int(order.current_revision_no or 1) + 1, default_note=po_router.DEFAULT_ROW_NOTE,
                                   lines=[target_lines[key] for key in wanted if key in target_lines])
    order.status = po_router._approved_po_status(order)
    _refresh_revision_after_change(db, order, actor, svc.role_of(current_user), f"Pulled in from {source.po_no} (one truck): {note}",
                                   kind="PULL_NEXT", actor_label=who)
    order.version = int(order.version or 1) + 1
    if open_order is not None:
        svc.record_event(db, open_order, "PULLED_NEXT", current_user, reason=choice, purchase_order_id=order.id,
                         before={"from_po_no": source.po_no}, after={"into_po_no": order.po_no, "lines": moved})
    db.commit()
    db.refresh(order)
    return {"purchase_order": po_router._serialize_order(order), "moved": moved,
            "message": f"{', '.join(svc.kg_words(row['qty_kg']) for row in moved)} moved from {source.po_no} into {order.po_no}. Receive them on this GRN."}


@router.get("/open-orders/{open_order_id}")
def get_open_order(open_order_id: uuid.UUID, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                   current_user: dict = Depends(require_role(VIEWER_ROLES))):
    return _detail(db, _load(db, plant_id, open_order_id), current_user)


@router.put("/open-orders/{open_order_id}")
def edit_open_order(open_order_id: uuid.UUID, payload: OpenOrderEdit, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                    current_user: dict = Depends(require_role(MAKER_ROLES))):
    order = _load(db, plant_id, open_order_id, lock=True)
    _check_version(order, payload.expected_version, "editing")
    if order.status != "DRAFT":
        raise HTTPException(409, "Only a draft open PO is edited. Amend an active one.")
    po_date = payload.po_date or order.po_date
    _check_dates(po_date, payload.valid_till)
    items = _items_for(db, plant_id, payload.lines)
    before = _snapshot(order)
    apply_vendor(order, current_user, plant_id, payload.supplier_id, payload.contact_person)
    order.po_date = po_date
    order.total_qty_kg, order.valid_till = payload.total_qty_kg, payload.valid_till
    order.terms = _clean_terms(payload.terms, plant_id, db)
    order.special_instruction = (payload.special_instruction or "").strip() or None
    order.notes = (payload.notes or "").strip() or None
    for line in list(order.lines):
        order.lines.remove(line)
    db.flush()
    for index, line in enumerate(payload.lines, start=1):
        order.lines.append(_make_line(order, index, line, items[str(line.item_id)]))
    order.version = int(order.version or 1) + 1
    order.updated_at = datetime.utcnow()
    db.flush()
    svc.record_event(db, order, "EDITED", current_user, before=before, after=_snapshot(order))
    if is_actual_owner(current_user):
        _activate(order, current_user, "Owner")
        svc.record_event(db, order, "APPROVED", current_user, after={"status": "ACTIVE"})
    else:
        order.approval_state = "PENDING"
        order.submitted_by, order.submitted_at = svc.actor_of(current_user), datetime.utcnow()
        svc.record_event(db, order, "SUBMITTED", current_user)
    db.commit()
    return _detail(db, order, current_user)


@router.post("/open-orders/{open_order_id}/approve")
def approve_open_order(open_order_id: uuid.UUID, payload: VersionPayload, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                       current_user: dict = Depends(get_current_user)):
    role = _decider(current_user)
    order = _load(db, plant_id, open_order_id, lock=True)
    _check_version(order, payload.expected_version, "approving")
    if order.status != "DRAFT" or order.approval_state != "PENDING":
        raise HTTPException(409, "This open PO is not waiting for approval.")
    _activate(order, current_user, role)
    order.version = int(order.version or 1) + 1
    svc.record_event(db, order, "APPROVED", current_user, after={"status": "ACTIVE", "approved_as": role})
    db.commit()
    _audit(current_user, plant_id, "purchase_open_order_approved", order.id, f"Open PO {order.open_po_no} approved", {"approved_as": role})
    return _detail(db, order, current_user)


@router.post("/open-orders/{open_order_id}/reject")
def reject_open_order(open_order_id: uuid.UUID, payload: VersionPayload, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                      current_user: dict = Depends(get_current_user)):
    _decider(current_user)
    choice = _reason(payload, "PURCHASE_REJECT", plant_id, current_user, "returning this open PO")
    order = _load(db, plant_id, open_order_id, lock=True)
    _check_version(order, payload.expected_version, "returning it")
    if order.status != "DRAFT" or order.approval_state != "PENDING":
        raise HTTPException(409, "This open PO is not waiting for approval.")
    order.approval_state = "REJECTED"
    order.rejected_by, order.rejected_at, order.rejection_reason = svc.actor_of(current_user), datetime.utcnow(), choice.text
    order.version = int(order.version or 1) + 1
    svc.record_event(db, order, "REJECTED", current_user, reason=choice)
    db.commit()
    return _detail(db, order, current_user)


@router.post("/open-orders/{open_order_id}/amend")
def amend_open_order(open_order_id: uuid.UUID, payload: AmendPayload, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                     current_user: dict = Depends(get_current_user)):
    """Owner amendment of an active open PO with an OPEN_PO_AMEND reason. A new rate counts only for dated POs
    booked after it; dated POs already made keep theirs unless revised."""
    _decider(current_user)
    order = _load(db, plant_id, open_order_id, lock=True)
    _check_version(order, payload.expected_version, "amending")
    if order.status != "ACTIVE":
        raise HTTPException(409, "Only an active open PO is amended.")
    choice = _reason(payload, "OPEN_PO_AMEND", plant_id, current_user, "the open PO amendment")
    balances = svc.balances_from(svc.linked_lines(db, [order.id]))
    before = _snapshot(order)
    lines_by_id = {str(line.id): line for line in order.lines or []}
    for change in payload.lines:
        line = lines_by_id.get(str(change.line_id))
        if line is None:
            raise HTTPException(422, "An amended line is not on this open PO.")
        sent = change.model_fields_set
        if "rate" in sent:
            line.rate = change.rate
        if "qty_kg" in sent:
            called = balances.get(str(line.id), {}).get("called_off", Decimal(0))
            if change.qty_kg is not None and change.qty_kg + Decimal("0.0005") < called:
                raise HTTPException(422, f"{line.item_code_snapshot}: {svc.kg_words(called)} is already called off; the line cannot go below it.")
            line.qty_kg = change.qty_kg
        if "width_mm" in sent:
            line.width_mm = change.width_mm
        if "diameter_in" in sent:
            line.diameter_in = change.diameter_in
        if "cobb" in sent:
            line.cobb = (change.cobb or "").strip() or None
    if payload.add_lines:
        items = _items_for(db, plant_id, payload.add_lines)
        present = {str(line.item_id) for line in order.lines or []}
        next_no = max((line.line_no for line in order.lines or []), default=0)
        for line in payload.add_lines:
            if str(line.item_id) in present:
                raise HTTPException(422, f"{items[str(line.item_id)].name} is already on this open PO; amend its line.")
            next_no += 1
            order.lines.append(_make_line(order, next_no, line, items[str(line.item_id)]))
    sent = payload.model_fields_set
    if "total_qty_kg" in sent and payload.total_qty_kg is not None:
        called_total = sum((value["called_off"] for value in balances.values()), Decimal(0))
        if payload.total_qty_kg + Decimal("0.0005") < called_total:
            raise HTTPException(422, f"{svc.kg_words(called_total)} is already called off; the total cannot go below it.")
        order.total_qty_kg = payload.total_qty_kg
    if "valid_till" in sent:
        _check_dates(order.po_date, payload.valid_till)
        order.valid_till = payload.valid_till
    if "contact_person" in sent:
        order.contact_person = (payload.contact_person or "").strip() or None
    if "terms" in sent and payload.terms is not None:
        order.terms = _clean_terms(payload.terms, plant_id, db)
    if "special_instruction" in sent:
        order.special_instruction = (payload.special_instruction or "").strip() or None
    db.flush()
    after = _snapshot(order)
    if after == before:
        raise HTTPException(422, "Nothing was changed.")
    order.revision_no = int(order.revision_no or 1) + 1
    order.version = int(order.version or 1) + 1
    order.updated_at = datetime.utcnow()
    svc.record_event(db, order, "AMENDED", current_user, reason=choice, before=before, after=after)
    db.commit()
    _audit(current_user, plant_id, "purchase_open_order_amended", order.id, f"Open PO {order.open_po_no} amended (revision {order.revision_no}): {choice.text}",
           {"before": before, "after": after, "reason_code": choice.code})
    return _detail(db, order, current_user)


@router.post("/open-orders/{open_order_id}/short-close")
def short_close_open_order(open_order_id: uuid.UUID, payload: VersionPayload, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                           current_user: dict = Depends(require_role(CLOSER_ROLES))):
    """Stops new call-offs. Dated POs already made are never touched (they close on their own)."""
    order = _load(db, plant_id, open_order_id, lock=True)
    _check_version(order, payload.expected_version, "short-closing")
    if order.status != "ACTIVE":
        raise HTTPException(409, "Only an active open PO is short-closed.")
    choice = _reason(payload, "PO_CLOSE", plant_id, current_user, "the short close")
    balance = svc.summary(order, svc.balances_from(svc.linked_lines(db, [order.id])))
    order.status = "CLOSED"
    order.closed_by, order.closed_at = svc.actor_of(current_user), datetime.utcnow()
    order.close_reason_code, order.close_reason_label, order.close_reason_note = choice.code, choice.label, choice.note
    order.version = int(order.version or 1) + 1
    svc.record_event(db, order, "SHORT_CLOSED", current_user, reason=choice,
                     before={"status": "ACTIVE", "balance_kg": balance["balance_kg"]}, after={"status": "CLOSED"})
    db.commit()
    _audit(current_user, plant_id, "purchase_open_order_short_closed", order.id, f"Open PO {order.open_po_no} short closed: {choice.text}",
           {"balance_kg": balance["balance_kg"]})
    return _detail(db, order, current_user)


@router.post("/open-orders/{open_order_id}/cancel")
def cancel_open_order(open_order_id: uuid.UUID, payload: VersionPayload, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                      current_user: dict = Depends(require_role(CLOSER_ROLES))):
    order = _load(db, plant_id, open_order_id, lock=True)
    _check_version(order, payload.expected_version, "cancelling")
    if order.status not in {"DRAFT", "ACTIVE"}:
        raise HTTPException(409, "This open PO is already closed or cancelled.")
    called = svc.summary(order, svc.balances_from(svc.linked_lines(db, [order.id])))["called_off_kg"]
    if called > svc.EPS or db.query(PurchaseOrder.id).filter(PurchaseOrder.open_order_id == order.id, PurchaseOrder.status != "CANCELLED").first():
        raise HTTPException(409, f"{order.open_po_no} has dated POs ({svc.kg_words(called)} called off). Short close it instead; cancel needs nothing called off.")
    choice = _reason(payload, "PO_CLOSE", plant_id, current_user, "cancelling this open PO")
    previous = order.status
    order.status = "CANCELLED"
    order.closed_by, order.closed_at = svc.actor_of(current_user), datetime.utcnow()
    order.close_reason_code, order.close_reason_label, order.close_reason_note = choice.code, choice.label, choice.note
    order.version = int(order.version or 1) + 1
    svc.record_event(db, order, "CANCELLED", current_user, reason=choice, before={"status": previous}, after={"status": "CANCELLED"})
    db.commit()
    _audit(current_user, plant_id, "purchase_open_order_cancelled", order.id, f"Open PO {order.open_po_no} cancelled: {choice.text}", {})
    return _detail(db, order, current_user)


@router.get("/open-orders/{open_order_id}/print")
def print_open_order(open_order_id: uuid.UUID, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                     current_user: dict = Depends(require_role(VIEWER_ROLES))):
    from ..services.po_print import open_order_document

    order = _load(db, plant_id, open_order_id)
    token = current_user.get("token", "")
    return open_order_document(order, plant=po_router._plant_master(token, plant_id), settings=svc.plant_settings(db, plant_id),
                               names=po_router._people_names(token))


@router.get("/open-orders/{open_order_id}/pdf")
def open_order_pdf(open_order_id: uuid.UUID, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                   current_user: dict = Depends(require_role(VIEWER_ROLES))):
    from ..services.procurement_documents import render_open_order_pdf

    order = _load(db, plant_id, open_order_id)
    token = current_user.get("token", "")
    pdf = render_open_order_pdf(order, names=po_router._people_names(token), buyer=po_router._plant_master(token, plant_id),
                                settings=svc.plant_settings(db, plant_id))
    filename = f"{order.open_po_no.replace('/', '-')}-R{order.revision_no}.pdf"
    return StreamingResponse(BytesIO(pdf), media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.post("/open-orders/{open_order_id}/release-check")
def open_order_release_check(open_order_id: uuid.UUID, payload: ReleaseCheckIn, db: Session = Depends(get_db),
                             plant_id: str = Depends(get_current_plant), current_user: dict = Depends(require_role(PURCHASE_ROLES))):
    order = _load(db, plant_id, open_order_id)
    requested: dict[str, Decimal] = {}
    for line in payload.lines:
        requested[str(line.open_order_line_id)] = requested.get(str(line.open_order_line_id), Decimal(0)) + line.qty_kg
    balances = svc.balances_from(svc.linked_lines(db, [order.id]), exclude_po_id=payload.exclude_po_id)
    return svc.release_check(order, balances, requested, is_owner=is_actual_owner(current_user))


@router.post("/open-orders/{open_order_id}/dated-orders")
def create_dated_order(open_order_id: uuid.UUID, payload: DatedOrderIn, db: Session = Depends(get_db),
                       plant_id: str = Depends(get_current_plant), current_user: dict = Depends(get_current_user)):
    """Book a dated delivery: a normal PO linked to the open PO, numbered <open_po_no>/<NN>. The Owner's is
    approved at once (when every line has a rate); the desk's goes to the Owner (submitted)."""
    owner = is_actual_owner(current_user)
    roles = set(current_user.get("roles") or [])
    if not owner and not roles & BOOKING_DESK and not (payload.unscheduled and "GRN" in roles):
        raise HTTPException(403, "Only the Owner, the plant head, the Planner or Store book deliveries on an open PO (GRN only for goods nobody booked).")
    # Retries of one booking key wait for the first and get its PO back (never a second PO, never a 409/500 race).
    request_lock(db, "dated-po-request", plant_id, payload.request_id)
    replay = db.query(PurchaseOrder).filter(PurchaseOrder.plant_id == plant_id, PurchaseOrder.request_id == payload.request_id).first()
    if replay is not None:
        if str(replay.open_order_id) != str(open_order_id):
            raise HTTPException(409, "This booking key was already used for another PO")
        return {"purchase_order": po_router._serialize_order(replay), "release": None, "approved": replay.status in svc.RECEIVABLE_PO_STATUSES,
                "message": f"{replay.po_no} was already booked."}
    order = _load(db, plant_id, open_order_id, lock=True)
    today = ist_today()
    if order.status != "ACTIVE":
        state = {"DRAFT": "not approved yet", "CLOSED": "short closed", "CANCELLED": "cancelled"}.get(order.status, order.status.lower())
        raise HTTPException(409, f"{order.open_po_no} is {state}: no new deliveries can be booked on it.")
    if order.valid_till and order.valid_till < today:
        raise HTTPException(409, f"{order.open_po_no} was valid till {rm_calendar.indian_date(order.valid_till)}. Amend its valid-till date to book more.")
    _assert_vendor_active(order, current_user, plant_id, unscheduled=bool(payload.unscheduled))
    delivery = today if payload.unscheduled else payload.delivery_date
    delivery_window(delivery)
    valid_warning = after_valid_till(order, delivery)
    lines_by_id = {str(line.id): line for line in order.lines or []}
    ids = [str(line.open_order_line_id) for line in payload.lines]
    if len(set(ids)) != len(ids):
        raise HTTPException(422, "Each open PO material appears once on a delivery.")
    requested: dict[str, Decimal] = {}
    for line in payload.lines:
        if str(line.open_order_line_id) not in lines_by_id:
            raise HTTPException(422, "A delivery line is not a material of this open PO.")
        requested[str(line.open_order_line_id)] = line.qty_kg
    balances = svc.balances_from(svc.linked_lines(db, [order.id]))
    check = svc.release_check(order, balances, requested, is_owner=owner)
    over_reason = None
    if not check["ok"]:
        has_reason = bool((payload.over_release_reason_code or "").strip())
        svc.assert_release_allowed(check, is_owner=owner, has_reason=has_reason)
        over_reason = po_router._reason_choice({"reason_code": payload.over_release_reason_code, "reason_note": payload.over_release_reason_note},
                                               "OPEN_PO_AMEND", plant_id, current_user, "calling off more than the open PO")
    po_lines = []
    links = []
    rate_changes = []
    for line in payload.lines:
        source = lines_by_id[str(line.open_order_line_id)]
        differs = line.rate is not None and (source.rate is None or abs(Decimal(str(line.rate)) - Decimal(str(source.rate))) > Decimal("0.00005"))
        if differs and not owner:
            raise HTTPException(403, "The rate comes from the open PO; only the Owner changes it on a delivery.")
        if differs:
            rate_changes.append({"open_order_line_id": str(source.id), "item_code": source.item_code_snapshot,
                                 "open_po_rate": float(source.rate) if source.rate is not None else None, "rate": float(line.rate)})
        rate = line.rate if (owner and line.rate is not None) else (source.rate if source.rate is not None else Decimal(0))
        master = dict(source.spec_json or {})
        pick = lambda value, fallback: value if value is not None else fallback  # noqa: E731
        po_lines.append(po_router.PurchaseOrderLineCreate(
            item_id=source.item_id, qty_ordered=float(line.qty_kg), unit_cost=float(rate), uom="KG",
            description=source.item.name if source.item else source.item_name_snapshot,
            width_mm=pick(line.width_mm, float(source.width_mm) if source.width_mm is not None else None),
            diameter_in=pick(line.diameter_in, float(source.diameter_in) if source.diameter_in is not None else None),
            slitted_width_mm=line.slitted_width_mm,
            gsm=pick(line.gsm, master.get("gsm")), bf=pick(line.bf, master.get("bf")), plybond=pick(line.plybond, master.get("plybond")),
            bulk=pick(line.bulk, master.get("bulk")),
            cobb=line.cobb if line.cobb is not None else (source.cobb or (str(master["cobb"]) if master.get("cobb") is not None else None)),
            notes=line.notes,
            metadata_json={"rate_source": "OWNER" if differs else "OPEN_PO",
                           **({"open_po_rate": float(source.rate) if source.rate is not None else None} if differs else {}),
                           "open_order_no": order.open_po_no, "open_order_revision_no": int(order.revision_no or 1),
                           "master_cobb": master.get("cobb")},
        ))
        links.append(source.id)
    rate_reason = None
    if rate_changes:
        # The Owner may book at another rate, but says why (OPEN_PO_AMEND); it is recorded on the PO and the open PO.
        rate_reason = po_router._reason_choice({"reason_code": payload.rate_reason_code or payload.over_release_reason_code,
                                                "reason_note": payload.rate_reason_note or payload.over_release_reason_note},
                                               "OPEN_PO_AMEND", plant_id, current_user, "booking at a rate other than the open PO's")
        for row in po_lines:
            if (row.metadata_json or {}).get("rate_source") == "OWNER":
                row.metadata_json = {**row.metadata_json, "rate_reason_code": rate_reason.code, "rate_reason_label": rate_reason.label,
                                     "rate_reason_note": rate_reason.note}
    vendor = dict(order.vendor_snapshot or {})
    po_no = svc.next_dated_po_no(db, order)
    metadata = {
        **{key: value for key, value in vendor.items() if key.startswith("supplier_") and key not in {"supplier_contact", "supplier_address", "supplier_gst_no", "supplier_name"}},
        "terms": list(order.terms or []), "contact_person": order.contact_person, "open_order_id": str(order.id),
        "open_order_no": order.open_po_no, "delivery_date": delivery.isoformat(), "unscheduled": bool(payload.unscheduled),
        "call_off_no": po_no.rsplit("/", 1)[-1],
        **({"over_release": {"reason_code": over_reason.code, "reason_label": over_reason.label, "reason_note": over_reason.note,
                             "warnings": check["warnings"]}} if over_reason else {}),
        **({"rate_change": {"reason_code": rate_reason.code, "reason_label": rate_reason.label, "reason_note": rate_reason.note,
                            "lines": rate_changes}} if rate_reason else {}),
        **({"after_valid_till": True} if valid_warning else {}),
    }
    create = po_router.PurchaseOrderCreate(
        request_id=payload.request_id, category="RM_PM", po_date=today, supplier_id=order.supplier_id, supplier_name=order.supplier_name_snapshot,
        supplier_contact=vendor.get("supplier_contact"), supplier_address=vendor.get("supplier_address"), supplier_gst_no=vendor.get("supplier_gst_no"),
        expected_date=delivery, notes=payload.notes, special_instruction=(order.special_instruction or None) and order.special_instruction[:500],
        metadata_json=metadata, lines=po_lines,
    )
    actor = svc.actor_of(current_user)
    approved_now = owner and all(float(line.unit_cost) > 0 for line in po_lines)

    def decide(saved: PurchaseOrder, revision: PurchaseOrderRevision) -> None:
        now = datetime.utcnow()
        if approved_now:
            # The Owner's own booking: submitted and approved by him at once (user decision 2026-10-30).
            revision.approval_state, revision.submitted_by, revision.submitted_at = "APPROVED", actor, now
            revision.approved_by, revision.approved_at = actor, now
            db.add(PurchaseApprovalDecision(revision_id=revision.id, decision="SUBMITTED", content_hash=revision.content_hash, actor=actor,
                                            actor_role="Owner", reason=f"Booked on open PO {order.open_po_no}"))
            db.add(PurchaseApprovalDecision(revision_id=revision.id, decision="APPROVED", content_hash=revision.content_hash, actor=actor,
                                            actor_role="Owner", reason=f"Booked by the Owner on open PO {order.open_po_no}"))
            saved.status, saved.approved_by, saved.approved_at, saved.approval_source = "APPROVED", actor, now, "OWNER"
            saved.submitted_by, saved.submitted_at = actor, now
        elif not owner:
            revision.approval_state, revision.submitted_by, revision.submitted_at = "SUBMITTED", actor, now
            db.add(PurchaseApprovalDecision(revision_id=revision.id, decision="SUBMITTED", content_hash=revision.content_hash, actor=actor,
                                            actor_role=svc.role_of(current_user), reason=f"Booked on open PO {order.open_po_no}"))
            saved.status, saved.submitted_by, saved.submitted_at = "SUBMITTED", actor, now
        saved.version = int(saved.version or 1) + 1

    saved = po_router._create_purchase_order(create, db, plant_id, current_user, po_no=po_no, open_order_id=order.id, line_links=links,
                                             commit=False, after_save=decide)
    order.version = int(order.version or 1) + 1
    called = {str(line.open_order_line_id): float(line.qty_kg) for line in payload.lines}
    svc.record_event(db, order, "CALL_OFF_OVER" if over_reason else "CALLED_OFF", current_user, reason=over_reason or rate_reason, purchase_order_id=saved.id,
                     after={"po_no": po_no, "delivery_date": delivery.isoformat(), "lines": called, "unscheduled": bool(payload.unscheduled),
                            **({"warnings": check["warnings"]} if over_reason else {}),
                            **({"rate_changes": rate_changes} if rate_changes else {}),
                            **({"after_valid_till": True} if valid_warning else {})})
    db.commit()
    db.refresh(saved)
    _audit(current_user, plant_id, "purchase_order_created", saved.id,
           f"Dated PO {po_no} booked on open PO {order.open_po_no} for {rm_calendar.indian_date(delivery)}",
           {"po_no": po_no, "open_order_no": order.open_po_no, "approved": approved_now, "unscheduled": bool(payload.unscheduled)})
    if approved_now:
        message = f"{po_no} booked for {rm_calendar.indian_date(delivery)} and approved. Send it to the vendor."
    elif owner:
        message = f"{po_no} booked for {rm_calendar.indian_date(delivery)} as a draft: fill the rate, then approve it."
    else:
        message = f"{po_no} booked for {rm_calendar.indian_date(delivery)}. It waits for the Owner's approval."
    if valid_warning:
        message = f"{message} {valid_warning}"
    return {"purchase_order": po_router._serialize_order(saved), "release": check, "approved": approved_now, "message": message,
            "warnings": [valid_warning] if valid_warning else []}
