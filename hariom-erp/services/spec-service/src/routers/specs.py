import json
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import (
    GlobalSpecDefaults,
    RecipeHeader,
    SpecDynamicField,
    SpecDynamicFieldValue,
    SpecificationSheet,
)
from ..save_ops import (
    bump_write_revision,
    payload_fingerprint,
    remember_save_operation,
    replay_or_conflict,
    require_expected_revision,
)

_QC_AUTHOR_ROLES = {"Owner", "Admin", "QC"}
_QC_APPROVER_ROLES = {"Owner", "Admin"}


def _user_roles(current_user: dict) -> set[str]:
    roles: set[str] = set()
    raw = current_user.get("roles")
    if isinstance(raw, list):
        roles.update(str(item) for item in raw if item)
    elif raw:
        roles.add(str(raw))
    if current_user.get("role"):
        roles.add(str(current_user["role"]))
    return roles


def _require_qc_author(current_user: dict) -> None:
    if _user_roles(current_user) & _QC_AUTHOR_ROLES:
        return
    raise HTTPException(status_code=403, detail="Operation not permitted for your role")


def _require_qc_approver(current_user: dict) -> None:
    if _user_roles(current_user) & _QC_APPROVER_ROLES:
        return
    raise HTTPException(status_code=403, detail="Operation not permitted for your role")
from .. import spec_math
from ..packing import packing_blockers
from ..provisional import provisional_until
from ..services.approval import ApprovalService
from ..utils.auth import (
    apply_plant_scope,
    get_current_plant,
    get_current_plant_scope,
    get_current_user,
    require_role,
)
from ..assign_ops import apply_assign, preview_assign
from ..config import get_settings
from ..final_limits import (
    canonical_from_spec,
    merge_canonical_into_payload,
    project_onto_profile,
    reject_qc_contractual_final,
)
from ..qc_profile import (
    QcProfileError,
    normalize_qc_profile,
    notching_review_required,
    profile_status,
    project_qc_read_contract,
)


router = APIRouter(prefix="/specs", tags=["specifications"])
settings = get_settings()

PROFILE_JSON_KEY = "profile_json"

COMPAT_DYNAMIC_FIELDS: dict[str, dict[str, str]] = {
    "customer_id": {"label": "Customer ID", "field_type": "text"},
    "customer_name_snapshot": {"label": "Customer Name Snapshot", "field_type": "text"},
    "id_min_mm": {"label": "ID Min (mm)", "field_type": "number"},
    "id_max_mm": {"label": "ID Max (mm)", "field_type": "number"},
    "od_min_mm": {"label": "OD Min (mm)", "field_type": "number"},
    "od_max_mm": {"label": "OD Max (mm)", "field_type": "number"},
    "length_min_mm": {"label": "Length Min (mm)", "field_type": "number"},
    "length_max_mm": {"label": "Length Max (mm)", "field_type": "number"},
    "weight_min_g": {"label": "Weight Min (g)", "field_type": "number"},
    "weight_max_g": {"label": "Weight Max (g)", "field_type": "number"},
    "cs_min_n": {"label": "CS Min (N)", "field_type": "number"},
    "cs_max_n": {"label": "CS Max (N)", "field_type": "number"},
    "moisture_min_pct": {"label": "Moisture Min (%)", "field_type": "number"},
    "moisture_max_pct": {"label": "Moisture Max (%)", "field_type": "number"},
    "adhesive_components_json": {"label": "Adhesive Components", "field_type": "text"},
    "recipe_sheet_json": {"label": "Recipe Sheet", "field_type": "text"},
    "candidate_papers_json": {"label": "Candidate Papers", "field_type": "text"},
    "notch_type": {"label": "Notch Tool", "field_type": "select"},
    "notch_distance_mm": {"label": "Notch Distance", "field_type": "select"},
    "notch_depth_mm": {"label": "Notch Deep", "field_type": "select"},
    "notching_holder": {"label": "Holder Tool", "field_type": "select"},
    "notching_blade": {"label": "Blade Tool", "field_type": "select"},
    "v_flat": {"label": "V + Flat Tool", "field_type": "select"},
    "punch": {"label": "Punch", "field_type": "select"},
    "notch_direction": {"label": "Direction", "field_type": "select"},
    "actual_tube_height_mm": {"label": "Actual Tube Height (mm)", "field_type": "number"},
    "bundle_type": {"label": "Bundle Type", "field_type": "text"},
    "bundle_code": {"label": "Bundle Code", "field_type": "text"},
    "packing_ply": {"label": "Packing Ply", "field_type": "number"},
    "qty_per_box": {"label": "Quantity per Box", "field_type": "number"},
    "packing_pcs": {"label": "Packing PCS", "field_type": "number"},
    "box_code": {"label": "Box Code", "field_type": "text"},
    "box_size": {"label": "Box Size", "field_type": "text"},
    "box_unit_weight_kg": {"label": "Box Unit Weight (kg)", "field_type": "number"},
    "plastic_required": {"label": "Plastic Required", "field_type": "boolean"},
    "plastic_sku": {"label": "Plastic SKU", "field_type": "text"},
    "plastic_size": {"label": "Plastic Size", "field_type": "text"},
    "plastic_unit_weight_kg": {"label": "Plastic Unit Weight (kg)", "field_type": "number"},
    "plastic_weight_per_box_kg": {"label": "Plastic Weight per Box (kg)", "field_type": "number"},
    "plastic_per_box": {"label": "Plastic per Box", "field_type": "number"},
    "fadda_sku": {"label": "Fadda SKU", "field_type": "text"},
    "fadda_unit_weight_kg": {"label": "Fadda Unit Weight (kg)", "field_type": "number"},
    "fadda_weight_per_box_kg": {"label": "Fadda Weight per Box (kg)", "field_type": "number"},
    "fadda_per_box": {"label": "Fadda per Box", "field_type": "number"},
    "bopp_required": {"label": "BOPP Required", "field_type": "boolean"},
    "special_instructions": {"label": "Special Instructions", "field_type": "text"},
    PROFILE_JSON_KEY: {"label": "Profile JSON", "field_type": "text"},
}


class DynamicFieldValueInput(BaseModel):
    field_key: str
    value: Optional[str] = None


class DynamicFieldValueResponse(BaseModel):
    field_key: str
    label: str
    value: Optional[str]
    field_type: str


class SpecCreate(BaseModel):
    customer_name: Optional[str] = None
    customer_id: Optional[str] = None
    customer_name_snapshot: Optional[str] = None
    tube_size_id: uuid.UUID
    mandrel_id: uuid.UUID
    required_cs: float
    target_tube_weight: float
    id_min_mm: Optional[float] = None
    id_max_mm: Optional[float] = None
    od_min_mm: Optional[float] = None
    od_max_mm: Optional[float] = None
    length_min_mm: Optional[float] = None
    length_max_mm: Optional[float] = None
    weight_min_g: Optional[float] = None
    weight_max_g: Optional[float] = None
    cs_min_n: Optional[float] = None
    cs_max_n: Optional[float] = None
    moisture_min_pct: Optional[float] = None
    moisture_max_pct: Optional[float] = None
    parchment_percent: Optional[float] = settings.DEFAULT_PARCHMENT_PERCENT
    parchment_color: Optional[str] = None
    parchment_allowed: Optional[bool] = True
    adhesive_percent: Optional[float] = spec_math.GLOBAL_ADHESIVE_PERCENT
    moisture_loss_percent: Optional[float] = 9.0
    adhesive_20100_percent: Optional[float] = None
    adhesive_30100_percent: Optional[float] = None
    shrink_percent: Optional[float] = settings.DEFAULT_SHRINK_PERCENT
    profile: Optional[Dict[str, Any]] = None
    qc_profile: Optional[Dict[str, Any]] = None
    dynamic_fields: Optional[List[DynamicFieldValueInput]] = None
    save_operation_key: Optional[str] = None
    expected_revision: Optional[int] = None


