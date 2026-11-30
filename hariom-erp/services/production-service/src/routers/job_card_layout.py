"""Job card layout setting and print facts (30 Nov 2026, plan sections 7–9).

- ``GET  /job-card-layout``: the plant's live layout (Owner, Admin). A plant that never saved one prints the
  client preset as v1. With "All plants" the answer lists every plant's live layout, read only.
- ``GET  /job-card-layout/versions``: every version of the plant's layout, newest first, with who and when.
- ``POST /job-card-layout``: save a new version (Owner, Admin, one concrete plant). The page sends the version it
  started from; if someone saved in between, the save is refused (409) so nobody overwrites a layout unseen.
- ``GET  /job-cards/{id}/print-facts``: what the printed card shows (header facts, the back's paper weights from
  the card's frozen BOM, moisture bands or ``null``) plus the layout live for the card's plant.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any, Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import job_card_layout as layouts
from ..database import get_db
from ..job_card_print import build_print_facts
from ..models import JobCard, JobCardStage, SalesOrder
from ..models_job_card_layout import JobCardLayoutVersion
from ..utils.auth import get_current_plant, get_current_plant_scope, require_role
from . import planning

router = APIRouter(tags=["job-card-layout"])

LAYOUT_ROLES: list[str] = []  # Owner and Admin only (require_role lets them through)
CARD_ROLES = ["Owner", "Admin", "PlantManager", "Planner", "Sales", "Dispatch", "Store", "QC", "InProcessQC", "RMIssue", "Operator"]
MASTER_TIMEOUT = 2.0


def _plant_key(plant: Any) -> str:
    text = str(plant or "").strip()
    try:
        return str(uuid.UUID(text))
    except ValueError:
        return text


def _actor_name(user: dict) -> str:
    return str(user.get("name") or user.get("full_name") or user.get("email") or user.get("username") or user.get("sub") or "")[:200]


def _version_dict(row: Optional[JobCardLayoutVersion], plant: str) -> dict[str, Any]:
    if row is None:
        config, _ = layouts.normalize_layout(layouts.preset_config(layouts.DEFAULT_PRESET))
        return {
            "plant_id": plant,
            "version": 1,
            "preset_key": layouts.DEFAULT_PRESET,
            "config": config,
            "note": "Client design (Nov 2026), the standard until a layout is saved",
            "created_by": None,
            "created_by_name": "Standard",
            "created_at": None,
            "stored": False,
            "summary": layouts.layout_summary(config),
        }
    config, _ = layouts.normalize_layout(row.config)
    return {
        "plant_id": row.plant_id,
        "version": int(row.version),
        "preset_key": row.preset_key,
        "config": config,
        "note": row.note,
        "created_by": row.created_by,
        "created_by_name": row.created_by_name,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "stored": True,
        "summary": layouts.layout_summary(config),
    }


def _live_row(db: Session, plant: str) -> Optional[JobCardLayoutVersion]:
    return (
        db.query(JobCardLayoutVersion)
        .filter(JobCardLayoutVersion.plant_id == plant)
        .order_by(JobCardLayoutVersion.version.desc())
        .first()
    )


def live_layout(db: Session, plant: Any) -> dict[str, Any]:
    key = _plant_key(plant)
    return _version_dict(_live_row(db, key), key)


def _catalogue() -> dict[str, Any]:
    return {
        "presets": layouts.preset_list(),
        "header_fields": list(layouts.HEADER_FIELDS),
        "header_boxes": layouts.HEADER_BOXES,
        "row_limits": {key: list(value) for key, value in layouts.ROW_LIMITS.items()},
        "back_blocks": list(layouts.BACK_BLOCKS),
        "front_budget_mm": round(layouts.FRONT_BUDGET_MM, 1),
    }


@router.get("/job-card-layout")
def get_layout(
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    _user: dict = Depends(require_role(LAYOUT_ROLES)),
):
    if plant_scope.get("scope_all"):
        plants = [_plant_key(plant) for plant in plant_scope.get("allowed_plants") or []]
        return {"scope_all": True, "read_only": True, "plants": [live_layout(db, plant) for plant in plants], **_catalogue()}
    plant = _plant_key(plant_scope.get("selected_plant_id"))
    return {"scope_all": False, "read_only": False, "plant_id": plant, "live": live_layout(db, plant), **_catalogue()}


@router.get("/job-card-layout/versions")
def list_versions(
    db: Session = Depends(get_db),
    plant: str = Depends(get_current_plant),
    _user: dict = Depends(require_role(LAYOUT_ROLES)),
):
    key = _plant_key(plant)
    rows = (
        db.query(JobCardLayoutVersion)
        .filter(JobCardLayoutVersion.plant_id == key)
        .order_by(JobCardLayoutVersion.version.desc())
        .all()
    )
    versions = [_version_dict(row, key) for row in rows] or [_version_dict(None, key)]
    return {"plant_id": key, "live_version": versions[0]["version"], "versions": versions}


class LayoutSave(BaseModel):
    model_config = ConfigDict(extra="forbid")
    config: dict[str, Any]
    base_version: int = Field(ge=1)
    preset_key: Optional[str] = Field(default=None, max_length=40)
    note: Optional[str] = Field(default=None, max_length=300)


@router.post("/job-card-layout")
def save_layout(
    payload: LayoutSave,
    db: Session = Depends(get_db),
    plant: str = Depends(get_current_plant),
    user: dict = Depends(require_role(LAYOUT_ROLES)),
):
    key = _plant_key(plant)
    live = _live_row(db, key)
    live_version = int(live.version) if live else 1
    if payload.base_version != live_version:
        raise HTTPException(
            status_code=409,
            detail=f"The layout changed since you opened it: v{live_version} is live now. Reload the page to see it, then save again.",
        )
    config, notes = layouts.normalize_layout(payload.config)
    preset_key = payload.preset_key if payload.preset_key in layouts.PRESETS else None
    actor_id = str(user.get("sub") or "")[:120]
    actor_name = _actor_name(user)
    now = datetime.utcnow()
    if live is None:
        # The standard v1 is written first, so the versions list always starts at v1.
        base_config, _ = layouts.normalize_layout(layouts.preset_config(layouts.DEFAULT_PRESET))
        db.add(
            JobCardLayoutVersion(
                plant_id=key, version=1, preset_key=layouts.DEFAULT_PRESET, config=base_config,
                note="Client design (Nov 2026), the standard", created_by=None, created_by_name="Standard",
                created_at=now - timedelta(seconds=1),
            )
        )
    row = JobCardLayoutVersion(
        plant_id=key,
        version=live_version + 1,
        preset_key=preset_key,
        config=config,
        note=(payload.note or "").strip() or None,
        created_by=actor_id or None,
        created_by_name=actor_name or None,
        created_at=now,
    )
    db.add(row)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Someone saved the layout at the same moment. Reload the page and save again.") from exc
    try:
        planning._record_audit_event(
            db=db, plant_id=planning._to_uuid(key), entity_type="job_card_layout", entity_id=row.id, action="job_card_layout_saved",
            actor_id=actor_id or None, actor_role=",".join(user.get("roles", [])),
            payload={"version": row.version, "preset_key": preset_key, "notes": notes, "summary": layouts.layout_summary(config)},
            before_payload=live.config if live else None, after_payload=config,
        )
    except Exception:  # noqa: BLE001 - a plant id that is not a UUID keeps no audit row; the save stands
        pass
    db.commit()
    return {"live": _version_dict(row, key), "notes": notes}


# ── Print facts ───────────────────────────────────────────────────────────────────────────────────────────────

def _service_token(plant: str) -> str:
    import jwt

    from ..security.jwt_handler import SECRET_KEY

    now = datetime.utcnow()
    claims = {"sub": "production-job-card-print", "roles": ["ProductionEffects"], "plant_id": plant, "allowed_plants": [plant],
              "iat": now, "exp": now + timedelta(minutes=2), "service": "production-job-card-print"}
    return jwt.encode(claims, SECRET_KEY, algorithm="HS256")


def _get_json(url: str, plant: str, token: str, params: Optional[dict] = None) -> Any:
    """A read from another service, or None when it does not answer in time (the card still prints)."""
    try:
        response = httpx.get(url, params=params or {}, headers={"Authorization": f"Bearer {token}", "X-Plant-ID": plant}, timeout=MASTER_TIMEOUT)
    except httpx.HTTPError:
        return None
    if response.status_code != 200:
        return None
    try:
        return response.json()
    except ValueError:
        return None


def _rows(value: Any) -> Optional[list[dict]]:
    if isinstance(value, list):
        return [row for row in value if isinstance(row, dict)]
    return None


@router.get("/job-cards/{job_card_id}/print-facts")
def print_facts(
    job_card_id: uuid.UUID,
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(require_role(CARD_ROLES)),
    with_masters: bool = Query(True, description="Read vendor / paper / mandrel / spec names from the other services"),
):
    query = db.query(JobCard, SalesOrder).outerjoin(SalesOrder, SalesOrder.id == JobCard.sales_order_id).filter(JobCard.id == job_card_id)
    row = planning._apply_plant_scope_filter(query, JobCard.plant_id, plant_scope).first()
    if not row:
        raise HTTPException(status_code=404, detail="Job card not found")
    job, sales_order = row
    stored = dict(job.spec_snapshot or {})
    effective = dict(stored)
    mode = "stored" if planning._is_stored_snapshot(stored) else "legacy_fallback"
    plant = _plant_key(job.plant_id)
    if mode == "legacy_fallback":
        try:
            effective = planning._merge_spec_snapshot(effective, planning._fetch_spec(job.spec_id, current_user.get("token", ""), plant, require_approved_active=False))
        except HTTPException:
            pass
    stages = db.query(JobCardStage).filter(JobCardStage.job_card_id == job.id).all()
    stages = sorted(stages, key=lambda item: planning._stage_sort_key(item.stage_type))
    doc = planning._build_document_snapshot(job_card=job, sales_order=sales_order, spec_snapshot=effective, stages=stages, snapshot_mode=mode)

    vendors = colours = papers = None
    mandrel = spec = None
    if with_masters:
        settings = planning.settings
        token = _service_token(plant)
        master = settings.MASTERDATA_SERVICE_URL
        vendors = _rows(_get_json(f"{master}/master/parchment/vendors", plant, token, {"include_inactive": "true"}))
        colours = _rows(_get_json(f"{master}/master/parchment/colors", plant, token, {"include_inactive": "true"}))
        papers = _rows(_get_json(f"{master}/master/papers/", plant, token, {"include_inactive": "true"}))
        mandrel_id = str(effective.get("mandrel_id") or "")
        if mandrel_id:
            mandrels = _rows(_get_json(f"{master}/master/mandrels/", plant, token, {"include_inactive": "true"})) or []
            mandrel = next((item for item in mandrels if str(item.get("id")) == mandrel_id), None)
        if job.spec_id:
            # The caller's own sign-in: the spec's dates for the footer (blank when the spec cannot be read).
            answer = _get_json(f"{settings.SPEC_SERVICE_URL}/specs/{job.spec_id}", plant, current_user.get("token", ""))
            spec = answer if isinstance(answer, dict) else None

    card = {
        "id": str(job.id),
        "plant_id": plant,
        "job_card_no": job.job_card_no,
        "released_qty": job.released_qty,
        "planned_qty": job.planned_qty,
        "parchment_color": getattr(job, "parchment_color", None),
        "spec_snapshot": effective,
        "material_plan_snapshot": dict(job.material_plan_snapshot or {}),
    }
    facts = build_print_facts(card=card, doc=doc, vendors=vendors, colours=colours, papers=papers, mandrel=mandrel, spec=spec)
    facts["masters_read"] = {"vendors": vendors is not None, "papers": papers is not None, "mandrel": mandrel is not None, "spec": spec is not None}
    facts["layout"] = live_layout(db, plant)
    return facts
