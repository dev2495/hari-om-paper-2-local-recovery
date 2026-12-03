"""Business rules for adhesive barrel sizes, monthly empty barrel weights, and whole-barrel tracking."""
from __future__ import annotations

import re
import uuid
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Iterable, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..models import ItemType
from ..models_adhesive import AdhesiveBarrelType, VendorEmptyBarrelWeight
from .books import ist_today

Q3 = Decimal("0.001")


def q3(value: Any) -> Decimal:
    return Decimal(str(value)).quantize(Q3, rounding=ROUND_HALF_UP)


def month_start_of(value: Optional[date] = None) -> date:
    day = value or ist_today()
    return date(day.year, day.month, 1)


def parse_month(raw: Optional[str]) -> date:
    if not raw:
        return month_start_of()
    text = str(raw).strip()
    match = re.match(r"^(\d{4})-(\d{2})(?:-\d{2})?$", text)
    if not match:
        raise HTTPException(status_code=422, detail="Month must be in YYYY-MM format")
    year, month = int(match.group(1)), int(match.group(2))
    if not (2020 <= year <= 2100 and 1 <= month <= 12):
        raise HTTPException(status_code=422, detail="Month is out of range")
    return date(year, month, 1)


def slug_container_code(label: str, explicit: Optional[str] = None) -> str:
    raw = (explicit or label or "").strip().upper()
    code = re.sub(r"[^A-Z0-9]+", "-", raw).strip("-")
    if not code:
        raise HTTPException(status_code=422, detail="Enter a container / barrel label (e.g. 200 kg HDPE Drum)")
    return code[:40]


def is_adhesive_item(item: Any) -> bool:
    if item is None:
        return False
    raw = getattr(item, "type", None)
    value = getattr(raw, "value", raw)
    return str(value or "").upper() == ItemType.ADHESIVE.value


def is_whole_barrel_batch(batch: Any, item: Any = None) -> bool:
    """All adhesive barrels/containers are issued whole (no partial issue, no floor return)."""
    resolved_item = item or getattr(batch, "item", None)
    if is_adhesive_item(resolved_item):
        return True
    meta = getattr(batch, "inward_metadata", None) or {}
    return str(meta.get("issue_mode") or "").upper() == "WHOLE_ONLY" or str(meta.get("tracking_unit") or "").upper() == "BARREL"


def serialize_barrel_type(row: AdhesiveBarrelType) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "plant_id": str(row.plant_id),
        "supplier_id": str(row.supplier_id),
        "supplier_name": row.supplier_name_snapshot,
        "container_code": row.container_code,
        "container_label": row.container_label,
        "nominal_net_kg": float(row.nominal_net_kg) if row.nominal_net_kg is not None else None,
        "default_empty_weight_kg": float(row.default_empty_weight_kg) if row.default_empty_weight_kg is not None else None,
        "active": bool(row.active),
        "created_by": row.created_by,
        "updated_by": row.updated_by,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def serialize_empty_weight(row: VendorEmptyBarrelWeight) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "plant_id": str(row.plant_id),
        "barrel_type_id": str(row.barrel_type_id),
        "supplier_id": str(row.supplier_id),
        "month_start": row.month_start.isoformat(),
        "month": row.month_start.strftime("%Y-%m"),
        "avg_empty_weight_kg": float(row.avg_empty_weight_kg),
        "sample_weights": [float(v) for v in (row.sample_weights_json or [])],
        "sample_count": int(row.sample_count or 1),
        "measured_by": row.measured_by,
        "measured_at": row.measured_at.isoformat() if row.measured_at else None,
        "notes": row.notes,
        "version": int(row.version or 1),
    }


def compute_average_empty_weight(
    *,
    sample_weights: Optional[Iterable[Any]] = None,
    avg_empty_weight_kg: Optional[Any] = None,
) -> tuple[Decimal, list[float], int]:
    cleaned: list[Decimal] = []
    for raw in sample_weights or []:
        if raw in (None, ""):
            continue
        val = q3(raw)
        if val <= 0:
            raise HTTPException(status_code=422, detail="Each empty barrel weight sample must be above 0 kg")
        cleaned.append(val)
    if cleaned:
        avg = (sum(cleaned) / Decimal(len(cleaned))).quantize(Q3, rounding=ROUND_HALF_UP)
        return avg, [float(v) for v in cleaned], len(cleaned)
    if avg_empty_weight_kg is not None:
        val = q3(avg_empty_weight_kg)
        if val <= 0:
            raise HTTPException(status_code=422, detail="Average empty barrel weight must be above 0 kg")
        return val, [float(val)], 1
    raise HTTPException(status_code=422, detail="Enter at least one empty barrel weight sample (kg)")