class SpecUpdate(BaseModel):
    customer_name: Optional[str] = None
    customer_id: Optional[str] = None
    customer_name_snapshot: Optional[str] = None
    tube_size_id: Optional[uuid.UUID] = None
    mandrel_id: Optional[uuid.UUID] = None
    required_cs: Optional[float] = None
    target_tube_weight: Optional[float] = None
    id_min_mm: Optional[float] = None
    id_max_mm: Optional[float] = None
    od_min_mm: Optional[float] = None
    od_max_mm: Optional[float] = None
    length_min_mm: Optional[float] = None
    length_max_mm: Optional[float] = None
    weight_min_g: Optional[float] = None
    weight_max_g: Optional[float] = None
    cs_min_n: Optional[float] = None
    cs_max_n: Optional[float] = None
    moisture_min_pct: Optional[float] = None
    moisture_max_pct: Optional[float] = None
    parchment_percent: Optional[float] = None
    parchment_color: Optional[str] = None
    parchment_allowed: Optional[bool] = None
    adhesive_percent: Optional[float] = None
    moisture_loss_percent: Optional[float] = None
    adhesive_20100_percent: Optional[float] = None
    adhesive_30100_percent: Optional[float] = None
    shrink_percent: Optional[float] = None
    profile: Optional[Dict[str, Any]] = None
    qc_profile: Optional[Dict[str, Any]] = None
    dynamic_fields: Optional[List[DynamicFieldValueInput]] = None
    save_operation_key: Optional[str] = None
    expected_revision: Optional[int] = None


class SpecResponse(BaseModel):
    seasonal_model: bool = False
    lineage_id: Optional[uuid.UUID] = None
    mandrel_diameter_mm: Optional[float] = None
    id: uuid.UUID
    customer_name: str
    customer_id: Optional[str] = None
    customer_name_snapshot: Optional[str] = None
    tube_size_id: uuid.UUID
    mandrel_id: uuid.UUID
    required_cs: float
    approved_cs: Optional[float]
    target_tube_weight: float
    id_min_mm: Optional[float] = None
    id_max_mm: Optional[float] = None
    od_min_mm: Optional[float] = None
    od_max_mm: Optional[float] = None
    length_min_mm: Optional[float] = None
    length_max_mm: Optional[float] = None
    weight_min_g: Optional[float] = None
    weight_max_g: Optional[float] = None
    cs_min_n: Optional[float] = None
    cs_max_n: Optional[float] = None
    moisture_min_pct: Optional[float] = None
    moisture_max_pct: Optional[float] = None
    parchment_percent: float
    parchment_color: Optional[str]
    parchment_allowed: bool = True
    adhesive_percent: float = spec_math.GLOBAL_ADHESIVE_PERCENT
    moisture_loss_percent: float = 9.0
    adhesive_20100_percent: Optional[float]
    adhesive_30100_percent: Optional[float]
    shrink_percent: float
    bamboo_max_length: int
    cut_loss_mm: int
    status: str
    version: int
    active: bool
    created_by: Optional[str]
    approved_by: Optional[str]
    provisional: bool = False
    provisional_until: Optional[str] = None
    plant_id: str
    created_at: datetime
    updated_at: Optional[datetime] = None  # 30 Nov 2026 Stream B: job card back footer
    recipe_sheet_json: Optional[str] = None
    adhesive_components_json: Optional[str] = None
    profile: Optional[Dict[str, Any]] = None
    qc_profile: Optional[Dict[str, Any]] = None
    qc_setup_status: Optional[str] = None
    write_revision: int = 1
    final_limits: Optional[Dict[str, Any]] = None
    dynamic_fields: List[DynamicFieldValueResponse]
    # Seasonal specs: per-season production readiness (recipe/QC), from the write-time projection.
    production_readiness: Optional[Dict[str, Any]] = None


class SpecDefaultsPayload(BaseModel):
    adhesive_percent: float = spec_math.GLOBAL_ADHESIVE_PERCENT
    parchment_percent: float = spec_math.GLOBAL_PARCHMENT_PERCENT
    moisture_loss_percent: float = spec_math.GLOBAL_MOISTURE_LOSS_PERCENT
    band_id_mm: float = 0.5
    band_od_mm: float = 0.5
    band_length_mm: float = 2.0
    band_weight_g: float = 5.0
    band_cs_pct: float = 7.0
    band_moisture_pct: float = 1.0


class SpecDefaultsResponse(SpecDefaultsPayload):
    plant_id: str
    updated_at: datetime


def _validate_recipe_profile_limits(payload: SpecCreate | SpecUpdate) -> None:
    profile = payload.profile if isinstance(payload.profile, dict) else {}
    recipe = profile.get("recipe") if isinstance(profile.get("recipe"), dict) else {}
    components = recipe.get("adhesive_components")
    rows = recipe.get("recipe_rows", recipe.get("rows"))

    for field in payload.dynamic_fields or []:
        if field.field_key == "adhesive_components_json" and components is None:
            components = _safe_json_loads(field.value, [])
        if field.field_key == "recipe_sheet_json" and rows is None:
            stored_recipe = _safe_json_loads(field.value, {})
            rows = stored_recipe.get("rows", stored_recipe.get("recipe_rows")) if isinstance(stored_recipe, dict) else []

    if isinstance(components, list) and components:
        if len(components) > 6:
            raise HTTPException(status_code=400, detail="A specification allows at most 6 adhesive components")

    if isinstance(rows, list) and rows:
        distinct_papers = {
            str(row.get("paper_id") or "").strip()
            for row in rows
            if isinstance(row, dict) and str(row.get("paper_id") or "").strip()
        }
        total_plies = sum(
            max(int(row.get("ply_count", row.get("plyCount", 0)) or 0), 0)
            for row in rows
            if isinstance(row, dict) and str(row.get("paper_id") or "").strip()
        )
        if len(distinct_papers) > spec_math.RECIPE_MAX_PAPERS:
            raise HTTPException(status_code=400, detail=f"A specification allows at most {spec_math.RECIPE_MAX_PAPERS} distinct paper masters")
        if total_plies > spec_math.RECIPE_MAX_PLIES:
            raise HTTPException(status_code=400, detail=f"A specification allows at most {spec_math.RECIPE_MAX_PLIES} total plies")


def _default_dynamic_label(field_key: str) -> str:
    return field_key.replace("_", " ").strip().title() or "Dynamic Field"


def _guess_field_type(value: Optional[str]) -> str:
    if value is None:
        return "text"
    text = str(value).strip().lower()
    if text in {"true", "false", "yes", "no"}:
        return "boolean"
    try:
        float(text)
        return "number"
    except ValueError:
        return "text"


def _dynamic_field_map(spec: SpecificationSheet) -> dict[str, Optional[str]]:
    mapping: dict[str, Optional[str]] = {}
    for value in spec.dynamic_values:
        if not value.field:
            continue
        mapping[value.field.key] = value.value
    return mapping


def _float_or_none(value: Any) -> Optional[float]:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _safe_json_loads(value: Any, fallback: Any) -> Any:
    if value in (None, ""):
        return fallback
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return fallback


def _normalize_dynamic_value(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value)
    return str(value)


def _normalize_percent(value: float, field_name: str) -> float:
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail=f"{field_name} must be numeric")
    if numeric < 0 or numeric > 100:
        raise HTTPException(status_code=400, detail=f"{field_name} must be between 0 and 100")
    return numeric


def _get_or_create_defaults(db: Session, plant_id: str) -> GlobalSpecDefaults:
    defaults = db.query(GlobalSpecDefaults).filter(GlobalSpecDefaults.plant_id == plant_id).first()
    if defaults:
        return defaults
    defaults = GlobalSpecDefaults(
        plant_id=plant_id,
        adhesive_percent=spec_math.GLOBAL_ADHESIVE_PERCENT,
        parchment_percent=spec_math.GLOBAL_PARCHMENT_PERCENT,
        moisture_loss_percent=spec_math.GLOBAL_MOISTURE_LOSS_PERCENT,
    )
    db.add(defaults)
    db.commit()
    db.refresh(defaults)
    return defaults


