"""Materials a vendor supplies (30 Nov 2026, plan section 3; decision 4).

    GET    /master/suppliers/{supplier_id}/materials              the vendor's linked materials
    POST   /master/suppliers/{supplier_id}/materials              link one or more (idempotent)
    PATCH  /master/suppliers/{supplier_id}/materials/{link_id}    the vendor's own name for it
    DELETE /master/suppliers/{supplier_id}/materials/{link_id}    unlink
    GET    /master/vendor-materials                               every link of the plant (optionally one vendor)
    POST   /master/vendor-materials/seed                          day-one links from purchase history (Owner/Admin)

Linking is open to the buying roles of decision 4: Owner, Admin, Store, Planner and the plant head. Reads follow
the vendor list (any signed-in user of the plant). Last rate / last received are not kept here: the BFF adds them
from the inventory GRN lines.
"""
from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session

from .. import models
from ..database import get_db
from ..models_vendor_material import LINK_SOURCES, VendorMaterialLink
from ..utils.auth import accepted_persisted_plant_ids, apply_plant_scope, get_current_plant, get_current_plant_scope, require_role

router = APIRouter(tags=["vendor-materials"])

# Decision 4 (30 Nov 2026): "Show all" and the link prompt are for Owner, Admin, Store, Planner and Plant head.
LINK_ROLES = ["Owner", "Admin", "Store", "Planner", "PlantManager"]
MATERIAL_TYPES = ("RAW_PAPER", "PARCHMENT", "ADHESIVE", "PACKAGING", "CONSUMABLE", "SPARE", "OTHER", "WIP", "FINISHED_GOOD")
MAX_ITEMS = 500


def _clean(value: Optional[str], limit: int) -> Optional[str]:
    text = " ".join(str(value or "").split())
    return text[:limit] or None


class MaterialIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    item_code: str = Field(min_length=1, max_length=50)
    item_id: Optional[str] = Field(default=None, max_length=64)
    item_name: Optional[str] = Field(default=None, max_length=200)
    material_type: Optional[str] = Field(default=None, max_length=30)
    vendor_item_name: Optional[str] = Field(default=None, max_length=200)

    @field_validator("item_code")
    @classmethod
    def _code(cls, value: str) -> str:
        cleaned = str(value or "").strip()
        if not cleaned:
            raise ValueError("Material code is required")
        return cleaned

    @field_validator("material_type")
    @classmethod
    def _type(cls, value: Optional[str]) -> Optional[str]:
        cleaned = str(value or "").strip().upper() or None
        return cleaned if cleaned in MATERIAL_TYPES else ("OTHER" if cleaned else None)


class LinkRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    items: List[MaterialIn] = Field(min_length=1, max_length=MAX_ITEMS)
    # HAND (Masters › Vendors) or PROMPT ("Link and use" on a PO / open PO / manual GRN).
    source: str = Field(default="HAND")

    @field_validator("source")
    @classmethod
    def _source(cls, value: str) -> str:
        cleaned = str(value or "HAND").strip().upper()
        return cleaned if cleaned in ("HAND", "PROMPT") else "HAND"


class LinkUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vendor_item_name: Optional[str] = Field(default=None, max_length=200)


class SeedRow(BaseModel):
    model_config = ConfigDict(extra="ignore")

    supplier_id: uuid.UUID
    item_code: str = Field(min_length=1, max_length=50)
    item_id: Optional[str] = Field(default=None, max_length=64)
    item_name: Optional[str] = Field(default=None, max_length=200)
    material_type: Optional[str] = Field(default=None, max_length=30)


class SeedRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    rows: List[SeedRow] = Field(default_factory=list, max_length=20000)


def _actor(user: dict) -> str:
    return str((user or {}).get("sub") or (user or {}).get("email") or "system")


