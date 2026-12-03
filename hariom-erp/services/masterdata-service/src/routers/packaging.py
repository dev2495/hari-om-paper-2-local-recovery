from __future__ import annotations

from datetime import datetime
from typing import List, Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from .. import models
from ..database import get_db
from ..utils.auth import (
    accepted_persisted_plant_ids,
    apply_plant_scope,
    get_current_plant,
    get_current_plant_scope,
    require_role,
)

router = APIRouter(prefix="/master/packaging", tags=["packaging"])


class BoxCreate(BaseModel):
    code: str
    length_mm: float
    width_mm: float
    height_mm: float
    size_label: str
    weight_kg: Optional[float] = None


class BoxUpdate(BaseModel):
    code: Optional[str] = None
    length_mm: Optional[float] = None
    width_mm: Optional[float] = None
    height_mm: Optional[float] = None
    size_label: Optional[str] = None
    weight_kg: Optional[float] = None
    active: Optional[bool] = None


class BoxResponse(BaseModel):
    id: uuid.UUID
    code: str
    length_mm: float
    width_mm: float
    height_mm: float
    size_label: str
    weight_kg: Optional[float]
    plant_id: str
    active: bool
    created_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class PlasticSheetCreate(BaseModel):
    sku: str
    size_label: str
    weight_kg: Optional[float] = None


class PlasticSheetUpdate(BaseModel):
    sku: Optional[str] = None
    size_label: Optional[str] = None
    weight_kg: Optional[float] = None
    active: Optional[bool] = None


class PlasticSheetResponse(BaseModel):
    id: uuid.UUID
    sku: str
    size_label: str
    weight_kg: Optional[float]
    plant_id: str
    active: bool
    created_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class FaddaCreate(BaseModel):
    sku: str
    weight_kg: Optional[float] = None


class FaddaUpdate(BaseModel):
    sku: Optional[str] = None
    weight_kg: Optional[float] = None
    active: Optional[bool] = None


class FaddaResponse(BaseModel):
    id: uuid.UUID
    sku: str
    weight_kg: Optional[float]
    plant_id: str
    active: bool
    created_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


def _normalize_code(value: Optional[str], label: str) -> str:
    resolved = str(value or "").strip().upper()
    if not resolved:
        raise HTTPException(status_code=422, detail=f"{label} is required")
    return resolved


def _get_box_or_404(db: Session, plant_values: list[str], box_id: uuid.UUID) -> models.PackagingBox:
    model = db.query(models.PackagingBox).filter(
        models.PackagingBox.id == box_id,
        models.PackagingBox.plant_id.in_(plant_values),
    ).first()
    if not model:
        raise HTTPException(status_code=404, detail="Packaging box not found")
    return model


def _get_plastic_or_404(db: Session, plant_values: list[str], plastic_id: uuid.UUID) -> models.PackagingPlasticSheet:
    model = db.query(models.PackagingPlasticSheet).filter(
        models.PackagingPlasticSheet.id == plastic_id,
        models.PackagingPlasticSheet.plant_id.in_(plant_values),
    ).first()
    if not model:
        raise HTTPException(status_code=404, detail="Plastic sheet not found")
    return model


def _get_fadda_or_404(db: Session, plant_values: list[str], fadda_id: uuid.UUID) -> models.PackagingFadda:
    model = db.query(models.PackagingFadda).filter(
        models.PackagingFadda.id == fadda_id,
        models.PackagingFadda.plant_id.in_(plant_values),
    ).first()
    if not model:
        raise HTTPException(status_code=404, detail="Fadda not found")
    return model


# Stock unit of each packaging kind: Box is stocked in PCS; Plastic, Fadda and all other packing items in KG.
PACKAGING_STOCK_UNIT = {"BOX": "PCS", "PLASTIC": "KG", "FADDA": "KG"}


def _packaging_rows(db: Session, plant_scope: dict, include_inactive: bool) -> list[dict]:
    """Every box, plastic sheet and fadda master in scope as one list keyed by code."""
    rows: list[dict] = []
    for kind, model, code_attr in (
        ("BOX", models.PackagingBox, "code"),
        ("PLASTIC", models.PackagingPlasticSheet, "sku"),
        ("FADDA", models.PackagingFadda, "sku"),
    ):
        query = db.query(model)
        if not include_inactive:
            query = query.filter(model.active == True)
        query = apply_plant_scope(query, model.plant_id, plant_scope)
        for item in query.order_by(getattr(model, code_attr).asc()).all():
            rows.append(
                {
                    "kind": kind,
                    "code": getattr(item, code_attr),
                    "size_label": getattr(item, "size_label", None),
                    "weight_kg": item.weight_kg,
                    "stock_unit": PACKAGING_STOCK_UNIT[kind],
                    "length_mm": getattr(item, "length_mm", None),
                    "width_mm": getattr(item, "width_mm", None),
                    "height_mm": getattr(item, "height_mm", None),
                    "active": bool(item.active),
                    "plant_id": item.plant_id,
                }
            )
    return rows