def _ensure_dynamic_field(
    *,
    key: str,
    plant_id: str,
    db: Session,
    label: Optional[str] = None,
    field_type: Optional[str] = None,
) -> SpecDynamicField:
    field = db.query(SpecDynamicField).filter(
        SpecDynamicField.key == key,
        SpecDynamicField.plant_id == plant_id,
    ).first()
    if field:
        meta = COMPAT_DYNAMIC_FIELDS.get(key, {})
        desired_label = label or meta.get("label")
        desired_type = field_type or meta.get("field_type")
        if desired_label and field.label != desired_label:
            field.label = desired_label
        if desired_type and field.field_type != desired_type:
            field.field_type = desired_type
        field.active = True
        return field

    meta = COMPAT_DYNAMIC_FIELDS.get(key, {})
    field = SpecDynamicField(
        key=key,
        label=label or meta.get("label") or _default_dynamic_label(key),
        field_type=field_type or meta.get("field_type") or "text",
        required=False,
        active=True,
        plant_id=plant_id,
    )
    db.add(field)
    db.flush()
    return field


def _profile_from_dynamic_map(dynamic_map: dict[str, Optional[str]]) -> Optional[dict[str, Any]]:
    stored_profile = _safe_json_loads(dynamic_map.get(PROFILE_JSON_KEY), None)
    profile = stored_profile if isinstance(stored_profile, dict) else {}

    recipe_payload = _safe_json_loads(dynamic_map.get("recipe_sheet_json"), {})
    adhesive_components = _safe_json_loads(dynamic_map.get("adhesive_components_json"), [])
    candidate_papers = _safe_json_loads(dynamic_map.get("candidate_papers_json"), [])

    if recipe_payload or adhesive_components or candidate_papers:
        recipe_profile = dict(profile.get("recipe") or {})
        if candidate_papers:
            recipe_profile["candidate_papers"] = candidate_papers
        if isinstance(recipe_payload, dict):
            rows = recipe_payload.get("rows")
            if isinstance(rows, list):
                recipe_profile["recipe_rows"] = rows
            elif isinstance(recipe_payload.get("recipe_rows"), list):
                recipe_profile["recipe_rows"] = recipe_payload.get("recipe_rows")
        if isinstance(adhesive_components, list):
            recipe_profile["adhesive_components"] = adhesive_components
        if recipe_profile:
            profile["recipe"] = recipe_profile

    notch_keys = [
        "notch_type",
        "notch_distance_mm",
        "notch_depth_mm",
        "notching_holder",
        "notching_blade",
        "v_flat",
        "punch",
        "notch_direction",
    ]
    notch_payload = {key: dynamic_map.get(key) for key in notch_keys if dynamic_map.get(key) not in (None, "")}
    if not notch_payload.get("notch_direction") and dynamic_map.get("tube_direction"):
        notch_payload["notch_direction"] = dynamic_map.get("tube_direction")
    if notch_payload:
        notch_profile = dict(profile.get("notch_tooling") or {})
        notch_profile["diagram"] = {**dict(notch_profile.get("diagram") or {}), **notch_payload}
        profile["notch_tooling"] = notch_profile

    packing_keys = [
        "bundle_type",
        "bundle_code",
        "packing_ply",
        "qty_per_box",
        "packing_pcs",
        "box_code",
        "box_size",
        "box_unit_weight_kg",
        "plastic_required",
        "plastic_sku",
        "plastic_size",
        "plastic_unit_weight_kg",
        "plastic_weight_per_box_kg",
        "plastic_per_box",
        "fadda_sku",
        "fadda_unit_weight_kg",
        "fadda_weight_per_box_kg",
        "fadda_per_box",
        "bopp_required",
        "special_instructions",
    ]
    packing_payload = {key: dynamic_map.get(key) for key in packing_keys if dynamic_map.get(key) not in (None, "")}
    if packing_payload:
        profile["packing"] = {**dict(profile.get("packing") or {}), **packing_payload}
        rules = dict(profile.get("packing_rules") or {})
        rules["packing_target"] = {**dict(rules.get("packing_target") or {}), **packing_payload}
        profile["packing_rules"] = rules

    return profile or None


def _compat_dynamic_values_from_payload(payload: SpecCreate | SpecUpdate) -> dict[str, Any]:
    compat_values = {
        key: getattr(payload, key, None)
        for key in [
            "customer_id",
            "customer_name_snapshot",
            "id_min_mm",
            "id_max_mm",
            "od_min_mm",
            "od_max_mm",
            "length_min_mm",
            "length_max_mm",
            "weight_min_g",
            "weight_max_g",
            "cs_min_n",
            "cs_max_n",
            "moisture_min_pct",
            "moisture_max_pct",
        ]
        if getattr(payload, key, None) is not None
    }

    profile = getattr(payload, "profile", None)
    if isinstance(profile, dict):
        compat_values[PROFILE_JSON_KEY] = profile

        recipe_profile = dict(profile.get("recipe") or {})
        candidate_papers = recipe_profile.get("candidate_papers")
        if candidate_papers is not None:
            compat_values["candidate_papers_json"] = candidate_papers

        recipe_rows = recipe_profile.get("recipe_rows")
        if recipe_rows is not None:
            compat_values["recipe_sheet_json"] = {"rows": recipe_rows}
        elif recipe_profile.get("rows") is not None:
            compat_values["recipe_sheet_json"] = {"rows": recipe_profile.get("rows")}

        if recipe_profile.get("adhesive_components") is not None:
            compat_values["adhesive_components_json"] = recipe_profile.get("adhesive_components")

        notch_section = dict(profile.get("notch_tooling") or {})
        notch_payload = {
            key: value
            for key, value in notch_section.items()
            if key not in {"diagram", "tooling_usage"} and value is not None
        }
        notch_payload.update(dict((notch_section.get("diagram") or {})))
        for key in [
            "notch_type",
            "notch_distance_mm",
            "notch_depth_mm",
            "notching_holder",
            "notching_blade",
            "v_flat",
            "punch",
            "notch_direction",
        ]:
            if notch_payload.get(key) is not None:
                compat_values[key] = notch_payload.get(key)

        packing_payload = {
            **dict((((profile.get("packing_rules") or {}).get("packing_target")) or {})),
            **dict(profile.get("packing") or {}),
        }
        for key in [
            "bundle_type",
            "bundle_code",
            "packing_ply",
            "qty_per_box",
            "packing_pcs",
            "box_code",
            "box_size",
            "box_unit_weight_kg",
            "plastic_required",
            "plastic_sku",
            "plastic_size",
            "plastic_unit_weight_kg",
            "plastic_weight_per_box_kg",
            "plastic_per_box",
            "fadda_sku",
            "fadda_unit_weight_kg",
            "fadda_weight_per_box_kg",
            "fadda_per_box",
            "bopp_required",
            "special_instructions",
        ]:
            if packing_payload.get(key) is not None:
                compat_values[key] = packing_payload.get(key)

    return compat_values


