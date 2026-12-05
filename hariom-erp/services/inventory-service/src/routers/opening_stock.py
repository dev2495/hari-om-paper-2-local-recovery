"""Opening stock page endpoints (client 2026-10-30): what is posted, a check before posting, and labels.

Posting itself stays ``POST /inventory/stock-control/opening-loads`` (stock_control.py), compatible
with its old callers. Owner and Admin enter and post; every role may view.
"""
from __future__ import annotations

import uuid
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..database import get_db
from ..services import opening_stock
from ..services.stock_lots import get_one_plant
from ..utils.auth import SUPER_ROLES, get_current_user, require_role

router = APIRouter(prefix="/inventory/stock-control", tags=["inventory-opening-stock"])


class PreviewLine(BaseModel):
    """A row as typed or pasted: anything may still be missing or wrong, the check says what."""
    item_id: Optional[str] = Field(default=None, max_length=64)
    kind: Optional[str] = Field(default=None, max_length=10)
    qty: Optional[float] = None
    location_id: Optional[str] = Field(default=None, max_length=64)
    old_mark: Optional[str] = Field(default=None, max_length=120)
    vendor_name: Optional[str] = Field(default=None, max_length=200)
    vendor_ref: Optional[str] = Field(default=None, max_length=120)
    stock_status: Optional[str] = Field(default=None, max_length=20)
    on_hold: bool = False
    hold_reason: Optional[str] = Field(default=None, max_length=300)
    # QC_HOLD code from Masters › Reason codes for a line put on hold (owner decision 4, 1 Nov 2026).
    hold_reason_code: Optional[str] = Field(default=None, max_length=80)
    hold_reason_note: Optional[str] = Field(default=None, max_length=300)
    unit_cost: Optional[float] = None
    # The reel's (or glue tank's, owner 3 Nov 2026) own AIT number, kept (client 2026-11-03); the check says when it is not one or is taken.
    serial: Optional[str] = Field(default=None, max_length=40)
    received_on: Optional[date] = None
    coil_count: Optional[int] = Field(default=None, ge=0, le=5000)
    physical_form: Optional[str] = Field(default=None, max_length=10)


class PreviewPayload(BaseModel):
    effective_date: Optional[date] = None
    lines: list[PreviewLine] = Field(default_factory=list, max_length=1000)


def _may_post(current_user: dict) -> bool:
    return bool(set(current_user.get("roles") or []) & SUPER_ROLES)


@router.get("/opening-stock")
def get_opening_stock(
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_one_plant),
    current_user: dict = Depends(get_current_user),
):
    """Go-live date and state, every posted batch with who and when, and the totals per unit."""
    return opening_stock.overview(db, plant_id, can_post=_may_post(current_user))


@router.post("/opening-loads/preview")
def preview_opening_load(
    payload: PreviewPayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_one_plant),
    # Only the people who post check a batch (Owner and Admin, spec 2.3).
    current_user: dict = Depends(require_role([])),
):
    """Check a batch before posting: errors and warnings per row, the date rule, totals per item and unit."""
    return opening_stock.preview(db, plant_id, payload.effective_date, payload.lines)


@router.get("/opening-loads/{load_id}/labels")
def opening_load_labels(
    load_id: uuid.UUID,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_one_plant),
    current_user: dict = Depends(get_current_user),
):
    """The batch with one label per reel / lot (QR /scan link, item, weight or qty, location, old mark)."""
    header = opening_stock.get_batch(db, plant_id, load_id)
    return opening_stock.serialize_batch(db, header, ordinal=opening_stock.batch_ordinal(db, plant_id, header), with_labels=True)


class OpeningSetupStatusUpdate(BaseModel):
    finalized: bool


