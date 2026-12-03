import logging
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session
from typing import Any, List, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator
from datetime import date, datetime
import uuid
from ..database import get_db
from ..models import InventoryQualityTemplate, ItemMaster, ItemType, StockTransaction, TrackingMode
from ..utils.audit_client import emit_audit_event
from ..utils.auth import get_current_plant, get_current_plant_scope, get_current_user, require_role
from ..quality_standards import materialize_item
from ..quality_profile_lifecycle import ProfileLifecycleError, apply_profile_approve, apply_profile_exemption, apply_profile_save, apply_tolerance_adjustment

_audit_logger = logging.getLogger(__name__)

router = APIRouter(prefix="/items", tags=["items"])

VALID_INWARD_UOMS = {"KG", "PCS", "L", "BOX", "PKT", "SET", "PAIR", "ROLL", "MTR", "DRUM", "CAN", "BAG"}


def _validate_material_unit(material_type, uom, density):
    if material_type in {"RAW_PAPER", "PARCHMENT"} and uom != "KG":
        raise HTTPException(422, "Paper and parchment stock must use KG")
    if uom == "L" and material_type == "ADHESIVE" and (density is None or float(density) <= 0):
        raise HTTPException(422, "Litre stock for adhesive requires a positive kg/litre density for BOM conversion")
    if uom == "L" and material_type not in {"ADHESIVE", "OTHER"}:
        raise HTTPException(422, "Litre stock is supported for adhesive and spares/consumables (OTHER) items only")


def _effective_qc_required(item_type: str, qc_required: Optional[bool]) -> bool:
    if qc_required is not None:
        return bool(qc_required)
    return str(item_type or "").strip().upper() not in {"TOOL", "OTHER"}


# Pydantic schemas
class ItemCreate(BaseModel):
    item_code: str
    name: str
    type: str  # RAW_PAPER, ADHESIVE, PARCHMENT, FINISHED_GOOD, PACKAGING, TOOL, OTHER
    tracking_mode: str | None = None  # REEL, BULK
    uom: str   # KG, PCS, L
    inward_uom: Optional[str] = None
    inward_to_base_factor: Optional[float] = Field(default=1.0, gt=0, allow_inf_nan=False)
    qc_required: Optional[bool] = None
    material_group: Optional[str] = Field(default=None, max_length=120)
    material_subgroup: Optional[str] = Field(default=None, max_length=120)
    density_kg_per_litre: Optional[float] = Field(default=None, gt=0, allow_inf_nan=False)
    unit_cost: float | None = None
    cost_source: str | None = None
    reorder_level: float | None = 0
    safety_stock: float | None = 0
    lead_time_days: float | None = 0

    @field_validator("inward_uom")
    @classmethod
    def validate_inward_uom(cls, value: Optional[str]):
        if value is None or not str(value).strip():
            return None
        normalized = str(value).strip().upper()
        if normalized not in VALID_INWARD_UOMS:
            raise ValueError(f"inward_uom must be one of {', '.join(sorted(VALID_INWARD_UOMS))}")
        return normalized

    @field_validator("unit_cost")
    @classmethod
    def validate_unit_cost(cls, value: float | None):
        if value is not None and value < 0:
            raise ValueError("unit_cost must be non-negative")
        return value

    @field_validator("reorder_level", "safety_stock", "lead_time_days")
    @classmethod
    def validate_policy_numbers(cls, value: float | None):
        if value is not None and value < 0:
            raise ValueError("inventory policy values must be non-negative")
        return value

    @field_validator("cost_source")
    @classmethod
    def validate_cost_source(cls, value: str | None):
        if value is None:
            return value
        normalized = value.strip().upper()
        if normalized not in {"MANUAL", "SUPPLIER", "AVG_BATCH"}:
            raise ValueError("cost_source must be MANUAL, SUPPLIER, or AVG_BATCH")
        return normalized

    @field_validator("type")
    @classmethod
    def validate_type(cls, value: str):
        normalized = value.strip().upper()
        if normalized not in {item.value for item in ItemType}:
            raise ValueError("type must be RAW_PAPER, ADHESIVE, PARCHMENT, FINISHED_GOOD, PACKAGING, TOOL, or OTHER")
        return normalized

    @field_validator("tracking_mode")
    @classmethod
    def validate_tracking_mode(cls, value: str | None):
        if value is None:
            return value
        normalized = value.strip().upper()
        if normalized not in {mode.value for mode in TrackingMode}:
            raise ValueError("tracking_mode must be REEL or BULK")
        return normalized

    @field_validator("uom")
    @classmethod
    def validate_uom(cls, value: str):
        normalized = value.strip().upper()
        if normalized not in {"KG", "PCS", "L"}:
            raise ValueError("uom must be KG, L or PCS")
        return normalized