def lookup_empty_barrel_weight(
    db: Session,
    plant_id: str,
    *,
    barrel_type_id: Optional[Any] = None,
    supplier_id: Optional[Any] = None,
    on_date: Optional[date] = None,
) -> dict[str, Any]:
    """Resolve the monthly avg empty barrel weight for a barrel size on ``on_date``.

    Returns current-month weight when recorded, plus prior-month weight as reference (never silently
    substituting a missing month as if it were entered for the current month).
    """
    target_month = month_start_of(on_date)
    barrel_type: Optional[AdhesiveBarrelType] = None
    if barrel_type_id:
        try:
            bt_uuid = barrel_type_id if isinstance(barrel_type_id, uuid.UUID) else uuid.UUID(str(barrel_type_id))
        except ValueError:
            bt_uuid = None
        if bt_uuid:
            barrel_type = (
                db.query(AdhesiveBarrelType)
                .filter(AdhesiveBarrelType.id == bt_uuid, AdhesiveBarrelType.plant_id == str(plant_id))
                .first()
            )
    if barrel_type is None and supplier_id:
        try:
            sup_uuid = supplier_id if isinstance(supplier_id, uuid.UUID) else uuid.UUID(str(supplier_id))
        except ValueError:
            sup_uuid = None
        if sup_uuid:
            candidates = (
                db.query(AdhesiveBarrelType)
                .filter(
                    AdhesiveBarrelType.plant_id == str(plant_id),
                    AdhesiveBarrelType.supplier_id == sup_uuid,
                    AdhesiveBarrelType.active.is_(True),
                )
                .all()
            )
            if len(candidates) == 1:
                barrel_type = candidates[0]

    if barrel_type is None:
        return {
            "barrel_type_id": str(barrel_type_id) if barrel_type_id else None,
            "container_code": None,
            "container_label": None,
            "month_start": target_month.isoformat(),
            "month": target_month.strftime("%Y-%m"),
            "empty_weight_kg": None,
            "empty_weight_source": "NO_BARREL_TYPE",
            "sample_count": 0,
            "prior_month_start": None,
            "prior_month_empty_weight_kg": None,
            "default_empty_weight_kg": None,
        }

    current = (
        db.query(VendorEmptyBarrelWeight)
        .filter(
            VendorEmptyBarrelWeight.plant_id == str(plant_id),
            VendorEmptyBarrelWeight.barrel_type_id == barrel_type.id,
            VendorEmptyBarrelWeight.month_start == target_month,
        )
        .first()
    )
    prior = (
        db.query(VendorEmptyBarrelWeight)
        .filter(
            VendorEmptyBarrelWeight.plant_id == str(plant_id),
            VendorEmptyBarrelWeight.barrel_type_id == barrel_type.id,
            VendorEmptyBarrelWeight.month_start < target_month,
        )
        .order_by(VendorEmptyBarrelWeight.month_start.desc())
        .first()
    )

    return {
        "barrel_type_id": str(barrel_type.id),
        "container_code": barrel_type.container_code,
        "container_label": barrel_type.container_label,
        "nominal_net_kg": float(barrel_type.nominal_net_kg) if barrel_type.nominal_net_kg is not None else None,
        "month_start": target_month.isoformat(),
        "month": target_month.strftime("%Y-%m"),
        "empty_weight_kg": float(current.avg_empty_weight_kg) if current is not None else None,
        "empty_weight_source": "CURRENT_MONTH" if current is not None else "MISSING",
        "sample_count": int(current.sample_count) if current is not None else 0,
        "measured_by": current.measured_by if current is not None else None,
        "measured_at": current.measured_at.isoformat() if current is not None and current.measured_at else None,
        "prior_month_start": prior.month_start.isoformat() if prior is not None else None,
        "prior_month_empty_weight_kg": float(prior.avg_empty_weight_kg) if prior is not None else None,
        "default_empty_weight_kg": float(barrel_type.default_empty_weight_kg) if barrel_type.default_empty_weight_kg is not None else None,
    }


def resolve_barrel_type(
    db: Session,
    plant_id: str,
    barrel_type_id: Optional[uuid.UUID],
    *,
    supplier_id: Optional[uuid.UUID] = None,
) -> Optional[AdhesiveBarrelType]:
    if barrel_type_id is None:
        return None
    row = (
        db.query(AdhesiveBarrelType)
        .filter(
            AdhesiveBarrelType.id == barrel_type_id,
            AdhesiveBarrelType.plant_id == str(plant_id),
            AdhesiveBarrelType.active.is_(True),
        )
        .first()
    )
    if row is None:
        raise HTTPException(status_code=422, detail="Selected adhesive barrel / container size was not found in this plant")
    if supplier_id is not None and str(row.supplier_id) != str(supplier_id):
        raise HTTPException(status_code=422, detail="Selected adhesive barrel size belongs to another vendor")
    return row
