"""API endpoints for adhesive vendor barrel / container sizes and monthly average empty barrel weights."""
from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..database import get_db
from ..models_adhesive import AdhesiveBarrelType, VendorEmptyBarrelWeight
from ..services import adhesive_barrels as svc
from ..utils.audit_client import emit_audit_event
from ..utils.auth import get_current_plant, require_role

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/inventory/adhesive-barrels", tags=["adhesive-barrels"])

READ_ROLES = ["Owner", "Admin", "Store", "GRN", "QC", "InwardQC", "PlantManager", "Planner", "RMIssue", "Accounts"]
WRITE_ROLES = ["Owner", "Admin", "Store", "GRN", "QC", "InwardQC", "PlantManager"]


class BarrelTypeCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    supplier_id: uuid.UUID
    supplier_name: str = Field(min_length=1, max_length=200)
    container_label: str = Field(min_length=1, max_length=120)
    container_code: Optional[str] = Field(default=None, max_length=40)
    nominal_net_kg: Optional[float] = Field(default=None, gt=0, le=100_000)
    default_empty_weight_kg: Optional[float] = Field(default=None, gt=0, le=5_000)


class BarrelTypeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    supplier_name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    container_label: Optional[str] = Field(default=None, min_length=1, max_length=120)
    nominal_net_kg: Optional[float] = Field(default=None, gt=0, le=100_000)
    default_empty_weight_kg: Optional[float] = Field(default=None, gt=0, le=5_000)
    active: Optional[bool] = None


class MonthlyEmptyWeightUpsert(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    barrel_type_id: uuid.UUID
    month: Optional[str] = Field(default=None, description="YYYY-MM; defaults to current IST month")
    sample_weights: list[float] = Field(default_factory=list, max_length=50)
    avg_empty_weight_kg: Optional[float] = Field(default=None, gt=0, le=5_000)
    notes: Optional[str] = Field(default=None, max_length=500)


@router.get("/types")
def list_barrel_types(
    supplier_id: Optional[uuid.UUID] = Query(default=None),
    include_inactive: bool = Query(default=False),
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(READ_ROLES)),
):
    query = db.query(AdhesiveBarrelType).filter(AdhesiveBarrelType.plant_id == str(plant_id))
    if supplier_id is not None:
        query = query.filter(AdhesiveBarrelType.supplier_id == supplier_id)
    if not include_inactive:
        query = query.filter(AdhesiveBarrelType.active.is_(True))
    rows = query.order_by(
        AdhesiveBarrelType.supplier_name_snapshot.asc(),
        AdhesiveBarrelType.nominal_net_kg.desc().nullslast(),
        AdhesiveBarrelType.container_label.asc(),
    ).all()
    return {"items": [svc.serialize_barrel_type(row) for row in rows]}


@router.post("/types")
def create_barrel_type(
    payload: BarrelTypeCreate,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(WRITE_ROLES)),
):
    actor = str(current_user.get("sub") or "unknown")
    code = svc.slug_container_code(payload.container_label, payload.container_code)
    row = AdhesiveBarrelType(
        plant_id=str(plant_id),
        supplier_id=payload.supplier_id,
        supplier_name_snapshot=payload.supplier_name.strip(),
        container_code=code,
        container_label=payload.container_label.strip(),
        nominal_net_kg=svc.q3(payload.nominal_net_kg) if payload.nominal_net_kg is not None else None,
        default_empty_weight_kg=svc.q3(payload.default_empty_weight_kg) if payload.default_empty_weight_kg is not None else None,
        active=True,
        created_by=actor,
        updated_by=actor,
    )
    db.add(row)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail=f"Barrel size '{payload.container_label.strip()}' already exists for {payload.supplier_name.strip()}",
        ) from exc
    db.refresh(row)
    try:
        emit_audit_event(
            token=current_user.get("token", ""),
            event_type="adhesive_barrel_type_created",
            entity_type="adhesive_barrel_type",
            entity_id=str(row.id),
            plant_id=str(plant_id),
            actor_role=str((current_user.get("roles") or ["?"])[0]),
            actor_email=actor,
            summary=f"Added adhesive barrel size {row.container_label} for {row.supplier_name_snapshot}",
            payload=svc.serialize_barrel_type(row),
        )
    except Exception as exc:
        logger.warning("audit emit failed for adhesive_barrel_type_created: %s", exc)
    return svc.serialize_barrel_type(row)