class ItemResponse(BaseModel):
    id: uuid.UUID
    item_code: str
    name: str
    type: str
    tracking_mode: str
    uom: str
    inward_uom: Optional[str] = None
    inward_to_base_factor: Optional[float] = 1.0
    qc_required: Optional[bool] = None
    density_kg_per_litre: Optional[float] = Field(default=None, gt=0, allow_inf_nan=False)
    unit_cost: float | None = None
    cost_source: str | None = None
    reorder_level: float | None = 0
    safety_stock: float | None = 0
    lead_time_days: float | None = 0
    spec_id: uuid.UUID | None = None
    quality_profile: dict | None = None
    material_group: str | None = None
    material_subgroup: str | None = None
    qc_nominals: dict | None = None
    plant_id: str
    active: str
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)

    @field_validator("plant_id", mode="before")
    @classmethod
    def serialize_plant_identity(cls, value):
        return str(value)


class ItemUpdate(BaseModel):
    name: Optional[str] = None
    type: Optional[str] = None
    tracking_mode: Optional[str] = None
    uom: Optional[str] = None
    inward_uom: Optional[str] = None
    inward_to_base_factor: Optional[float] = Field(default=None, gt=0, allow_inf_nan=False)
    qc_required: Optional[bool] = None
    material_group: Optional[str] = Field(default=None, max_length=120)
    material_subgroup: Optional[str] = Field(default=None, max_length=120)
    density_kg_per_litre: Optional[float] = Field(default=None, gt=0, allow_inf_nan=False)
    unit_cost: Optional[float] = None
    cost_source: Optional[str] = None
    reorder_level: Optional[float] = None
    safety_stock: Optional[float] = None
    lead_time_days: Optional[float] = None
    active: Optional[str] = None

    @field_validator("inward_uom")
    @classmethod
    def validate_update_inward_uom(cls, value: Optional[str]):
        if value is None or not str(value).strip():
            return None
        normalized = str(value).strip().upper()
        if normalized not in VALID_INWARD_UOMS:
            raise ValueError(f"inward_uom must be one of {', '.join(sorted(VALID_INWARD_UOMS))}")
        return normalized

    @field_validator("unit_cost", "reorder_level", "safety_stock", "lead_time_days")
    @classmethod
    def validate_non_negative(cls, value: float | None):
        if value is not None and value < 0:
            raise ValueError("numeric policy values must be non-negative")
        return value

    @field_validator("cost_source")
    @classmethod
    def validate_cost_source(cls, value: str | None):
        if value is None:
            return value
        normalized = value.strip().upper()
        if normalized not in {"MANUAL", "SUPPLIER", "AVG_BATCH"}:
            raise ValueError("cost_source must be MANUAL, SUPPLIER, or AVG_BATCH")
        return normalized

    @field_validator("type")
    @classmethod
    def validate_type(cls, value: str | None):
        if value is None:
            return value
        normalized = value.strip().upper()
        if normalized not in {item.value for item in ItemType}:
            raise ValueError("type must be RAW_PAPER, ADHESIVE, PARCHMENT, FINISHED_GOOD, PACKAGING, TOOL, or OTHER")
        return normalized

    @field_validator("tracking_mode")
    @classmethod
    def validate_tracking_mode(cls, value: str | None):
        if value is None:
            return value
        normalized = value.strip().upper()
        if normalized not in {mode.value for mode in TrackingMode}:
            raise ValueError("tracking_mode must be REEL or BULK")
        return normalized

    @field_validator("uom")
    @classmethod
    def validate_uom(cls, value: str | None):
        if value is None:
            return value
        normalized = value.strip().upper()
        if normalized not in {"KG", "PCS", "L"}:
            raise ValueError("uom must be KG, L or PCS")
        return normalized

    @field_validator("active")
    @classmethod
    def validate_active(cls, value: str | None):
        if value is None:
            return value
        normalized = value.strip().lower()
        if normalized not in {"true", "false"}:
            raise ValueError("active must be true or false")
        return normalized

@router.get("/", response_model=List[ItemResponse])
def get_items(
    type: str = None,
    tracking_mode: str = None,
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(get_current_user)
):
    """List all active items"""
    query = db.query(ItemMaster).filter(ItemMaster.active == "true")
    if plant_scope.get("scope_all"):
        allowed_plants = plant_scope.get("allowed_plants") or []
        if allowed_plants:
            query = query.filter(ItemMaster.plant_id.in_(allowed_plants))
    else:
        query = query.filter(ItemMaster.plant_id == plant_scope["selected_plant_id"])
    
    if type:
        query = query.filter(ItemMaster.type == type.strip().upper())
    if tracking_mode:
        query = query.filter(ItemMaster.tracking_mode == tracking_mode.strip().upper())
    
    return query.all()