def _serialize_spec(spec: SpecificationSheet) -> dict:
    dynamic_map = _dynamic_field_map(spec)
    recipe_sheet_json = dynamic_map.get("recipe_sheet_json")
    adhesive_components_json = dynamic_map.get("adhesive_components_json")

    dynamic_values = []
    for value in spec.dynamic_values:
        if not value.field:
            continue
        dynamic_values.append(
            {
                "field_key": value.field.key,
                "label": value.field.label,
                "value": value.value,
                "field_type": value.field.field_type,
            }
        )

    payload = {
        "id": spec.id,
        "customer_name": spec.customer_name,
        "customer_id": dynamic_map.get("customer_id"),
        "customer_name_snapshot": dynamic_map.get("customer_name_snapshot") or spec.customer_name,
        "tube_size_id": spec.tube_size_id,
        "mandrel_id": spec.mandrel_id,
        "required_cs": spec.required_cs,
        "approved_cs": spec.approved_cs,
        "target_tube_weight": spec.target_tube_weight,
        "id_min_mm": _float_or_none(dynamic_map.get("id_min_mm")) or spec.id_min_mm,
        "id_max_mm": _float_or_none(dynamic_map.get("id_max_mm")) or spec.id_max_mm,
        "od_min_mm": _float_or_none(dynamic_map.get("od_min_mm")) or spec.od_min_mm,
        "od_max_mm": _float_or_none(dynamic_map.get("od_max_mm")) or spec.od_max_mm,
        "length_min_mm": _float_or_none(dynamic_map.get("length_min_mm")) or spec.length_min_mm,
        "length_max_mm": _float_or_none(dynamic_map.get("length_max_mm")) or spec.length_max_mm,
        "weight_min_g": _float_or_none(dynamic_map.get("weight_min_g")) or spec.weight_min_g,
        "weight_max_g": _float_or_none(dynamic_map.get("weight_max_g")) or spec.weight_max_g,
        "cs_min_n": _float_or_none(dynamic_map.get("cs_min_n")) or spec.cs_min_n,
        "cs_max_n": _float_or_none(dynamic_map.get("cs_max_n")) or spec.cs_max_n,
        "moisture_min_pct": _float_or_none(dynamic_map.get("moisture_min_pct")) or spec.moisture_min_pct,
        "moisture_max_pct": _float_or_none(dynamic_map.get("moisture_max_pct")) or spec.moisture_max_pct,
        "parchment_percent": spec.parchment_percent,
        "parchment_color": spec.parchment_color,
        "parchment_allowed": bool(spec.parchment_allowed) if spec.parchment_allowed is not None else True,
        "adhesive_percent": float(spec.adhesive_percent) if spec.adhesive_percent is not None else spec_math.GLOBAL_ADHESIVE_PERCENT,
        "moisture_loss_percent": float(spec.moisture_loss_percent) if spec.moisture_loss_percent is not None else 9.0,
        "adhesive_20100_percent": spec.adhesive_20100_percent,
        "adhesive_30100_percent": spec.adhesive_30100_percent,
        "shrink_percent": spec.shrink_percent,
        "bamboo_max_length": spec.bamboo_max_length,
        "cut_loss_mm": spec.cut_loss_mm,
        "status": spec.status,
        "version": spec.version,
        "active": spec.active,
        "created_by": spec.created_by,
        "approved_by": spec.approved_by,
        "provisional": bool(getattr(spec, "provisional", False)),
        "provisional_until": provisional_until().isoformat() if getattr(spec, "provisional", False) else None,
        "plant_id": spec.plant_id,
        "created_at": spec.created_at,
        # 30 Nov 2026 Stream B: the job card back's footer prints the spec's "Last updated".
        "updated_at": spec.updated_at,
        "recipe_sheet_json": recipe_sheet_json,
        "adhesive_components_json": adhesive_components_json,
        "profile": _profile_from_dynamic_map(dynamic_map),
        "qc_profile": spec.qc_profile if isinstance(spec.qc_profile, dict) else None,
        "qc_setup_status": profile_status(spec.qc_profile if isinstance(spec.qc_profile, dict) else None),
        "write_revision": int(spec.write_revision or 1),
        "seasonal_model": bool(spec.seasonal_model),
        "lineage_id": spec.lineage_id,
        "mandrel_diameter_mm": spec.mandrel_diameter_mm,
        "dynamic_fields": sorted(dynamic_values, key=lambda x: x["field_key"]),
    }
    canonical = canonical_from_spec(spec)
    payload["final_limits"] = canonical
    payload["qc_profile"] = project_onto_profile(payload["qc_profile"], canonical)
    payload["qc_profile"] = project_qc_read_contract(
        payload["qc_profile"],
        spec,
        dynamic_map=dynamic_map,
    )
    payload["qc_setup_status"] = profile_status(payload["qc_profile"] if isinstance(payload["qc_profile"], dict) else None)
    return payload


def _upsert_dynamic_values(
    spec_id: uuid.UUID,
    dynamic_fields: Optional[List[DynamicFieldValueInput]],
    plant_id: str,
    db: Session,
):
    if dynamic_fields is None:
        return

    field_map = {
        field.key: field
        for field in db.query(SpecDynamicField).filter(
            SpecDynamicField.active == True,
            SpecDynamicField.plant_id == plant_id,
        ).all()
    }

    deduped_entries: dict[str, Optional[str]] = {}
    for entry in dynamic_fields:
        key = str(entry.field_key or "").strip()
        if key:
            deduped_entries[key] = entry.value

    for field_key, entry_value in deduped_entries.items():
        field = field_map.get(field_key)
        if not field:
            field = _ensure_dynamic_field(
                key=field_key,
                plant_id=plant_id,
                label=_default_dynamic_label(field_key),
                field_type=_guess_field_type(entry_value),
                db=db,
            )
            field_map[field_key] = field

        value_model = db.query(SpecDynamicFieldValue).filter(
            SpecDynamicFieldValue.spec_id == spec_id,
            SpecDynamicFieldValue.field_id == field.id
        ).first()

        if not value_model:
            value_model = SpecDynamicFieldValue(
                spec_id=spec_id,
                plant_id=plant_id,
                field_id=field.id,
                value=entry_value
            )
            db.add(value_model)
        else:
            value_model.plant_id = plant_id
            value_model.value = entry_value


def _upsert_compat_dynamic_values(
    spec_id: uuid.UUID,
    compat_values: dict[str, Any],
    *,
    plant_id: str,
    db: Session,
):
    if compat_values:
        db.flush()
    for key, raw_value in compat_values.items():
        field = _ensure_dynamic_field(key=key, plant_id=plant_id, db=db)
        stored_value = _normalize_dynamic_value(raw_value)
        value_model = db.query(SpecDynamicFieldValue).filter(
            SpecDynamicFieldValue.spec_id == spec_id,
            SpecDynamicFieldValue.field_id == field.id,
        ).first()
        if not value_model:
            value_model = SpecDynamicFieldValue(
                spec_id=spec_id,
                plant_id=plant_id,
                field_id=field.id,
                value=stored_value,
            )
            db.add(value_model)
        else:
            value_model.plant_id = plant_id
            value_model.value = stored_value


def _merged_dynamic_fields_for_replacement(
    previous: SpecificationSheet,
    payload_fields: Optional[List[DynamicFieldValueInput]],
) -> List[DynamicFieldValueInput]:
    merged: dict[str, Optional[str]] = {}
    for value in previous.dynamic_values:
        if value.field:
            merged[value.field.key] = value.value
    for entry in payload_fields or []:
        merged[entry.field_key] = entry.value
    return [DynamicFieldValueInput(field_key=key, value=value) for key, value in merged.items()]


def _replacement_spec_from_payload(
    *,
    previous: SpecificationSheet,
    payload: SpecUpdate,
    plant_id: str,
    current_user: dict,
) -> SpecificationSheet:
    updates = payload.model_dump(exclude_unset=True, exclude={"dynamic_fields", "profile", "save_operation_key", "expected_revision"})

    def resolved(field: str):
        return updates[field] if field in updates else getattr(previous, field)

    customer_name = str(
        updates.get("customer_name")
        or updates.get("customer_name_snapshot")
        or previous.customer_name_snapshot
        or previous.customer_name
        or ""
    ).strip()
    if not customer_name:
        raise HTTPException(status_code=400, detail="customer_name or customer_name_snapshot is required")

    customer_id_value = updates.get("customer_id") if "customer_id" in updates else previous.customer_id
    return SpecificationSheet(
        customer_name=customer_name,
        customer_id=uuid.UUID(str(customer_id_value)) if customer_id_value else None,
        customer_name_snapshot=updates.get("customer_name_snapshot") or customer_name,
        tube_size_id=resolved("tube_size_id"),
        mandrel_id=resolved("mandrel_id"),
        required_cs=resolved("required_cs"),
        target_tube_weight=resolved("target_tube_weight"),
        id_min_mm=resolved("id_min_mm"),
        id_max_mm=resolved("id_max_mm"),
        od_min_mm=resolved("od_min_mm"),
        od_max_mm=resolved("od_max_mm"),
        length_min_mm=resolved("length_min_mm"),
        length_max_mm=resolved("length_max_mm"),
        weight_min_g=resolved("weight_min_g"),
        weight_max_g=resolved("weight_max_g"),
        cs_min_n=resolved("cs_min_n"),
        cs_max_n=resolved("cs_max_n"),
        moisture_min_pct=resolved("moisture_min_pct"),
        moisture_max_pct=resolved("moisture_max_pct"),
        parchment_percent=resolved("parchment_percent"),
        parchment_color=resolved("parchment_color"),
        parchment_allowed=resolved("parchment_allowed"),
        adhesive_percent=resolved("adhesive_percent"),
        moisture_loss_percent=resolved("moisture_loss_percent"),
        adhesive_20100_percent=resolved("adhesive_20100_percent"),
        adhesive_30100_percent=resolved("adhesive_30100_percent"),
        shrink_percent=resolved("shrink_percent"),
        bamboo_max_length=previous.bamboo_max_length or settings.BAMBOO_MAX_LENGTH,
        cut_loss_mm=previous.cut_loss_mm or settings.CUT_LOSS_MM,
        status="trial" if previous.status == "trial" else "draft",
        version=int(previous.version or 1) + 1,
        write_revision=int(previous.write_revision or 1) + 1,
        active=True,
        created_by=current_user.get("sub"),
        plant_id=plant_id,
        qc_profile=normalize_qc_profile(
            updates.get("qc_profile") if "qc_profile" in updates else previous.qc_profile,
            previous=previous.qc_profile if isinstance(previous.qc_profile, dict) else None,
            mutating=True,
        ),
    )