@router.get("/opening-setup-status")
def get_opening_setup_status(
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_one_plant),
    current_user: dict = Depends(get_current_user),
):
    """Go-live 1-time opening stock readiness & completion summary per material category."""
    from datetime import datetime
    from sqlalchemy import func
    from ..models import InventoryLocation, InventoryOpeningLoad, InventoryOpeningLoadLine, ItemMaster, ItemType
    from ..models_adhesive import AdhesiveBarrelType, VendorEmptyBarrelWeight
    from ..models_weight import PlantSetting
    from ..services.books import ist_today

    ps = db.get(PlantSetting, str(plant_id))
    month_key = ist_today().strftime("%Y-%m")

    # Posted opening lines grouped by material category
    rows = (
        db.query(ItemMaster.type, func.count(InventoryOpeningLoadLine.id), func.coalesce(func.sum(InventoryOpeningLoadLine.qty), 0.0))
        .join(InventoryOpeningLoadLine, InventoryOpeningLoadLine.item_id == ItemMaster.id)
        .join(InventoryOpeningLoad, InventoryOpeningLoad.id == InventoryOpeningLoadLine.opening_load_id)
        .filter(InventoryOpeningLoad.plant_id == str(plant_id))
        .group_by(ItemMaster.type)
        .all()
    )
    posted_by_type: dict[str, dict] = {}
    for raw_type, cnt, total_qty in rows:
        t = str(getattr(raw_type, "value", raw_type) or "").upper()
        posted_by_type[t] = {"count": int(cnt or 0), "total_qty": round(float(total_qty or 0.0), 3)}

    item_counts = (
        db.query(ItemMaster.type, func.count(ItemMaster.id))
        .filter(ItemMaster.plant_id == str(plant_id), ItemMaster.active == "true", ItemMaster.type != ItemType.FINISHED_GOOD)
        .group_by(ItemMaster.type)
        .all()
    )
    items_by_type = {str(getattr(t, "value", t) or "").upper(): int(c or 0) for t, c in item_counts}

    locations_count = (
        db.query(func.count(InventoryLocation.id))
        .filter(InventoryLocation.plant_id == str(plant_id), InventoryLocation.active == "true")
        .scalar()
        or 0
    )
    barrel_types_count = (
        db.query(func.count(AdhesiveBarrelType.id))
        .filter(AdhesiveBarrelType.plant_id == str(plant_id), AdhesiveBarrelType.active.is_(True))
        .scalar()
        or 0
    )
    empty_weights_count = (
        db.query(func.count(VendorEmptyBarrelWeight.id))
        .filter(VendorEmptyBarrelWeight.plant_id == str(plant_id), VendorEmptyBarrelWeight.month_key == month_key)
        .scalar()
        or 0
    )
    batches_count = (
        db.query(func.count(InventoryOpeningLoad.id))
        .filter(InventoryOpeningLoad.plant_id == str(plant_id))
        .scalar()
        or 0
    )

    categories = [
        {"key": "RAW_PAPER", "label": "Paper Reels", "unit": "KG", "items": items_by_type.get("RAW_PAPER", 0), **posted_by_type.get("RAW_PAPER", {"count": 0, "total_qty": 0.0})},
        {"key": "ADHESIVE", "label": "Adhesive Barrels", "unit": "KG", "items": items_by_type.get("ADHESIVE", 0), **posted_by_type.get("ADHESIVE", {"count": 0, "total_qty": 0.0})},
        {"key": "PARCHMENT", "label": "Parchment (Colour · Vendor)", "unit": "KG", "items": items_by_type.get("PARCHMENT", 0), **posted_by_type.get("PARCHMENT", {"count": 0, "total_qty": 0.0})},
        {"key": "PACKAGING", "label": "Packing (Box / Plastic / Fadda)", "unit": "MIXED", "items": items_by_type.get("PACKAGING", 0), **posted_by_type.get("PACKAGING", {"count": 0, "total_qty": 0.0})},
        {"key": "OTHER", "label": "Spares & Consumables", "unit": "MIXED", "items": items_by_type.get("OTHER", 0), **posted_by_type.get("OTHER", {"count": 0, "total_qty": 0.0})},
        {"key": "TOOL", "label": "Physical Tools", "unit": "PCS", "items": items_by_type.get("TOOL", 0), **posted_by_type.get("TOOL", {"count": 0, "total_qty": 0.0})},
    ]

    return {
        "plant_id": str(plant_id),
        "month_key": month_key,
        "finalized": bool(getattr(ps, "opening_setup_finalized", False)) if ps else False,
        "finalized_by": getattr(ps, "opening_setup_finalized_by", None) if ps else None,
        "finalized_at": ps.opening_setup_finalized_at.isoformat() if ps and ps.opening_setup_finalized_at else None,
        "can_finalize": _may_post(current_user),
        "preflight": {
            "master_items_count": sum(items_by_type.values()),
            "locations_count": int(locations_count),
            "barrel_types_count": int(barrel_types_count),
            "empty_weights_this_month_count": int(empty_weights_count),
            "opening_batches_count": int(batches_count),
        },
        "categories": categories,
    }


@router.put("/opening-setup-status")
def set_opening_setup_status(
    payload: OpeningSetupStatusUpdate,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_one_plant),
    current_user: dict = Depends(require_role([])),
):
    """Owner / Admin audited toggle to mark the 1-time go-live opening stock setup complete (or reopen)."""
    from datetime import datetime
    from ..models_weight import PlantSetting

    ps = db.get(PlantSetting, str(plant_id))
    if ps is None:
        ps = PlantSetting(plant_id=str(plant_id))
        db.add(ps)
    ps.opening_setup_finalized = bool(payload.finalized)
    ps.opening_setup_finalized_by = str(current_user.get("sub") or "unknown") if payload.finalized else None
    ps.opening_setup_finalized_at = datetime.utcnow() if payload.finalized else None
    db.commit()
    return {
        "plant_id": str(plant_id),
        "finalized": bool(ps.opening_setup_finalized),
        "finalized_by": ps.opening_setup_finalized_by,
        "finalized_at": ps.opening_setup_finalized_at.isoformat() if ps.opening_setup_finalized_at else None,
    }