@router.post("/", response_model=ItemResponse)
def create_item(
    item: ItemCreate,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin"]))
):
    """Create new item (Admin only)"""
    # Check if item_code already exists in this plant
    existing = db.query(ItemMaster).filter(
        ItemMaster.item_code == item.item_code,
        ItemMaster.plant_id == plant_id
    ).first()
    if existing:
        raise HTTPException(status_code=400, detail=f"Item code '{item.item_code}' already exists in this plant")
    
    payload = item.model_dump()
    item_type = payload["type"]
    tracking_mode = payload.get("tracking_mode") or (
        TrackingMode.REEL.value if item_type == ItemType.RAW_PAPER.value else TrackingMode.BULK.value
    )
    if item_type not in {ItemType.RAW_PAPER.value, ItemType.PARCHMENT.value} and tracking_mode == TrackingMode.REEL.value:
        raise HTTPException(status_code=400, detail="Only paper items can use physical reel/coil tracking")

    _validate_material_unit(item_type, payload["uom"], payload.get("density_kg_per_litre"))
    resolved_inward_uom = payload.get("inward_uom") or payload["uom"]
    resolved_factor = float(payload.get("inward_to_base_factor") or 1.0)
    if resolved_inward_uom == payload["uom"]:
        resolved_factor = 1.0
    resolved_qc_req = _effective_qc_required(item_type, payload.get("qc_required"))
    db_item = ItemMaster(
        item_code=payload["item_code"],
        name=payload["name"],
        type=item_type,
        tracking_mode=tracking_mode,
        uom=payload["uom"],
        inward_uom=resolved_inward_uom,
        inward_to_base_factor=resolved_factor,
        qc_required=resolved_qc_req,
        material_group=(payload.get("material_group") or "").strip() or None,
        material_subgroup=(payload.get("material_subgroup") or "").strip() or None,
        density_kg_per_litre=payload.get("density_kg_per_litre"),
        unit_cost=payload.get("unit_cost"),
        cost_source=payload.get("cost_source"),
        reorder_level=payload.get("reorder_level") or 0,
        safety_stock=payload.get("safety_stock") or 0,
        lead_time_days=payload.get("lead_time_days") or 0,
        plant_id=plant_id,
    )
    db.add(db_item)
    db.flush()
    # The incoming QC profile comes from QC's parameter list + Masters bands for this type.
    materialize_item(db, db_item, actor=current_user.get("sub") or "standards", reason="Material created")
    db.commit()
    db.refresh(db_item)
    try:
        emit_audit_event(
            token=current_user.get("token", ""),
            event_type="item_created",
            entity_type="item",
            entity_id=str(db_item.id),
            plant_id=str(plant_id),
            actor_role=str((current_user.get("roles") or ["?"])[0]),
            actor_email=current_user.get("sub"),
            summary=f"Item {db_item.item_code} ({db_item.name}) created",
            payload={
                "item_code": db_item.item_code,
                "name": db_item.name,
                "type": item_type,
                "tracking_mode": tracking_mode,
                "uom": payload["uom"],
                "unit_cost": payload.get("unit_cost"),
                "cost_source": payload.get("cost_source"),
            },
        )
    except Exception as exc:
        _audit_logger.warning("audit emit failed for item_created %s: %s", db_item.id, exc)
    return db_item


@router.put("/{item_id}", response_model=ItemResponse)
def update_item(
    item_id: uuid.UUID,
    item: ItemUpdate,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin", "Store"])),
):
    """Update item costing and inventory policy controls."""
    db_item = db.query(ItemMaster).filter(
        ItemMaster.id == item_id,
        ItemMaster.plant_id == plant_id,
    ).first()
    if not db_item:
        raise HTTPException(status_code=404, detail="Item not found")

    payload = item.model_dump(exclude_unset=True)
    next_type = payload.get("type", db_item.type.value if hasattr(db_item.type, "value") else db_item.type)
    next_tracking = payload.get(
        "tracking_mode",
        db_item.tracking_mode.value if hasattr(db_item.tracking_mode, "value") else db_item.tracking_mode,
    )
    if next_type not in {ItemType.RAW_PAPER.value, ItemType.PARCHMENT.value} and next_tracking == TrackingMode.REEL.value:
        raise HTTPException(status_code=400, detail="Only paper or parchment items can use physical reel/coil tracking")

    next_uom = payload.get("uom", str(getattr(db_item.uom, "value", db_item.uom)))
    _validate_material_unit(next_type, next_uom, payload.get("density_kg_per_litre", db_item.density_kg_per_litre))
    # Existing quantities have the original unit; never reinterpret historical stock.
    if next_uom != str(getattr(db_item.uom, "value", db_item.uom)):
        raise HTTPException(409, "Create a new material code to change its base unit; existing stock and BOM history retain their unit")
    if "density_kg_per_litre" in payload and payload["density_kg_per_litre"] != (float(db_item.density_kg_per_litre) if db_item.density_kg_per_litre is not None else None):
        raise HTTPException(409, "Create a new material code to change density; historical BOM and stock conversions retain their basis")
    changed_fields: list[str] = []
    for field in (
        "name",
        "type",
        "tracking_mode",
        "uom",
        "inward_uom",
        "inward_to_base_factor",
        "qc_required",
        "material_group",
        "material_subgroup",
        "density_kg_per_litre",
        "unit_cost",
        "cost_source",
        "reorder_level",
        "safety_stock",
        "lead_time_days",
        "active",
    ):
        if field in payload:
            setattr(db_item, field, payload[field])
            changed_fields.append(field)
    if (db_item.inward_uom or next_uom) == next_uom:
        db_item.inward_to_base_factor = 1.0
    if "type" in changed_fields or "qc_required" in changed_fields or "material_group" in changed_fields:
        db.flush()
        materialize_item(db, db_item, actor=current_user.get("sub") or "standards", reason="Material settings updated")

    db.commit()
    db.refresh(db_item)
    try:
        emit_audit_event(
            token=current_user.get("token", ""),
            event_type="item_updated",
            entity_type="item",
            entity_id=str(db_item.id),
            plant_id=str(plant_id),
            actor_role=str((current_user.get("roles") or ["?"])[0]),
            actor_email=current_user.get("sub"),
            summary=f"Item {db_item.item_code} updated ({', '.join(changed_fields) or 'no change'})",
            payload={
                "item_code": db_item.item_code,
                "changed_fields": changed_fields,
                "updates": {key: payload[key] for key in changed_fields},
            },
        )
    except Exception as exc:
        _audit_logger.warning("audit emit failed for item_updated %s: %s", db_item.id, exc)
    return db_item