def _link_view(row: VendorMaterialLink) -> dict:
    return {
        "id": str(row.id), "plant_id": row.plant_id, "supplier_id": str(row.supplier_id), "item_code": row.item_code,
        "item_id": row.item_id, "item_name": row.item_name, "material_type": row.material_type,
        "vendor_item_name": row.vendor_item_name, "source": row.source, "added_by": row.added_by,
        "added_at": row.added_at.isoformat() if row.added_at else None,
        "updated_by": row.updated_by, "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def _supplier(db: Session, supplier_id: uuid.UUID, plant_id: str) -> models.Supplier:
    supplier = db.query(models.Supplier).filter(
        models.Supplier.id == supplier_id, models.Supplier.plant_id.in_(accepted_persisted_plant_ids(plant_id)),
    ).first()
    if not supplier:
        raise HTTPException(status_code=404, detail="Vendor not found in this plant")
    return supplier


def _audit(user: dict, *, event_type: str, supplier: models.Supplier, summary: str, payload: dict) -> None:
    """Readable audit line beside the transactional outbox row (best effort, never blocks the save)."""
    try:
        from ..utils.audit_client import emit_audit_event

        emit_audit_event(
            token=str((user or {}).get("token") or ""), event_type=event_type, entity_type="supplier",
            entity_id=str(supplier.id), plant_id=str(supplier.plant_id),
            actor_role=str(((user or {}).get("roles") or ["?"])[0]), actor_email=(user or {}).get("sub"),
            summary=summary, payload=payload,
        )
    except Exception:
        pass


def link_materials(db: Session, supplier: models.Supplier, items: list[dict], *, source: str, actor: str) -> tuple[list[VendorMaterialLink], int]:
    """Add the links that are missing (codes compared without case); an existing link keeps its source and date.
    A vendor's own name sent for an existing link updates it. Returns (new rows, how many already existed)."""
    existing = {row.item_code.upper(): row for row in db.query(VendorMaterialLink).filter(
        VendorMaterialLink.supplier_id == supplier.id, VendorMaterialLink.plant_id == supplier.plant_id).all()}
    created: list[VendorMaterialLink] = []
    already = 0
    now = datetime.utcnow()
    for item in items:
        code = str(item.get("item_code") or "").strip()
        if not code:
            continue
        key = code.upper()
        own_name = _clean(item.get("vendor_item_name"), 200)
        if key in existing:
            already += 1
            row = existing[key]
            if own_name and own_name != row.vendor_item_name:
                row.vendor_item_name, row.updated_by, row.updated_at = own_name, actor, now
            if not row.item_id and item.get("item_id"):
                row.item_id = str(item.get("item_id"))
            continue
        row = VendorMaterialLink(
            plant_id=supplier.plant_id, supplier_id=supplier.id, item_code=code,
            item_id=str(item.get("item_id")) if item.get("item_id") else None, item_name=_clean(item.get("item_name"), 200),
            material_type=item.get("material_type"), vendor_item_name=own_name,
            source=source if source in LINK_SOURCES else "HAND", added_by=actor, added_at=now,
        )
        db.add(row)
        existing[key] = row
        created.append(row)
    return created, already


@router.get("/master/suppliers/{supplier_id}/materials")
def list_vendor_materials(supplier_id: uuid.UUID, db: Session = Depends(get_db), plant_scope: dict = Depends(get_current_plant_scope)):
    query = db.query(VendorMaterialLink).filter(VendorMaterialLink.supplier_id == supplier_id)
    rows = apply_plant_scope(query, VendorMaterialLink.plant_id, plant_scope).order_by(VendorMaterialLink.item_code.asc()).all()
    return {"supplier_id": str(supplier_id), "items": [_link_view(row) for row in rows], "count": len(rows)}


@router.get("/master/vendor-materials")
def list_plant_vendor_materials(
    supplier_id: Optional[uuid.UUID] = Query(default=None),
    db: Session = Depends(get_db), plant_scope: dict = Depends(get_current_plant_scope),
):
    query = db.query(VendorMaterialLink)
    if supplier_id:
        query = query.filter(VendorMaterialLink.supplier_id == supplier_id)
    rows = apply_plant_scope(query, VendorMaterialLink.plant_id, plant_scope).order_by(VendorMaterialLink.supplier_id, VendorMaterialLink.item_code).all()
    return {"items": [_link_view(row) for row in rows], "count": len(rows)}


@router.post("/master/suppliers/{supplier_id}/materials")
def add_vendor_materials(
    supplier_id: uuid.UUID, payload: LinkRequest, db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant), current_user: dict = Depends(require_role(LINK_ROLES)),
):
    supplier = _supplier(db, supplier_id, plant_id)
    actor = _actor(current_user)
    created, already = link_materials(db, supplier, [item.model_dump() for item in payload.items], source=payload.source, actor=actor)
    db.commit()
    if created:
        codes = [row.item_code for row in created]
        summary = (f"{codes[0]} linked to {supplier.name}" if len(codes) == 1 else f"{len(codes)} materials linked to {supplier.name}")
        _audit(current_user, event_type="vendor_materials_linked", supplier=supplier, summary=summary,
               payload={"item_codes": codes, "source": payload.source})
    rows = db.query(VendorMaterialLink).filter(VendorMaterialLink.supplier_id == supplier.id).order_by(VendorMaterialLink.item_code).all()
    return {"supplier_id": str(supplier.id), "linked": [_link_view(row) for row in created], "already_linked": already,
            "items": [_link_view(row) for row in rows], "count": len(rows)}