@router.get("/unit-weights")
def get_packaging_unit_weights(
    codes: Optional[str] = Query(None, description="Comma-separated box codes / plastic or fadda SKUs; all when omitted"),
    include_inactive: bool = Query(False),
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
):
    """Per-piece weight (kg) of packaging masters by code: the source for packing consumption maths.

    ``weight_kg`` is the weight of ONE piece (one box, one plastic sheet, one fadda). Codes are matched
    case-insensitively; codes with no master in this plant are listed in ``missing``. A master whose
    weight is blank is returned with ``weight_kg: null`` (callers must warn, not drop it silently).
    """
    rows = _packaging_rows(db, plant_scope, include_inactive)
    wanted = [str(code).strip().upper() for code in (codes or "").split(",") if str(code).strip()]
    if wanted:
        wanted_set = set(wanted)
        rows = [row for row in rows if str(row["code"]).upper() in wanted_set]
        found = {str(row["code"]).upper() for row in rows}
        missing = [code for code in dict.fromkeys(wanted) if code not in found]
    else:
        missing = []
    return {"items": rows, "by_code": {str(row["code"]).upper(): row for row in rows}, "missing": missing}


@router.get("/defaults")
def get_packaging_defaults(
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
):
    """Default plastic / fadda for a spec: the master when exactly one active one exists, else none."""
    rows = _packaging_rows(db, plant_scope, False)
    counts = {kind: sum(1 for row in rows if row["kind"] == kind) for kind in ("BOX", "PLASTIC", "FADDA")}

    def single(kind: str) -> Optional[str]:
        matches = [row["code"] for row in rows if row["kind"] == kind]
        return matches[0] if len(matches) == 1 else None

    return {"plastic_sku": single("PLASTIC"), "fadda_sku": single("FADDA"), "active_counts": counts}


@router.get("/boxes", response_model=List[BoxResponse])
def get_boxes(
    include_inactive: bool = Query(False, description="Include disabled boxes for master maintenance"),
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
):
    query = db.query(models.PackagingBox)
    if not include_inactive:
        query = query.filter(models.PackagingBox.active == True)
    query = apply_plant_scope(query, models.PackagingBox.plant_id, plant_scope)
    return query.order_by(models.PackagingBox.code.asc()).all()


@router.post("/boxes", response_model=BoxResponse)
def create_box(
    payload: BoxCreate,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin"])),
):
    del current_user
    plant_values = accepted_persisted_plant_ids(plant_id)
    code = _normalize_code(payload.code, "code")
    existing = db.query(models.PackagingBox).filter(
        models.PackagingBox.plant_id.in_(plant_values),
        models.PackagingBox.code == code,
    ).first()
    if existing:
        raise HTTPException(status_code=409, detail="Packaging box code already exists in this plant")
    model = models.PackagingBox(
        code=code,
        length_mm=payload.length_mm,
        width_mm=payload.width_mm,
        height_mm=payload.height_mm,
        size_label=payload.size_label.strip(),
        weight_kg=payload.weight_kg,
        plant_id=plant_id,
    )
    db.add(model)
    db.commit()
    db.refresh(model)
    return model


@router.put("/boxes/{box_id}", response_model=BoxResponse)
def update_box(
    box_id: uuid.UUID,
    payload: BoxUpdate,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin"])),
):
    del current_user
    plant_values = accepted_persisted_plant_ids(plant_id)
    model = _get_box_or_404(db, plant_values, box_id)
    update_data = payload.model_dump(exclude_unset=True)
    if "code" in update_data:
        code = _normalize_code(update_data["code"], "code")
        duplicate = db.query(models.PackagingBox).filter(
            models.PackagingBox.id != box_id,
            models.PackagingBox.plant_id.in_(plant_values),
            models.PackagingBox.code == code,
        ).first()
        if duplicate:
            raise HTTPException(status_code=409, detail="Packaging box code already exists in this plant")
        model.code = code
    for key, value in update_data.items():
        if key == "code":
            continue
        if key == "size_label" and value is not None:
            model.size_label = str(value).strip()
        else:
            setattr(model, key, value)
    db.commit()
    db.refresh(model)
    return model


@router.delete("/boxes/{box_id}")
def delete_box(
    box_id: uuid.UUID,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin"])),
):
    del current_user
    plant_values = accepted_persisted_plant_ids(plant_id)
    model = _get_box_or_404(db, plant_values, box_id)
    model.active = False
    db.commit()
    return {"message": "Packaging box deactivated successfully"}


@router.get("/plastic-sheets", response_model=List[PlasticSheetResponse])
def get_plastic_sheets(
    include_inactive: bool = Query(False, description="Include disabled plastic SKUs for master maintenance"),
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
):
    query = db.query(models.PackagingPlasticSheet)
    if not include_inactive:
        query = query.filter(models.PackagingPlasticSheet.active == True)
    query = apply_plant_scope(query, models.PackagingPlasticSheet.plant_id, plant_scope)
    return query.order_by(models.PackagingPlasticSheet.sku.asc()).all()