MASTER_ITEM_TYPES = {"RAW_PAPER", "ADHESIVE", "PARCHMENT", "PACKAGING", "TOOL", "OTHER"}
MASTER_SYNC_ROLES = ["Admin", "Owner", "PlantManager", "Purchase", "Store", "GRN", "Planner", "RMIssue"]


class MasterItemLine(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_code: str = Field(min_length=1, max_length=50)
    name: str = Field(min_length=1, max_length=200)
    type: str
    uom: str = "KG"
    inward_uom: Optional[str] = None
    inward_to_base_factor: Optional[float] = Field(default=1.0, gt=0)
    qc_required: Optional[bool] = None
    # The master's own values for inward QC (paper GSM, BF, thickness...) and its group (variety).
    nominals: Optional[dict[str, Optional[Any]]] = None
    group: Optional[str] = Field(default=None, max_length=120)

    @field_validator("type")
    @classmethod
    def _type(cls, value: str) -> str:
        normalized = value.strip().upper()
        if normalized not in MASTER_ITEM_TYPES:
            raise ValueError("Masters create paper, adhesive, parchment, packaging, tool or other materials only")
        return normalized

    @field_validator("uom")
    @classmethod
    def _uom(cls, value: str) -> str:
        normalized = value.strip().upper()
        if normalized not in {"KG", "PCS", "L"}:
            raise ValueError("uom must be KG, L or PCS")
        return normalized


AUTHORITATIVE_MASTER_TYPES = {"RAW_PAPER", "ADHESIVE", "PARCHMENT", "PACKAGING"}


class InactiveMasterLine(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_code: str = Field(min_length=1, max_length=50)
    type: str

    @field_validator("type")
    @classmethod
    def _type(cls, value: str) -> str:
        normalized = value.strip().upper()
        if normalized not in MASTER_ITEM_TYPES:
            raise ValueError("Invalid material type")
        return normalized


class MasterItemSync(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lines: list[MasterItemLine] = Field(default_factory=list, max_length=3000)
    inactive_lines: list[InactiveMasterLine] = Field(default_factory=list, max_length=3000)
    authoritative_types: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("authoritative_types")
    @classmethod
    def _auth_types(cls, values: list[str]) -> list[str]:
        out: list[str] = []
        for value in values or []:
            normalized = str(value or "").strip().upper()
            if normalized in AUTHORITATIVE_MASTER_TYPES and normalized not in out:
                out.append(normalized)
        return out


@router.post("/sync-from-masters")
def sync_items_from_masters(
    payload: MasterItemSync,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(MASTER_SYNC_ROLES)),
):
    """Keep inventorydb.item_master strictly in step with active/disabled masterdb records.

    - Active masters: create missing stock items, reactivate previously disabled items, refresh name/nominals.
    - Disabled masters (inactive_lines) and absent records in authoritative_types (RAW_PAPER, ADHESIVE,
      PARCHMENT, PACKAGING): soft-deactivate (active = 'false') so disabled duplicates never leak into
      Opening Stock, PO, GRN, Issue, QC tolerances or Excel templates, while preserving historical records.
    """
    # Pages and master saves may call this at the same moment: one sync per plant at a time.
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": f"item-master-sync:{plant_id}"})
    existing = {
        str(row.item_code or "").strip().upper(): row
        for row in db.query(ItemMaster).filter(ItemMaster.plant_id == plant_id).all()
    }
    created: list[str] = []
    deactivated: list[str] = []
    reactivated: list[str] = []
    conflicts: list[dict[str, str]] = []
    seen: set[str] = set()
    refreshed = 0
    for line in payload.lines:
        code = line.item_code.strip()
        key = code.upper()
        if not key or key in seen:
            continue
        seen.add(key)
        current = existing.get(key)
        if current is not None:
            current_type = current.type.value if hasattr(current.type, "value") else str(current.type)
            if current_type != line.type:
                conflicts.append({"item_code": code, "existing_type": current_type, "master_type": line.type})
                continue
            was_inactive = str(current.active).lower() == "false"
            if was_inactive:
                current.active = "true"
                reactivated.append(current.item_code)
            next_name = line.name.strip()
            name_changed = bool(next_name and next_name != (current.name or "").strip())
            if name_changed:
                current.name = next_name
            # The master stays the source of its own QC values: keys it supplies follow it; values
            # typed in Masters for checks the master has no field for are kept. A group set in
            # Masters is never replaced.
            nominals = dict(current.qc_nominals or {}) if isinstance(current.qc_nominals, dict) else {}
            incoming_nominals = {
                k: (float(v) if isinstance(v, (int, float)) else v)
                for k, v in (line.nominals or {}).items()
                if v is not None and (not isinstance(v, (int, float)) or float(v) > 0)
            }
            merged = {**nominals, **incoming_nominals}
            group_changed = bool(line.group and not (current.material_group or "").strip())
            # Migrate legacy REEL parchment to BULK and legacy PCS Fadda to KG when safe (no conflicting stock).
            mode_migrated = False
            if current_type == "PARCHMENT" and str(getattr(current.tracking_mode, "value", current.tracking_mode)) == TrackingMode.REEL.value:
                current.tracking_mode = TrackingMode.BULK
                mode_migrated = True
            uom_migrated = False
            current_uom = str(getattr(current.uom, "value", current.uom)).upper()
            if current_type == "PACKAGING" and line.uom and line.uom.upper() != current_uom:
                has_tx = db.query(StockTransaction.id).filter(StockTransaction.item_id == current.id).first() is not None
                if not has_tx:
                    current.uom = line.uom.upper()
                    uom_migrated = True
            if merged != nominals or group_changed or mode_migrated or uom_migrated or was_inactive or name_changed:
                current.qc_nominals = merged or None
                if group_changed:
                    current.material_group = line.group.strip()
                db.flush()
                materialize_item(db, current, actor=current_user.get("sub") or "masters", reason="Master values updated")
                refreshed += 1
            continue
        uom = "KG" if line.type in {"RAW_PAPER", "PARCHMENT"} else line.uom
        inward_u = (line.inward_uom or uom).strip().upper()
        inward_f = float(line.inward_to_base_factor or 1.0) if inward_u != uom else 1.0
        qc_req = _effective_qc_required(line.type, line.qc_required)
        clean_nominals = {
            k: (float(v) if isinstance(v, (int, float)) else v)
            for k, v in (line.nominals or {}).items()
            if v is not None and (not isinstance(v, (int, float)) or float(v) > 0)
        } or None
        item = ItemMaster(
            item_code=code,
            name=line.name.strip(),
            type=line.type,
            tracking_mode=TrackingMode.REEL.value if line.type == "RAW_PAPER" else TrackingMode.BULK.value,
            uom=uom,
            inward_uom=inward_u,
            inward_to_base_factor=inward_f,
            qc_required=qc_req,
            plant_id=plant_id,
            qc_nominals=clean_nominals,
            material_group=(line.group or "").strip() or None,
        )
        db.add(item)
        db.flush()
        materialize_item(db, item, actor=current_user.get("sub") or "masters", reason="Created from master")
        existing[key] = item
        created.append(code)

    # Soft-deactivate any explicitly disabled master whose code is not backed by an active twin.
    for inactive in payload.inactive_lines:
        key = inactive.item_code.strip().upper()
        if not key or key in seen:
            continue
        current = existing.get(key)
        if current is None:
            continue
        current_type = current.type.value if hasattr(current.type, "value") else str(current.type)
        if current_type == inactive.type and str(current.active).lower() != "false":
            current.active = "false"
            deactivated.append(current.item_code)

    # For authoritative master-owned types (papers, adhesives, parchments, packaging), any stock item
    # not present among active masters (e.g. disabled earlier, renamed code, legacy vendor-less parchment)
    # is soft-deactivated so it can never leak into selection lists.
    auth_types = set(payload.authoritative_types or [])
    if auth_types:
        for key, current in existing.items():
            if key in seen:
                continue
            current_type = current.type.value if hasattr(current.type, "value") else str(current.type)
            if current_type in auth_types and str(current.active).lower() != "false":
                current.active = "false"
                deactivated.append(current.item_code)

    db.commit()
    return {
        "created": created,
        "refreshed": refreshed,
        "deactivated": deactivated,
        "reactivated": reactivated,
        "conflicts": conflicts,
        "checked": len(seen),
    }


class FinishedGoodForSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_code: str = Field(min_length=1, max_length=50)
    name: str = Field(min_length=1, max_length=200)


@router.post("/finished-good-for-spec", response_model=ItemResponse)
def finished_good_for_spec(
    payload: FinishedGoodForSpec,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin", "Owner", "PlantManager", "Production", "ProductionEffects", "Planner"])),
):
    """The finished-good item a job card posts into: the plant's FG item with the order line's
    product code, created on first use (client rule 2026-10-18: closing Process creates the FG)."""
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": f"item-master-sync:{plant_id}"})
    code = payload.item_code.strip()
    rows = db.query(ItemMaster).filter(ItemMaster.plant_id == plant_id).all()
    by_code = {str(row.item_code or "").strip().upper(): row for row in rows}
    found = by_code.get(code.upper())
    if found is not None and (found.type.value if hasattr(found.type, "value") else str(found.type)) == ItemType.FINISHED_GOOD.value:
        if str(found.active) == "false":
            found.active = "true"
            db.commit()
            db.refresh(found)
        return found
    if found is not None:
        # The product code is taken by a raw material; keep the FG apart with an FG- prefix.
        code = f"FG-{code}"[:50]
        found = by_code.get(code.upper())
        if found is not None and (found.type.value if hasattr(found.type, "value") else str(found.type)) == ItemType.FINISHED_GOOD.value:
            return found
        suffix = 2
        while code.upper() in by_code:
            code = f"FG-{payload.item_code.strip()}"[:46] + f"-{suffix}"
            suffix += 1
    item = ItemMaster(
        item_code=code,
        name=payload.name.strip(),
        type=ItemType.FINISHED_GOOD.value,
        tracking_mode=TrackingMode.BULK.value,
        uom="PCS",
        plant_id=plant_id,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


@router.get("/{item_id}", response_model=ItemResponse)
def get_item(
    item_id: uuid.UUID,
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(get_current_user)
):
    """Get item details"""
    query = db.query(ItemMaster).filter(ItemMaster.id == item_id)
    if plant_scope.get("scope_all"):
        allowed_plants = plant_scope.get("allowed_plants") or []
        if allowed_plants:
            query = query.filter(ItemMaster.plant_id.in_(allowed_plants))
    else:
        query = query.filter(ItemMaster.plant_id == plant_scope["selected_plant_id"])
    item = query.first()
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")
    return item


class ItemQualityProfileUpdate(BaseModel):
    quality_profile: dict
    setup_status: Optional[str] = None


class ItemQualityProfileApprove(BaseModel):
    expected_revision: int
    exemption: bool = False
    effective_from: Optional[date] = None
    effective_to: Optional[date] = None
    scope_plant_id: Optional[str] = None


class ToleranceAdjustment(BaseModel):
    code: str = Field(..., min_length=1, max_length=80)
    min: Optional[float] = None
    max: Optional[float] = None


class ItemQualityToleranceAdjust(BaseModel):
    expected_revision: int
    adjustments: List[ToleranceAdjustment] = Field(default_factory=list)
    note: Optional[str] = Field(default=None, max_length=500)


class ItemQualityProfileCopyTemplate(BaseModel):
    material_type: Optional[str] = None


def _actor_roles(current_user: dict) -> list[str]:
    raw = current_user.get("roles") or current_user.get("role") or []
    if isinstance(raw, str):
        return [raw]
    return [str(item) for item in raw]


def _profile_history(before, after, action, actor, **extra):
    before = before if isinstance(before, dict) else {}
    return {**after, "history": [*(before.get("history") or []), {
        "action": action, "actor": actor, "at": datetime.utcnow().isoformat() + "Z",
        "revision": after.get("revision"), "status": after.get("status"),
        "before_parameters": before.get("parameters") or [], "parameters": after.get("parameters") or [],
        **extra,
    }]}


def _last_saved_by(profile: Any) -> Optional[str]:
    """Who saved the current revision (maker), from the profile's own edit history."""
    if not isinstance(profile, dict):
        return None
    revision = profile.get("revision")
    for entry in reversed(profile.get("history") or []):
        if isinstance(entry, dict) and entry.get("action") in {"SAVED", "TEMPLATE_COPIED"} and entry.get("revision") == revision:
            return str(entry.get("actor") or "") or None
    return None


@router.put("/{item_id}/quality-profile", response_model=ItemResponse)
def upsert_item_quality_profile(
    item_id: uuid.UUID,
    payload: ItemQualityProfileUpdate,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin", "Owner", "QC", "InwardQC"])),
):
    db_item = db.query(ItemMaster).filter(ItemMaster.id == item_id, ItemMaster.plant_id == plant_id).with_for_update().populate_existing().first()
    if not db_item:
        raise HTTPException(status_code=404, detail="Item not found")
    incoming = dict(payload.quality_profile or {})
    parameters = incoming.get("parameters")
    if parameters is not None and not isinstance(parameters, list):
        raise HTTPException(status_code=400, detail="quality_profile.parameters must be a list")
    previous_profile = dict(db_item.quality_profile or {})
    try:
        db_item.quality_profile = apply_profile_save(
            db_item.quality_profile if isinstance(db_item.quality_profile, dict) else None,
            incoming,
            requested_status=payload.setup_status,
            actor_roles=_actor_roles(current_user),
        )
    except ProfileLifecycleError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.as_dict()) from exc
    db_item.quality_profile = _profile_history(previous_profile, db_item.quality_profile, "SAVED", current_user.get("sub"))
    db.commit()
    db.refresh(db_item)
    return db_item


@router.put("/{item_id}/quality-profile/tolerances", response_model=ItemResponse)
def adjust_item_quality_tolerances(
    item_id: uuid.UUID,
    payload: ItemQualityToleranceAdjust,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin", "Owner", "QC", "InwardQC"])),
):
    """Masters screen: re-band QC's existing parameters (min/max only); needs Owner/Admin approval."""
    db_item = db.query(ItemMaster).filter(ItemMaster.id == item_id, ItemMaster.plant_id == plant_id).with_for_update().populate_existing().first()
    if not db_item:
        raise HTTPException(status_code=404, detail="Item not found")
    previous_profile = dict(db_item.quality_profile or {})
    try:
        db_item.quality_profile = apply_tolerance_adjustment(
            previous_profile,
            [row.model_dump() for row in payload.adjustments],
            expected_revision=payload.expected_revision,
            note=payload.note,
        )
    except ProfileLifecycleError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.as_dict()) from exc
    # Recorded as SAVED so maker-checker applies: the adjuster cannot approve their own change.
    db_item.quality_profile = _profile_history(
        previous_profile, db_item.quality_profile, "SAVED", current_user.get("sub"),
        source="MASTERS_TOLERANCE_ADJUSTMENT", note=payload.note,
    )
    db.commit()
    db.refresh(db_item)
    emit_audit_event(
        token=current_user.get("token", ""),
        event_type="item_quality_tolerance_adjusted",
        entity_type="item",
        entity_id=str(db_item.id),
        plant_id=str(plant_id),
        actor_role=str((current_user.get("roles") or ["?"])[0]),
        actor_email=current_user.get("sub"),
        summary=f"{db_item.item_code} inward QC tolerances adjusted from Masters (rev {db_item.quality_profile.get('revision')}, awaiting approval)",
        payload={"adjustments": [row.model_dump() for row in payload.adjustments], "note": payload.note},
    )
    return db_item


@router.post("/{item_id}/quality-profile/approve", response_model=ItemResponse)
def approve_item_quality_profile(
    item_id: uuid.UUID,
    payload: ItemQualityProfileApprove,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin", "Owner"])),
):
    db_item = db.query(ItemMaster).filter(ItemMaster.id == item_id, ItemMaster.plant_id == plant_id).with_for_update().populate_existing().first()
    if not db_item:
        raise HTTPException(status_code=404, detail="Item not found")
    previous_profile = dict(db_item.quality_profile or {})
    maker = _last_saved_by(previous_profile)
    if maker and maker == str(current_user.get("sub") or ""):
        raise HTTPException(
            status_code=409,
            detail={
                "code": "SELF_APPROVAL",
                "message": "You saved this revision, so another Owner/Admin must approve it (maker-checker).",
            },
        )
    try:
        if payload.exemption:
            db_item.quality_profile = apply_profile_exemption(
                db_item.quality_profile if isinstance(db_item.quality_profile, dict) else None,
                expected_revision=payload.expected_revision,
                actor=str(current_user.get("sub") or "unknown"),
                actor_roles=_actor_roles(current_user),
                plant_id=payload.scope_plant_id or plant_id,
                item_id=str(db_item.id),
                effective_from=payload.effective_from,
                effective_to=payload.effective_to,
            )
        else:
            db_item.quality_profile = apply_profile_approve(
                db_item.quality_profile if isinstance(db_item.quality_profile, dict) else None,
                expected_revision=payload.expected_revision,
                actor=str(current_user.get("sub") or "unknown"),
                actor_roles=_actor_roles(current_user),
            )
    except ProfileLifecycleError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.as_dict()) from exc
    db_item.quality_profile = _profile_history(previous_profile, db_item.quality_profile, "APPROVED", current_user.get("sub"))
    db.commit()
    db.refresh(db_item)
    return db_item


