import logging
from datetime import date, datetime
from typing import List, Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import case, text
from sqlalchemy.orm import Session, joinedload

from ..concession_use import guard_concession_stock
from ..database import get_db
from ..reasons import reason_input, resolve_reason, token_of
from ..models import (
    InventoryLocation,
    ItemMaster,
    PaperReel,
    ReelIssue,
    ReelIssueStatus,
    ReelScanEvent,
    ReelScanEventType,
    ReelScanSource,
    ReelStatus,
    ReferenceType,
    StockBatch,
    StockTransaction,
    TrackingMode,
    TransactionType,
)
from sqlalchemy import func
from ..services.books import assert_books_open
from ..services.issue_backdate import IssuedFor, batch_inward_day, check_reel_ready, issue_business_moment, ready_by, resolve_issue_moment, shift_rank
from ..services.shift_rule import floor_shift_now
from ..utils.audit_client import emit_audit_event
from ..utils.auth import get_current_plant, get_current_plant_scope, get_current_user, require_role

_audit_logger = logging.getLogger(__name__)

router = APIRouter(prefix="/reel-issues", tags=["reel-issues"])

VALID_SHIFTS = {"A", "B", "C", "GENERAL", "DAY", "NIGHT"}
VALID_STATUSES = {"OPEN", "CLOSED"}
VALID_SECTIONS = {"WINDER_SECTION", "SLITTING_SECTION"}
ISSUABLE_STOCK_STATUSES = {"UNRESTRICTED", "WIP"}
# Incoming reels must be slit into production-ready coils before winding.
SECTION_FOR_FORM = {"REEL": "SLITTING_SECTION", "COIL": "WINDER_SECTION"}


def _reel_form(reel: PaperReel) -> str:
    return str(getattr(reel, "physical_form", None) or "REEL").strip().upper()


def _require_section_for_form(reel: PaperReel, section: str) -> None:
    form = _reel_form(reel)
    expected = SECTION_FOR_FORM.get(form, "WINDER_SECTION")
    if section == expected:
        return
    if form == "REEL":
        raise HTTPException(
            status_code=400,
            detail=f"{reel.reel_code} is a reel. Issue it to slitting; the output coils are then issued to production.",
        )
    raise HTTPException(
        status_code=400,
        detail=f"{reel.reel_code} is a coil. Issue it directly to production; reels must go through slitting.",
    )


def _to_uuid(value: str, field: str = "plant_id") -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid {field}: {value}") from exc


def _normalize_shift(shift: str) -> str:
    normalized = shift.strip().upper()
    if normalized not in VALID_SHIFTS:
        raise HTTPException(status_code=400, detail="Invalid shift")
    return normalized


def _normalize_status(status_value: Optional[str]) -> Optional[str]:
    if status_value is None:
        return None
    normalized = status_value.strip().upper()
    if normalized not in VALID_STATUSES:
        raise HTTPException(status_code=400, detail="Invalid status filter")
    return normalized


def _normalize_section(value: str) -> str:
    normalized = str(value or "").strip().upper()
    if normalized not in VALID_SECTIONS:
        raise HTTPException(status_code=400, detail="issue_section must be WINDER_SECTION or SLITTING_SECTION")
    return normalized


def _parse_uuid_list(value: Optional[str], field_name: str) -> list[uuid.UUID]:
    if not value:
        return []
    parsed: list[uuid.UUID] = []
    for raw in value.split(","):
        text = raw.strip()
        if not text:
            continue
        try:
            parsed.append(uuid.UUID(text))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid {field_name}: {text}") from exc
    return parsed


class ReelIssueCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    reel_id: uuid.UUID
    issue_section: Optional[str] = None
    machine_id: Optional[uuid.UUID] = None
    # Older screens sent the winder under this name; it was silently dropped.
    winder_machine_id: Optional[uuid.UUID] = None
    # Older screens still send these; they are ignored. The shift and business date come from ``issued_for``.
    shift: Optional[str] = None
    issue_date: Optional[date] = None
    # The desk's "Issued on" (client 29 Nov 2026): one business date + shift for the whole batch. Left out,
    # the server dates the issue now by the shift rule (client 2026-10-30).
    issued_for: Optional[IssuedFor] = None
    # The whole reel / coil goes to the floor and is consumed in full (client rule 2026-10-18);
    # when given, it must equal the reel's current weight.
    issued_weight_kg: Optional[float] = Field(default=None, gt=0)
    customer_id: Optional[uuid.UUID] = None
    sales_order_id: Optional[uuid.UUID] = None
    # The desk's key for this issue: the same key again (double tap, retry) returns the first issue.
    request_id: Optional[uuid.UUID] = None

    @field_validator("shift")
    @classmethod
    def validate_shift(cls, value: Optional[str]) -> Optional[str]:
        return None if value in (None, "") else _normalize_shift(value)

    @field_validator("issue_section")
    @classmethod
    def validate_issue_section(cls, value: Optional[str]) -> Optional[str]:
        return None if value is None else _normalize_section(value)

    @model_validator(mode="after")
    def fold_machine_alias(self) -> "ReelIssueCreate":
        if self.machine_id is None:
            self.machine_id = self.winder_machine_id
        elif self.winder_machine_id is not None and self.winder_machine_id != self.machine_id:
            raise ValueError("machine_id and winder_machine_id disagree")
        return self


# Parchment goes to the floor by colour and kg, never by coil number (client 2026-10-26).
WEIGHT_ISSUE_TYPES = {"PARCHMENT"}


def _item_type(item) -> str:
    raw = getattr(item, "type", None)
    return str(getattr(raw, "value", raw) or "").upper()


class WeightIssueCreate(BaseModel):
    """Issue a weight of one parchment colour; the oldest cleared coils are used first."""
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    item_id: uuid.UUID
    qty_kg: float = Field(gt=0)
    # Older screens still send these; they are ignored. The shift and business date come from ``issued_for``.
    shift: Optional[str] = None
    issue_date: Optional[date] = None
    issued_for: Optional[IssuedFor] = None
    notes: Optional[str] = Field(default=None, max_length=500)
    request_id: Optional[uuid.UUID] = None

    @field_validator("shift")
    @classmethod
    def validate_shift(cls, value: Optional[str]) -> Optional[str]:
        return None if value in (None, "") else _normalize_shift(value)