@router.put("/types/{type_id}")
def update_barrel_type(
    type_id: uuid.UUID,
    payload: BarrelTypeUpdate,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(WRITE_ROLES)),
):
    row = (
        db.query(AdhesiveBarrelType)
        .filter(AdhesiveBarrelType.id == type_id, AdhesiveBarrelType.plant_id == str(plant_id))
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="Adhesive barrel size not found")
    actor = str(current_user.get("sub") or "unknown")
    if payload.supplier_name is not None:
        row.supplier_name_snapshot = payload.supplier_name.strip()
    if payload.container_label is not None:
        row.container_label = payload.container_label.strip()
    if payload.nominal_net_kg is not None:
        row.nominal_net_kg = svc.q3(payload.nominal_net_kg)
    if payload.default_empty_weight_kg is not None:
        row.default_empty_weight_kg = svc.q3(payload.default_empty_weight_kg)
    if payload.active is not None:
        row.active = payload.active
    row.updated_by = actor
    row.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(row)
    return svc.serialize_barrel_type(row)


@router.delete("/types/{type_id}")
def disable_barrel_type(
    type_id: uuid.UUID,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(WRITE_ROLES)),
):
    row = (
        db.query(AdhesiveBarrelType)
        .filter(AdhesiveBarrelType.id == type_id, AdhesiveBarrelType.plant_id == str(plant_id))
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="Adhesive barrel size not found")
    row.active = False
    row.updated_by = str(current_user.get("sub") or "unknown")
    row.updated_at = datetime.utcnow()
    db.commit()
    return {"ok": True, "id": str(row.id), "active": False}


@router.get("/empty-weights")
def list_monthly_empty_weights(
    month: Optional[str] = Query(default=None, description="YYYY-MM; defaults to current IST month"),
    supplier_id: Optional[uuid.UUID] = Query(default=None),
    include_inactive: bool = Query(default=False),
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(READ_ROLES)),
):
    target_month = svc.parse_month(month)
    query = db.query(AdhesiveBarrelType).filter(AdhesiveBarrelType.plant_id == str(plant_id))
    if supplier_id is not None:
        query = query.filter(AdhesiveBarrelType.supplier_id == supplier_id)
    if not include_inactive:
        query = query.filter(AdhesiveBarrelType.active.is_(True))
    barrel_types = query.order_by(
        AdhesiveBarrelType.supplier_name_snapshot.asc(),
        AdhesiveBarrelType.nominal_net_kg.desc().nullslast(),
        AdhesiveBarrelType.container_label.asc(),
    ).all()

    type_ids = [row.id for row in barrel_types]
    current_rows: dict[uuid.UUID, VendorEmptyBarrelWeight] = {}
    prior_rows: dict[uuid.UUID, VendorEmptyBarrelWeight] = {}
    if type_ids:
        for row in (
            db.query(VendorEmptyBarrelWeight)
            .filter(
                VendorEmptyBarrelWeight.plant_id == str(plant_id),
                VendorEmptyBarrelWeight.barrel_type_id.in_(type_ids),
                VendorEmptyBarrelWeight.month_start == target_month,
            )
            .all()
        ):
            current_rows[row.barrel_type_id] = row
        for row in (
            db.query(VendorEmptyBarrelWeight)
            .filter(
                VendorEmptyBarrelWeight.plant_id == str(plant_id),
                VendorEmptyBarrelWeight.barrel_type_id.in_(type_ids),
                VendorEmptyBarrelWeight.month_start < target_month,
            )
            .order_by(VendorEmptyBarrelWeight.month_start.desc())
            .all()
        ):
            prior_rows.setdefault(row.barrel_type_id, row)

    items = []
    for bt in barrel_types:
        cur = current_rows.get(bt.id)
        prev = prior_rows.get(bt.id)
        items.append({
            "barrel_type": svc.serialize_barrel_type(bt),
            "month": target_month.strftime("%Y-%m"),
            "month_start": target_month.isoformat(),
            "status": "SET" if cur is not None else "MISSING",
            "current": svc.serialize_empty_weight(cur) if cur is not None else None,
            "prior": svc.serialize_empty_weight(prev) if prev is not None else None,
        })

    set_count = sum(1 for item in items if item["status"] == "SET")
    return {
        "month": target_month.strftime("%Y-%m"),
        "month_start": target_month.isoformat(),
        "total": len(items),
        "set_count": set_count,
        "missing_count": len(items) - set_count,
        "items": items,
    }