_TEMPLATE_UNITS = {"gsm": "g/m²", "moisture_pct": "%", "solid_content": "%", "temperature": "°C", "caliper_mm": "mm", "width_mm": "mm"}


def _template_unit(key: str, label: str) -> str:
    """Unit for a copied template row: known keys, else the '(unit)' in its label, else unitless."""
    if key in _TEMPLATE_UNITS:
        return _TEMPLATE_UNITS[key]
    text = str(label or "")
    if "(" in text and text.rstrip().endswith(")"):
        return text[text.rfind("(") + 1 : -1].strip()
    return ""


@router.post("/{item_id}/quality-profile/copy-template", response_model=ItemResponse)
def copy_item_quality_template(
    item_id: uuid.UUID,
    payload: ItemQualityProfileCopyTemplate,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin", "Owner", "QC", "InwardQC"])),
):
    db_item = db.query(ItemMaster).filter(ItemMaster.id == item_id, ItemMaster.plant_id == plant_id).with_for_update().populate_existing().first()
    if not db_item:
        raise HTTPException(status_code=404, detail="Item not found")
    material = str(
        payload.material_type
        or (db_item.type.value if hasattr(db_item.type, "value") else db_item.type)
    ).strip().upper()
    if material == "PACKING":
        material = "PACKAGING"
    rows = (
        db.query(InventoryQualityTemplate)
        .filter(
            InventoryQualityTemplate.material_type == material,
            InventoryQualityTemplate.plant_id.in_(["GLOBAL", plant_id]),
            InventoryQualityTemplate.active == "true",
        )
        .order_by(InventoryQualityTemplate.sort_order.asc(), InventoryQualityTemplate.label.asc())
        .all()
    )
    by_key: dict[str, InventoryQualityTemplate] = {}
    for row in rows:
        by_key[row.parameter_key] = row
    ordered = sorted(by_key.values(), key=lambda row: (float(row.sort_order or 0), row.label))
    incoming = {
        "parameters": [
            {
                "code": row.parameter_key,
                "label": row.label,
                "input_type": row.input_type,
                "options": row.options or [],
                "required": bool(row.required) if not isinstance(row.required, str) else str(row.required).lower() == "true",
                "unit": _template_unit(row.parameter_key, row.label),
                "min": None,
                "max": None,
                "applicable": True,
            }
            for row in ordered
        ],
        "copied_from": {
            "source": "inventory_quality_templates",
            "material_type": material,
            "copied_at": datetime.utcnow().isoformat(),
            "template_keys": [row.parameter_key for row in ordered],
        },
        "inspection_required": True,
    }
    previous_profile = dict(db_item.quality_profile or {})
    try:
        db_item.quality_profile = apply_profile_save(
            db_item.quality_profile if isinstance(db_item.quality_profile, dict) else None,
            incoming,
            requested_status="draft",
            actor_roles=_actor_roles(current_user),
        )
    except ProfileLifecycleError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.as_dict()) from exc
    db_item.quality_profile = _profile_history(previous_profile, db_item.quality_profile, "TEMPLATE_COPIED", current_user.get("sub"))
    db.commit()
    db.refresh(db_item)
    return db_item