def _update_draft_in_place(
    *,
    spec: SpecificationSheet,
    payload: SpecUpdate,
    plant_id: str,
    db: Session,
    fingerprint: Optional[str] = None,
) -> SpecificationSheet:
    updates = payload.model_dump(exclude_unset=True, exclude={"dynamic_fields", "profile", "save_operation_key", "expected_revision"})
    customer_name = str(
        updates.get("customer_name")
        or updates.get("customer_name_snapshot")
        or spec.customer_name_snapshot
        or spec.customer_name
        or ""
    ).strip()
    if not customer_name:
        raise HTTPException(status_code=400, detail="customer_name or customer_name_snapshot is required")

    for field, value in updates.items():
        if field == "customer_id":
            value = uuid.UUID(str(value)) if value else None
        if field == "qc_profile":
            value = normalize_qc_profile(
                value,
                previous=spec.qc_profile if isinstance(spec.qc_profile, dict) else None,
                mutating=True,
            )
        if hasattr(spec, field):
            setattr(spec, field, value)
    spec.customer_name = customer_name
    spec.customer_name_snapshot = updates.get("customer_name_snapshot") or customer_name
    bump_write_revision(spec)

    _upsert_dynamic_values(spec.id, payload.dynamic_fields, plant_id, db)
    _upsert_compat_dynamic_values(
        spec.id,
        _compat_dynamic_values_from_payload(payload),
        plant_id=plant_id,
        db=db,
    )
    if fingerprint:
        remember_save_operation(
            db=db,
            plant_id=plant_id,
            operation_key=payload.save_operation_key,
            fingerprint=fingerprint,
            spec_id=spec.id,
        )
    db.commit()
    db.refresh(spec)
    return spec


@router.get("/constants")
def get_spec_constants(
    current_user: dict = Depends(get_current_user)
):
    return {
        "bamboo_max_length_mm": settings.BAMBOO_MAX_LENGTH,
        "cut_loss_mm": settings.CUT_LOSS_MM,
        "default_parchment_percent": settings.DEFAULT_PARCHMENT_PERCENT,
        "default_shrink_percent": settings.DEFAULT_SHRINK_PERCENT,
    }


@router.get("/defaults", response_model=SpecDefaultsResponse)
def get_spec_defaults(
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(get_current_user),
):
    return _get_or_create_defaults(db, plant_id)


@router.put("/defaults", response_model=SpecDefaultsResponse)
def update_spec_defaults(
    payload: SpecDefaultsPayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin", "Owner"])),
):
    defaults = _get_or_create_defaults(db, plant_id)
    defaults.adhesive_percent = _normalize_percent(payload.adhesive_percent, "adhesive_percent")
    defaults.parchment_percent = _normalize_percent(payload.parchment_percent, "parchment_percent")
    defaults.moisture_loss_percent = _normalize_percent(payload.moisture_loss_percent, "moisture_loss_percent")
    for field, ceiling in (
        ("band_id_mm", 10.0),
        ("band_od_mm", 10.0),
        ("band_length_mm", 50.0),
        ("band_weight_g", 500.0),
        ("band_cs_pct", 50.0),
        ("band_moisture_pct", 20.0),
    ):
        value = float(getattr(payload, field))
        if not 0 <= value <= ceiling:
            raise HTTPException(status_code=400, detail=f"{field} must be between 0 and {ceiling:g}")
        setattr(defaults, field, value)
    defaults.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(defaults)
    return defaults


@router.post("/", response_model=SpecResponse)
def create_spec(
    spec: SpecCreate,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin", "Owner"]))
):
    _validate_recipe_profile_limits(spec)
    merge_canonical_into_payload(spec)
    customer_name = str(spec.customer_name or spec.customer_name_snapshot or "").strip()
    if not customer_name:
        raise HTTPException(status_code=400, detail="customer_name or customer_name_snapshot is required")

    fingerprint = payload_fingerprint(spec)
    replayed = replay_or_conflict(
        db=db,
        plant_id=plant_id,
        operation_key=spec.save_operation_key,
        fingerprint=fingerprint,
    )
    if replayed is not None:
        return _serialize_spec(replayed)

    model = SpecificationSheet(
        customer_name=customer_name,
        customer_id=uuid.UUID(str(spec.customer_id)) if spec.customer_id else None,
        customer_name_snapshot=spec.customer_name_snapshot or customer_name,
        tube_size_id=spec.tube_size_id,
        mandrel_id=spec.mandrel_id,
        required_cs=spec.required_cs,
        target_tube_weight=spec.target_tube_weight,
        id_min_mm=spec.id_min_mm,
        id_max_mm=spec.id_max_mm,
        od_min_mm=spec.od_min_mm,
        od_max_mm=spec.od_max_mm,
        length_min_mm=spec.length_min_mm,
        length_max_mm=spec.length_max_mm,
        weight_min_g=spec.weight_min_g,
        weight_max_g=spec.weight_max_g,
        cs_min_n=spec.cs_min_n,
        cs_max_n=spec.cs_max_n,
        moisture_min_pct=spec.moisture_min_pct,
        moisture_max_pct=spec.moisture_max_pct,
        parchment_percent=spec.parchment_percent,
        parchment_color=spec.parchment_color,
        parchment_allowed=spec.parchment_allowed if spec.parchment_allowed is not None else True,
        adhesive_percent=spec.adhesive_percent,
        moisture_loss_percent=spec.moisture_loss_percent,
        adhesive_20100_percent=spec.adhesive_20100_percent,
        adhesive_30100_percent=spec.adhesive_30100_percent,
        shrink_percent=spec.shrink_percent,
        bamboo_max_length=settings.BAMBOO_MAX_LENGTH,
        cut_loss_mm=settings.CUT_LOSS_MM,
        created_by=current_user.get("sub"),
        plant_id=plant_id,
        qc_profile=normalize_qc_profile(spec.qc_profile) if spec.qc_profile is not None else None,
        write_revision=1,
    )
    db.add(model)
    db.flush()

    _upsert_dynamic_values(model.id, spec.dynamic_fields, plant_id, db)
    _upsert_compat_dynamic_values(
        model.id,
        _compat_dynamic_values_from_payload(spec),
        plant_id=plant_id,
        db=db,
    )
    remember_save_operation(
        db=db,
        plant_id=plant_id,
        operation_key=spec.save_operation_key,
        fingerprint=fingerprint,
        spec_id=model.id,
    )

    db.commit()
    db.refresh(model)
    return _serialize_spec(model)


@router.get("/qc-parameter-dictionary")
def get_qc_parameter_dictionary(
    current_user: dict = Depends(get_current_user),
):
    from ..qc_profile import STAGE_PARAMETER_DEFS, empty_qc_profile, EXACT_STAGE_LABELS

    return {
        "stages": {
            stage: [dict(item) for item in rows]
            for stage, rows in STAGE_PARAMETER_DEFS.items()
        },
        "client_labels": {stage: list(labels) for stage, labels in EXACT_STAGE_LABELS.items()},
        "empty_profile": empty_qc_profile(),
    }