@router.put("/empty-weights")
def upsert_monthly_empty_weight(
    payload: MonthlyEmptyWeightUpsert,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(WRITE_ROLES)),
):
    target_month = svc.parse_month(payload.month)
    barrel_type = (
        db.query(AdhesiveBarrelType)
        .filter(
            AdhesiveBarrelType.id == payload.barrel_type_id,
            AdhesiveBarrelType.plant_id == str(plant_id),
        )
        .first()
    )
    if barrel_type is None:
        raise HTTPException(status_code=404, detail="Adhesive barrel size not found in this plant")

    avg, samples, count = svc.compute_average_empty_weight(
        sample_weights=payload.sample_weights,
        avg_empty_weight_kg=payload.avg_empty_weight_kg,
    )
    actor = str(current_user.get("sub") or "unknown")
    now = datetime.utcnow()

    existing = (
        db.query(VendorEmptyBarrelWeight)
        .filter(
            VendorEmptyBarrelWeight.plant_id == str(plant_id),
            VendorEmptyBarrelWeight.barrel_type_id == barrel_type.id,
            VendorEmptyBarrelWeight.month_start == target_month,
        )
        .with_for_update()
        .first()
    )
    previous_avg = float(existing.avg_empty_weight_kg) if existing is not None else None
    if existing is None:
        existing = VendorEmptyBarrelWeight(
            plant_id=str(plant_id),
            barrel_type_id=barrel_type.id,
            supplier_id=barrel_type.supplier_id,
            month_start=target_month,
            avg_empty_weight_kg=avg,
            sample_weights_json=samples,
            sample_count=count,
            measured_by=actor,
            measured_at=now,
            notes=(payload.notes or "").strip() or None,
            version=1,
        )
        db.add(existing)
    else:
        existing.avg_empty_weight_kg = avg
        existing.sample_weights_json = samples
        existing.sample_count = count
        existing.measured_by = actor
        existing.measured_at = now
        existing.notes = (payload.notes or "").strip() or None
        existing.version = int(existing.version or 1) + 1
        existing.updated_at = now

    if barrel_type.default_empty_weight_kg is None:
        barrel_type.default_empty_weight_kg = avg
        barrel_type.updated_by = actor
        barrel_type.updated_at = now

    db.commit()
    db.refresh(existing)
    try:
        emit_audit_event(
            token=current_user.get("token", ""),
            event_type="adhesive_empty_barrel_weight_set",
            entity_type="vendor_empty_barrel_weight",
            entity_id=str(existing.id),
            plant_id=str(plant_id),
            actor_role=str((current_user.get("roles") or ["?"])[0]),
            actor_email=actor,
            summary=(
                f"Empty barrel weight for {barrel_type.supplier_name_snapshot} · {barrel_type.container_label} "
                f"({target_month.strftime('%b %Y')}): {float(avg):g} kg ({count} sample{'s' if count != 1 else ''})"
            ),
            payload={
                "barrel_type_id": str(barrel_type.id),
                "supplier_id": str(barrel_type.supplier_id),
                "month": target_month.strftime("%Y-%m"),
                "from_avg_kg": previous_avg,
                "to_avg_kg": float(avg),
                "sample_weights": samples,
                "notes": existing.notes,
            },
        )
    except Exception as exc:
        logger.warning("audit emit failed for adhesive_empty_barrel_weight_set: %s", exc)
    return {
        "barrel_type": svc.serialize_barrel_type(barrel_type),
        "entry": svc.serialize_empty_weight(existing),
    }


@router.get("/empty-weights/history/{barrel_type_id}")
def barrel_empty_weight_history(
    barrel_type_id: uuid.UUID,
    limit: int = Query(default=24, ge=1, le=60),
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(READ_ROLES)),
):
    barrel_type = (
        db.query(AdhesiveBarrelType)
        .filter(
            AdhesiveBarrelType.id == barrel_type_id,
            AdhesiveBarrelType.plant_id == str(plant_id),
        )
        .first()
    )
    if barrel_type is None:
        raise HTTPException(status_code=404, detail="Adhesive barrel size not found")
    rows = (
        db.query(VendorEmptyBarrelWeight)
        .filter(
            VendorEmptyBarrelWeight.plant_id == str(plant_id),
            VendorEmptyBarrelWeight.barrel_type_id == barrel_type.id,
        )
        .order_by(VendorEmptyBarrelWeight.month_start.desc())
        .limit(limit)
        .all()
    )
    return {
        "barrel_type": svc.serialize_barrel_type(barrel_type),
        "history": [svc.serialize_empty_weight(row) for row in rows],
    }