@router.patch("/master/suppliers/{supplier_id}/materials/{link_id}")
def update_vendor_material(
    supplier_id: uuid.UUID, link_id: uuid.UUID, payload: LinkUpdate, db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant), current_user: dict = Depends(require_role(LINK_ROLES)),
):
    supplier = _supplier(db, supplier_id, plant_id)
    row = db.query(VendorMaterialLink).filter(VendorMaterialLink.id == link_id, VendorMaterialLink.supplier_id == supplier.id).first()
    if not row:
        raise HTTPException(status_code=404, detail="This material is not linked to the vendor")
    before = row.vendor_item_name
    row.vendor_item_name = _clean(payload.vendor_item_name, 200)
    row.updated_by, row.updated_at = _actor(current_user), datetime.utcnow()
    db.commit()
    _audit(current_user, event_type="vendor_material_renamed", supplier=supplier,
           summary=f"{supplier.name}'s name for {row.item_code}: {row.vendor_item_name or 'cleared'}",
           payload={"item_code": row.item_code, "before": before, "after": row.vendor_item_name})
    return _link_view(row)


@router.delete("/master/suppliers/{supplier_id}/materials/{link_id}")
def unlink_vendor_material(
    supplier_id: uuid.UUID, link_id: uuid.UUID, db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant), current_user: dict = Depends(require_role(LINK_ROLES)),
):
    supplier = _supplier(db, supplier_id, plant_id)
    row = db.query(VendorMaterialLink).filter(VendorMaterialLink.id == link_id, VendorMaterialLink.supplier_id == supplier.id).first()
    if not row:
        raise HTTPException(status_code=404, detail="This material is not linked to the vendor")
    code = row.item_code
    db.delete(row)
    db.commit()
    _audit(current_user, event_type="vendor_material_unlinked", supplier=supplier, summary=f"{code} unlinked from {supplier.name}",
           payload={"item_code": code})
    return {"id": str(link_id), "item_code": code, "unlinked": True}


@router.post("/master/vendor-materials/seed")
def seed_vendor_materials(
    payload: SeedRequest, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin"])),
):
    """Day-one links (plan section 3): every vendor to every material it appeared with on a PO, an open PO or a
    GRN. Idempotent: links that exist are kept as they are, so running it again adds 0. Returns the count per
    vendor for the release note. Rows for a vendor that is not in this plant are skipped and counted."""
    by_supplier: dict[uuid.UUID, list[dict]] = defaultdict(list)
    for row in payload.rows:
        by_supplier[row.supplier_id].append(row.model_dump())
    plant_values = accepted_persisted_plant_ids(plant_id)
    suppliers = {row.id: row for row in db.query(models.Supplier).filter(
        models.Supplier.id.in_(list(by_supplier)), models.Supplier.plant_id.in_(plant_values)).all()} if by_supplier else {}
    actor = _actor(current_user)
    results, skipped = [], 0
    for supplier_id, items in by_supplier.items():
        supplier = suppliers.get(supplier_id)
        if supplier is None:
            skipped += len(items)
            continue
        created, already = link_materials(db, supplier, items, source="HISTORY", actor=actor)
        db.flush()
        results.append({"supplier_id": str(supplier.id), "supplier_code": supplier.supplier_code, "supplier_name": supplier.name,
                        "linked_now": len(created), "already_linked": already, "codes_now": [row.item_code for row in created],
                        "total_linked": db.query(VendorMaterialLink).filter(VendorMaterialLink.supplier_id == supplier.id).count()})
    db.commit()
    for row in results:
        if row["linked_now"]:
            supplier = suppliers[uuid.UUID(row["supplier_id"])]
            _audit(current_user, event_type="vendor_materials_seeded", supplier=supplier,
                   summary=f"{row['linked_now']} materials linked to {supplier.name} from purchase history",
                   payload={"item_codes": row["codes_now"], "source": "HISTORY"})
    results.sort(key=lambda row: str(row["supplier_name"]).lower())
    return {"plant_id": plant_id, "vendors": results, "linked_now": sum(row["linked_now"] for row in results),
            "already_linked": sum(row["already_linked"] for row in results), "skipped_rows": skipped}
