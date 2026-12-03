"""Packing auto-consumption switch per plant (owner decision 3 Dec 2026).

ON  = each box packed at the Process step takes its box (PCS), plastic sheet and fadda (KG) out of
      stock, so the store cannot issue packing to the floor by hand (it would be taken twice).
OFF = (default) the store issues packing to the floor and the month-end theory meets those issues.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from ..models_weight import PlantSetting


def packing_auto_consume_on(db: Session, plant_id: Any) -> bool:
    row = db.get(PlantSetting, str(plant_id))
    return bool(getattr(row, "packing_auto_consume", False)) if row is not None else False


def packing_settings_payload(plant_id: Any, row: PlantSetting | None) -> dict[str, Any]:
    return {
        "plant_id": str(plant_id),
        "packing_auto_consume": bool(getattr(row, "packing_auto_consume", False)) if row is not None else False,
        "updated_by": getattr(row, "packing_auto_consume_by", None) if row is not None else None,
        "updated_at": row.packing_auto_consume_at.isoformat() if row is not None and getattr(row, "packing_auto_consume_at", None) else None,
    }