class AssignProfilePayload(BaseModel):
    template_spec_id: uuid.UUID
    spec_ids: List[uuid.UUID]
    publish: bool = False


class FinalLimitsUpdate(BaseModel):
    id_min_mm: Optional[float] = None
    id_max_mm: Optional[float] = None
    od_min_mm: Optional[float] = None
    od_max_mm: Optional[float] = None
    length_min_mm: Optional[float] = None
    length_max_mm: Optional[float] = None
    weight_min_g: Optional[float] = None
    weight_max_g: Optional[float] = None
    cs_min_n: Optional[float] = None
    cs_max_n: Optional[float] = None
    save_operation_key: Optional[str] = None
    expected_revision: Optional[int] = None
    qc_profile: Optional[Dict[str, Any]] = None


@router.post("/qc-profile/assign-preview")
def preview_qc_profile_assign(
    payload: AssignProfilePayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin", "Owner", "QC"])),
):
    _require_qc_author(current_user)
    return preview_assign(
        db=db,
        plant_id=plant_id,
        template_spec_id=payload.template_spec_id,
        spec_ids=payload.spec_ids,
    )


@router.post("/qc-profile/assign")
def apply_qc_profile_assign(
    payload: AssignProfilePayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin", "Owner", "QC"])),
):
    _require_qc_author(current_user)
    if db.query(SpecificationSheet).filter(SpecificationSheet.id.in_([payload.template_spec_id, *(payload.spec_ids or [])]), SpecificationSheet.plant_id == plant_id, SpecificationSheet.seasonal_model.is_(True)).first():
        raise HTTPException(409, "Seasonal specifications use global QC rules and customer/spec overrides")
    for target in db.query(SpecificationSheet).filter(SpecificationSheet.id.in_(list(payload.spec_ids or [])), SpecificationSheet.plant_id == plant_id).all():
        _enforce_live_qc_lock(target, current_user, plant_id)
    return apply_assign(
        db=db,
        plant_id=plant_id,
        template_spec_id=payload.template_spec_id,
        spec_ids=payload.spec_ids,
        publish=payload.publish,
    )


@router.put("/{spec_id}/final-limits", response_model=SpecResponse)
def update_spec_final_limits(
    spec_id: uuid.UUID,
    payload: FinalLimitsUpdate,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin", "Owner"])),
):
    merge_canonical_into_payload(payload)
    updates = payload.model_dump(exclude_unset=True)
    return update_spec(
        spec_id,
        SpecUpdate(**updates),
        db=db,
        plant_id=plant_id,
        current_user=current_user,
    )


@router.get("/", response_model=List[SpecResponse])
def get_specs(
    status: Optional[str] = Query(None),
    customer_name: Optional[str] = Query(None),
    active_only: bool = Query(True),
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(get_current_user)
):
    query = apply_plant_scope(db.query(SpecificationSheet), SpecificationSheet.plant_id, plant_scope)
    if status:
        query = query.filter(SpecificationSheet.status == status)
    if customer_name:
        query = query.filter(SpecificationSheet.customer_name.ilike(f"%{customer_name}%"))
    if active_only:
        query = query.filter(SpecificationSheet.active == True)
    specs = query.order_by(SpecificationSheet.created_at.desc()).all()
    from ..season_models import SpecReadiness

    seasonal_ids = [spec.id for spec in specs if spec.seasonal_model]
    readiness: Dict[uuid.UUID, Dict[str, Any]] = {}
    for start in range(0, len(seasonal_ids), 500):
        for row in db.query(SpecReadiness).filter(SpecReadiness.spec_id.in_(seasonal_ids[start:start + 500])).all():
            details = row.details or {}
            readiness.setdefault(row.spec_id, {})[row.season] = {"ready": bool(row.ready), "blockers": details.get("blockers") or []}
    results = []
    for spec in specs:
        item = _serialize_spec(spec)
        if spec.seasonal_model:
            item["production_readiness"] = readiness.get(spec.id) or {}
        results.append(item)
    return results


@router.get("/{spec_id}", response_model=SpecResponse)
def get_spec(
    spec_id: uuid.UUID,
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(get_current_user)
):
    spec = apply_plant_scope(
        db.query(SpecificationSheet).filter(SpecificationSheet.id == spec_id),
        SpecificationSheet.plant_id,
        plant_scope,
    ).first()
    if not spec:
        raise HTTPException(status_code=404, detail="Specification not found")
    result=_serialize_spec(spec)
    if spec.seasonal_model:
        from .seasonal import resolved
        from ..season_models import SeasonState
        state=db.get(SeasonState,"ORGANIZATION")
        try:result["qc_profile"]=resolved(db,spec,state.active_season if state else "ROY")
        except HTTPException:result["qc_profile"]={"status":"missing","source":"GLOBAL_RULES","missing_profile_marker":True}
    return result


def _live_spec_usage(spec_id: uuid.UUID, token: str, plant_id: str) -> dict:
    """Open sales lines and running job cards on a spec. Raises if either service can't answer."""
    import os

    import httpx

    headers = {"Authorization": f"Bearer {token}", "X-Plant-ID": str(plant_id)}
    sales_url = os.getenv("SALES_SERVICE_URL", "http://127.0.0.1:18008")
    production_url = os.getenv("PRODUCTION_SERVICE_URL", "http://127.0.0.1:18004")
    try:
        sales = httpx.get(f"{sales_url}/sales-orders/spec-usage/{spec_id}", headers=headers, timeout=8.0)
        production = httpx.get(f"{production_url}/job-cards/spec-usage/{spec_id}", headers=headers, timeout=8.0)
    except httpx.RequestError as exc:
        raise HTTPException(status_code=503, detail=f"Could not confirm the spec is free of open orders: {exc}") from exc
    if sales.status_code >= 400 or production.status_code >= 400:
        raise HTTPException(status_code=503, detail="Could not confirm the spec is free of open orders and running job cards; try again.")
    return {**sales.json(), **production.json()}


def _enforce_live_spec_edit_lock(spec: SpecificationSheet, current_user: dict, plant_id: str) -> None:
    """A live (approved) spec is the BOM for running work: only the Owner may change it,
    and only when no open order line or running job card still uses it."""
    if str(spec.status or "").lower() not in {"approved", "trial"}:
        return
    roles = set(current_user.get("roles") or []) | {current_user.get("role")}
    if "Owner" not in roles:
        raise HTTPException(status_code=403, detail="Only the Owner can change a live specification.")
    usage = _live_spec_usage(spec.id, str(current_user.get("token") or ""), plant_id)
    open_lines = int(usage.get("open_lines") or 0)
    open_cards = int(usage.get("open_job_cards") or 0)
    if open_lines or open_cards:
        parts = []
        if open_lines:
            parts.append(f"{open_lines} open order line(s) ({', '.join(usage.get('orders') or [])})")
        if open_cards:
            parts.append(f"{open_cards} running job card(s) ({', '.join(str(n) for n in (usage.get('job_card_nos') or []) if n)})")
        raise HTTPException(
            status_code=409,
            detail=(
                "This live specification is still in use: " + " and ".join(parts) + ". "
                "Close those orders / job cards first, or clone the spec for new orders."
            ),
        )


def _enforce_live_qc_lock(spec: SpecificationSheet, current_user: dict, plant_id: str) -> None:
    """Approved tolerances on a live spec follow the live-spec rule (Owner only, nothing open on it).

    First-time setup is open to QC/Admin: a live spec that never had approved tolerances needs
    them before floor entries can be checked, and nothing running depends on them yet.
    """
    if str(spec.status or "").lower() not in {"approved", "trial"}:
        return
    current = spec.qc_profile if isinstance(spec.qc_profile, dict) else {}
    if str(current.get("status") or "").lower() != "approved" and not current.get("approved_snapshot"):
        return
    _enforce_live_spec_edit_lock(spec, current_user, plant_id)


