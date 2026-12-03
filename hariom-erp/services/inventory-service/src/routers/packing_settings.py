"""GET / PUT the plant's packing auto-consumption switch (System › Plants)."""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from ..database import get_db
from ..models_weight import PlantSetting
from ..services.packing_settings import packing_settings_payload
from ..utils.auth import get_current_plant, get_current_user, require_role

router = APIRouter(prefix="/inventory/packing-settings", tags=["packing settings"])


class PackingSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    packing_auto_consume: bool


@router.get("")
def get_packing_settings(db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant), current_user: dict = Depends(get_current_user)):
    return packing_settings_payload(plant_id, db.get(PlantSetting, str(plant_id)))


@router.put("")
def update_packing_settings(
    payload: PackingSettingsUpdate,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin"])),
):
    row = db.query(PlantSetting).filter(PlantSetting.plant_id == str(plant_id)).with_for_update().first()
    if row is None:
        row = PlantSetting(plant_id=str(plant_id), version=0)
        db.add(row)
    row.packing_auto_consume = bool(payload.packing_auto_consume)
    row.packing_auto_consume_by = str(current_user.get("sub") or "unknown")
    row.packing_auto_consume_at = datetime.utcnow()
    db.commit()
    db.refresh(row)
    return packing_settings_payload(plant_id, row)