@router.delete("/{item_id}")
def delete_item(
    item_id: uuid.UUID,
    force: bool = False,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin", "Store", "Owner"])),
):
    """Soft-delete an item by setting active='false'.

    A hard delete is not permitted because StockTransaction + StockBatch rows
    foreign-key onto the item, and historical valuation must remain auditable.

    Refuses (HTTP 409) if the item still has positive stock-on-hand unless
    `force=true` is passed in the query string. The deactivation never deletes
    historical transactions or batches.
    """
    db_item = db.query(ItemMaster).filter(
        ItemMaster.id == item_id,
        ItemMaster.plant_id == plant_id,
    ).first()
    if not db_item:
        raise HTTPException(status_code=404, detail="Item not found")

    # Safety check: refuse if there is positive available balance unless force.
    if not force:
        from ..services import get_item_balance
        balance = float(get_item_balance(str(item_id), db) or 0.0)
        if balance > 0.001:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "ITEM_HAS_OPEN_BALANCE",
                    "message": (
                        f"Item still has {balance:.3f} units on hand. Issue or transfer the "
                        "balance first, or pass ?force=true to deactivate anyway "
                        "(the balance will remain visible on the inactive item)."
                    ),
                    "item_id": str(item_id),
                    "item_code": db_item.item_code,
                    "available_qty": balance,
                },
            )

    db_item.active = "false"
    db.commit()
    try:
        emit_audit_event(
            token=current_user.get("token", ""),
            event_type="item_deleted",
            entity_type="item",
            entity_id=str(db_item.id),
            plant_id=str(plant_id),
            actor_role=str((current_user.get("roles") or ["?"])[0]),
            actor_email=current_user.get("sub"),
            summary=f"Item {db_item.item_code} soft-deleted (force={bool(force)})",
            payload={
                "item_code": db_item.item_code,
                "force": bool(force),
                "soft_delete": True,
            },
        )
    except Exception as exc:
        _audit_logger.warning("audit emit failed for item_deleted %s: %s", db_item.id, exc)
    return {
        "id": str(db_item.id),
        "item_code": db_item.item_code,
        "active": db_item.active,
        "message": "Item soft-deleted. Historical transactions are preserved.",
    }