@router.post("/plastic-sheets", response_model=PlasticSheetResponse)
def create_plastic_sheet(
    payload: PlasticSheetCreate,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin"])),
):
    del current_user
    plant_values = accepted_persisted_plant_ids(plant_id)
    sku = _normalize_code(payload.sku, "sku")
    existing = db.query(models.PackagingPlasticSheet).filter(
        models.PackagingPlasticSheet.plant_id.in_(plant_values),
        models.PackagingPlasticSheet.sku == sku,
    ).first()
    if existing:
        raise HTTPException(status_code=409, detail="Plastic sheet SKU already exists in this plant")
    model = models.PackagingPlasticSheet(
        sku=sku,
        size_label=payload.size_label.strip(),
        weight_kg=payload.weight_kg,
        plant_id=plant_id,
    )
    db.add(model)
    db.commit()
    db.refresh(model)
    return model


@router.put("/plastic-sheets/{plastic_id}", response_model=PlasticSheetResponse)
def update_plastic_sheet(
    plastic_id: uuid.UUID,
    payload: PlasticSheetUpdate,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin"])),
):
    del current_user
    plant_values = accepted_persisted_plant_ids(plant_id)
    model = _get_plastic_or_404(db, plant_values, plastic_id)
    update_data = payload.model_dump(exclude_unset=True)
    if "sku" in update_data:
        sku = _normalize_code(update_data["sku"], "sku")
        duplicate = db.query(models.PackagingPlasticSheet).filter(
            models.PackagingPlasticSheet.id != plastic_id,
            models.PackagingPlasticSheet.plant_id.in_(plant_values),
            models.PackagingPlasticSheet.sku == sku,
        ).first()
        if duplicate:
            raise HTTPException(status_code=409, detail="Plastic sheet SKU already exists in this plant")
        model.sku = sku
    for key, value in update_data.items():
        if key == "sku":
            continue
        if key == "size_label" and value is not None:
            model.size_label = str(value).strip()
        else:
            setattr(model, key, value)
    db.commit()
    db.refresh(model)
    return model


@router.delete("/plastic-sheets/{plastic_id}")
def delete_plastic_sheet(
    plastic_id: uuid.UUID,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin"])),
):
    del current_user
    plant_values = accepted_persisted_plant_ids(plant_id)
    model = _get_plastic_or_404(db, plant_values, plastic_id)
    model.active = False
    db.commit()
    return {"message": "Plastic sheet deactivated successfully"}


@router.get("/fadda", response_model=List[FaddaResponse])
def get_fadda(
    include_inactive: bool = Query(False, description="Include disabled fadda SKUs for master maintenance"),
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
):
    query = db.query(models.PackagingFadda)
    if not include_inactive:
        query = query.filter(models.PackagingFadda.active == True)
    query = apply_plant_scope(query, models.PackagingFadda.plant_id, plant_scope)
    return query.order_by(models.PackagingFadda.sku.asc()).all()


@router.post("/fadda", response_model=FaddaResponse)
def create_fadda(
    payload: FaddaCreate,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin"])),
):
    del current_user
    plant_values = accepted_persisted_plant_ids(plant_id)
    sku = _normalize_code(payload.sku, "sku")
    existing = db.query(models.PackagingFadda).filter(
        models.PackagingFadda.plant_id.in_(plant_values),
        models.PackagingFadda.sku == sku,
    ).first()
    if existing:
        raise HTTPException(status_code=409, detail="Fadda SKU already exists in this plant")
    model = models.PackagingFadda(
        sku=sku,
        weight_kg=payload.weight_kg,
        plant_id=plant_id,
    )
    db.add(model)
    db.commit()
    db.refresh(model)
    return model


@router.put("/fadda/{fadda_id}", response_model=FaddaResponse)
def update_fadda(
    fadda_id: uuid.UUID,
    payload: FaddaUpdate,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin"])),
):
    del current_user
    plant_values = accepted_persisted_plant_ids(plant_id)
    model = _get_fadda_or_404(db, plant_values, fadda_id)
    update_data = payload.model_dump(exclude_unset=True)
    if "sku" in update_data:
        sku = _normalize_code(update_data["sku"], "sku")
        duplicate = db.query(models.PackagingFadda).filter(
            models.PackagingFadda.id != fadda_id,
            models.PackagingFadda.plant_id.in_(plant_values),
            models.PackagingFadda.sku == sku,
        ).first()
        if duplicate:
            raise HTTPException(status_code=409, detail="Fadda SKU already exists in this plant")
        model.sku = sku
    for key, value in update_data.items():
        if key != "sku":
            setattr(model, key, value)
    db.commit()
    db.refresh(model)
    return model


@router.delete("/fadda/{fadda_id}")
def delete_fadda(
    fadda_id: uuid.UUID,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin"])),
):
    del current_user
    plant_values = accepted_persisted_plant_ids(plant_id)
    model = _get_fadda_or_404(db, plant_values, fadda_id)
    model.active = False
    db.commit()
    return {"message": "Fadda deactivated successfully"}