@router.put("/{spec_id}", response_model=SpecResponse)
def update_spec(
    spec_id: uuid.UUID,
    payload: SpecUpdate,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin", "Owner"]))
):
    _validate_recipe_profile_limits(payload)
    merge_canonical_into_payload(payload)
    spec = db.query(SpecificationSheet).filter(
        SpecificationSheet.id == spec_id,
        SpecificationSheet.plant_id == plant_id
    ).first()
    if not spec:
        raise HTTPException(status_code=404, detail="Specification not found")
    if not spec.active:
        raise HTTPException(status_code=400, detail="Inactive specification versions are read-only")

    fingerprint = payload_fingerprint(payload)
    replayed = replay_or_conflict(
        db=db,
        plant_id=plant_id,
        operation_key=payload.save_operation_key,
        fingerprint=fingerprint,
    )
    if replayed is not None:
        return _serialize_spec(replayed)
    require_expected_revision(spec, payload.expected_revision)

    if spec.seasonal_model:
        raise HTTPException(status_code=409, detail="Use the seasonal document command for this specification")
    if spec.status == "draft":
        return _serialize_spec(
            _update_draft_in_place(
                spec=spec,
                payload=payload,
                plant_id=plant_id,
                db=db,
                fingerprint=fingerprint,
            )
        )
    if spec.status == "review":
        raise HTTPException(
            status_code=409,
            detail="Specification is under approval review. Return it to draft before editing.",
        )
    _enforce_live_spec_edit_lock(spec, current_user, plant_id)

    replacement = _replacement_spec_from_payload(
        previous=spec,
        payload=payload,
        plant_id=plant_id,
        current_user=current_user,
    )
    db.add(replacement)
    db.flush()

    spec.active = False
    if spec.status in {"draft", "trial", "approved"}:
        spec.status = "obsolete"

    _upsert_dynamic_values(
        replacement.id,
        _merged_dynamic_fields_for_replacement(spec, payload.dynamic_fields),
        plant_id,
        db,
    )
    _upsert_compat_dynamic_values(
        replacement.id,
        _compat_dynamic_values_from_payload(payload),
        plant_id=plant_id,
        db=db,
    )
    remember_save_operation(
        db=db,
        plant_id=plant_id,
        operation_key=payload.save_operation_key,
        fingerprint=fingerprint,
        spec_id=replacement.id,
    )

    db.commit()
    db.refresh(replacement)
    return _serialize_spec(replacement)


class QcProfileUpdate(BaseModel):
    qc_profile: Dict[str, Any]
    status: Optional[str] = None
    save_operation_key: Optional[str] = None
    expected_revision: Optional[int] = None


@router.put("/{spec_id}/qc-profile", response_model=SpecResponse)
def upsert_spec_qc_profile(
    spec_id: uuid.UUID,
    payload: QcProfileUpdate,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin", "Owner", "QC"])),
):
    _require_qc_author(current_user)
    spec = db.query(SpecificationSheet).filter(
        SpecificationSheet.id == spec_id,
        SpecificationSheet.plant_id == plant_id,
    ).first()
    if not spec:
        raise HTTPException(status_code=404, detail="Specification not found")
    if spec.seasonal_model:
        raise HTTPException(status_code=409, detail="Use seasonal global rules and customer/spec overlays for this specification")
    if not spec.active:
        raise HTTPException(status_code=400, detail="Inactive specification versions are read-only")
    if spec.status == "review":
        raise HTTPException(
            status_code=409,
            detail="Specification is under approval review. Return it to draft before editing quality parameters.",
        )
    _enforce_live_qc_lock(spec, current_user, plant_id)
    fingerprint = payload_fingerprint(payload)
    replayed = replay_or_conflict(
        db=db,
        plant_id=plant_id,
        operation_key=payload.save_operation_key,
        fingerprint=fingerprint,
    )
    if replayed is not None:
        return _serialize_spec(replayed)
    require_expected_revision(spec, payload.expected_revision)
    reject_qc_contractual_final(payload.qc_profile, spec)
    try:
        normalized = normalize_qc_profile(
            payload.qc_profile,
            previous=spec.qc_profile if isinstance(spec.qc_profile, dict) else None,
            mutating=True,
        )
    except QcProfileError as exc:
        raise HTTPException(status_code=400, detail={"code": exc.code, "message": exc.message}) from exc
    if payload.status == "approved":
        raise HTTPException(
            status_code=403,
            detail="Approved QC status requires the dedicated approve command. JSON save cannot self-approve.",
        )
    if notching_review_required(normalized, spec) and payload.status == "complete":
        raise HTTPException(
            status_code=400,
            detail={
                "code": "NOTCHING_REVIEW_REQUIRED",
                "message": "Unknown or changed notching cannot be completed. Decide applicability; do not store zero or skip automatically.",
            },
        )
    if payload.status in {"draft", "complete", "pending_review"}:
        normalized["status"] = payload.status
    spec.qc_profile = normalized
    bump_write_revision(spec)
    remember_save_operation(
        db=db,
        plant_id=plant_id,
        operation_key=payload.save_operation_key,
        fingerprint=fingerprint,
        spec_id=spec.id,
    )
    db.commit()
    db.refresh(spec)
    return _serialize_spec(spec)


class QcProfileApprovePayload(BaseModel):
    expected_revision: int


@router.post("/{spec_id}/qc-profile/approve", response_model=SpecResponse)
def approve_spec_qc_profile(
    spec_id: uuid.UUID,
    payload: QcProfileApprovePayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin", "Owner"])),
):
    _require_qc_approver(current_user)
    spec = db.query(SpecificationSheet).filter(
        SpecificationSheet.id == spec_id,
        SpecificationSheet.plant_id == plant_id,
    ).first()
    if not spec:
        raise HTTPException(status_code=404, detail="Specification not found")
    if spec.seasonal_model:
        raise HTTPException(status_code=409, detail="Use seasonal global rules and customer/spec overlays for this specification")
    _enforce_live_qc_lock(spec, current_user, plant_id)
    current = spec.qc_profile if isinstance(spec.qc_profile, dict) else {}
    current_revision = int(current.get("revision") or 1)
    if int(payload.expected_revision) != current_revision:
        raise HTTPException(
            status_code=409,
            detail={"code": "STALE_REVISION", "message": "QC profile revision changed since preview.", "current_revision": current_revision},
        )
    _approve_qc_profile_in_place(spec, current, current_user)
    bump_write_revision(spec)
    db.commit()
    db.refresh(spec)
    return _serialize_spec(spec)


def _qc_profile_bounds_complete(spec: SpecificationSheet) -> bool:
    """True when every required stage parameter has limits, whatever the saved status label."""
    current = spec.qc_profile if isinstance(spec.qc_profile, dict) else None
    if not current:
        return False
    if profile_status(current) == "approved":
        return True
    if notching_review_required(current, spec):
        return False
    return profile_status({**current, "status": "complete"}) in {"complete", "approved"}


def _approve_qc_profile_in_place(spec: SpecificationSheet, current: dict, current_user: dict) -> None:
    try:
        normalized = normalize_qc_profile(current, previous=current, mutating=True, allow_approved=True)
    except QcProfileError as exc:
        raise HTTPException(status_code=400, detail={"code": exc.code, "message": exc.message}) from exc
    if notching_review_required(normalized, spec):
        raise HTTPException(
            status_code=400,
            detail={
                "code": "NOTCHING_REVIEW_REQUIRED",
                "message": "Unknown or changed notching cannot be approved as NOT APPLICABLE or skipped.",
            },
        )
    computed = profile_status({**normalized, "status": "complete"})
    if computed not in {"complete", "approved"}:
        raise HTTPException(status_code=400, detail="QC profile is incomplete and cannot be approved.")
    normalized["status"] = "approved"
    normalized["approved_by"] = current_user.get("sub")
    normalized["approved_at"] = datetime.utcnow().isoformat()
    normalized["approved_snapshot"] = dict(normalized)
    spec.qc_profile = normalized