def plan_weight_issue(coils: list[tuple[str, float]], qty_kg: float) -> list[tuple[str, float]]:
    """(coil key, kg taken) oldest first until ``qty_kg`` is covered. Raises if the coils hold less."""
    wanted = round(float(qty_kg), 3)
    available = round(sum(max(0.0, float(weight or 0.0)) for _, weight in coils), 3)
    if wanted <= 0:
        raise ValueError("Enter the kg going to the floor.")
    if wanted > available + 0.0005:
        raise ValueError(f"Only {available:g} kg is cleared for issue. You asked for {wanted:g} kg.")
    plan: list[tuple[str, float]] = []
    left = wanted
    for key, weight in coils:
        if left <= 0.0005:
            break
        take = round(min(left, max(0.0, float(weight or 0.0))), 3)
        if take <= 0:
            continue
        plan.append((key, take))
        left = round(left - take, 3)
    return plan


class ReelIssueClosePayload(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    consumed_weight_kg: float = Field(ge=0)


class ReelIssueResponse(BaseModel):
    id: uuid.UUID
    plant_id: uuid.UUID
    reel_id: uuid.UUID
    issue_section: str
    machine_id: Optional[uuid.UUID] = None
    sales_order_id: Optional[uuid.UUID] = None
    customer_id: Optional[uuid.UUID] = None
    shift: str
    issue_date: date
    issued_weight_kg: float
    consumed_weight_kg: float = 0.0
    remaining_weight_kg: float
    status: str
    closed_at: Optional[datetime] = None
    created_at: datetime
    reel_code: Optional[str] = None
    physical_form: Optional[str] = None
    reel_current_weight_kg: Optional[float] = None
    issue_mode: str = "LEGACY"
    slitting_card: Optional[dict] = None
    paper_code: Optional[str] = None
    paper_name: Optional[str] = None
    gsm: Optional[float] = None
    width_mm: Optional[float] = None
    # Issue history (2026-10-30): when it was registered (naive UTC), the shift in words, who issued it
    # and the rack it was picked from.
    issued_at: Optional[datetime] = None
    shift_label: Optional[str] = None
    issued_by: Optional[str] = None
    from_location_id: Optional[uuid.UUID] = None
    # Back-dated issue (client 29 Nov 2026): typed in later than the shift it counts in.
    backdated: bool = False
    backdated_by: Optional[str] = None
    entered_at: Optional[datetime] = None
    idempotent: bool = False

    model_config = ConfigDict(from_attributes=True)


def shift_words(shift: Optional[str], day: Optional[date]) -> str:
    """"Shift B · 30 Oct"; older rows written as GENERAL read "General shift · 30 Oct"."""
    code = str(shift or "").strip().upper()
    name = f"Shift {code}" if code in {"A", "B", "C"} else ("General shift" if code == "GENERAL" else (code.title() or "Shift not recorded"))
    return f"{name} · {day.day} {day.strftime('%b')}" if day else name


def _serialize_issue(issue: ReelIssue, *, idempotent: bool = False) -> ReelIssueResponse:
    reel = getattr(issue, "reel", None)
    return ReelIssueResponse(
        id=issue.id,
        plant_id=issue.plant_id,
        reel_id=issue.reel_id,
        issue_section=str(issue.issue_section or "WINDER_SECTION"),
        machine_id=issue.winder_machine_id,
        sales_order_id=issue.sales_order_id,
        customer_id=issue.customer_id,
        shift=issue.shift,
        issue_date=issue.issue_date,
        issued_weight_kg=float(issue.issued_weight_kg or 0.0),
        consumed_weight_kg=float(getattr(issue, "consumed_weight_kg", 0.0) or 0.0),
        remaining_weight_kg=float(issue.remaining_weight_kg or 0.0),
        status=issue.status.value if isinstance(issue.status, ReelIssueStatus) else str(issue.status),
        closed_at=getattr(issue, "closed_at", None),
        created_at=issue.created_at,
        reel_code=reel.reel_code if reel is not None else None,
        physical_form=_reel_form(reel) if reel is not None else None,
        reel_current_weight_kg=float(reel.current_weight_kg or 0.0) if reel is not None else None,
        issue_mode=str(getattr(issue, "issue_mode", None) or "LEGACY"),
        slitting_card=getattr(issue, "slitting_card", None),
        paper_code=reel.paper.item_code if reel is not None and getattr(reel, "paper", None) is not None else None,
        paper_name=reel.paper.name if reel is not None and getattr(reel, "paper", None) is not None else None,
        gsm=float(reel.gsm) if reel is not None and reel.gsm is not None else None,
        width_mm=float(reel.width_mm) if reel is not None and reel.width_mm is not None else None,
        # When it counts (a back-dated issue: its shift); entered_at / created_at are when it was typed in.
        issued_at=issue_business_moment(issue),
        shift_label=shift_words(issue.shift, issue.issue_date),
        issued_by=getattr(issue, "issued_by", None),
        from_location_id=getattr(issue, "from_location_id", None) or (reel.location_id if reel is not None else None),
        backdated=bool(getattr(issue, "backdated", False)),
        backdated_by=getattr(issue, "backdated_by", None),
        entered_at=getattr(issue, "entered_at", None) or issue.created_at,
        idempotent=idempotent,
    )


# Shift A before Shift B within a business date (SQL), for the issue lists (review M2, 29 Nov 2026).
_SHIFT_ORDER = case((ReelIssue.shift == "B", 1), else_=0)


def _lock_request(db: Session, kind: str, plant_id: str, request_id: Optional[uuid.UUID]) -> None:
    """One desk request at a time per key: a double tap waits for the first, then finds it."""
    if request_id is None or db.bind is None or db.bind.dialect.name != "postgresql":
        return
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": f"{kind}:{plant_id}:{request_id}"})


def _held_words(status: str) -> str:
    status = str(status or "").upper()
    if status == "BLOCKED":
        return "it was rejected by incoming QC"
    if status in {"QC_HOLD", "QUARANTINE", "PENDING"}:
        return "it is waiting for incoming QC"
    return f"it is on hold ({status.replace('_', ' ').lower() or 'not cleared'})"


def _already_issued_detail(db: Session, reel: PaperReel) -> str:
    last = db.query(ReelIssue).filter(ReelIssue.reel_id == reel.id).order_by(ReelIssue.created_at.desc()).first()
    if last is not None:
        return f"{reel.reel_code} was already issued to the floor ({shift_words(last.shift, last.issue_date)}) and is used up. Nothing is left to issue."
    if reel.status == ReelStatus.SCRAP:
        return f"{reel.reel_code} was scrapped. It cannot be issued."
    return f"{reel.reel_code} has no weight left. Nothing is left to issue."


@router.post("", response_model=ReelIssueResponse)
def create_reel_issue(
    payload: ReelIssueCreate,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Store", "PlantManager", "RMIssue"])),
):
    _lock_request(db, "reel-issue", plant_id, payload.request_id)
    if payload.request_id is not None:
        replay = db.query(ReelIssue).options(joinedload(ReelIssue.reel)).filter(
            ReelIssue.plant_id == _to_uuid(plant_id), ReelIssue.request_id == payload.request_id,
        ).first()
        if replay is not None:
            if replay.reel_id != payload.reel_id:
                raise HTTPException(status_code=409, detail="This issue key was already used for another reel. Scan again to issue it.")
            return _serialize_issue(replay, idempotent=True)
    reel = db.query(PaperReel).filter(
        PaperReel.id == payload.reel_id,
        PaperReel.plant_id == _to_uuid(plant_id),
    ).with_for_update().populate_existing().first()
    if not reel:
        raise HTTPException(status_code=404, detail="Reel not found in this plant")
    if reel.status in {ReelStatus.CONSUMED, ReelStatus.SCRAP} or float(reel.current_weight_kg or 0.0) <= 0:
        raise HTTPException(status_code=400, detail=_already_issued_detail(db, reel))
    # The desk's "Issued on" shift, or now (shift rule). Future shifts, too far back and closed months refuse.
    moment = resolve_issue_moment(payload.issued_for, current_user)
    floor = moment.floor
    assert_books_open(db, plant_id, floor.business_date)
    if _item_type(reel.paper) in WEIGHT_ISSUE_TYPES:
        raise HTTPException(
            status_code=400,
            detail="Parchment is issued by colour and kg, not by coil number. Use the Adhesive / parchment / packing issue tab.",
        )
    # Floor issue (client rule 2026-10-18): a reel goes to the slitter, a coil straight to the
    # winders; no machine is chosen, only the shift, and the whole reel is consumed.
    section = payload.issue_section or SECTION_FOR_FORM.get(_reel_form(reel), "WINDER_SECTION")
    _require_section_for_form(reel, section)
    full_weight = round(float(reel.current_weight_kg or 0.0), 3)
    if payload.issued_weight_kg is not None and abs(float(payload.issued_weight_kg) - full_weight) > 0.0005:
        raise HTTPException(status_code=400, detail=f"{reel.reel_code} goes to the floor whole: issue its full {full_weight:g} kg")
    payload.issued_weight_kg = full_weight
    guard_concession_stock(
        db,
        plant_id=plant_id,
        entity=reel,
        customer_id=payload.customer_id,
        sales_order_id=payload.sales_order_id,
        allowed_statuses=ISSUABLE_STOCK_STATUSES,
        blocked_detail=f"{reel.reel_code} is not QC-approved for issue: {_held_words(reel.stock_status)}. It goes to the floor once incoming QC passes it.",
    )
    if payload.issued_weight_kg > float(reel.current_weight_kg or 0.0):
        raise HTTPException(status_code=400, detail="Issued weight exceeds available reel weight")
    # Never before the reel came in or passed incoming QC.
    check_reel_ready(db, reel, moment)

    existing_open_issue = db.query(ReelIssue).filter(
        ReelIssue.reel_id == reel.id,
        ReelIssue.status == ReelIssueStatus.OPEN,
    ).first()
    if existing_open_issue:
        raise HTTPException(status_code=400, detail=f"{reel.reel_code} is already on the floor (open issue). Nothing is left to issue.")

    # The issue counts on the chosen shift (issue_date / shift); created_at stays the real entry time, so the
    # "entered after an approved count" checks see a back-dated issue (review M2, 29 Nov 2026).
    now = moment.entered_at
    is_reel = section == "SLITTING_SECTION"
    issue = ReelIssue(
        plant_id=_to_uuid(plant_id),
        reel_id=payload.reel_id,
        issue_section=section,
        winder_machine_id=payload.machine_id,
        sales_order_id=payload.sales_order_id,
        customer_id=payload.customer_id,
        shift=floor.shift,
        issue_date=floor.business_date,
        created_at=now,
        entered_at=moment.entered_at,
        backdated=moment.backdated,
        backdated_by=moment.backdated_by,
        issued_by=current_user.get("sub"),
        from_location_id=reel.location_id,
        request_id=payload.request_id,
        issued_weight_kg=payload.issued_weight_kg,
        consumed_weight_kg=payload.issued_weight_kg,
        remaining_weight_kg=0.0,
        # A reel stays open until its slitting card (coils made + wastage) is written; a coil
        # is done the moment it reaches the floor.
        status=ReelIssueStatus.OPEN if is_reel else ReelIssueStatus.CLOSED,
        closed_at=None if is_reel else now,
        issue_mode="FLOOR",
    )
    reel.current_weight_kg = 0.0
    reel.status = ReelStatus.CONSUMED
    db.add(issue)
    db.flush()
    db.add(
        ReelScanEvent(
            plant_id=_to_uuid(plant_id),
            reel_id=reel.id,
            event_type=ReelScanEventType.ISSUE_SCAN,
            source=ReelScanSource.INVENTORY,
            operator_id=None,
            event_metadata={
                "issue_id": str(issue.id),
                "issue_section": section,
                "machine_id": str(payload.machine_id) if payload.machine_id else None,
                "shift": floor.shift,
                "issue_date": floor.business_date.isoformat(),
                "issued_by": current_user.get("sub"),
                "from_location_id": str(reel.location_id) if reel.location_id else None,
                "issued_weight_kg": float(payload.issued_weight_kg),
                "physical_form": _reel_form(reel),
                **moment.metadata(),
            },
        )
    )
    db.commit()
    db.refresh(issue)
    try:
        emit_audit_event(
            token=current_user.get("token", ""),
            event_type="reel_issue_created",
            entity_type="reel_issue",
            entity_id=str(issue.id),
            plant_id=str(plant_id),
            actor_role=str((current_user.get("roles") or ["?"])[0]),
            actor_email=current_user.get("sub"),
            summary=f"{'Reel' if is_reel else 'Coil'} {reel.reel_code} issued to the floor ({payload.issued_weight_kg} kg, {'slitting' if is_reel else 'winding'}), {floor.label}{' (back-dated)' if moment.backdated else ''}",
            payload={
                "reel_id": str(payload.reel_id),
                "issue_section": section,
                "machine_id": str(payload.machine_id) if payload.machine_id else None,
                "shift": floor.shift,
                "issue_date": floor.business_date.isoformat(),
                "issued_weight_kg": float(payload.issued_weight_kg),
                **moment.metadata(),
            },
        )
    except Exception as exc:
        _audit_logger.warning("audit emit failed for reel_issue_created %s: %s", issue.id, exc)
    return _serialize_issue(issue)


@router.post("/by-weight")
def issue_parchment_by_weight(
    payload: WeightIssueCreate,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Store", "PlantManager", "RMIssue"])),
):
    """Parchment to the floor by colour and kg (client 2026-10-26): no coil number is chosen.

    The oldest QC-cleared coils of that colour are used first; a coil that is only partly used
    stays in stock with what is left. Each coil touched gets one closed floor issue row, so the
    monthly material summary and the issue registers count the kg as before.
    """
    item = db.query(ItemMaster).filter(ItemMaster.id == payload.item_id, ItemMaster.plant_id == str(plant_id)).first()
    if not item:
        raise HTTPException(status_code=404, detail="Material not found in this plant")
    if _item_type(item) not in WEIGHT_ISSUE_TYPES:
        raise HTTPException(status_code=400, detail=f"{item.name} is not issued by weight. Reels and coils of paper are issued by their reel label (AIT / reel number).")
    _lock_request(db, "weight-issue", plant_id, payload.request_id)
    if payload.request_id is not None:
        replay = db.query(ReelIssue).options(joinedload(ReelIssue.reel)).filter(
            ReelIssue.plant_id == _to_uuid(plant_id), ReelIssue.request_id == payload.request_id,
        ).order_by(ReelIssue.created_at.asc()).all()
        if replay:
            return _weight_issue_replay(db, item, plant_id, replay)
    moment = resolve_issue_moment(payload.issued_for, current_user)
    floor = moment.floor
    assert_books_open(db, plant_id, floor.business_date)

    # New Colour+Vendor parchment items use BULK tracking (StockBatch); cleanly delegate FIFO kg issue here
    # so any legacy caller hitting /reel-issues/by-weight works seamlessly instead of finding 0 PaperReels.
    tracking_val = item.tracking_mode.value if hasattr(item.tracking_mode, "value") else str(item.tracking_mode or "").upper()
    if tracking_val == TrackingMode.BULK.value:
        ext_prefix = f"WISSUE:{payload.request_id}:" if payload.request_id else None
        if ext_prefix:
            prev_txns = (
                db.query(StockTransaction)
                .filter(StockTransaction.plant_id == str(plant_id), StockTransaction.external_ref.like(f"{ext_prefix}%"))
                .order_by(StockTransaction.created_at.asc())
                .all()
            )
            if prev_txns:
                issued_prev = round(sum(abs(float(t.qty_change or 0.0)) for t in prev_txns), 3)
                avail_now = round(
                    float(
                        db.query(func.coalesce(func.sum(StockTransaction.qty_change), 0.0))
                        .join(StockBatch, StockBatch.id == StockTransaction.batch_id)
                        .filter(
                            StockBatch.plant_id == str(plant_id),
                            StockBatch.item_id == item.id,
                            StockBatch.stock_status.in_(sorted(ISSUABLE_STOCK_STATUSES)),
                        )
                        .scalar()
                        or 0.0
                    ),
                    3,
                )
                return {
                    "item_id": str(item.id), "item_code": item.item_code, "item_name": item.name, "uom": "KG",
                    "issued_kg": issued_prev, "available_after_kg": max(0.0, avail_now), "shift": floor.shift,
                    "issue_date": floor.business_date.isoformat(), "shift_label": floor.label,
                    "issued_at": floor.at_utc.isoformat(), "entered_at": moment.entered_at.isoformat(),
                    "backdated": moment.backdated, "backdated_by": moment.backdated_by,
                    "coils": [{"issue_id": str(t.id), "reel_code": str(t.batch_id or ""), "issued_kg": round(abs(float(t.qty_change or 0.0)), 3), "left_kg": None} for t in prev_txns],
                    "idempotent": True,
                    "message": f"{issued_prev:g} kg of {item.name} already issued to the floor (idempotent).",
                }
        batches = (
            db.query(StockBatch)
            .filter(
                StockBatch.plant_id == str(plant_id),
                StockBatch.item_id == item.id,
                StockBatch.stock_status.in_(sorted(ISSUABLE_STOCK_STATUSES)),
            )
            .order_by(StockBatch.created_at.asc())
            .with_for_update()
            .all()
        )
        if moment.backdated and batches:
            ready_ids = {b.id for b in ready_by(db, "BATCH", batches, moment, lambda b: batch_inward_day(db, b))}
            batches = [b for b in batches if b.id in ready_ids]
        avail_pairs: list[tuple[StockBatch, float]] = []
        for b in batches:
            bal = round(
                float(
                    db.query(func.coalesce(func.sum(StockTransaction.qty_change), 0.0))
                    .filter(StockTransaction.batch_id == b.id, StockTransaction.plant_id == str(plant_id))
                    .scalar()
                    or 0.0
                ),
                3,
            )
            if bal > 0.0005:
                avail_pairs.append((b, bal))
        try:
            plan = plan_weight_issue([(str(b.id), bal) for b, bal in avail_pairs], payload.qty_kg)
        except ValueError as exc:
            when = f" on {floor.label}" if moment.backdated else ""
            raise HTTPException(status_code=400, detail=f"{item.name}{when}: {exc}") from exc
        by_batch_id = {str(b.id): (b, bal) for b, bal in avail_pairs}
        touched_bulk = []
        ref_id = uuid.uuid4()
        for idx, (bid, take) in enumerate(plan, start=1):
            b, bal = by_batch_id[bid]
            left = round(max(0.0, bal - take), 3)
            tx = StockTransaction(
                item_id=item.id,
                batch_id=b.id,
                transaction_type=TransactionType.ISSUE_PRODUCTION,
                qty_change=-take,
                reference_type=ReferenceType.PRODUCTION_JOB,
                reference_id=ref_id,
                plant_id=str(plant_id),
                location_id=b.location_id,
                stock_status=b.stock_status,
                effective_date=floor.business_date,
                external_ref=f"{ext_prefix}{idx}"[:120] if ext_prefix else None,
                movement_metadata={
                    "reason_code": "FLOOR_ISSUE",
                    "issue_mode": "BY_WEIGHT_BULK",
                    "destination": "FLOOR",
                    "shift": floor.shift,
                    "notes": payload.notes,
                    "issued_by": current_user.get("sub"),
                    **moment.metadata(),
                },
            )
            db.add(tx)
            db.flush()
            touched_bulk.append({
                "issue_id": str(tx.id),
                "reel_code": (b.inward_metadata or {}).get("amigo_no") or b.batch_no,
                "issued_kg": take,
                "left_kg": left,
            })
        db.commit()
        issued = round(sum(r["issued_kg"] for r in touched_bulk), 3)
        total_before = sum(bal for _, bal in avail_pairs)
        available_after = round(max(0.0, total_before - issued), 3)
        return {
            "item_id": str(item.id), "item_code": item.item_code, "item_name": item.name, "uom": "KG",
            "issued_kg": issued, "available_after_kg": available_after, "shift": floor.shift,
            "issue_date": floor.business_date.isoformat(), "shift_label": floor.label,
            "issued_at": floor.at_utc.isoformat(), "entered_at": moment.entered_at.isoformat(),
            "backdated": moment.backdated, "backdated_by": moment.backdated_by,
            "coils": touched_bulk, "idempotent": False,
            "message": f"{issued:g} kg of {item.name} issued to the floor · {floor.label}. {available_after:g} kg left in stock.",
        }

    coils = (
        db.query(PaperReel)
        .filter(
            PaperReel.plant_id == _to_uuid(plant_id),
            PaperReel.paper_id == item.id,
            PaperReel.status == ReelStatus.IN_STOCK,
            PaperReel.stock_status.in_(sorted(ISSUABLE_STOCK_STATUSES)),
            PaperReel.current_weight_kg > 0,
        )
        .order_by(PaperReel.inward_date.asc(), PaperReel.created_at.asc(), PaperReel.reel_code.asc())
        .with_for_update()
        .populate_existing()
        .all()
    )
    busy = {
        row[0] for row in db.query(ReelIssue.reel_id).filter(
            ReelIssue.reel_id.in_([coil.id for coil in coils]), ReelIssue.status == ReelIssueStatus.OPEN,
        ).all()
    } if coils else set()
    coils = [coil for coil in coils if coil.id not in busy]
    # Back-dated: only coils already in and cleared by that shift.
    coils = ready_by(db, "REEL", coils, moment, lambda coil: coil.inward_date)
    try:
        plan = plan_weight_issue([(str(coil.id), float(coil.current_weight_kg or 0.0)) for coil in coils], payload.qty_kg)
    except ValueError as exc:
        when = f" on {floor.label}" if moment.backdated else ""
        raise HTTPException(status_code=400, detail=f"{item.name}{when}: {exc}") from exc
    by_id = {str(coil.id): coil for coil in coils}
    now = moment.entered_at  # real entry time; the business day is issue_date / shift (review M2)
    touched = []
    for key, take in plan:
        coil = by_id[key]
        issue = ReelIssue(
            plant_id=_to_uuid(plant_id), reel_id=coil.id, issue_section="WINDER_SECTION",
            shift=floor.shift, issue_date=floor.business_date, issued_weight_kg=take,
            consumed_weight_kg=take, remaining_weight_kg=0.0, status=ReelIssueStatus.CLOSED,
            closed_at=now, issue_mode="FLOOR", created_at=now, issued_by=current_user.get("sub"),
            from_location_id=coil.location_id, request_id=payload.request_id,
            entered_at=moment.entered_at, backdated=moment.backdated, backdated_by=moment.backdated_by,
        )
        left = round(float(coil.current_weight_kg or 0.0) - take, 3)
        coil.current_weight_kg = 0.0 if left <= 0.0005 else left
        if coil.current_weight_kg == 0.0:
            coil.status = ReelStatus.CONSUMED
        db.add(issue)
        db.flush()
        db.add(ReelScanEvent(
            plant_id=_to_uuid(plant_id), reel_id=coil.id, event_type=ReelScanEventType.ISSUE_SCAN,
            source=ReelScanSource.INVENTORY,
            event_metadata={"issue_id": str(issue.id), "issue_mode": "BY_WEIGHT", "shift": floor.shift,
                            "issue_date": floor.business_date.isoformat(), "issued_by": current_user.get("sub"),
                            "issued_weight_kg": take, "left_kg": coil.current_weight_kg, "notes": payload.notes,
                            **moment.metadata()},
        ))
        touched.append({"issue_id": str(issue.id), "reel_code": coil.reel_code, "issued_kg": take, "left_kg": coil.current_weight_kg})
    db.commit()
    issued = round(sum(row["issued_kg"] for row in touched), 3)
    available_after = round(sum(float(coil.current_weight_kg or 0.0) for coil in coils), 3)
    try:
        emit_audit_event(
            token=current_user.get("token", ""), event_type="parchment_issued_by_weight", entity_type="item",
            entity_id=str(item.id), plant_id=str(plant_id), actor_role=str((current_user.get("roles") or ["?"])[0]),
            actor_email=current_user.get("sub"),
            summary=f"{issued:g} kg of {item.name} issued to the floor, {floor.label}{' (back-dated)' if moment.backdated else ''}",
            payload={"item_id": str(item.id), "qty_kg": issued, "shift": floor.shift, "issue_date": floor.business_date.isoformat(), "coils": touched,
                     **moment.metadata()},
        )
    except Exception as exc:
        _audit_logger.warning("audit emit failed for parchment_issued_by_weight %s: %s", item.id, exc)
    return {
        "item_id": str(item.id), "item_code": item.item_code, "item_name": item.name, "uom": "KG",
        "issued_kg": issued, "available_after_kg": available_after, "shift": floor.shift,
        "issue_date": floor.business_date.isoformat(), "shift_label": floor.label, "issued_at": floor.at_utc.isoformat(),
        "entered_at": moment.entered_at.isoformat(), "backdated": moment.backdated, "backdated_by": moment.backdated_by,
        "coils": touched, "idempotent": False,
        "message": f"{issued:g} kg of {item.name} issued to the floor · {floor.label}. {available_after:g} kg left in stock.",
    }


def _weight_issue_replay(db: Session, item: ItemMaster, plant_id: str, rows: list[ReelIssue]) -> dict:
    """The answer the first by-weight request got, for the same key sent again (nothing is issued twice)."""
    issued = round(sum(float(row.issued_weight_kg or 0.0) for row in rows), 3)
    available = db.query(PaperReel).filter(
        PaperReel.plant_id == _to_uuid(plant_id), PaperReel.paper_id == item.id, PaperReel.status == ReelStatus.IN_STOCK,
        PaperReel.stock_status.in_(sorted(ISSUABLE_STOCK_STATUSES)), PaperReel.current_weight_kg > 0,
    ).all()
    available_after = round(sum(float(coil.current_weight_kg or 0.0) for coil in available), 3)
    first = rows[0]
    label = shift_words(first.shift, first.issue_date)
    return {
        "item_id": str(item.id), "item_code": item.item_code, "item_name": item.name, "uom": "KG",
        "issued_kg": issued, "available_after_kg": available_after, "shift": first.shift,
        "issue_date": first.issue_date.isoformat(), "shift_label": label,
        "issued_at": issue_business_moment(first).isoformat() if issue_business_moment(first) else None,
        "entered_at": (first.entered_at or first.created_at).isoformat() if (first.entered_at or first.created_at) else None,
        "backdated": bool(first.backdated), "backdated_by": first.backdated_by,
        "coils": [{"issue_id": str(row.id), "reel_code": row.reel.reel_code if row.reel else None, "issued_kg": float(row.issued_weight_kg or 0.0),
                   "left_kg": float(row.reel.current_weight_kg or 0.0) if row.reel else None} for row in rows],
        "idempotent": True,
        "message": f"Already issued: {issued:g} kg of {item.name} went to the floor · {label}. Nothing was issued twice.",
    }


@router.get("/by-weight/coils")
def parchment_coils_to_pick(
    item_id: uuid.UUID = Query(...),
    qty_kg: Optional[float] = Query(default=None, gt=0, le=100000),
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(get_current_user),
):
    """The coils a by-weight parchment issue takes, in the same order (oldest QC-cleared coil first, coils
    already out on an open issue left out), with where each one sits: the desk shows "Pick from <rack>"
    beside each coil (spec 2.7). With ``qty_kg``: only the coils that weight uses, and how much of each."""
    item = db.query(ItemMaster).filter(ItemMaster.id == item_id, ItemMaster.plant_id == str(plant_id)).first()
    if not item:
        raise HTTPException(status_code=404, detail="Material not found in this plant")
    coils = (
        db.query(PaperReel)
        .filter(
            PaperReel.plant_id == _to_uuid(plant_id),
            PaperReel.paper_id == item.id,
            PaperReel.status == ReelStatus.IN_STOCK,
            PaperReel.stock_status.in_(sorted(ISSUABLE_STOCK_STATUSES)),
            PaperReel.current_weight_kg > 0,
        )
        .order_by(PaperReel.inward_date.asc(), PaperReel.created_at.asc(), PaperReel.reel_code.asc())
        .all()
    )
    busy = {
        row[0] for row in db.query(ReelIssue.reel_id).filter(
            ReelIssue.reel_id.in_([coil.id for coil in coils]), ReelIssue.status == ReelIssueStatus.OPEN,
        ).all()
    } if coils else set()
    coils = [coil for coil in coils if coil.id not in busy]
    takes: dict[str, float] = {}
    if qty_kg:
        try:
            takes = dict(plan_weight_issue([(str(coil.id), float(coil.current_weight_kg or 0.0)) for coil in coils], qty_kg))
        except ValueError:
            takes = {}  # more than is cleared: the issue itself refuses in plain words; show every coil
    places = {
        str(row.id): row for row in db.query(InventoryLocation).filter(
            InventoryLocation.id.in_([coil.location_id for coil in coils if coil.location_id]),
        ).all()
    } if coils else {}
    rows = []
    for coil in coils:
        if takes and str(coil.id) not in takes:
            continue
        place = places.get(str(coil.location_id)) if coil.location_id else None
        rows.append({
            "reel_id": str(coil.id), "reel_code": coil.reel_code, "kg": round(float(coil.current_weight_kg or 0.0), 3),
            "take_kg": takes.get(str(coil.id)), "inward_date": coil.inward_date.isoformat() if coil.inward_date else None,
            "location": {"id": str(place.id), "code": place.code, "name": str(place.name or "").strip() or place.code} if place is not None else None,
        })
    return {"item_id": str(item.id), "item_name": item.name, "uom": "KG", "coils": rows}


@router.get("", response_model=List[ReelIssueResponse])
def list_reel_issues(
    reel_id: Optional[uuid.UUID] = Query(default=None),
    machine_id: Optional[uuid.UUID] = Query(default=None),
    winder_machine_id: Optional[uuid.UUID] = Query(default=None),
    winder: Optional[uuid.UUID] = Query(default=None),
    issue_section: Optional[str] = Query(default=None),
    shift: Optional[str] = Query(default=None),
    issue_date: Optional[date] = Query(default=None),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    issue_ids: Optional[str] = Query(default=None, description="Comma-separated reel issue UUIDs"),
    status: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(get_current_user),
):
    effective_machine = machine_id or winder_machine_id or winder
    normalized_status = _normalize_status(status)
    selected_issue_ids = _parse_uuid_list(issue_ids, "issue_ids")

    query = db.query(ReelIssue).options(joinedload(ReelIssue.reel))
    if plant_scope.get("scope_all"):
        allowed_plants = plant_scope.get("allowed_plants") or []
        if allowed_plants:
            query = query.filter(ReelIssue.plant_id.in_([_to_uuid(value) for value in allowed_plants]))
    else:
        query = query.filter(ReelIssue.plant_id == _to_uuid(plant_scope["selected_plant_id"]))

    if effective_machine:
        query = query.filter(ReelIssue.winder_machine_id == effective_machine)
    if reel_id:
        query = query.filter(ReelIssue.reel_id == reel_id)
    if issue_section:
        query = query.filter(ReelIssue.issue_section == _normalize_section(issue_section))
    if shift:
        query = query.filter(ReelIssue.shift == _normalize_shift(shift))
    if issue_date:
        query = query.filter(ReelIssue.issue_date == issue_date)
    if date_from:
        query = query.filter(ReelIssue.issue_date >= date_from)
    if date_to:
        query = query.filter(ReelIssue.issue_date <= date_to)
    if selected_issue_ids:
        query = query.filter(ReelIssue.id.in_(selected_issue_ids))
    if normalized_status:
        query = query.filter(ReelIssue.status == ReelIssueStatus(normalized_status))

    # Business order (review M2): issue date, then shift (A before B), then when it was typed in.
    rows = query.order_by(ReelIssue.issue_date.desc(), _SHIFT_ORDER.desc(), ReelIssue.created_at.desc()).offset(offset).limit(limit).all()
    return [_serialize_issue(row) for row in rows]


@router.post("/{issue_id}/close", response_model=ReelIssueResponse)
def close_reel_issue(
    issue_id: uuid.UUID,
    payload: ReelIssueClosePayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Store", "PlantManager", "RMIssue"])),
):
    issue = db.query(ReelIssue).filter(
        ReelIssue.id == issue_id,
        ReelIssue.plant_id == _to_uuid(plant_id),
    ).first()
    if not issue:
        raise HTTPException(status_code=404, detail="Reel issue not found")
    reel = db.query(PaperReel).filter(
        PaperReel.id == issue.reel_id,
        PaperReel.plant_id == _to_uuid(plant_id),
    ).with_for_update().populate_existing().first()
    if not reel:
        raise HTTPException(status_code=404, detail="Linked reel not found")

    # Lock parent then issue, the same order used by slitting, to serialize returns.
    issue = db.query(ReelIssue).filter(ReelIssue.id == issue_id).with_for_update().populate_existing().one()
    if issue.status != ReelIssueStatus.OPEN:
        raise HTTPException(status_code=409, detail="Reel issue is already closed")
    if str(getattr(issue, "issue_mode", "") or "") == "FLOOR":
        raise HTTPException(status_code=409, detail="Material issued to the floor is consumed in full; nothing comes back. Record the slitting card instead.")
    # An old (LEGACY) issue closes today and takes the consumed kg off the reel now.
    assert_books_open(db, plant_id, None)

    consumed = float(payload.consumed_weight_kg)
    if str(issue.issue_section or "") == "SLITTING_SECTION" and consumed > 0:
        raise HTTPException(
            status_code=409,
            detail="Record slitting output on this reel so the output coils are created; close with 0 kg only to return the reel unslit.",
        )
    if consumed > float(issue.issued_weight_kg):
        raise HTTPException(status_code=400, detail="Consumed weight cannot exceed issued weight")
    if consumed > float(reel.current_weight_kg):
        raise HTTPException(status_code=400, detail="Consumed weight cannot exceed reel current weight")

    issue.remaining_weight_kg = float(issue.issued_weight_kg) - consumed
    issue.consumed_weight_kg = consumed
    issue.status = ReelIssueStatus.CLOSED
    issue.closed_at = datetime.utcnow()

    reel.current_weight_kg = float(reel.current_weight_kg) - consumed
    if reel.current_weight_kg < 0:
        raise HTTPException(status_code=400, detail="Reel weight cannot go negative")
    if abs(reel.current_weight_kg) < 1e-9:
        reel.current_weight_kg = 0.0
    reel.status = ReelStatus.CONSUMED if reel.current_weight_kg == 0 else ReelStatus.IN_STOCK

    db.add(
        ReelScanEvent(
            plant_id=_to_uuid(plant_id),
            reel_id=reel.id,
            event_type=ReelScanEventType.CLOSE_SCAN,
            source=ReelScanSource.INVENTORY,
            operator_id=None,
            event_metadata={
                "issue_id": str(issue.id),
                "consumed_weight_kg": consumed,
                "remaining_issue_weight_kg": issue.remaining_weight_kg,
                "reel_status": reel.status.value,
            },
        )
    )

    db.commit()
    db.refresh(issue)
    try:
        emit_audit_event(
            token=current_user.get("token", ""),
            event_type="reel_issue_closed",
            entity_type="reel_issue",
            entity_id=str(issue.id),
            plant_id=str(plant_id),
            actor_role=str((current_user.get("roles") or ["?"])[0]),
            actor_email=current_user.get("sub"),
            summary=f"Reel issue closed (consumed {consumed} kg)",
            payload={
                "reel_id": str(issue.reel_id),
                "consumed_weight_kg": consumed,
                "remaining_weight_kg": float(issue.remaining_weight_kg or 0.0),
                "reel_status": reel.status.value if hasattr(reel.status, "value") else str(reel.status),
            },
        )
    except Exception as exc:
        _audit_logger.warning("audit emit failed for reel_issue_closed %s: %s", issue.id, exc)
    return _serialize_issue(issue)


class SlittingCardPayload(BaseModel):
    """What came out of one reel on the slitter: the floor writes it like a job card."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    coils_made: int = Field(gt=0, le=500)
    wastage_kg: float = Field(ge=0)
    coil_width_mm: Optional[float] = Field(default=None, gt=0)
    slit_date: Optional[date] = None
    shift: Optional[str] = None
    operator_name: Optional[str] = Field(default=None, max_length=120)
    notes: Optional[str] = Field(default=None, max_length=500)
    # Correcting a written card picks an ENTRY_CORRECTION code from Masters › Reason codes (owner decision 4,
    # 1 Nov 2026); `correction_reason` is the old free text, kept as the note when sent with a code.
    correction_reason: Optional[str] = Field(default=None, max_length=500)
    correction_reason_code: Optional[str] = Field(default=None, max_length=80)
    correction_reason_note: Optional[str] = Field(default=None, max_length=500)

    @field_validator("shift")
    @classmethod
    def validate_shift(cls, value: Optional[str]) -> Optional[str]:
        return None if value in (None, "") else _normalize_shift(value)


@router.post("/{issue_id}/slitting-card", response_model=ReelIssueResponse)
def record_slitting_card(
    issue_id: uuid.UUID,
    payload: SlittingCardPayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Store", "PlantManager", "RMIssue", "Operator"])),
):
    issue = db.query(ReelIssue).filter(
        ReelIssue.id == issue_id, ReelIssue.plant_id == _to_uuid(plant_id),
    ).with_for_update().populate_existing().first()
    if not issue:
        raise HTTPException(status_code=404, detail="Reel issue not found")
    if str(getattr(issue, "issue_mode", "") or "") != "FLOOR" or str(issue.issue_section or "") != "SLITTING_SECTION":
        raise HTTPException(status_code=409, detail="A slitting card belongs to a reel issued to the floor for slitting")
    issued = float(issue.issued_weight_kg or 0.0)
    if payload.wastage_kg > issued + 1e-6:
        raise HTTPException(status_code=422, detail=f"Wastage {payload.wastage_kg:g} kg is more than the {issued:g} kg reel")
    existing = dict(issue.slitting_card or {})
    roles = set(current_user.get("roles") or [])
    correction = None
    if existing:
        if not roles & {"Owner", "Admin", "PlantManager"}:
            raise HTTPException(status_code=403, detail="The slitting card is already written; a plant manager corrects it")
        code, note = reason_input(payload, code_key="correction_reason_code", note_keys=("correction_reason_note", "correction_reason"))
        correction = resolve_reason(category="ENTRY_CORRECTION", code=code, note=note, plant_id=plant_id,
                                    token=token_of(current_user), what="correcting the slitting card")
    good_kg = round(issued - float(payload.wastage_kg), 3)
    card = {
        "coils_made": int(payload.coils_made),
        "wastage_kg": round(float(payload.wastage_kg), 3),
        "wastage_pct": round(100.0 * float(payload.wastage_kg) / issued, 2) if issued else None,
        "good_kg": good_kg,
        "kg_per_coil": round(good_kg / int(payload.coils_made), 3) if payload.coils_made else None,
        "coil_width_mm": payload.coil_width_mm,
        "slit_date": (payload.slit_date or issue.issue_date).isoformat(),
        "shift": payload.shift or issue.shift,
        "operator_name": (payload.operator_name or "").strip() or None,
        "notes": (payload.notes or "").strip() or None,
        "recorded_by": current_user.get("sub"),
        "recorded_at": datetime.utcnow().isoformat(),
        "history": [*(existing.get("history") or []), *([{k: v for k, v in existing.items() if k != "history"} | {
            "corrected_because": correction.text, "corrected_because_code": correction.code,
            "corrected_because_label": correction.label, "corrected_because_note": correction.note}] if existing else [])],
    }
    issue.slitting_card = card
    issue.status = ReelIssueStatus.CLOSED
    issue.closed_at = issue.closed_at or datetime.utcnow()
    db.commit()
    db.refresh(issue)
    try:
        emit_audit_event(
            token=current_user.get("token", ""),
            event_type="slitting_card_recorded",
            entity_type="reel_issue",
            entity_id=str(issue.id),
            plant_id=str(plant_id),
            actor_role=str((current_user.get("roles") or ["?"])[0]),
            actor_email=current_user.get("sub"),
            summary=f"Slitting card: {card['coils_made']} coils, {card['wastage_kg']} kg wastage from {issued:g} kg",
            payload={"reel_id": str(issue.reel_id), **{k: v for k, v in card.items() if k != "history"}},
        )
    except Exception as exc:
        _audit_logger.warning("audit emit failed for slitting_card_recorded %s: %s", issue.id, exc)
    return _serialize_issue(issue)


@router.get("/slitting-report")
def slitting_report(
    date_from: date = Query(...),
    date_to: date = Query(...),
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(get_current_user),
):
    """Reels sent to the slitter in the period with their slitting cards: coils made, wastage,
    and the reels still waiting for a card."""
    if date_to < date_from:
        raise HTTPException(status_code=422, detail="The period end is before its start")
    query = db.query(ReelIssue).options(joinedload(ReelIssue.reel)).filter(
        ReelIssue.issue_mode == "FLOOR", ReelIssue.issue_section == "SLITTING_SECTION",
        ReelIssue.issue_date >= date_from, ReelIssue.issue_date <= date_to,
    )
    if plant_scope.get("scope_all"):
        allowed = plant_scope.get("allowed_plants") or []
        if allowed:
            query = query.filter(ReelIssue.plant_id.in_([_to_uuid(value) for value in allowed]))
    else:
        query = query.filter(ReelIssue.plant_id == _to_uuid(plant_scope["selected_plant_id"]))
    rows = [_serialize_issue(issue).model_dump(mode="json") for issue in query.order_by(ReelIssue.issue_date.asc(), _SHIFT_ORDER.asc(), ReelIssue.created_at.asc()).all()]
    carded = [row for row in rows if row.get("slitting_card")]
    issued_kg = sum(float(row["issued_weight_kg"] or 0) for row in carded)
    wastage_kg = sum(float(row["slitting_card"].get("wastage_kg") or 0) for row in carded)
    by_paper: dict[str, dict] = {}
    for row in carded:
        key = row.get("paper_code") or "—"
        entry = by_paper.setdefault(key, {"paper_code": key, "paper_name": row.get("paper_name"), "reels": 0, "issued_kg": 0.0, "coils_made": 0, "wastage_kg": 0.0})
        entry["reels"] += 1
        entry["issued_kg"] += float(row["issued_weight_kg"] or 0)
        entry["coils_made"] += int(row["slitting_card"].get("coils_made") or 0)
        entry["wastage_kg"] += float(row["slitting_card"].get("wastage_kg") or 0)
    for entry in by_paper.values():
        entry["wastage_pct"] = round(100.0 * entry["wastage_kg"] / entry["issued_kg"], 2) if entry["issued_kg"] else None
    return {
        "date_from": date_from.isoformat(), "date_to": date_to.isoformat(),
        "summary": {
            "reels_issued": len(rows), "cards_written": len(carded), "cards_pending": len(rows) - len(carded),
            "issued_kg": round(sum(float(row["issued_weight_kg"] or 0) for row in rows), 3),
            "carded_kg": round(issued_kg, 3), "coils_made": sum(int(row["slitting_card"].get("coils_made") or 0) for row in carded),
            "wastage_kg": round(wastage_kg, 3), "wastage_pct": round(100.0 * wastage_kg / issued_kg, 2) if issued_kg else None,
        },
        "by_paper": sorted(by_paper.values(), key=lambda entry: -entry["issued_kg"]),
        "rows": rows,
    }