@router.post("/{spec_id}/submit-review")
def submit_spec_for_review(
    spec_id: uuid.UUID,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin", "Owner"])),
):
    spec = db.query(SpecificationSheet).filter(
        SpecificationSheet.id == spec_id,
        SpecificationSheet.plant_id == plant_id,
        SpecificationSheet.active == True,
    ).first()
    if not spec:
        raise HTTPException(status_code=404, detail="Specification not found")
    if spec.seasonal_model:
        raise HTTPException(status_code=409, detail="Use seasonal review for this specification")
    if spec.status == "review":
        return {"spec_id": str(spec.id), "status": "review", "message": "Specification is already under approval review"}
    if spec.status != "draft":
        raise HTTPException(status_code=409, detail="Only a saved draft can be submitted for review")

    recipe = db.query(RecipeHeader).filter(
        RecipeHeader.spec_id == spec.id,
        RecipeHeader.plant_id == plant_id,
        RecipeHeader.status == "trial",
    ).order_by(RecipeHeader.version.desc()).first()
    blockers: list[str] = []
    if not recipe or not recipe.layers:
        blockers.append("paper recipe is empty")
    else:
        distinct_papers = len({str(layer.paper_id) for layer in recipe.layers})
        if not spec_math.RECIPE_MIN_PAPERS <= distinct_papers <= spec_math.RECIPE_MAX_PAPERS:
            blockers.append(f"recipe must use {spec_math.RECIPE_MIN_PAPERS}-{spec_math.RECIPE_MAX_PAPERS} distinct papers")
        if not 1 <= len(recipe.layers) <= spec_math.RECIPE_MAX_PLIES:
            blockers.append(f"recipe must contain 1-{spec_math.RECIPE_MAX_PLIES} plies")

        if not blockers:
            tube_length = (
                (float(spec.length_min_mm) + float(spec.length_max_mm)) / 2.0
                if spec.length_min_mm is not None and spec.length_max_mm is not None
                else 0.0
            )
            id_mm = (
                (float(spec.id_min_mm) + float(spec.id_max_mm)) / 2.0
                if spec.id_min_mm is not None and spec.id_max_mm is not None
                else 0.0
            )
            preview = spec_math.compute_preview(
                mandrel_od_mm=id_mm,
                tube_length_mm=tube_length,
                papers=[
                    spec_math.RecipePaper(
                        paper_id=str(layer.paper_id),
                        gsm=float(layer.gsm_snapshot or 0.0),
                        bulk=float(layer.bulk_snapshot or 1.0),
                        ply_count=1,
                    )
                    for layer in recipe.layers
                ],
                target_dry_g=float(spec.target_tube_weight or 0.0),
                adhesive_percent=float(spec.adhesive_percent or spec_math.GLOBAL_ADHESIVE_PERCENT),
                parchment_percent=float(spec.parchment_percent or 0.0),
                moisture_loss_percent=float(spec.moisture_loss_percent or spec_math.GLOBAL_MOISTURE_LOSS_PERCENT),
                parchment_allowed=bool(spec.parchment_allowed),
            )
            if not preview.validation.delta_ok:
                blockers.append(
                    f"modeled dry weight variance {preview.validation.delta_g:+.2f} g exceeds +/-{spec_math.DELTA_ABS_G:.0f} g"
                )

    dynamic_map = _dynamic_field_map(spec)
    adhesive_components = _safe_json_loads(dynamic_map.get("adhesive_components_json"), [])
    if not isinstance(adhesive_components, list) or not adhesive_components:
        blockers.append("adhesive recipe is empty")
    else:
        if len(adhesive_components) > 6:
            blockers.append("adhesive recipe exceeds 6 components")
        ratio_total = sum(
            float(component.get("ratio_percent") or 0.0)
            for component in adhesive_components
            if isinstance(component, dict)
        )
        if abs(ratio_total - 100.0) > 0.01:
            blockers.append(f"adhesive component ratios must total 100% (found {ratio_total:g}%)")
    parchment_share = float(spec.parchment_percent or 0.0) if spec.parchment_allowed else 0.0
    total_additions = float(spec.adhesive_percent or spec_math.GLOBAL_ADHESIVE_PERCENT)
    if total_additions <= 0 or parchment_share > total_additions:
        blockers.append("parchment share cannot exceed total additions")
    missing_footer = [
        key for key in ("valid_upto", "prepared_by", "prepared_date", "sign_off_note")
        if not str(dynamic_map.get(key) or "").strip()
    ]
    if missing_footer:
        blockers.append(f"release footer is incomplete ({', '.join(missing_footer)})")
    if not _qc_profile_bounds_complete(spec):
        blockers.append(
            "stage QC tolerances are incomplete (set winding, oven and process limits and decide notching)"
        )
    blockers.extend(packing_blockers(dynamic_map))
    if blockers:
        raise HTTPException(status_code=409, detail="Review blockers: " + "; ".join(blockers))

    spec.status = "review"
    db.commit()
    return {"spec_id": str(spec.id), "status": "review", "message": "Specification submitted for approval review"}


class ApproveSpecPayload(BaseModel):
    recipe_id: Optional[uuid.UUID] = None

@router.post("/{spec_id}/approve")
def approve_spec(
    spec_id: uuid.UUID,
    payload: ApproveSpecPayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin"]))
):
    spec = db.query(SpecificationSheet).filter(
        SpecificationSheet.id == spec_id,
        SpecificationSheet.plant_id == plant_id
    ).first()
    if not spec:
        raise HTTPException(status_code=404, detail="Specification not found")
    if spec.seasonal_model:
        raise HTTPException(status_code=409, detail="Use seasonal approval for this specification")
    if spec.status != "review":
        raise HTTPException(status_code=409, detail="Owner approval requires a specification in review status")

    duplicate = db.query(SpecificationSheet).filter(
        SpecificationSheet.id != spec.id,
        SpecificationSheet.plant_id == plant_id,
        SpecificationSheet.active == True,
        SpecificationSheet.status == "approved",
        SpecificationSheet.tube_size_id == spec.tube_size_id,
        SpecificationSheet.required_cs == spec.required_cs,
        SpecificationSheet.target_tube_weight == spec.target_tube_weight,
    ).first()
    if duplicate:
        raise HTTPException(
            status_code=400,
            detail="An active approved spec already exists for this tube size + CS + target weight"
        )

    recipe = None
    if payload.recipe_id:
        recipe = db.query(RecipeHeader).filter(
            RecipeHeader.id == payload.recipe_id,
            RecipeHeader.spec_id == spec.id
        ).first()
    else:
        recipe = db.query(RecipeHeader).filter(
            RecipeHeader.spec_id == spec.id,
            RecipeHeader.status == "trial"
        ).order_by(RecipeHeader.version.desc()).first()

    if not recipe:
        raise HTTPException(status_code=400, detail="No trial recipe found for this specification")

    missing_packing = packing_blockers(_dynamic_field_map(spec))
    if missing_packing:
        raise HTTPException(
            status_code=409,
            detail={"code": "PACKING_INCOMPLETE", "message": "Approval blockers: " + "; ".join(missing_packing), "blockers": missing_packing},
        )

    # A live spec must carry an approved process-QC standard; otherwise job cards are
    # released with missing_qc_setup and stage inspections are blocked on the floor.
    # The Owner/Admin approving the spec is also the QC approver, so a bounds-complete
    # profile is approved in the same step.
    qc_current = spec.qc_profile if isinstance(spec.qc_profile, dict) else {}
    if profile_status(qc_current) != "approved":
        if not _qc_profile_bounds_complete(spec):
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "QC_PROFILE_INCOMPLETE",
                    "message": "Stage QC tolerances are incomplete. Return the spec to draft and complete winding, oven and process limits before approval.",
                },
            )
        _require_qc_approver(current_user)
        _approve_qc_profile_in_place(spec, qc_current, current_user)
        bump_write_revision(spec)
        db.flush()

    service = ApprovalService(db)
    result = service.approve_recipe(str(recipe.id), approved_by=current_user.get("sub"))
    db.commit()
    return result


@router.post("/{spec_id}/obsolete")
def obsolete_spec(
    spec_id: uuid.UUID,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Admin", "Owner"]))
):
    spec = db.query(SpecificationSheet).filter(
        SpecificationSheet.id == spec_id,
        SpecificationSheet.plant_id == plant_id
    ).first()
    if not spec:
        raise HTTPException(status_code=404, detail="Specification not found")
        
    service = ApprovalService(db)
    return service.obsolete_spec(str(spec_id))
