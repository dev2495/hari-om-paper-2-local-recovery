from __future__ import annotations

import logging

from collections import defaultdict
from copy import deepcopy
from datetime import date, datetime, timedelta
import csv
import hashlib
import io
import json
import math
import os
import re
from typing import Any, Optional
import uuid
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import String, and_, cast, func, or_
from sqlalchemy.orm import Session, selectinload

from ..config import get_settings
from ..database import get_db
from contextvars import ContextVar
from ..job_card_numbering import allocate_child_job_card_no, allocate_job_card_no
from ..lifecycle_rules import BAMBOO_STAGES, OUTPUT_TOLERANCE, missed_slot_deadline, planned_in_stage_units, shift_business_date, shift_slot, within_output_tolerance
from ..models import (
    AuditEvent,
    Dispatch,
    JobCard,
    JobCardShortClose,
    JobCardStage,
    JobCardStageSegment,
    MachineStageCapacityProfile,
    MonthlyMaterialProvisional,
    PackingRecord,
    PLANT_A_UUID,
    PLANT_B_UUID,
    QualityHold,
    QualityInspection,
    SalesOrder,
    ShiftMaterialLedger,
    StageQueueOrder,
)
from ..quality_eval import (
    apply_qc_setup_marker,
    non_waivable_release_detail,
    evaluate_job_stage,
    evaluate_stage_quality,
    instrument_not_ready_detail,
    instrument_readiness_for_snapshot,
    missing_qc_setup_blocks_checkpoint,
    missing_qc_setup_detail,
    submission_error,
)
from ..pending_by_order import summarize_job_cards_by_sales_order
from ..due_risk import (
    DUE_RISK_OVERDUE,
    DUE_RISK_PRIORITY,
    classify_due_risk,
    due_risk_label,
    is_open_job_status,
    overdue_label,
    plant_today,
    priority_window,
)
from ..schemas.planning import (
    AssignMachinePayload,
    StageOutputBatchPayload,
    BoardMovePayload,
    JobCardAggregatesResponse,
    JobCardCreate,
    JobCardPlannerSummary,
    JobCardPlanningDetail,
    JobCardPlanningStage,
    JobCardStageCount,
    JobCardStageSegmentResponse,
    JobCardResponse,
    PendingJobCardByOrderItem,
    PendingJobCardByOrderResponse,
    PlanningBoardLane,
    PlanningBoardMachineConstraint,
    PlanningBoardResponse,
    PlanningBoardStageView,
    PlanningBoardStageSummary,
    PlanningShift,
    PlanningQueueResponse,
    PlanningSuggestion,
    QueueJobCardItem,
    QueueMachineBucket,
    ReorderQueuePayload,
    ReleasePreflightLineResult,
    ReleasePreflightPayload,
    ReleasePreflightResponse,
    ReleaseSyncLineResult,
    ReleaseSyncPayload,
    ReleaseSyncResponse,
    SalesOrderCreate,
    SalesOrderResponse,
    StageActionResponse,
    StageSegmentSplitPayload,
    StageOutputPayload,
)
from ..utils.auth import get_current_plant, get_current_plant_scope, require_role

logger = logging.getLogger(__name__)
router = APIRouter(tags=["planning"])
settings = get_settings()

STAGE_SEQUENCE = ["SLITTING", "WINDER", "OVEN", "PROCESS", "PACKING", "QC", "DISPATCH"]
PLANT_TIMEZONE = ZoneInfo("Asia/Kolkata")
OVEN_BATCH_MIN_HOURS = 5.0
OVEN_BATCH_MAX_HOURS = 6.0
NOTCH_TOOL_FIELD_CATEGORY_MAP = {
    "notch_type": ("NOTCH", "Notch"),
    "notching_blade": ("BLADE", "Blade"),
    "notching_holder": ("HOLDER", "Holder"),
    "v_flat": ("V_FLAT", "V + Flat"),
    "punch": ("PUNCH", "Punch"),
}
STAGE_TO_MACHINE_DEPARTMENT = {
    "SLITTING": "SLITTING",
    "WINDER": "WINDER",
    "OVEN": "OVEN",
    "PROCESS": "PROCESS",
    "PACKING": "PACKING",
}
STAGE_DEFAULT_CAPACITY_UNITS = {
    "SLITTING": "REELS_PER_DAY",
    "WINDER": "METERS_PER_DAY",
    "OVEN": "BATCHES_PER_DAY",
    "PROCESS": "TUBES_PER_DAY",
    "PACKING": "TUBES_PER_DAY",
    "QC": "TUBES_PER_DAY",
    "DISPATCH": "TUBES_PER_DAY",
}
QC_BLOCKING_STATUSES = {"HOLD"}
_CLAIMED_GOOD_STOCK_LABELS = {"UNRESTRICTED", "RELEASED", "GOOD", "AVAILABLE", "PASS", "FREE"}
_CLAIMED_GOOD_ELIGIBILITY = {"UNRESTRICTED", "RELEASED", "ELIGIBLE", "PASS", "GOOD"}


def _restricted_stock_actuals(actuals: Optional[dict[str, Any]]) -> dict[str, Any]:
    payload = dict(actuals or {})
    claimed_status = str(payload.get("stock_status") or "").strip().upper()
    claimed_disposition = str(payload.get("disposition") or "").strip().upper()
    claimed_eligibility = str(payload.get("eligibility") or "").strip().upper()
    payload["stock_status"] = "QC_HOLD"
    payload["eligibility"] = "BLOCKED"
    payload["quality_review_pending"] = True
    payload["physical_output_recorded"] = True
    payload["failed_qty_labelled_good"] = False
    if (
        claimed_status in _CLAIMED_GOOD_STOCK_LABELS
        or claimed_disposition in _CLAIMED_GOOD_STOCK_LABELS
        or claimed_eligibility in _CLAIMED_GOOD_ELIGIBILITY
    ):
        payload["disposition"] = "HOLD"
        payload["client_good_label_rejected"] = True
    elif claimed_disposition:
        payload["disposition"] = claimed_disposition
    return payload


def _active_hold_summaries(holds: list[QualityHold]) -> list[dict[str, Any]]:
    return [
        {
            "id": str(hold.id),
            "stage": hold.stage_type,
            "reason": hold.reason,
            "status": hold.status,
            "created_by": hold.created_by,
        }
        for hold in holds
    ]


PROCESS_QC_STAGES = {"SLITTING", "WINDER", "OVEN", "PROCESS", "PACKING"}
FINAL_SPEC_QC_STAGE = "QC"
FINAL_SPEC_QC_FIELDS = [
    ("ID", "id", "id_min_mm", "id_max_mm"),
    ("OD", "od", "od_min_mm", "od_max_mm"),
    ("Length", "length", "length_min_mm", "length_max_mm"),
    ("Weight", "weight", "weight_min_g", "weight_max_g"),
    ("CS", "cs", "cs_min_n", "cs_max_n"),
]
WINDER_METER_CAPACITY_UNIT = "METERS_PER_DAY"
WINDER_BAMBOO_CAPACITY_UNIT = "BAMBOOS_PER_DAY"
CAPACITY_SPLIT_STAGES = {"WINDER", "PROCESS", "OVEN"}
MISSING_CAPACITY_POLICY_WARNING = "No capacity is set for this machine and shift, so the fit was not checked."
CLOSED_DATE_WARNING = "This day is a plant holiday; work planned here is flagged."


def _machine_code(machine: Optional[dict[str, Any]], fallback: str = "this machine") -> str:
    """How a machine is named in a message: its code (W-01), else its name. Never an id fragment."""
    machine = machine or {}
    return str(machine.get("code") or "").strip() or str(machine.get("name") or "").strip() or fallback


def _machine_title(machine: Optional[dict[str, Any]], fallback: str = "this machine") -> str:
    """Code and name on first mention: "W-01 (Winder 1)"; just the code when the name adds nothing."""
    machine = machine or {}
    code = str(machine.get("code") or "").strip()
    name = str(machine.get("name") or "").strip()
    if code and name and name.upper() != code.upper():
        return f"{code} ({name})"
    return code or name or fallback


_MACHINE_LOOKUP_CACHE: dict[str, tuple[float, dict[str, dict[str, Any]]]] = {}


def _stage_machine_lookup(stage: str, token: str, plant_id: str) -> dict[str, dict[str, Any]]:
    """{machine_id: machine} for one stage's machines, cached a minute per plant (messages only; never raises)."""
    import time as _time

    key = f"{plant_id}:{stage}"
    cached = _MACHINE_LOOKUP_CACHE.get(key)
    if cached and _time.monotonic() - cached[0] < 60:
        return cached[1]
    try:
        rows = _fetch_stage_machines(stage, token, plant_id)
    except Exception:  # pragma: no cover - a message falls back to plain words
        rows = []
    lookup = {str(row.get("id")): row for row in rows or [] if row.get("id")}
    if lookup:
        _MACHINE_LOOKUP_CACHE[key] = (_time.monotonic(), lookup)
    return lookup


def _winder_override_warning(
    job_card: JobCard,
    machine_id: Optional[uuid.UUID],
    *,
    release_machine: Optional[dict[str, Any]] = None,
    planned_machine: Optional[dict[str, Any]] = None,
) -> Optional[str]:
    """Plain words when the planner uses another winder than the one chosen at release (a flag, never a block)."""
    if machine_id is None:
        return None
    planned = _machine_title(planned_machine, "another winder")
    assigned_winder = job_card.assigned_winder_machine_id
    if assigned_winder is None:
        return f"No winder was chosen at release; planned on {planned}."
    if str(assigned_winder) != str(machine_id):
        return f"Released for {_machine_title(release_machine, 'another winder')}, planned on {planned}."
    return None


def _winder_override_for(job_card: JobCard, machine_id: Optional[uuid.UUID], token: str, plant_id: str,
                         planned_machine: Optional[dict[str, Any]] = None) -> Optional[str]:
    """``_winder_override_warning`` with both winders named from the machine master."""
    if machine_id is None:
        return None
    if job_card.assigned_winder_machine_id is not None and str(job_card.assigned_winder_machine_id) == str(machine_id):
        return None
    lookup = _stage_machine_lookup("WINDER", token, plant_id)
    return _winder_override_warning(
        job_card,
        machine_id,
        release_machine=lookup.get(str(job_card.assigned_winder_machine_id)) if job_card.assigned_winder_machine_id else None,
        planned_machine=planned_machine or lookup.get(str(machine_id)),
    )
SHIFT_CALENDAR = [
    {"code": "SHIFT_A", "label": "Shift A", "capacity_share": 1.0},
    {"code": "SHIFT_B", "label": "Shift B", "capacity_share": 1.0},
]
MACHINE_BLOCKING_STATUSES = {"MAINT", "DOWN"}
VIRTUAL_STAGE_CAPACITY = {
    "QC": 12000.0,
    "DISPATCH": 12000.0,
}


def _normalize_stage(stage: str) -> str:
    normalized = stage.strip().upper()
    if normalized not in STAGE_SEQUENCE:
        raise HTTPException(
            status_code=400,
            detail="stage must be one of SLITTING, WINDER, OVEN, PROCESS, PACKING, QC, DISPATCH",
        )
    return normalized


def _next_stage(stage: str, stage_sequence: Optional[list[str]] = None) -> str:
    sequence = list(stage_sequence or STAGE_SEQUENCE)
    if stage not in sequence:
        raise HTTPException(status_code=400, detail=f"Invalid stage '{stage}'")
    index = sequence.index(stage)
    if index == len(sequence) - 1:
        return "DONE"
    return sequence[index + 1]


def _stage_index(stage: str) -> int:
    if stage not in STAGE_SEQUENCE:
        raise HTTPException(status_code=400, detail=f"Invalid stage '{stage}'")
    return STAGE_SEQUENCE.index(stage)


def _routing_stages_from_snapshot(spec_snapshot: dict[str, Any]) -> list[str]:
    if bool(spec_snapshot.get("operational_requires_slitting") or spec_snapshot.get("requires_slitting")):
        return list(STAGE_SEQUENCE)
    return [stage for stage in STAGE_SEQUENCE if stage != "SLITTING"]


def _shift_codes() -> list[str]:
    return [str(item["code"]) for item in SHIFT_CALENDAR]


def _shift_share(shift_code: Optional[str]) -> float:
    normalized = str(shift_code or "SHIFT_A").upper()
    for item in SHIFT_CALENDAR:
        if item["code"] == normalized:
            return float(item["capacity_share"])
    return 1.0


def _shift_label(shift_code: Optional[str]) -> str:
    normalized = str(shift_code or "SHIFT_A").upper()
    for item in SHIFT_CALENDAR:
        if item["code"] == normalized:
            return str(item["label"])
    return normalized.replace("_", " ")


def _sorted_stage_rows(stages: list[JobCardStage]) -> list[JobCardStage]:
    return sorted(stages, key=lambda item: _stage_sort_key(item.stage_type))


def _to_uuid(value: str, field: str = "plant_id") -> uuid.UUID:
    normalized = str(value or "").strip().upper()
    if normalized in {"PLANT_A", "PLANT-1", "PLANT_1", "PLANT1"}:
        return PLANT_A_UUID
    if normalized in {"PLANT_B", "PLANT-2", "PLANT_2", "PLANT2"}:
        return PLANT_B_UUID
    try:
        return uuid.UUID(str(value))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid {field}: {value}") from exc


def _nullable_uuid(value: Any) -> Optional[uuid.UUID]:
    if value in (None, ""):
        return None
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def _optional_positive_float(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _fetch_spec(
    spec_id: uuid.UUID,
    token: str,
    plant_id: str,
    require_approved_active: bool = True,
) -> dict[str, Any]:
    with httpx.Client(timeout=10.0) as client:
        response = client.get(
            f"{settings.SPEC_SERVICE_URL}/specs/{spec_id}",
            headers={"Authorization": f"Bearer {token}", "X-Plant-ID": plant_id},
        )
    if response.status_code != 200:
        raise HTTPException(status_code=400, detail="Unable to validate specification")
    spec = response.json()
    if require_approved_active:
        status = str(spec.get("status", "")).lower()
        if status != "approved" or not bool(spec.get("active", False)):
            raise HTTPException(status_code=400, detail="Specification must be approved and active")
    return spec


def _seasonal_release_blockers(spec_id: str, token: str, plant_id: str) -> list[str]:
    try:
        with httpx.Client(timeout=10.0) as client:
            response = client.get(
                f"{settings.SPEC_SERVICE_URL}/specs/{spec_id}/release-readiness",
                headers={"Authorization": f"Bearer {token}", "X-Plant-ID": plant_id},
            )
    except httpx.HTTPError:
        return ["could not confirm specification readiness; try again"]
    if response.status_code != 200:
        return ["could not confirm specification readiness; try again"]
    body = response.json()
    return [] if body.get("ready") else [str(item) for item in (body.get("blockers") or ["not ready"])]


def _fetch_machine(machine_id: uuid.UUID, token: str, plant_id: str) -> dict[str, Any]:
    with httpx.Client(timeout=10.0) as client:
        response = client.get(
            f"{settings.MASTERDATA_SERVICE_URL}/master/machines/{machine_id}",
            headers={"Authorization": f"Bearer {token}", "X-Plant-ID": plant_id},
        )
    if response.status_code != 200:
        raise HTTPException(status_code=400, detail="Unable to validate machine")
    return response.json()


def _fetch_stage_machines(stage: str, token: str, plant_id: str) -> list[dict[str, Any]]:
    department = STAGE_TO_MACHINE_DEPARTMENT.get(stage)
    if not department:
        return []
    with httpx.Client(timeout=10.0) as client:
        response = client.get(
            f"{settings.MASTERDATA_SERVICE_URL}/master/machines/",
            headers={"Authorization": f"Bearer {token}", "X-Plant-ID": plant_id},
            params={"department": department},
        )
    if response.status_code != 200:
        raise HTTPException(status_code=400, detail="Unable to load machine lanes")
    return response.json() or []


def _fetch_sales_order(order_id: uuid.UUID, token: str, plant_id: str) -> dict[str, Any]:
    with httpx.Client(timeout=10.0) as client:
        response = client.get(
            f"{settings.SALES_SERVICE_URL}/sales-orders/{order_id}",
            headers={"Authorization": f"Bearer {token}", "X-Plant-ID": plant_id},
        )
    if response.status_code != 200:
        raise HTTPException(status_code=400, detail="Unable to validate sales order")
    return response.json()


def _sync_sales_release_lot_job_card(release_lot_id: uuid.UUID, job_card_id: uuid.UUID, token: str, plant_id: str) -> None:
    with httpx.Client(timeout=10.0) as client:
        response = client.post(
            f"{settings.SALES_SERVICE_URL}/sales-orders/release-lots/{release_lot_id}/sync-job-card",
            headers={"Authorization": f"Bearer {token}", "X-Plant-ID": plant_id},
            json={"job_card_id": str(job_card_id)},
        )
    if response.status_code >= 400:
        raise HTTPException(status_code=400, detail="Unable to sync sales release lot with job card")


def _fetch_recipes_for_spec(spec_id: uuid.UUID, token: str, plant_id: str) -> list[dict[str, Any]]:
    with httpx.Client(timeout=10.0) as client:
        response = client.get(
            f"{settings.SPEC_SERVICE_URL}/recipes/spec/{spec_id}",
            headers={"Authorization": f"Bearer {token}", "X-Plant-ID": plant_id},
        )
    if response.status_code != 200:
        return []
    return response.json() or []


def _fetch_spec_calculation(path: str, token: str, plant_id: str, params: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    with httpx.Client(timeout=10.0) as client:
        response = client.get(
            f"{settings.SPEC_SERVICE_URL}{path}",
            params=params or None,
            headers={"Authorization": f"Bearer {token}", "X-Plant-ID": plant_id},
        )
    if response.status_code != 200:
        return {}
    data = response.json()
    return data if isinstance(data, dict) else {}


def _json_hash(value: Any) -> str:
    blob = json.dumps(value, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _fetch_paper_catalog_for_theory(token: str, plant_id: str) -> dict[str, dict[str, Any]]:
    with httpx.Client(timeout=15.0) as client:
        response = client.get(
            f"{settings.MASTERDATA_SERVICE_URL}/master/papers/",
            headers={"Authorization": f"Bearer {token}", "X-Plant-ID": plant_id},
        )
    if response.status_code != 200:
        return {}
    rows = response.json() or []
    return {str(row.get("id") or ""): row for row in rows}


def _fetch_adhesive_catalog_for_theory(token: str, plant_id: str) -> dict[str, dict[str, Any]]:
    """Adhesive masters by id: the stock item of an adhesive carries the master's internal code."""
    try:
        with httpx.Client(timeout=15.0) as client:
            response = client.get(
                f"{settings.MASTERDATA_SERVICE_URL}/master/adhesives/",
                headers={"Authorization": f"Bearer {token}", "X-Plant-ID": plant_id},
            )
    except httpx.HTTPError:
        return {}
    if response.status_code != 200:
        return {}
    rows = response.json() or []
    return {str(row.get("id") or ""): row for row in rows if isinstance(row, dict)}


def _fetch_inventory_item_catalog_for_theory(token: str, plant_id: str) -> list[dict[str, Any]]:
    with httpx.Client(timeout=15.0) as client:
        response = client.get(
            f"{settings.INVENTORY_SERVICE_URL}/items/",
            headers={"Authorization": f"Bearer {token}", "X-Plant-ID": plant_id},
        )
    if response.status_code != 200:
        return []
    rows = response.json()
    return rows if isinstance(rows, list) else []


def _find_inventory_item_match(
    *,
    inventory_items: list[dict[str, Any]],
    item_type: str,
    exact_codes: Optional[list[str]] = None,
    loose_tokens: Optional[list[str]] = None,
) -> Optional[dict[str, Any]]:
    normalized_type = str(item_type or "").strip().upper()
    exact = [str(value or "").strip().upper() for value in (exact_codes or []) if str(value or "").strip()]
    loose = [str(value or "").strip().upper() for value in (loose_tokens or []) if str(value or "").strip()]

    typed_items = [row for row in inventory_items if str(row.get("type") or "").strip().upper() == normalized_type]
    if not typed_items:
        return None

    for candidate in typed_items:
        candidate_code = str(candidate.get("item_code") or "").strip().upper()
        if candidate_code and candidate_code in exact:
            return candidate

    if len(typed_items) == 1:
        return typed_items[0]

    if not loose:
        return None

    matches: list[dict[str, Any]] = []
    for candidate in typed_items:
        haystack = " ".join(
            [
                str(candidate.get("item_code") or "").strip().upper(),
                str(candidate.get("name") or "").strip().upper(),
            ]
        )
        if all(token in haystack for token in loose):
            matches.append(candidate)
    return matches[0] if len(matches) == 1 else None


def _card_live_boxes(job_card: JobCard) -> list:
    """The card's packed boxes (box cards, owner decision 2026-11-01); [] for cards packed the old way."""
    from sqlalchemy.orm import object_session
    from ..entry_models import FgBox
    try:
        session = object_session(job_card)
    except Exception:  # a plain object (tests, previews) has no session and no boxes
        return []
    if session is None or getattr(job_card, "id", None) is None:
        return []
    try:
        return session.query(FgBox).filter(FgBox.job_card_id == job_card.id, FgBox.status != "VOID").order_by(FgBox.seq_no).all()
    except Exception:
        return []


def _job_card_produced_qty_for_theory(job_card: JobCard) -> float:
    boxes = _card_live_boxes(job_card)
    if boxes:
        # Box cards: the theory follows what is actually packed in boxes.
        return float(sum(int(box.qty or 0) for box in boxes))
    packing_record = getattr(job_card, "packing_record", None)
    if packing_record and float(getattr(packing_record, "total_packed_qty", 0.0) or 0.0) > 0:
        return float(packing_record.total_packed_qty or 0.0)

    best_stage_index = -1
    best_qty = 0.0
    stage_order = {"SLITTING": 0, "WINDER": 1, "OVEN": 2, "PROCESS": 3, "PACKING": 4, "QC": 5, "DISPATCH": 6}
    for stage_row in getattr(job_card, "stages", []) or []:
        qty = float(stage_row.output_qty or 0.0)
        if qty <= 0:
            continue
        score = stage_order.get(str(stage_row.stage_type or "").upper(), -1)
        if score > best_stage_index or (score == best_stage_index and qty > best_qty):
            best_stage_index = score
            best_qty = qty
    return best_qty


def _parchment_item_code(color: str) -> str:
    """Older colour-only stock code (PARCHMENT-<COLOUR>); kept for colours without a vendor."""
    return ("PARCHMENT-" + re.sub(r"[^A-Z0-9]+", "-", color.strip().upper()).strip("-"))[:50]


def _parchment_stock_code(color: str, vendor_name: str = "", vendor_id: str = "") -> str:
    """PARCH-<COLOUR>-<VENDOR>: the same rule as the BFF masters sync (apps/bff-api master_items.parchment_item_code)."""
    import hashlib

    def slug(value: str) -> str:
        return re.sub(r"[^A-Z0-9]+", "-", str(value or "").strip().upper()).strip("-")

    color_slug = slug(color) or "COLOR"
    vendor_slug = slug(vendor_name) or (slug(str(vendor_id)[:8]) if vendor_id else "")
    if not vendor_slug:
        return f"PARCHMENT-{color_slug}"[:50]
    candidate = f"PARCH-{color_slug}-{vendor_slug}"
    if len(candidate) <= 50:
        return candidate
    suffix = hashlib.sha1(f"{color_slug}|{vendor_slug}|{vendor_id}".encode()).hexdigest()[:6].upper()
    return f"PARCH-{color_slug[:22].rstrip('-')}-{vendor_slug[:12].rstrip('-')}-{suffix}"[:50]


def _packaging_theory_rows(
    *,
    job_card: JobCard,
    inventory_items: list[dict[str, Any]],
    produced_qty: float,
) -> list[dict[str, Any]]:
    """Packing material consumed by the card, from its spec sheet (client rule 2026-10-18:
    packing is not a floor step; boxes, plastic and fadda are consumed from the spec).

    Boxes = good pieces / Qty per box (rounded up); plastic and fadda = boxes x per-box count.
    Posted in the stock item's unit: pieces for PCS items, pieces x unit weight for KG items."""
    spec_snapshot = dict(getattr(job_card, "spec_snapshot", {}) or {})
    boxes = _card_live_boxes(job_card)
    if boxes:
        return _box_packaging_theory_rows(boxes=boxes, inventory_items=inventory_items, produced_qty=produced_qty)
    packing = getattr(job_card, "packing_record", None)
    consumption = dict(((getattr(packing, "snapshot", None) or {}).get("packaging_consumption")) or {})
    if not consumption and produced_qty > 0:
        consumption = _packing_consumption_snapshot(packed_qty=produced_qty, spec_snapshot=spec_snapshot)
    by_code = {str(row.get("item_code") or "").strip().upper(): row for row in inventory_items}
    lines = [
        ("Box", consumption.get("box_code"), int(consumption.get("box_count") or 0), _snapshot_float(spec_snapshot.get("box_unit_weight_kg")) or 0.0),
        ("Plastic sheet", (consumption.get("plastic") or {}).get("sku"), int((consumption.get("plastic") or {}).get("consumed_pcs") or 0), float((consumption.get("plastic") or {}).get("unit_weight_kg") or 0.0)),
        ("Fadda", (consumption.get("fadda") or {}).get("sku"), int((consumption.get("fadda") or {}).get("consumed_pcs") or 0), float((consumption.get("fadda") or {}).get("unit_weight_kg") or 0.0)),
    ]
    rows: list[dict[str, Any]] = []
    for label, code, pieces, unit_weight in lines:
        item_code = str(code or "").strip().upper()
        if not item_code or pieces <= 0:
            continue
        item = by_code.get(item_code) or {}
        in_kg = str(item.get("uom") or "PCS").upper() == "KG"
        warnings = []
        if in_kg and unit_weight <= 0:
            # Never dropped silently (owner decision 5, 2026-11-01): kept in pieces with a warning.
            warnings.append(f"{item_code} is stocked in kg but has no unit weight; theory kept in pieces")
            in_kg = False
        if not item:
            warnings.append(f"{label} {item_code} is not a stock item")
        quantity = round(pieces * unit_weight, 6) if in_kg else float(pieces)
        rows.append({
            "item_code": item_code,
            "item_name": str(item.get("name") or f"{label} {code}").strip(),
            "provisional_theory_consumption_kg": quantity,
            "advisory_allocated_order_qty": round(produced_qty, 4),
            "unit": "KG" if in_kg else "PCS",
            "pieces": pieces,
            **({"warnings": warnings} if warnings else {}),
        })
    return rows


def _box_packaging_theory_rows(*, boxes: list, inventory_items: list[dict[str, Any]], produced_qty: float) -> list[dict[str, Any]]:
    """Packing theory of a box card: one box per packed box, plastic / fadda x per-box count, kg from the
    Packaging masters' weights. A line that cannot be counted is posted in pieces with a warning (never dropped)."""
    from ..boxes import card_packaging_totals
    totals = card_packaging_totals(boxes)
    by_code = {str(row.get("item_code") or "").strip().upper(): row for row in inventory_items}
    rows: list[dict[str, Any]] = []
    labels = {"BOX": "Box", "PLASTIC": "Plastic sheet", "FADDA": "Fadda"}
    for line in totals["lines"]:
        code = str(line.get("code") or "").strip().upper()
        pieces = float(line.get("pcs") or 0)
        if not code or pieces <= 0:
            continue
        item = by_code.get(code)
        warnings = []
        in_kg = str((item or {}).get("uom") or "PCS").upper() == "KG"
        weight = float(line.get("unit_weight_kg") or 0)
        if item is None:
            warnings.append(f"{labels.get(line.get('kind'), 'Packing')} {code} is not a stock item; theory kept in pieces")
        if in_kg and weight <= 0:
            warnings.append(f"{code} is stocked in kg but has no unit weight; theory kept in pieces")
        quantity = round(pieces * weight, 6) if in_kg and weight > 0 else pieces
        rows.append({
            "item_code": code,
            "item_name": str((item or {}).get("name") or f"{labels.get(line.get('kind'), 'Packing')} {code}").strip(),
            "provisional_theory_consumption_kg": quantity,
            "advisory_allocated_order_qty": round(produced_qty, 4),
            "unit": "KG" if in_kg and weight > 0 else "PCS",
            "pieces": pieces,
            "box_count": totals["box_count"],
            # The boxes this row already counts: a per-box posting never adds a box twice (issue #13).
            "box_ids": [str(box.id) for box in boxes if getattr(box, "status", None) != "VOID" and getattr(box, "id", None) is not None],
            **({"warnings": warnings} if warnings else {}),
        })
    if totals["warnings"] and rows:
        # Spec gaps (no box code, plastic with no SKU …) stay on each box and on the card; the first row carries them.
        rows[0]["packing_warnings"] = totals["warnings"]
    return rows


def _build_provisional_material_rows_for_job_card(
    *,
    job_card: JobCard,
    paper_catalog: dict[str, dict[str, Any]],
    inventory_items: list[dict[str, Any]],
    adhesive_catalog: Optional[dict[str, dict[str, Any]]] = None,
) -> list[dict[str, Any]]:
    material_snapshot = dict(getattr(job_card, "material_plan_snapshot", {}) or {})
    bom_snapshot = dict(material_snapshot.get("bom_snapshot") or material_snapshot.get("theoretical_consumption") or {})
    paper_rows = list((((bom_snapshot.get("raw_materials") or {}).get("papers")) or []))
    adhesive_rows = list(((((bom_snapshot.get("raw_materials") or {}).get("adhesives")) or {}).get("components")) or [])
    parchment_row = dict((((bom_snapshot.get("raw_materials") or {}).get("parchment")) or {}))
    produced_qty = _job_card_produced_qty_for_theory(job_card)
    packaging_rows = _packaging_theory_rows(job_card=job_card, inventory_items=inventory_items, produced_qty=produced_qty)
    if not paper_rows and not adhesive_rows and not parchment_row:
        return packaging_rows

    planned_output_qty = float(material_snapshot.get("planned_output_qty") or getattr(job_card, "planned_qty", 0.0) or 0.0)
    if produced_qty <= 0 or planned_output_qty <= 0:
        return packaging_rows

    raw_ratio = produced_qty / planned_output_qty
    theory_capped = raw_ratio > 1.5
    ratio = max(0.0, min(1.5, raw_ratio))
    target_bamboo_count = material_snapshot.get("target_bamboo_count")
    pcs_per_bamboo = material_snapshot.get("pcs_per_bamboo")
    provisional_bamboo_count = None
    try:
        if target_bamboo_count:
            provisional_bamboo_count = float(target_bamboo_count) * ratio
        elif pcs_per_bamboo:
            provisional_bamboo_count = produced_qty / max(float(pcs_per_bamboo), 1.0)
    except (TypeError, ValueError):
        provisional_bamboo_count = None
    if not provisional_bamboo_count or provisional_bamboo_count <= 0:
        return packaging_rows

    aggregated: dict[str, dict[str, Any]] = {}
    cap_warning = (
        f"Produced qty ({produced_qty:g}) exceeded 150% of planned qty ({planned_output_qty:g}); "
        "RM theory ratio was capped at 1.5x — verify Job Card quantities."
        if theory_capped
        else None
    )

    def accumulate(item_code: str, item_name: Optional[str], weight_kg: float) -> None:
        normalized_code = str(item_code or "").strip().upper()
        if not normalized_code:
            return
        if weight_kg <= 0:
            return
        bucket = aggregated.setdefault(
            normalized_code,
            {
                "item_code": normalized_code,
                "item_name": item_name,
                "provisional_theory_consumption_kg": 0.0,
                "advisory_allocated_order_qty": round(produced_qty, 4),
                **({"warnings": [cap_warning], "theory_capped_at_150pct": True} if cap_warning else {}),
            },
        )
        if item_name and not bucket.get("item_name"):
            bucket["item_name"] = item_name
        bucket["provisional_theory_consumption_kg"] = round(
            float(bucket["provisional_theory_consumption_kg"] or 0.0) + weight_kg,
            6,
        )

    for paper_row in paper_rows:
        paper_id = str(paper_row.get("paper_id") or "")
        catalog_row = paper_catalog.get(paper_id, {})
        catalog_code = str(catalog_row.get("code") or paper_id or "UNKNOWN").strip().upper()
        gsm_value = paper_row.get("gsm")
        gsm_token = ""
        try:
            if gsm_value is not None:
                gsm_token = str(int(round(float(gsm_value))))
        except (TypeError, ValueError):
            gsm_token = ""
        inventory_match = _find_inventory_item_match(
            inventory_items=inventory_items,
            item_type="RAW_PAPER",
            exact_codes=[catalog_code],
            loose_tokens=[gsm_token] if gsm_token else None,
        )
        item_code = catalog_code or str((inventory_match or {}).get("item_code") or "UNKNOWN").strip().upper() or "UNKNOWN"
        item_name_parts = [
            str((inventory_match or {}).get("name") or "").strip(),
            str(catalog_row.get("variety") or "").strip() if not inventory_match else "",
            f"GSM {catalog_row.get('gsm')}" if catalog_row.get("gsm") is not None and not inventory_match else "",
        ]
        item_name = " · ".join([part for part in item_name_parts if part]) or None
        accumulate(
            item_code,
            item_name,
            round(float(paper_row.get("weight_kg") or 0.0) * provisional_bamboo_count, 6),
        )

    for adhesive_row in adhesive_rows:
        component_name = str(adhesive_row.get("name") or "").strip() or "Adhesive"
        # The adhesive's own stock item (master internal code) is what the floor issues and the stock
        # count counts, so theory posts there (client 2026-10-25: reconcile issue vs theory vs count).
        master = (adhesive_catalog or {}).get(str(adhesive_row.get("adhesive_id") or ""))
        master_code = str(adhesive_row.get("item_code") or (master or {}).get("internal_code") or (master or {}).get("code") or "").strip().upper()
        stock_item = next((row for row in inventory_items if master_code and str(row.get("item_code") or "").strip().upper() == master_code), None)
        if stock_item:
            accumulate(
                master_code,
                str(stock_item.get("name") or component_name).strip() or None,
                round(float(adhesive_row.get("weight_kg") or 0.0) * provisional_bamboo_count, 6),
            )
            continue
        normalized_name = component_name.upper().replace(" ", "").replace("-", "")
        adhesive_code = next(
            (
                token
                for token in ["20100", "30100", "30101", "TL4LV"]
                if token in normalized_name
            ),
            None,
        )
        inventory_match = _find_inventory_item_match(
            inventory_items=inventory_items,
            item_type="ADHESIVE",
            exact_codes=[adhesive_code] if adhesive_code else None,
            loose_tokens=[adhesive_code] if adhesive_code else [component_name.upper()],
        )
        item_code = str(adhesive_code or component_name).strip().upper().replace(" ", "_")
        item_name = str((inventory_match or {}).get("name") or component_name).strip() or None
        accumulate(
            item_code,
            item_name,
            round(float(adhesive_row.get("weight_kg") or 0.0) * provisional_bamboo_count, 6),
        )

    # The approved recipe only allows parchment (COMM-08); the order line decides whether it is wound.
    # An order placed without parchment consumes none, so the month's theory must not expect any.
    ordered_without_parchment = (dict(getattr(job_card, "spec_snapshot", {}) or {})).get("sales_order_line_parchment_required") is False
    if parchment_row and not ordered_without_parchment:
        color = str(parchment_row.get("color") or "").strip()
        inventory_match = _find_inventory_item_match(
            inventory_items=inventory_items,
            item_type="PARCHMENT",
            exact_codes=["PARCHMENT"],
            loose_tokens=[color.upper()] if color else None,
        )
        # Parchment is stocked per colour (PARCHMENT-<COLOUR>, as the masters create it), so the
        # month-end stock count of that colour meets this theory; older plants with one generic
        # PARCHMENT item keep posting to it.
        # Since 3 Dec 2026 parchment is stocked per colour + vendor (PARCH-<COLOUR>-<VENDOR>): the card
        # records the code at release; a card without it uses the only active item of that colour.
        def _code_of(row: dict[str, Any]) -> str:
            return str(row.get("item_code") or "").strip().upper()

        bare_colour = color.split(" / ")[0].strip() if color else ""
        stock_code = str((dict(getattr(job_card, "spec_snapshot", {}) or {})).get("parchment_stock_code") or "").strip().upper()
        colour_item = next((row for row in inventory_items if stock_code and _code_of(row) == stock_code), None)
        if colour_item is None and bare_colour:
            group = bare_colour.upper()
            same_colour = [
                row for row in inventory_items
                if str(row.get("type") or "").upper() == "PARCHMENT" and str(row.get("active", "true")).lower() != "false"
                and (str(row.get("material_group") or "").strip().upper() == group or _code_of(row).startswith(_parchment_stock_code(bare_colour, "X")[:-1]))
            ]
            if len(same_colour) == 1:
                colour_item = same_colour[0]
        colour_code = _code_of(colour_item) if colour_item else (stock_code or (_parchment_item_code(bare_colour) if bare_colour else ""))
        if colour_item is None and colour_code:
            colour_item = next((row for row in inventory_items if _code_of(row) == colour_code), None)
        item_code = colour_code if colour_item or (colour_code and not any(_code_of(row) == "PARCHMENT" for row in inventory_items)) else "PARCHMENT"
        inventory_match = colour_item or inventory_match
        item_name = str((inventory_match or {}).get("name") or (f"Parchment · {color}" if color else "Parchment")).strip() or None
        accumulate(
            item_code,
            item_name,
            round(float(parchment_row.get("weight_kg") or 0.0) * provisional_bamboo_count, 6),
        )

    for row in packaging_rows:
        bucket = aggregated.setdefault(row["item_code"], {**row, "provisional_theory_consumption_kg": 0.0})
        bucket["provisional_theory_consumption_kg"] = round(float(bucket["provisional_theory_consumption_kg"] or 0.0) + float(row["provisional_theory_consumption_kg"]), 6)
    return list(aggregated.values())


def _upsert_monthly_provisional_theory(
    *,
    db: Session,
    job_card: JobCard,
    selected_stage: str,
    token: str,
    plant_id: str,
    current_user: dict[str, Any],
) -> None:
    # Theory posts once the card's good output is known: at Process close (Process is the last
    # floor step, client rule 2026-10-18) or, on older cards, at Packing / final QC close.
    if selected_stage not in {"PROCESS", "PACKING", "QC"}:
        return
    # Month-end close (spec 2.1, client 2026-10-28): the posting is dated by the IST day of the close
    # (never the UTC day), there is one posting per card per material, a card is never in two months,
    # and a closed month never changes: a close dated inside it posts into the next open month and is
    # flagged "posted after close".
    from ..models import MonthlyMaterialClose
    from ..services.consumption import ist_day, month_key, next_month_start

    paper_catalog = _fetch_paper_catalog_for_theory(token, plant_id)
    inventory_items = _fetch_inventory_item_catalog_for_theory(token, plant_id)
    rows = _build_provisional_material_rows_for_job_card(
        job_card=job_card,
        paper_catalog=paper_catalog,
        inventory_items=inventory_items,
        adhesive_catalog=_fetch_adhesive_catalog_for_theory(token, plant_id),
    )
    activity_dt = None
    for stage_row in getattr(job_card, "stages", []) or []:
        if str(stage_row.stage_type or "").upper() == selected_stage:
            activity_dt = stage_row.actual_end or stage_row.entered_at or stage_row.actual_start
            break
    posted_on = ist_day(activity_dt)

    closed_months = {
        value
        for (value,) in db.query(MonthlyMaterialClose.month_start).filter(
            MonthlyMaterialClose.plant_id == job_card.plant_id,
            MonthlyMaterialClose.status == "APPROVED",
        ).all()
    }
    card_rows = db.query(MonthlyMaterialProvisional).filter(
        MonthlyMaterialProvisional.plant_id == job_card.plant_id,
        MonthlyMaterialProvisional.job_card_id == job_card.id,
    ).all()
    frozen_months = sorted({row.month_start for row in card_rows if row.month_start in closed_months})
    if frozen_months:
        # Already posted into a month that is now closed: that posting stands and is never repeated.
        _record_audit_event(
            db=db,
            plant_id=job_card.plant_id,
            entity_type="job_card",
            entity_id=job_card.id,
            action="provisional_theory_kept_in_closed_month",
            actor_id=current_user.get("sub"),
            actor_role=str(current_user.get("role") or current_user.get("acting_role") or ""),
            job_card_id=job_card.id,
            payload={"source_stage": selected_stage, "closed_month": month_key(frozen_months[0]), "posted_on": posted_on.isoformat()},
        )
        return

    month_start = posted_on.replace(day=1)
    closed_month_of_close: Optional[date] = None
    while month_start in closed_months:
        closed_month_of_close = closed_month_of_close or month_start
        month_start = next_month_start(month_start)

    existing_rows: dict[str, MonthlyMaterialProvisional] = {}
    for row in card_rows:
        if row.month_start == month_start:
            existing_rows[str(row.item_code or "").strip().upper()] = row
        else:
            # An earlier posting in a month that is still open moves to the month of this close.
            db.delete(row)

    keep_codes: set[str] = set()
    for row in rows:
        item_code = str(row["item_code"]).strip().upper()
        keep_codes.add(item_code)
        existing = existing_rows.get(item_code)
        if existing is None:
            existing = MonthlyMaterialProvisional(
                plant_id=job_card.plant_id,
                month_start=month_start,
                job_card_id=job_card.id,
                sales_order_line_id=job_card.sales_order_line_id,
                item_code=item_code,
                created_by=current_user.get("sub"),
            )
            db.add(existing)
            existing_rows[item_code] = existing
        existing.item_name = row.get("item_name")
        existing.provisional_theory_consumption_kg = float(row.get("provisional_theory_consumption_kg") or 0.0)
        existing.advisory_allocated_order_qty = float(row.get("advisory_allocated_order_qty") or 0.0)
        existing.source_stage = selected_stage
        existing.snapshot = {
            "selected_stage": selected_stage,
            "job_card_status": job_card.status,
            "planned_qty": float(job_card.planned_qty or 0.0),
            "posted_on": posted_on.isoformat(),
            "stage_closed_at": activity_dt.isoformat() if activity_dt else None,
            **({"posted_after_close": month_key(closed_month_of_close)} if closed_month_of_close else {}),
            **({"unit": row["unit"], "pieces": row.get("pieces")} if row.get("unit") else {}),
            **({"warnings": row["warnings"]} if row.get("warnings") else {}),
            **({"packing_warnings": row["packing_warnings"]} if row.get("packing_warnings") else {}),
            **({"box_count": row["box_count"]} if row.get("box_count") is not None else {}),
            **({"box_ids": row["box_ids"]} if row.get("box_ids") is not None else {}),
        }

    for item_code, existing in existing_rows.items():
        if item_code not in keep_codes:
            db.delete(existing)

    if rows:
        _record_audit_event(
            db=db,
            plant_id=job_card.plant_id,
            entity_type="job_card",
            entity_id=job_card.id,
            action="provisional_theory_posted",
            actor_id=current_user.get("sub"),
            actor_role=str(current_user.get("role") or current_user.get("acting_role") or ""),
            job_card_id=job_card.id,
            payload={
                "source_stage": selected_stage,
                "month_start": month_start.isoformat(),
                "posted_on": posted_on.isoformat(),
                **({"posted_after_close": month_key(closed_month_of_close)} if closed_month_of_close else {}),
                "rows": rows,
            },
        )


def _post_box_packaging_theory(
    *,
    db: Session,
    job_card: JobCard,
    box: Any,
    token: str,
    plant_id: str,
    current_user: dict[str, Any],
) -> str:
    """Add one packed box's own packing theory (box, plastic, fadda) to the card's month posting (issue #13).

    Before, every box re-posted the whole card (paper, adhesive, parchment and all boxes' packing). Now a box adds
    only its own packing, in the same month and with the same rules as the whole-card posting (IST day of the
    Process stage, never into a closed month, one row per card per material). The rows record which boxes they
    count, so a retried box or a whole-card posting that already counted it is never added twice. Process close
    still re-posts the whole card, which gives the same totals as before. Falls back to the whole-card posting
    when a row cannot simply be added to (posted before box ids were kept, or in another unit).
    Returns "added", "skipped" (nothing to add / month closed) or "full"."""
    from ..models import MonthlyMaterialClose
    from ..services.consumption import ist_day, month_key, next_month_start

    def full() -> str:
        _upsert_monthly_provisional_theory(db=db, job_card=job_card, selected_stage="PROCESS", token=token, plant_id=plant_id, current_user=current_user)
        return "full"

    if box is None or getattr(box, "status", None) == "VOID":
        return "skipped"
    inventory_items = _fetch_inventory_item_catalog_for_theory(token, plant_id)
    rows = _box_packaging_theory_rows(boxes=[box], inventory_items=inventory_items, produced_qty=float(getattr(box, "qty", 0) or 0))
    if not rows:
        return "skipped"
    box_id = str(box.id)
    db.flush()  # the session does not autoflush: rows added by an earlier box in this session must be seen
    activity_dt = None
    for stage_row in getattr(job_card, "stages", []) or []:
        if str(stage_row.stage_type or "").upper() == "PROCESS":
            activity_dt = stage_row.actual_end or stage_row.entered_at or stage_row.actual_start
            break
    posted_on = ist_day(activity_dt)
    closed_months = {
        value
        for (value,) in db.query(MonthlyMaterialClose.month_start).filter(
            MonthlyMaterialClose.plant_id == job_card.plant_id,
            MonthlyMaterialClose.status == "APPROVED",
        ).all()
    }
    card_rows = db.query(MonthlyMaterialProvisional).filter(
        MonthlyMaterialProvisional.plant_id == job_card.plant_id,
        MonthlyMaterialProvisional.job_card_id == job_card.id,
    ).all()
    if any(row.month_start in closed_months for row in card_rows):
        # Same rule as the whole-card posting: a card already posted into a closed month is never posted again.
        return full()
    month_start = posted_on.replace(day=1)
    closed_month_of_close: Optional[date] = None
    while month_start in closed_months:
        closed_month_of_close = closed_month_of_close or month_start
        month_start = next_month_start(month_start)

    by_code = {str(row.item_code or "").strip().upper(): row for row in card_rows if row.month_start == month_start}
    for row in rows:
        existing = by_code.get(str(row["item_code"]).strip().upper())
        if existing is None:
            continue
        snap = existing.snapshot or {}
        if "box_ids" not in snap or str(snap.get("unit") or "") != str(row.get("unit") or ""):
            return full()
    moved = [row for row in card_rows if row.month_start != month_start]
    if any(str(row.item_code or "").strip().upper() in by_code for row in moved):
        return full()
    for row in moved:
        # An earlier posting in a month that is still open moves to this month (a card is never in two months).
        row.month_start = month_start
        by_code[str(row.item_code or "").strip().upper()] = row

    added: list[dict[str, Any]] = []
    for row in rows:
        item_code = str(row["item_code"]).strip().upper()
        existing = by_code.get(item_code)
        snap = dict((existing.snapshot if existing is not None else None) or {})
        if box_id in [str(value) for value in snap.get("box_ids") or []]:
            continue
        if existing is None:
            existing = MonthlyMaterialProvisional(
                plant_id=job_card.plant_id,
                month_start=month_start,
                job_card_id=job_card.id,
                sales_order_line_id=job_card.sales_order_line_id,
                item_code=item_code,
                created_by=current_user.get("sub"),
                provisional_theory_consumption_kg=0.0,
                advisory_allocated_order_qty=0.0,
            )
            db.add(existing)
            by_code[item_code] = existing
        existing.item_name = existing.item_name or row.get("item_name")
        existing.provisional_theory_consumption_kg = round(float(existing.provisional_theory_consumption_kg or 0.0) + float(row["provisional_theory_consumption_kg"] or 0.0), 6)
        existing.advisory_allocated_order_qty = round(float(existing.advisory_allocated_order_qty or 0.0) + float(row.get("advisory_allocated_order_qty") or 0.0), 4)
        existing.source_stage = "PROCESS"
        box_ids = [str(value) for value in snap.get("box_ids") or []] + [box_id]
        warnings = list(snap.get("warnings") or [])
        for warning in list(row.get("warnings") or []) + list(row.get("packing_warnings") or []):
            if warning not in warnings:
                warnings.append(warning)
        snap.update({
            "selected_stage": "PROCESS",
            "job_card_status": job_card.status,
            "planned_qty": float(job_card.planned_qty or 0.0),
            "posted_on": posted_on.isoformat(),
            "stage_closed_at": activity_dt.isoformat() if activity_dt else None,
            "unit": row.get("unit"),
            "pieces": round(float(snap.get("pieces") or 0.0) + float(row.get("pieces") or 0.0), 4),
            "box_count": len(box_ids),
            "box_ids": box_ids,
            **({"warnings": warnings} if warnings else {}),
            **({"posted_after_close": month_key(closed_month_of_close)} if closed_month_of_close else {}),
        })
        existing.snapshot = snap
        added.append(row)
    if not added:
        return "skipped"
    db.flush()
    _record_audit_event(
        db=db,
        plant_id=job_card.plant_id,
        entity_type="job_card",
        entity_id=job_card.id,
        action="provisional_box_theory_posted",
        actor_id=current_user.get("sub"),
        actor_role=str(current_user.get("role") or current_user.get("acting_role") or ""),
        job_card_id=job_card.id,
        payload={"box_id": box_id, "box_code": getattr(box, "box_code", None), "month_start": month_start.isoformat(), "posted_on": posted_on.isoformat(),
                 "rows": [{key: value for key, value in row.items() if key != "box_ids"} for row in added]},
    )
    return "added"


def _clean_denier(value: Any) -> str:
    """Denier as typed (\"75D/36F\", \"150\"): trimmed, single spaces, at most 40 characters."""
    return re.sub(r"\s+", " ", str(value or "")).strip()[:40]


def _apply_release_denier(db: Session, job_card: JobCard, denier: Any, current_user: dict, plant_uuid: uuid.UUID) -> None:
    """Keep the optional denier typed at release on the card's frozen snapshot (client 2026-11-21).

    A replay with no denier never clears one already saved; a different denier on a replay is
    recorded like an edit (audit row with before/after)."""
    text = _clean_denier(denier)
    snapshot = dict(job_card.spec_snapshot or {})
    before = str(snapshot.get("denier") or "")
    if not text or text == before:
        return
    snapshot["denier"] = text
    job_card.spec_snapshot = snapshot
    db.flush()
    _record_audit_event(
        db=db, plant_id=plant_uuid, entity_type="job_card", entity_id=job_card.id, action="denier_set",
        actor_id=current_user.get("sub"), actor_role=",".join(current_user.get("roles", [])), job_card_id=job_card.id,
        payload={"denier": text, "source": "release"}, before_payload={"denier": before or None},
    )


def _clean_remark(value: Any) -> str:
    """Release remark printed in the Job Card REMARK box: single spaces, at most 200 characters."""
    return re.sub(r"\s+", " ", str(value or "")).strip()[:200]


def _apply_release_remark(db: Session, job_card: JobCard, remark: Any, current_user: dict, plant_uuid: uuid.UUID) -> None:
    text = _clean_remark(remark)
    snapshot = dict(job_card.spec_snapshot or {})
    before = str(snapshot.get("release_remark") or "")
    if not text or text == before:
        return
    snapshot["release_remark"] = text
    job_card.spec_snapshot = snapshot
    db.flush()
    _record_audit_event(
        db=db, plant_id=plant_uuid, entity_type="job_card", entity_id=job_card.id, action="remark_set",
        actor_id=current_user.get("sub"), actor_role=",".join(current_user.get("roles", [])), job_card_id=job_card.id,
        payload={"release_remark": text, "source": "release"}, before_payload={"release_remark": before or None},
    )


def _record_audit_event(
    *,
    db: Session,
    plant_id: uuid.UUID,
    entity_type: str,
    entity_id: uuid.UUID,
    action: str,
    actor_id: Optional[str],
    actor_role: Optional[str],
    payload: dict[str, Any],
    job_card_id: Optional[uuid.UUID] = None,
    request_id: Optional[str] = None,
    before_payload: Optional[dict[str, Any]] = None,
    after_payload: Optional[dict[str, Any]] = None,
) -> None:
    db.add(
        AuditEvent(
            plant_id=plant_id,
            entity_type=entity_type,
            entity_id=entity_id,
            action=action,
            actor_id=actor_id,
            actor_role=actor_role,
            job_card_id=job_card_id,
            request_id=request_id,
            before_hash=_json_hash(before_payload) if before_payload is not None else None,
            after_hash=_json_hash(after_payload) if after_payload is not None else None,
            payload=payload,
        )
    )


CAPABILITY_DIMENSIONS = (
    # (spec min, spec max, machine min, machine max, how the machine side reads, how the spec side reads)
    ("id_min_mm", "id_max_mm", "id_min_mm", "id_max_mm", "takes {range} inside diameter", "{value} inside diameter"),
    ("od_min_mm", "od_max_mm", "od_min_mm", "od_max_mm", "takes {range} outside diameter", "{value} outside diameter"),
    ("length_min_mm", "length_max_mm", "length_min_mm", "length_max_mm", "makes {range} tubes", "{value}"),
)
CAPABILITY_LABEL = {"id_min_mm": "inside diameter", "od_min_mm": "outside diameter", "length_min_mm": "length"}


def _mm(value: float) -> str:
    """1500 -> "1,500"; 76.4 -> "76.4" (Indian grouping is the same below a lakh)."""
    rounded = round(float(value), 1)
    return f"{rounded:,.0f}" if rounded == int(rounded) else f"{rounded:,.1f}"


def _mm_range(low: float, high: float) -> str:
    return f"{_mm(low)} mm" if abs(float(low) - float(high)) < 1e-9 else f"{_mm(low)}–{_mm(high)} mm"


def _capability_gaps(machine: dict[str, Any], spec_snapshot: dict[str, Any]) -> list[str]:
    """Plain sentences for each way the spec does not fit the machine's saved ranges; [] when it fits.

    e.g. "W-03 makes 100–1,200 mm tubes; this spec needs 1,500 mm."
    """
    code = _machine_code(machine)
    spec_snapshot = spec_snapshot or {}
    gaps: list[str] = []
    unchecked: list[str] = []
    for spec_min_key, spec_max_key, machine_min_key, machine_max_key, machine_words, spec_words in CAPABILITY_DIMENSIONS:
        spec_min, spec_max = _snapshot_float(spec_snapshot.get(spec_min_key)), _snapshot_float(spec_snapshot.get(spec_max_key))
        machine_min, machine_max = _snapshot_float(machine.get(machine_min_key)), _snapshot_float(machine.get(machine_max_key))
        if None in (spec_min, spec_max, machine_min, machine_max):
            unchecked.append(CAPABILITY_LABEL[spec_min_key])
            continue
        if spec_min < machine_min or spec_max > machine_max:
            gaps.append(
                f"{code} {machine_words.format(range=_mm_range(machine_min, machine_max))}; "
                f"this spec needs {spec_words.format(value=_mm_range(spec_min, spec_max))}."
            )
    if unchecked:
        gaps.append(f"The {' and '.join(unchecked)} fit was not checked: the size range on {code} or on this spec is incomplete.")
    supported_mandrels = machine.get("supported_mandrel_ids") or []
    snapshot_mandrel_id = str(spec_snapshot.get("mandrel_id") or "").strip()
    if supported_mandrels and snapshot_mandrel_id and snapshot_mandrel_id not in {str(value) for value in supported_mandrels}:
        gaps.append(f"{code} is not set up for this spec's mandrel.")
    return gaps


def _validate_machine_compatibility(
    machine: dict[str, Any],
    stage: str,
    spec_snapshot: dict[str, Any],
    plant_id: str,
    *,
    strict_winder_capabilities: bool = False,
) -> Optional[str]:
    """Identity, plant, department and availability gate (400). The size fit is advice only.

    Planning never blocks (client 2026-10-30): a spec outside a machine's saved ID/OD/length range or
    mandrel comes back as a plain-words flag ("W-03 makes 100–1,200 mm tubes; this spec needs 1,500 mm.
    Check the setup before running.") on every stage. ``strict_winder_capabilities`` (the release list of
    compatible winders) raises the same sentences instead.
    """
    try:
        machine_plant_id = _to_uuid(str(machine.get("plant_id") or ""), "machine.plant_id")
        selected_plant_id = _to_uuid(str(plant_id or ""), "plant_id")
    except HTTPException:
        machine_plant_id = None
        selected_plant_id = None
    if machine_plant_id != selected_plant_id:
        raise HTTPException(status_code=400, detail="Machine belongs to another plant")
    if not bool(machine.get("is_active", machine.get("active", False))):
        raise HTTPException(status_code=400, detail=f"{_machine_code(machine, 'Machine')} is inactive")
    machine_status = str(machine.get("status") or "UP").strip().upper()
    if machine_status in MACHINE_BLOCKING_STATUSES:
        raise HTTPException(status_code=400, detail=f"{_machine_code(machine, 'Machine')} is {machine_status}; restore it before scheduling")

    expected_department = STAGE_TO_MACHINE_DEPARTMENT.get(stage)
    if machine.get("department") != expected_department:
        raise HTTPException(status_code=400, detail=f"Machine department must be {expected_department} for {stage}")

    if stage == "PACKING":
        return None

    gaps = _capability_gaps(machine, spec_snapshot)
    if not gaps:
        return None
    if strict_winder_capabilities:
        raise HTTPException(status_code=400, detail=" ".join(gaps))
    return f"{' '.join(gaps)} Check the setup before running."


def _validate_winder_queue_identity(machine: dict[str, Any], plant_id: str) -> None:
    """Sales release admission: real same-plant WINDER queue only. No geometry/capacity veto."""
    try:
        machine_plant_id = _to_uuid(str(machine.get("plant_id") or ""), "machine.plant_id")
        selected_plant_id = _to_uuid(str(plant_id or ""), "plant_id")
    except HTTPException:
        machine_plant_id = None
        selected_plant_id = None
    if machine_plant_id != selected_plant_id:
        raise HTTPException(status_code=400, detail="Winder belongs to another plant")
    if str(machine.get("department") or "").strip().upper() != "WINDER":
        raise HTTPException(status_code=400, detail="Selected machine is not a WINDER queue")
    if not machine.get("id"):
        raise HTTPException(status_code=400, detail="Winder identity is missing")


def _compatibility_warning_for_machine(
    machine: dict[str, Any],
    spec_snapshot: dict[str, Any],
    plant_id: str,
) -> Optional[str]:
    try:
        _validate_machine_compatibility(machine, "WINDER", spec_snapshot, plant_id, strict_winder_capabilities=True)
    except HTTPException as exc:
        return str(exc.detail)
    return None


def _validate_machine_presence_for_packing(machine: dict[str, Any], plant_id: str) -> None:
    _validate_machine_compatibility(machine, "PACKING", {}, plant_id)


def _normalize_sales_status(value: Any) -> str:
    return str(value or "").strip().lower()


def _today_utc_window(now_utc: datetime) -> tuple[datetime, datetime]:
    local_now = now_utc.replace(tzinfo=ZoneInfo("UTC")).astimezone(PLANT_TIMEZONE)
    local_start = datetime(local_now.year, local_now.month, local_now.day, tzinfo=PLANT_TIMEZONE)
    local_end = local_start + timedelta(days=1)
    return (
        local_start.astimezone(ZoneInfo("UTC")).replace(tzinfo=None),
        local_end.astimezone(ZoneInfo("UTC")).replace(tzinfo=None),
    )


def _parse_cycle_hours(value: Any) -> Optional[float]:
    if value in (None, ""):
        return None
    if isinstance(value, str) and ":" in value:
        parts = value.split(":")
        if len(parts) >= 2:
            try:
                hours = float(parts[0])
                minutes = float(parts[1])
                return hours + (minutes / 60.0)
            except ValueError:
                return None
    try:
        raw = float(value)
    except (TypeError, ValueError):
        return None
    if raw <= 0:
        return None
    # Interpret large values as minutes.
    if raw > 24:
        return raw / 60.0
    return raw


def _extract_oven_cycle_hours(stage_row: JobCardStage, entry_snapshot: dict[str, Any]) -> Optional[float]:
    if stage_row.planned_start and stage_row.planned_end and stage_row.planned_end >= stage_row.planned_start:
        return (stage_row.planned_end - stage_row.planned_start).total_seconds() / 3600.0

    cycle_hours = _parse_cycle_hours(entry_snapshot.get("cycle_time_hours"))
    if cycle_hours is not None:
        return cycle_hours

    cycle_hours = _parse_cycle_hours(entry_snapshot.get("cycle_time"))
    if cycle_hours is not None:
        return cycle_hours

    cycle_minutes = _parse_cycle_hours(entry_snapshot.get("cycle_time_min"))
    if cycle_minutes is not None:
        return cycle_minutes / 60.0

    return None


def _snapshot_mid(min_value: Any, max_value: Any) -> Optional[float]:
    try:
        min_number = float(min_value)
        max_number = float(max_value)
    except (TypeError, ValueError):
        return None
    return (min_number + max_number) / 2.0


def _snapshot_number(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number


def _resolve_bamboo_plan_for_length(
    tube_length_mm: Optional[float],
    *,
    bamboo_min: float = 1390.0,
    bamboo_max: float = 1560.0,
    bamboo_increment: float = 10.0,
    cut_loss: float = 40.0,
) -> dict[str, float | int] | None:
    if tube_length_mm is None:
        return None
    try:
        resolved_tube_length = float(tube_length_mm)
    except (TypeError, ValueError):
        return None
    if resolved_tube_length <= 0:
        return None

    max_usable_length = max(bamboo_max - cut_loss, 0.0)
    tubes_from_max = int(math.floor(max_usable_length / resolved_tube_length))
    exact_required_bamboo = (tubes_from_max * resolved_tube_length) + cut_loss
    rounded_bamboo = math.ceil(exact_required_bamboo / bamboo_increment) * bamboo_increment
    selected_bamboo = min(bamboo_max, max(bamboo_min, rounded_bamboo))
    usable_length = max(selected_bamboo - cut_loss, 0.0)
    tubes_per_bamboo = max(int(math.floor(usable_length / resolved_tube_length)), 0)

    return {
        "tube_length_mm": resolved_tube_length,
        "selected_bamboo_length_mm": selected_bamboo,
        "usable_length_mm": usable_length,
        "tubes_per_bamboo": tubes_per_bamboo,
        "exact_required_bamboo_length_mm": exact_required_bamboo,
        "bamboo_min_length_mm": bamboo_min,
        "bamboo_max_length_mm": bamboo_max,
        "bamboo_increment_mm": bamboo_increment,
        "cut_loss_mm": cut_loss,
    }


def _pcs_per_bamboo_from_snapshot(spec_snapshot: dict[str, Any]) -> Optional[int]:
    bamboo_plan = _winder_bamboo_plan_from_snapshot(spec_snapshot)
    if not bamboo_plan:
        return None
    return max(int(bamboo_plan["tubes_per_bamboo"]), 1)


def _winder_bamboo_plan_from_snapshot(spec_snapshot: dict[str, Any]) -> dict[str, float | int] | None:
    snapshot = spec_snapshot or {}
    selected_length = _snapshot_number(
        snapshot.get("selected_bamboo_length_mm")
        or snapshot.get("selected_bamboo_length")
        or snapshot.get("bamboo_length_mm")
    )
    pcs_per_bamboo = _snapshot_number(snapshot.get("pcs_per_bamboo") or snapshot.get("tubes_per_bamboo"))
    if selected_length and selected_length > 0 and pcs_per_bamboo and pcs_per_bamboo > 0:
        return {
            "tube_length_mm": 0.0,
            "selected_bamboo_length_mm": selected_length,
            "usable_length_mm": selected_length,
            "tubes_per_bamboo": max(int(pcs_per_bamboo), 1),
            "exact_required_bamboo_length_mm": selected_length,
            "bamboo_min_length_mm": selected_length,
            "bamboo_max_length_mm": selected_length,
            "bamboo_increment_mm": 10.0,
            "cut_loss_mm": float(snapshot.get("cut_loss_mm") or 40.0),
        }

    length_mid = _snapshot_mid(snapshot.get("length_min_mm"), snapshot.get("length_max_mm"))
    if length_mid is None:
        length_mid = _snapshot_number(snapshot.get("tube_length_mm") or snapshot.get("length_mm"))
    if length_mid is None:
        return None
    bamboo_plan = _resolve_bamboo_plan_for_length(
        length_mid,
        bamboo_min=float(snapshot.get("bamboo_min_length") or 1390.0),
        bamboo_max=float(snapshot.get("bamboo_max_length") or 1560.0),
        bamboo_increment=float(snapshot.get("bamboo_increment_mm") or 10.0),
        cut_loss=float(snapshot.get("cut_loss_mm") or 40.0),
    )
    return bamboo_plan


def _winder_capacity_meters_for_bamboos(bamboo_count: float, spec_snapshot: dict[str, Any]) -> float:
    bamboo_plan = _winder_bamboo_plan_from_snapshot(spec_snapshot)
    if not bamboo_plan:
        return max(float(bamboo_count or 0.0), 0.0)
    selected_length_mm = max(float(bamboo_plan["selected_bamboo_length_mm"] or 0.0), 0.0)
    if selected_length_mm <= 0:
        return max(float(bamboo_count or 0.0), 0.0)
    return max(float(bamboo_count or 0.0), 0.0) * selected_length_mm / 1000.0


def _winder_capacity_meters_for_qty(planned_qty: float, spec_snapshot: dict[str, Any]) -> float:
    """Winding metres for a qty in pcs: whole bamboos x bamboo length. 0 when the spec has no tube length
    (pcs are never counted as metres; the board shows such a card as "length missing")."""
    qty = max(float(planned_qty or 0.0), 0.0)
    bamboo_plan = _winder_bamboo_plan_from_snapshot(spec_snapshot)
    if not bamboo_plan:
        return 0.0
    pcs_per_bamboo = max(int(bamboo_plan["tubes_per_bamboo"] or 1), 1)
    bamboo_count = float(math.ceil(qty / pcs_per_bamboo)) if qty > 0 else 0.0
    return _winder_capacity_meters_for_bamboos(bamboo_count, spec_snapshot)


def _winder_metres_or_none(planned_qty: float, spec_snapshot: dict[str, Any]) -> Optional[float]:
    """Winding metres of a planned qty, or None when the spec has no tube length (shown "length missing")."""
    if not _winder_bamboo_plan_from_snapshot(spec_snapshot or {}):
        return None
    return round(_winder_capacity_meters_for_qty(planned_qty, spec_snapshot or {}), 2)


def _planned_load_for_capacity(
    *,
    stage: str,
    capacity_unit: str,
    planned_qty: float,
    spec_snapshot: dict[str, Any],
) -> float:
    qty = max(float(planned_qty or 0.0), 0.0)
    if capacity_unit == "REELS_PER_DAY":
        return 1.0 if qty > 0 else 0.0
    if capacity_unit == "BATCHES_PER_DAY":
        return 1.0 if qty > 0 else 0.0
    if stage == "WINDER" and capacity_unit == WINDER_METER_CAPACITY_UNIT:
        return _winder_capacity_meters_for_qty(qty, spec_snapshot)
    if capacity_unit == WINDER_BAMBOO_CAPACITY_UNIT:
        pcs_per_bamboo = _pcs_per_bamboo_from_snapshot(spec_snapshot)
        if pcs_per_bamboo and pcs_per_bamboo > 0:
            return float(math.ceil(qty / pcs_per_bamboo))
        return qty
    return qty


def _required_capacity_for_job(
    *,
    stage: str,
    planned_qty: float,
    spec_snapshot: dict[str, Any],
    capacity_unit: Optional[str] = None,
) -> float:
    resolved_unit = capacity_unit or STAGE_DEFAULT_CAPACITY_UNITS.get(stage, "TUBES_PER_DAY")
    return round(
        _planned_load_for_capacity(
            stage=stage,
            capacity_unit=resolved_unit,
            planned_qty=planned_qty,
            spec_snapshot=spec_snapshot,
        ),
        2,
    )


def _execution_load_for_capacity(
    *,
    capacity_unit: str,
    output_qty: float,
    spec_snapshot: Optional[dict[str, Any]] = None,
) -> float:
    qty = max(float(output_qty or 0.0), 0.0)
    if capacity_unit in {"REELS_PER_DAY", "BATCHES_PER_DAY"}:
        return 1.0 if qty > 0 else 0.0
    if capacity_unit == WINDER_METER_CAPACITY_UNIT:
        return _winder_capacity_meters_for_bamboos(qty, spec_snapshot or {})
    return qty


def _oven_bamboo_capacity_profile(stage: str, machine: dict[str, Any]) -> tuple[Optional[float], Optional[str]]:
    if stage != "OVEN":
        return None, None
    batches_per_shift = _snapshot_float(machine.get("capacity_value"))
    bamboos_per_batch = _snapshot_float(machine.get("batch_bamboo_capacity"))
    if not batches_per_shift or not bamboos_per_batch:
        return None, None
    return round(batches_per_shift * bamboos_per_batch, 2), "BAMBOOS_PER_DAY"


def _resolve_capacity_profile(
    *,
    db: Session,
    plant_id: uuid.UUID,
    stage: str,
    machine_id: uuid.UUID,
    machine_capacity: Optional[float],
    on_day: Optional[date] = None,
) -> tuple[Optional[float], Optional[str]]:
    rows = (
        db.query(MachineStageCapacityProfile)
        .filter(
            MachineStageCapacityProfile.plant_id == plant_id,
            MachineStageCapacityProfile.stage_type == stage,
            MachineStageCapacityProfile.machine_id == machine_id,
            MachineStageCapacityProfile.active.is_(True),
        )
        .order_by(MachineStageCapacityProfile.effective_date.desc(), MachineStageCapacityProfile.created_at.desc())
        .all()
    )
    effective_day = on_day or plant_today()
    for row in rows:
        if row.effective_date is None or row.effective_date <= effective_day:
            return float(row.capacity_value or 0.0), str(row.capacity_unit or STAGE_DEFAULT_CAPACITY_UNITS.get(stage, "TUBES_PER_DAY"))

    fallback_capacity = float(machine_capacity or 0.0)
    if fallback_capacity <= 0:
        return None, None
    return fallback_capacity, STAGE_DEFAULT_CAPACITY_UNITS.get(stage, "TUBES_PER_DAY")


def _shift_capacity_value(capacity_value: Optional[float], shift_code: Optional[str]) -> Optional[float]:
    if capacity_value is None:
        return None
    return round(float(capacity_value), 2)


def _fetch_plant_closed_dates(
    token: str,
    plant_id: str,
    around: date,
    horizon_days: int = 30,
) -> set[date]:
    years = {around.year, (around + timedelta(days=max(horizon_days, 0))).year}
    closed: set[date] = set()
    headers = {"Authorization": f"Bearer {token}", "X-Plant-ID": str(plant_id)}
    try:
        with httpx.Client(timeout=5.0) as client:
            for year in sorted(years):
                response = client.get(
                    f"{settings.MASTERDATA_SERVICE_URL}/master/holidays/",
                    params={"year": year},
                    headers=headers,
                )
                if response.status_code != 200:
                    continue
                payload = response.json()
                rows = payload if isinstance(payload, list) else payload.get("items") or payload.get("holidays") or []
                for row in rows:
                    raw = row.get("holiday_date") if isinstance(row, dict) else None
                    if not raw:
                        continue
                    text = str(raw)[:10]
                    try:
                        closed.add(date.fromisoformat(text))
                    except ValueError:
                        continue
    except Exception:
        return set()
    return closed


def _feasibility_warning(
    *,
    plan_date: Optional[date],
    closed_dates: Optional[set[date]],
    capacity: Optional[float],
    capacity_unit: Optional[str],
    planned_total: float,
    stage: str,
    machine_label: Optional[str] = None,
    shift_code: Optional[str] = None,
) -> Optional[str]:
    if plan_date is not None and closed_dates and plan_date in closed_dates:
        return CLOSED_DATE_WARNING
    if not capacity or capacity <= 0 or not capacity_unit:
        return MISSING_CAPACITY_POLICY_WARNING
    if planned_total <= capacity:
        return None
    unit = CAPACITY_UNIT_WORDS.get(str(capacity_unit).upper(), str(capacity_unit).lower().replace("_", " "))
    where = " · ".join(part for part in (
        machine_label,
        f"{plan_date:%d %b}" if plan_date else None,
        _shift_label(shift_code) if shift_code else None,
    ) if part) or f"This {PLAN_STAGE_LABEL.get(stage, stage.title())} slot"
    return (
        f"{where} is over capacity: {_qty_words(planned_total)} {unit} planned on {_qty_words(capacity)} {unit} "
        f"(exceeds by {_qty_words(planned_total - float(capacity))} {unit}). The plan is kept; move or split a card if needed."
    )


CAPACITY_UNIT_WORDS = {
    "METERS_PER_DAY": "m",
    "BAMBOOS_PER_DAY": "bamboos",
    "BATCHES_PER_DAY": "batches",
    "TUBES_PER_DAY": "pcs",
    "REELS_PER_DAY": "reels",
}


def _qty_words(value: float) -> str:
    """7200 -> "7,200"; 92.4 -> "92.4"."""
    rounded = round(float(value or 0.0), 1)
    return f"{rounded:,.0f}" if rounded == int(rounded) else f"{rounded:,.1f}"


def _capacity_warning_message(
    db: Session,
    plant_id: uuid.UUID,
    stage: str,
    machine_id: Optional[uuid.UUID],
    machine_capacity: Optional[float],
    plan_date: Optional[date] = None,
    shift_code: Optional[str] = None,
    closed_dates: Optional[set[date]] = None,
    resolved_capacity: Optional[float] = None,
    resolved_unit: Optional[str] = None,
    use_resolved: bool = False,
    machine: Optional[dict[str, Any]] = None,
) -> Optional[str]:
    if machine_id is None or stage == "PACKING":
        if plan_date is not None and closed_dates and plan_date in closed_dates:
            return CLOSED_DATE_WARNING
        return None
    capacity, capacity_unit = None, None
    if use_resolved:
        capacity, capacity_unit = resolved_capacity, resolved_unit
    elif machine is not None:
        # The oven plans in bamboos (batches x bamboos per batch), the same capacity the board shows.
        capacity, capacity_unit = _oven_bamboo_capacity_profile(stage, machine)
    if not use_resolved and not capacity:
        capacity, capacity_unit = _resolve_capacity_profile(
            db=db,
            plant_id=plant_id,
            stage=stage,
            machine_id=machine_id,
            machine_capacity=machine_capacity,
            on_day=plan_date,
        )
    if plan_date is not None and closed_dates and plan_date in closed_dates:
        return CLOSED_DATE_WARNING
    if not capacity or capacity <= 0 or not capacity_unit:
        return MISSING_CAPACITY_POLICY_WARNING

    queue_rows = (
        db.query(JobCardStageSegment, JobCard)
        .join(JobCard, JobCard.id == JobCardStageSegment.job_card_id)
        .filter(
            JobCardStageSegment.plant_id == plant_id,
            JobCardStageSegment.stage_type == stage,
            JobCardStageSegment.machine_id == machine_id,
            JobCardStageSegment.status.notin_(["COMPLETED", "CANCELLED"]),
        )
    )
    if plan_date is not None:
        queue_rows = queue_rows.filter(JobCardStageSegment.plan_date == plan_date)
    if shift_code is not None:
        queue_rows = queue_rows.filter(JobCardStageSegment.shift_code == shift_code)
    queue_rows = queue_rows.all()
    planned_total = 0.0
    for queue_row, _job_card in queue_rows:
        planned_total += float(queue_row.required_capacity or 0.0)
    return _feasibility_warning(
        plan_date=plan_date,
        closed_dates=closed_dates,
        capacity=capacity,
        capacity_unit=capacity_unit,
        planned_total=planned_total,
        stage=stage,
        machine_label=_machine_code(machine, "") if machine else None,
        shift_code=shift_code,
    )


def _parse_execution_timestamp(value: Optional[datetime]) -> Optional[datetime]:
    """Normalise a shop-floor time to naive UTC.

    Times copied from the paper job card are plant wall-clock times, so a
    value without an offset is read as plant local time (IST), not UTC.
    """
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=PLANT_TIMEZONE)
    return value.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)


# Stages whose Start (A) / End (B) are written on the paper card. Completion
# must carry those card times so actuals reflect the floor, not typing time.
CARD_TIMED_STAGES = {"SLITTING", "WINDER", "OVEN", "PROCESS"}
LATE_ENTRY_THRESHOLD_HOURS = 6.0
FUTURE_TIME_TOLERANCE = timedelta(minutes=10)
MAX_CARD_STAGE_DURATION_HOURS = 72.0
TIME_RECONCILIATION_LOG_LIMIT = 50

# The supervisor UI and the job-card document snapshot historically used
# different keys for the same oven readings; keep both populated.
ENTRY_SNAPSHOT_ALIASES: dict[str, list[tuple[str, str]]] = {
    "OVEN": [
        ("pre_weight", "pre_oven_weight_kg"),
        ("post_weight", "post_oven_weight_kg"),
        ("pre_moisture", "moisture_before"),
        ("post_moisture", "moisture_after"),
        ("rejection_code", "reject_reason_code"),
    ],
    "WINDER": [("rejection_code", "reject_reason_code")],
    "PROCESS": [("rejection_code", "reject_reason")],
}


def _canonicalize_entry_snapshot(stage: str, snapshot: dict[str, Any]) -> dict[str, Any]:
    result = dict(snapshot or {})
    for canonical, alias in ENTRY_SNAPSHOT_ALIASES.get(stage, []):
        canonical_value = result.get(canonical)
        alias_value = result.get(alias)
        if canonical_value in (None, "") and alias_value not in (None, ""):
            result[canonical] = alias_value
        elif alias_value in (None, "") and canonical_value not in (None, ""):
            result[alias] = canonical_value
    return result


def _fmt_utc(value: Optional[datetime]) -> Optional[str]:
    return value.replace(tzinfo=ZoneInfo("UTC")).isoformat() if value else None


def _stage_word(stage: str) -> str:
    """The stage in plain words for messages on the floor ("Winding", not "WINDER")."""
    return {"SLITTING": "Slitting", "WINDER": "Winding", "OVEN": "Oven", "PROCESS": "Process", "PACKING": "Packing", "QC": "Final QC", "DISPATCH": "Dispatch"}.get(str(stage or "").upper(), str(stage or "").title())


def _reconcile_card_times(
    *,
    stage: str,
    save_mode: str,
    card_start: Optional[datetime],
    card_end: Optional[datetime],
    now: datetime,
    job_card_created_at: Optional[datetime],
    override_reason: Optional[str],
) -> tuple[dict[str, Any], list[str]]:
    """Reconcile card Start/End times against the system entry time.

    All datetimes are naive UTC. Card times never block an entry (client decision
    2026-10-11: the card must keep moving); odd times are recorded and returned as
    soft warnings for the time-reconciliation register instead.
    """
    warnings: list[str] = []
    word = _stage_word(stage)
    times_reversed = bool(card_start and card_end and card_end < card_start)
    if times_reversed:
        warnings.append(f"{word} end time (B) is before start time (A); check the date on the card.")
    for label, value in (("start time (A)", card_start), ("end time (B)", card_end)):
        if value and value > now + FUTURE_TIME_TOLERANCE:
            warnings.append(f"{word} {label} is later than the entry time; check the time written on the card.")
    if save_mode == "complete" and stage in CARD_TIMED_STAGES and not (card_start and card_end):
        warnings.append(f"{word} was completed without card times, so the time it was entered is used as the end time.")

    if job_card_created_at and card_start and card_start < job_card_created_at - timedelta(hours=12):
        warnings.append(f"{word} start time is earlier than the job card was released; check the card date.")

    cycle_minutes: Optional[float] = None
    if card_start and card_end and not times_reversed:
        cycle_minutes = round((card_end - card_start).total_seconds() / 60.0, 1)
        if cycle_minutes > MAX_CARD_STAGE_DURATION_HOURS * 60:
            warnings.append(f"{word} cycle time is {cycle_minutes / 60:.1f} h; check the card dates.")

    anchor = card_end or card_start
    lag_minutes = round(max(0.0, (now - anchor).total_seconds() / 60.0), 1) if anchor else None
    late_entry = bool(lag_minutes is not None and lag_minutes > LATE_ENTRY_THRESHOLD_HOURS * 60)
    if late_entry:
        warnings.append(
            f"{word} entered {lag_minutes / 60:.1f} h after the card time; flagged for time reconciliation."
        )
    record = {
        "card_start_time": _fmt_utc(card_start),
        "card_end_time": _fmt_utc(card_end),
        "cycle_time_minutes": cycle_minutes,
        "entered_at": _fmt_utc(now),
        "entry_lag_minutes": lag_minutes,
        "late_entry": late_entry,
        "time_source": "CARD" if card_end else "SYSTEM_ENTRY",
        "save_mode": save_mode,
    }
    return record, warnings


def _segment_bucket_entries(
    db: Session,
    plant_id: uuid.UUID,
    stage: str,
    machine_id: Optional[uuid.UUID],
    plan_date: Optional[date],
    shift_code: Optional[str],
    exclude_id: Optional[uuid.UUID] = None,
) -> list[JobCardStageSegment]:
    query = db.query(JobCardStageSegment).filter(
        JobCardStageSegment.plant_id == plant_id,
        JobCardStageSegment.stage_type == stage,
        JobCardStageSegment.status.notin_(["COMPLETED", "CANCELLED"]),
    )
    if machine_id is None:
        query = query.filter(JobCardStageSegment.machine_id.is_(None))
    else:
        query = query.filter(JobCardStageSegment.machine_id == machine_id)
    if plan_date is None:
        query = query.filter(JobCardStageSegment.plan_date.is_(None))
    else:
        query = query.filter(JobCardStageSegment.plan_date == plan_date)
    if shift_code is None:
        query = query.filter(JobCardStageSegment.shift_code.is_(None))
    else:
        query = query.filter(JobCardStageSegment.shift_code == shift_code)
    if exclude_id:
        query = query.filter(JobCardStageSegment.id != exclude_id)
    return query.order_by(JobCardStageSegment.sequence_no.asc(), JobCardStageSegment.created_at.asc()).all()


def _resequence_stage_segments(db: Session, segments: list[JobCardStageSegment]) -> None:
    temp_base = max((int(segment.sequence_no or 0) for segment in segments), default=0) + len(segments) + 1_000
    for idx, segment in enumerate(segments, start=1):
        segment.sequence_no = temp_base + idx
    db.flush()
    for idx, segment in enumerate(segments, start=1):
        segment.sequence_no = idx


def _next_segment_sequence_for_bucket(
    db: Session,
    plant_id: uuid.UUID,
    stage: str,
    machine_id: Optional[uuid.UUID],
    plan_date: Optional[date],
    shift_code: Optional[str],
) -> int:
    query = db.query(func.max(JobCardStageSegment.sequence_no)).filter(
        JobCardStageSegment.plant_id == plant_id,
        JobCardStageSegment.stage_type == stage,
        JobCardStageSegment.status.notin_(["COMPLETED", "CANCELLED"]),
    )
    if machine_id is None:
        query = query.filter(JobCardStageSegment.machine_id.is_(None))
    else:
        query = query.filter(JobCardStageSegment.machine_id == machine_id)
    if plan_date is None:
        query = query.filter(JobCardStageSegment.plan_date.is_(None))
    else:
        query = query.filter(JobCardStageSegment.plan_date == plan_date)
    if shift_code is None:
        query = query.filter(JobCardStageSegment.shift_code.is_(None))
    else:
        query = query.filter(JobCardStageSegment.shift_code == shift_code)
    return int(query.scalar() or 0) + 1


def _temporary_segment_sequence(
    db: Session,
    plant_id: uuid.UUID,
    stage: str,
    machine_id: Optional[uuid.UUID],
    plan_date: Optional[date],
    shift_code: Optional[str],
) -> int:
    return _next_segment_sequence_for_bucket(
        db=db,
        plant_id=plant_id,
        stage=stage,
        machine_id=machine_id,
        plan_date=plan_date,
        shift_code=shift_code,
    ) + 1_000_000


def _place_stage_segment(
    db: Session,
    segment: JobCardStageSegment,
    desired_sequence: int,
    machine_id: Optional[uuid.UUID],
    plan_date: Optional[date],
    shift_code: Optional[str],
) -> None:
    old_bucket = (segment.machine_id, segment.plan_date, segment.shift_code)
    new_bucket = (machine_id, plan_date, shift_code)
    bucket_changed = old_bucket != new_bucket
    if bucket_changed:
        segment.machine_id = machine_id
        segment.plan_date = plan_date
        segment.shift_code = shift_code
        segment.sequence_no = _temporary_segment_sequence(
            db=db,
            plant_id=segment.plant_id,
            stage=segment.stage_type,
            machine_id=machine_id,
            plan_date=plan_date,
            shift_code=shift_code,
        )
        db.flush()
        previous_entries = _segment_bucket_entries(
            db=db,
            plant_id=segment.plant_id,
            stage=segment.stage_type,
            machine_id=old_bucket[0],
            plan_date=old_bucket[1],
            shift_code=old_bucket[2],
            exclude_id=segment.id,
        )
        if previous_entries:
            _resequence_stage_segments(db, previous_entries)

    target_entries = _segment_bucket_entries(
        db=db,
        plant_id=segment.plant_id,
        stage=segment.stage_type,
        machine_id=machine_id,
        plan_date=plan_date,
        shift_code=shift_code,
        exclude_id=segment.id,
    )
    position = max(1, min(desired_sequence, len(target_entries) + 1))
    segment.machine_id = machine_id
    segment.plan_date = plan_date
    segment.shift_code = shift_code
    target_entries.insert(position - 1, segment)
    _resequence_stage_segments(db, target_entries)


def _next_segment_no_for_stage(db: Session, job_card_id: uuid.UUID, stage: str) -> int:
    current_max = (
        db.query(func.max(JobCardStageSegment.segment_no))
        .filter(
            JobCardStageSegment.job_card_id == job_card_id,
            JobCardStageSegment.stage_type == stage,
        )
        .scalar()
    )
    return int(current_max or 0) + 1


def _open_stage_segments(db: Session, job_card_id: uuid.UUID, stage: str) -> list[JobCardStageSegment]:
    return (
        db.query(JobCardStageSegment)
        .filter(
            JobCardStageSegment.job_card_id == job_card_id,
            JobCardStageSegment.stage_type == stage,
            JobCardStageSegment.status.notin_(["COMPLETED", "CANCELLED"]),
        )
        .order_by(
            JobCardStageSegment.plan_date.asc().nullsfirst(),
            JobCardStageSegment.shift_code.asc().nullsfirst(),
            JobCardStageSegment.sequence_no.asc(),
            JobCardStageSegment.created_at.asc(),
        )
        .all()
    )


def _all_stage_segments(db: Session, job_card_id: uuid.UUID, stage: str) -> list[JobCardStageSegment]:
    return (
        db.query(JobCardStageSegment)
        .filter(
            JobCardStageSegment.job_card_id == job_card_id,
            JobCardStageSegment.stage_type == stage,
        )
        .order_by(JobCardStageSegment.segment_no.asc(), JobCardStageSegment.created_at.asc())
        .all()
    )


def _sync_stage_row_from_segments(
    stage_row: JobCardStage,
    segments: list[JobCardStageSegment],
) -> None:
    open_segments = [segment for segment in segments if segment.status not in {"COMPLETED", "CANCELLED"}]
    completed_segments = [segment for segment in segments if segment.status == "COMPLETED"]
    if open_segments:
        lead = open_segments[0]
        stage_row.machine_id = lead.machine_id
        stage_row.plan_date = lead.plan_date
        stage_row.shift_code = lead.shift_code
        stage_row.required_capacity = round(sum(float(segment.required_capacity or 0.0) for segment in open_segments), 2)
        if any(segment.status == "RUNNING" for segment in open_segments):
            stage_row.status = "RUNNING"
        elif any(segment.status == "ASSIGNED" for segment in open_segments):
            stage_row.status = "ASSIGNED"
        else:
            stage_row.status = _queue_status_for_stage(lead.machine_id)
    elif completed_segments:
        last_completed = max(
            completed_segments,
            key=lambda row: row.completed_at or row.started_at or row.created_at,
        )
        stage_row.machine_id = last_completed.machine_id
        stage_row.plan_date = last_completed.plan_date
        stage_row.shift_code = last_completed.shift_code
        stage_row.required_capacity = 0.0
        stage_row.status = "COMPLETED"
    else:
        stage_row.status = "PLANNED"

    if completed_segments:
        stage_row.input_qty = round(sum(float(segment.input_qty or 0.0) for segment in completed_segments), 2)
        stage_row.output_qty = round(sum(float(segment.output_qty or 0.0) for segment in completed_segments), 2)
        stage_row.scrap_qty = round(sum(float(segment.scrap_qty or 0.0) for segment in completed_segments), 2)
        starts = [segment.started_at for segment in completed_segments if segment.started_at]
        ends = [segment.completed_at for segment in completed_segments if segment.completed_at]
        if starts:
            stage_row.actual_start = min(starts)
        if ends:
            stage_row.actual_end = max(ends)


def _lane_existing_segment_load(
    db: Session,
    plant_id: uuid.UUID,
    stage: str,
    machine_id: Optional[uuid.UUID],
    plan_date: Optional[date],
    shift_code: Optional[str],
    exclude_segment_id: Optional[uuid.UUID] = None,
) -> float:
    rows = _segment_bucket_entries(
        db=db,
        plant_id=plant_id,
        stage=stage,
        machine_id=machine_id,
        plan_date=plan_date,
        shift_code=shift_code,
        exclude_id=exclude_segment_id,
    )
    return round(sum(float(row.required_capacity or 0.0) for row in rows), 2)


def _capacity_allocation_to_qty(
    stage: str,
    capacity_unit: str,
    spec_snapshot: dict[str, Any],
    remaining_qty: float,
    available_capacity: float,
) -> tuple[float, float]:
    qty_left = max(float(remaining_qty or 0.0), 0.0)
    capacity_left = max(float(available_capacity or 0.0), 0.0)
    if qty_left <= 0 or capacity_left <= 0:
        return 0.0, 0.0
    if stage == "WINDER" and capacity_unit == WINDER_METER_CAPACITY_UNIT:
        bamboo_plan = _winder_bamboo_plan_from_snapshot(spec_snapshot)
        if not bamboo_plan:
            qty = min(qty_left, capacity_left)
            return qty, qty
        selected_length_mm = max(float(bamboo_plan["selected_bamboo_length_mm"] or 0.0), 0.0)
        pcs_per_bamboo = max(int(bamboo_plan["tubes_per_bamboo"] or 1), 1)
        meters_per_bamboo = selected_length_mm / 1000.0
        if meters_per_bamboo <= 0:
            return 0.0, 0.0
        allocatable_bamboo = max(int(math.floor(capacity_left / meters_per_bamboo)), 0)
        if allocatable_bamboo <= 0:
            return 0.0, 0.0
        qty = min(qty_left, float(allocatable_bamboo * pcs_per_bamboo))
        required_capacity = _winder_capacity_meters_for_qty(qty, spec_snapshot)
        return qty, required_capacity
    if capacity_unit == WINDER_BAMBOO_CAPACITY_UNIT:
        pcs_per_bamboo = max(int(_pcs_per_bamboo_from_snapshot(spec_snapshot) or 1), 1)
        allocatable_bamboo = max(int(math.floor(capacity_left)), 0)
        if allocatable_bamboo <= 0:
            return 0.0, 0.0
        qty = min(qty_left, float(allocatable_bamboo * pcs_per_bamboo))
        required_capacity = float(math.ceil(qty / pcs_per_bamboo)) if qty > 0 else 0.0
        return qty, required_capacity
    if capacity_unit in {"REELS_PER_DAY", "BATCHES_PER_DAY"}:
        return qty_left, 1.0
    qty = min(qty_left, capacity_left)
    return qty, qty


def _future_stage_slots(
    start_date: date,
    shift_code: Optional[str],
    horizon_days: int = 30,
    closed_dates: Optional[set[date]] = None,
) -> list[tuple[date, str]]:
    ordered_codes = _shift_codes()
    current_code = shift_code if shift_code in ordered_codes else ordered_codes[0]
    start_index = ordered_codes.index(current_code)
    closed = closed_dates or set()
    slots: list[tuple[date, str]] = []
    for day_offset in range(horizon_days):
        slot_day = start_date + timedelta(days=day_offset)
        if slot_day in closed:
            continue
        codes = ordered_codes[start_index:] if day_offset == 0 else ordered_codes
        for code in codes:
            slots.append((slot_day, code))
    return slots


def _resolve_active_segment(
    db: Session,
    *,
    job_card: JobCard,
    stage: str,
    segment_id: Optional[uuid.UUID],
) -> JobCardStageSegment:
    if segment_id is not None:
        segment = (
            db.query(JobCardStageSegment)
            .filter(
                JobCardStageSegment.id == segment_id,
                JobCardStageSegment.job_card_id == job_card.id,
                JobCardStageSegment.stage_type == stage,
            )
            .first()
        )
        if not segment:
            raise HTTPException(status_code=404, detail="Stage segment not found")
        if segment.status in {"COMPLETED", "CANCELLED"}:
            raise HTTPException(status_code=400, detail="Selected stage segment is not editable")
        return segment

    open_segments = _open_stage_segments(db, job_card.id, stage)
    if not open_segments:
        raise HTTPException(status_code=400, detail="No open stage segment is available")
    if len(open_segments) > 1:
        raise HTTPException(status_code=409, detail="segment_id is required when multiple open segments exist for this stage")
    return open_segments[0]


def _append_stage_segment(
    *,
    db: Session,
    job_card: JobCard,
    stage_row: JobCardStage,
    machine_id: Optional[uuid.UUID],
    plan_date: Optional[date],
    shift_code: Optional[str],
    planned_qty: float,
    required_capacity: float,
    split_source: str,
    split_parent_segment_id: Optional[uuid.UUID],
    status: str,
) -> JobCardStageSegment:
    segment = JobCardStageSegment(
        plant_id=job_card.plant_id,
        job_card_id=job_card.id,
        stage_type=stage_row.stage_type,
        segment_no=_next_segment_no_for_stage(db, job_card.id, stage_row.stage_type),
        machine_id=machine_id,
        plan_date=plan_date,
        shift_code=shift_code,
        planned_qty=round(float(planned_qty or 0.0), 2),
        required_capacity=round(float(required_capacity or 0.0), 2),
        status=status,
        split_source=split_source,
        split_parent_segment_id=split_parent_segment_id,
        sequence_no=_next_segment_sequence_for_bucket(
            db=db,
            plant_id=job_card.plant_id,
            stage=stage_row.stage_type,
            machine_id=machine_id,
            plan_date=plan_date,
            shift_code=shift_code,
        ),
    )
    db.add(segment)
    db.flush()
    return segment


def _split_segment_capacity(
    segment: JobCardStageSegment,
    primary_qty: float,
) -> tuple[float, float]:
    original_qty = float(segment.planned_qty or 0.0)
    original_capacity = float(segment.required_capacity or 0.0)
    if original_qty <= 0:
        return 0.0, 0.0
    ratio = min(max(primary_qty / original_qty, 0.0), 1.0)
    primary_capacity = round(original_capacity * ratio, 2)
    secondary_capacity = round(max(original_capacity - primary_capacity, 0.0), 2)
    return primary_capacity, secondary_capacity


def _validate_execution_capacity(
    db: Session,
    stage_row: JobCardStage,
    stage: str,
    machine: dict[str, Any],
    output_qty: float,
    entry_snapshot: dict[str, Any],
    reference_time: Optional[datetime] = None,
    card_cycle_hours: Optional[float] = None,
    override_reason: Optional[str] = None,
    warnings: Optional[list[str]] = None,
) -> None:
    machine_id = stage_row.machine_id
    if machine_id is None or stage == "PACKING":
        return

    machine_capacity = float(machine.get("capacity_value") or 0.0)
    capacity, capacity_unit = _oven_bamboo_capacity_profile(stage, machine)
    if not capacity:
        capacity, capacity_unit = _resolve_capacity_profile(
            db=db,
            plant_id=stage_row.job_card.plant_id,
            stage=stage,
            machine_id=machine_id,
            machine_capacity=machine_capacity,
        )
    if capacity and capacity > 0 and capacity_unit:
        # Bucket against the day the work physically happened (card end time),
        # not the day it was typed in; late entries otherwise eat today's capacity.
        start_utc, end_utc = _today_utc_window(reference_time or datetime.utcnow())
        normalized_shift = stage_row.shift_code or "SHIFT_A"
        completed_rows = (
            db.query(JobCardStageSegment.output_qty, JobCard.spec_snapshot)
            .join(JobCard, JobCard.id == JobCardStageSegment.job_card_id)
            .filter(
                JobCardStageSegment.stage_type == stage,
                JobCardStageSegment.machine_id == machine_id,
                JobCardStageSegment.shift_code == normalized_shift,
                JobCardStageSegment.status == "COMPLETED",
                JobCardStageSegment.completed_at.isnot(None),
                JobCardStageSegment.completed_at >= start_utc,
                JobCardStageSegment.completed_at < end_utc,
            )
            .all()
        )
        consumed_today = sum(
            _execution_load_for_capacity(
                capacity_unit=capacity_unit,
                output_qty=float(output_row or 0.0),
                spec_snapshot=spec_snapshot or {},
            )
            for output_row, spec_snapshot in completed_rows
        )
        projected = consumed_today + _execution_load_for_capacity(
            capacity_unit=capacity_unit,
            output_qty=float(output_qty or 0.0),
            spec_snapshot=stage_row.job_card.spec_snapshot or {},
        )
        # Planning is exact; the floor may beat the plan by up to +10% in a shift.
        tolerance_cap = capacity * (1.0 + OUTPUT_TOLERANCE)
        if projected > tolerance_cap and not override_reason:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"{stage} output is past the +{int(OUTPUT_TOLERANCE * 100)}% shift tolerance for {normalized_shift}. "
                    f"Projected {projected:.2f} {capacity_unit} > {tolerance_cap:.2f} {capacity_unit} "
                    f"(capacity {capacity:.2f}). Add an override reason if this is real."
                ),
            )
        if projected > capacity and warnings is not None:
            over_pct = projected / capacity * 100 - 100
            tolerance_pct = int(OUTPUT_TOLERANCE * 100)
            warnings.append(
                # Past the cap the save only went through on the override reason; say so, never "inside".
                f"{_stage_word(stage)} shift output is {over_pct:.1f}% over capacity — past the +{tolerance_pct}% tolerance, saved with the override reason."
                if projected > tolerance_cap
                else f"{_stage_word(stage)} shift output is {over_pct:.1f}% over capacity — inside the +{tolerance_pct}% tolerance."
            )

    if stage == "OVEN":
        cycle_hours = card_cycle_hours if card_cycle_hours is not None else _extract_oven_cycle_hours(stage_row, entry_snapshot or {})
        if cycle_hours is None:
            return
        if cycle_hours < OVEN_BATCH_MIN_HOURS or cycle_hours > OVEN_BATCH_MAX_HOURS:
            message = (
                f"Oven batch cycle must be between {OVEN_BATCH_MIN_HOURS:.0f} and "
                f"{OVEN_BATCH_MAX_HOURS:.0f} hours. Received {cycle_hours:.2f}."
            )
            # The card records what physically happened; a supervisor override
            # lets it be booked (flagged) instead of forcing an edited time.
            if override_reason:
                if warnings is not None:
                    warnings.append(f"{message} Accepted under override.")
                return
            raise HTTPException(status_code=409, detail=message)


# Set while a whole-card batch runs in one DB transaction: calls to other services are
# recorded here and made only after the commit, so a failed stage never leaves them behind.
_DEFERRED_EXTERNAL: ContextVar[Optional[list[dict[str, Any]]]] = ContextVar("deferred_external_calls", default=None)


def _post_fg_inward_if_configured(
    job_card: JobCard,
    final_stage_row: JobCardStage,
    packing_record: Optional[PackingRecord],
    token: str,
    plant_id: str,
    *,
    accepted_qty: Optional[float] = None,
) -> Optional[dict[str, Any]]:
    deferred = _DEFERRED_EXTERNAL.get()
    if deferred is not None:
        deferred.append({"kind": "fg_inward", "job_card_id": job_card.id, "stage_id": final_stage_row.id,
                         "packing_record_id": packing_record.id if packing_record else None})
        return None
    snapshot = final_stage_row.entry_snapshot or {}
    fg_item_id = snapshot.get("fg_item_id") or (job_card.spec_snapshot or {}).get("fg_item_id")
    if not fg_item_id:
        return None

    output_qty = float(final_stage_row.output_qty or 0.0)
    if (job_card.spec_snapshot or {}).get("entry_model") == "V2":
        if accepted_qty is None:
            raise HTTPException(409, "Final QC accepted quantity is required for finished-goods inward")
        output_qty = min(output_qty, float(accepted_qty))
    if output_qty <= 0:
        return None

    try:
        fg_item_uuid = str(uuid.UUID(str(fg_item_id)))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid fg_item_id in stage snapshot") from exc

    batch_no = str(snapshot.get("fg_batch_no") or f"FG-{str(job_card.id).replace('-', '')[:8].upper()}")
    payload = {
        "item_id": fg_item_uuid,
        "batch_no": batch_no,
        "qty": output_qty,
        "production_job_id": str(job_card.id),
        "spec_id": str(job_card.spec_id),
        "external_ref": f"FG-{job_card.id}",
        "location_id": (
            str(packing_record.location_id)
            if packing_record and packing_record.location_id
            else (str(final_stage_row.location_id) if final_stage_row.location_id else None)
        ),
        "stock_status": (
            str(packing_record.stock_status)
            if packing_record and packing_record.stock_status
            else str(snapshot.get("stock_status") or "UNRESTRICTED")
        ),
    }
    with httpx.Client(timeout=10.0) as client:
        response = client.post(
            f"{settings.INVENTORY_SERVICE_URL}/fg-inward/",
            json=payload,
            headers={"Authorization": f"Bearer {token}", "X-Plant-ID": plant_id},
        )
    if response.status_code not in (200, 201):
        raise HTTPException(status_code=502, detail="Failed to post FG inward for completed job card")
    result = response.json() if response.headers.get("content-type", "").startswith("application/json") else None
    if result is not None and accepted_qty is not None:
        result = {**result, "fg_accepted_qty": output_qty}
    return result


def _apply_fg_inward_snapshot(
    packing_record: Optional[PackingRecord],
    fg_inward_result: Optional[dict[str, Any]],
) -> None:
    if not packing_record or not fg_inward_result:
        return
    snapshot = dict(packing_record.snapshot or {})
    snapshot["inventory_batch_id"] = fg_inward_result.get("batch_id")
    snapshot["inventory_transaction_id"] = fg_inward_result.get("transaction_id")
    snapshot["inventory_stock_status"] = fg_inward_result.get("stock_status")
    for key in ("fg_accepted_qty", "qc_rejected_qty"):
        if key in fg_inward_result:snapshot[key] = fg_inward_result[key]
    packing_record.snapshot = snapshot


def _dynamic_field_map(spec: dict[str, Any]) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for row in spec.get("dynamic_fields") or []:
        key = row.get("field_key")
        if key:
            values[str(key)] = row.get("value")
    return values


def _snapshot_value(value: Any) -> Any:
    if value in (None, "", "null"):
        return None
    return value


def _snapshot_json(value: Any, fallback: Any) -> Any:
    raw = _snapshot_value(value)
    if raw is None:
        return fallback
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(str(raw))
    except (TypeError, ValueError, json.JSONDecodeError):
        return fallback


def _snapshot_float(value: Any) -> Optional[float]:
    value = _snapshot_value(value)
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _snapshot_midpoint(min_value: Any, max_value: Any) -> Optional[float]:
    min_number = _snapshot_float(min_value)
    max_number = _snapshot_float(max_value)
    if min_number is None or max_number is None:
        return None
    return round((min_number + max_number) / 2, 2)


def _snapshot_date(value: Any) -> Optional[date]:
    raw = _snapshot_value(value)
    if raw is None:
        return None
    try:
        return date.fromisoformat(str(raw))
    except ValueError:
        return None


def _snapshot_due_date(snapshot: Optional[dict[str, Any]], sales_order: Optional[SalesOrder] = None) -> Optional[date]:
    snapshot = snapshot or {}
    if "sales_order_line_due_date" in snapshot and _snapshot_value(snapshot.get("sales_order_line_due_date")) is None:
        # Released without a delivery date (optional since 28 Oct 2026): "No date", never overdue.
        # The local order copy's date is only a placeholder then, so it is not used.
        return None
    return _snapshot_date(snapshot.get("sales_order_line_due_date")) or (
        sales_order.due_date if sales_order else None
    )


def _job_due_date(job_card: JobCard, sales_order: Optional[SalesOrder] = None) -> Optional[date]:
    return _snapshot_due_date(job_card.spec_snapshot, sales_order)


def _format_measure(value: Any, digits: int = 2) -> str:
    number = _snapshot_float(value)
    if number is None:
        return ""
    if math.isclose(number, round(number), abs_tol=1e-9):
        return str(int(round(number)))
    return f"{number:.{digits}f}".rstrip("0").rstrip(".")


def _display_bool(value: Any) -> str:
    raw = _snapshot_value(value)
    if raw is None:
        return ""
    normalized = str(raw).strip().lower()
    if normalized in {"true", "1", "yes", "y"}:
        return "Yes"
    if normalized in {"false", "0", "no", "n"}:
        return "No"
    return str(raw)


def _notch_tooling_usage_from_values(values: dict[str, Any]) -> list[dict[str, Any]]:
    usage: list[dict[str, Any]] = []
    for field_key, (category, label) in NOTCH_TOOL_FIELD_CATEGORY_MAP.items():
        value = values.get(field_key)
        value_text = str(value or "").strip()
        if not value_text:
            continue
        usage.append(
            {
                "field_key": field_key,
                "label": label,
                "category": category,
                "tool_name": value_text,
            }
        )
    return usage


def _notch_tooling_usage_from_snapshot(spec_snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    existing = spec_snapshot.get("tooling_usage")
    if isinstance(existing, list):
        return [row for row in existing if isinstance(row, dict)]
    profile_usage = ((spec_snapshot.get("notch_tooling") or {}).get("tooling_usage")) if isinstance(spec_snapshot.get("notch_tooling"), dict) else None
    if isinstance(profile_usage, list):
        return [row for row in profile_usage if isinstance(row, dict)]
    return _notch_tooling_usage_from_values(spec_snapshot)


def _derive_thickness(
    outer_min: Any,
    outer_max: Any,
    inner_min: Any,
    inner_max: Any,
) -> dict[str, Optional[float]]:
    od_avg = _snapshot_midpoint(outer_min, outer_max)
    id_avg = _snapshot_midpoint(inner_min, inner_max)
    od_min = _snapshot_float(outer_min)
    od_max = _snapshot_float(outer_max)
    id_min = _snapshot_float(inner_min)
    id_max = _snapshot_float(inner_max)

    return {
        "avg": round((od_avg - id_avg) / 2, 2) if od_avg is not None and id_avg is not None else None,
        "min": round((od_min - id_max) / 2, 2) if od_min is not None and id_max is not None else None,
        "max": round((od_max - id_min) / 2, 2) if od_max is not None and id_min is not None else None,
    }


def _size_label(spec_snapshot: dict[str, Any]) -> str:
    id_avg = _snapshot_float(spec_snapshot.get("id_avg_mm")) or _snapshot_midpoint(spec_snapshot.get("id_min_mm"), spec_snapshot.get("id_max_mm"))
    od_avg = _snapshot_float(spec_snapshot.get("od_avg_mm")) or _snapshot_midpoint(spec_snapshot.get("od_min_mm"), spec_snapshot.get("od_max_mm"))
    # The optional actual height is a downstream display override only. Recipe,
    # yield and consumption math continue to use the selected tube master range.
    length_avg = _snapshot_float(spec_snapshot.get("actual_tube_height_mm"))
    if length_avg is None or length_avg <= 0:
        length_avg = _snapshot_midpoint(spec_snapshot.get("length_min_mm"), spec_snapshot.get("length_max_mm"))
    parts = [_format_measure(id_avg), _format_measure(od_avg), _format_measure(length_avg)]
    if not any(parts):
        return "-"
    return " x ".join(part or "-" for part in parts)


def _packing_instructions(dynamic_map: dict[str, Any]) -> str:
    box_code = dynamic_map.get("box_code") or dynamic_map.get("box")
    parts: list[str] = []
    if dynamic_map.get("bundle_type"):
        parts.append(f"Bundle {dynamic_map['bundle_type']}")
    if dynamic_map.get("bundle_code"):
        parts.append(f"Bundle Code {dynamic_map['bundle_code']}")
    if dynamic_map.get("packing_ply"):
        parts.append(f"Packing Ply {dynamic_map['packing_ply']}")
    if dynamic_map.get("qty_per_box"):
        parts.append(f"Qty/Box {dynamic_map['qty_per_box']}")
    if dynamic_map.get("packing_pcs"):
        parts.append(f"Packing Pcs {dynamic_map['packing_pcs']}")
    if box_code:
        parts.append(f"Box {box_code}")
    if dynamic_map.get("box_size"):
        parts.append(f"Box Size {dynamic_map['box_size']}")
    if _display_bool(dynamic_map.get("plastic_required")) == "Yes":
        parts.append(f"Plastic Yes ({dynamic_map.get('plastic_sku') or 'SKU pending'})")
    elif dynamic_map.get("plastic_sku"):
        parts.append(f"Plastic SKU {dynamic_map['plastic_sku']}")
    if dynamic_map.get("plastic_per_box"):
        parts.append(f"Plastic/Box {dynamic_map['plastic_per_box']}")
    if dynamic_map.get("fadda_sku"):
        parts.append(f"Fadda {dynamic_map['fadda_sku']}")
    if dynamic_map.get("fadda_per_box"):
        parts.append(f"Fadda/Box {dynamic_map['fadda_per_box']}")
    if _display_bool(dynamic_map.get("bopp_required")) == "Yes":
        parts.append("BOPP Yes")
    if dynamic_map.get("special_instructions"):
        parts.append(str(dynamic_map["special_instructions"]))
    return " | ".join(parts)


def _serialize_job_quality_inspection(row: QualityInspection) -> dict[str, Any]:
    evaluation = dict(getattr(row, "evaluation", None) or {})
    frozen = list(evaluation.get("frozen_rules") or [])
    return {
        "id": str(row.id),
        "stage_type": row.stage_type,
        "status": row.status,
        "readings": row.readings or {},
        "failures": row.failures or [],
        "reasons": getattr(row, "reasons", None) or {},
        "sample_id": getattr(row, "sample_id", None),
        "evaluation": evaluation,
        "frozen_rules": frozen,
        "profile_revision": evaluation.get("profile_revision"),
        "created_by": row.created_by,
        "created_at": row.created_at,
        "measured_at": evaluation.get("measured_at"),
        "recorded_at": evaluation.get("recorded_at"),
        "late_quality_exception": bool(evaluation.get("late_quality_exception")),
        "late_exception_label": evaluation.get("late_exception_label"),
        "surviving_stock": list(evaluation.get("surviving_stock") or []),
        "earlier_shipments": list(evaluation.get("earlier_shipments") or []),
        "retroactive_prevention_claimed": bool(evaluation.get("retroactive_prevention_claimed")),
    }


def _is_stored_snapshot(spec_snapshot: dict[str, Any]) -> bool:
    required_keys = [
        "weight_min_g",
        "weight_max_g",
        "cs_min_n",
        "cs_max_n",
        "moisture_min_pct",
        "moisture_max_pct",
        "bamboo_max_length",
        "cut_loss_mm",
    ]
    return all(spec_snapshot.get(key) is not None for key in required_keys)


def _merge_spec_snapshot(base_snapshot: dict[str, Any], spec_payload: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base_snapshot)
    dynamic_map = _dynamic_field_map(spec_payload)

    for key in [
        "approved_cs",
        "weight_min_g",
        "weight_max_g",
        "cs_min_n",
        "cs_max_n",
        "moisture_min_pct",
        "moisture_max_pct",
        "parchment_color",
        "shrink_percent",
        "bamboo_max_length",
        "cut_loss_mm",
    ]:
        if merged.get(key) is None and spec_payload.get(key) is not None:
            merged[key] = spec_payload.get(key)

    flat_dynamic = {
        "actual_tube_height_mm": dynamic_map.get("actual_tube_height_mm"),
        "notch_type": dynamic_map.get("notch_type"),
        "notch_distance_mm": dynamic_map.get("notch_distance_mm"),
        "notch_depth_mm": dynamic_map.get("notch_depth_mm"),
        "notching_holder": dynamic_map.get("notching_holder"),
        "notching_blade": dynamic_map.get("notching_blade"),
        "blade": dynamic_map.get("notching_blade"),
        "holder": dynamic_map.get("notching_holder"),
        "v_flat": dynamic_map.get("v_flat"),
        "punch": dynamic_map.get("punch"),
        "notch_direction": dynamic_map.get("notch_direction") or dynamic_map.get("tube_direction"),
        "tube_direction": dynamic_map.get("notch_direction") or dynamic_map.get("tube_direction"),
        "tooling_usage": _notch_tooling_usage_from_values(dynamic_map),
        "top_paper_required": dynamic_map.get("top_paper_required"),
        "bundle_type": dynamic_map.get("bundle_type"),
        "bundle_code": dynamic_map.get("bundle_code"),
        "packing_ply": dynamic_map.get("packing_ply"),
        "qty_per_box": dynamic_map.get("qty_per_box"),
        "packing_pcs": dynamic_map.get("packing_pcs"),
        "box_code": dynamic_map.get("box_code") or dynamic_map.get("box"),
        "box_size": dynamic_map.get("box_size"),
        "box_unit_weight_kg": dynamic_map.get("box_unit_weight_kg"),
        "plastic_required": _display_bool(dynamic_map.get("plastic_required")),
        "plastic_sku": dynamic_map.get("plastic_sku"),
        "plastic_size": dynamic_map.get("plastic_size"),
        "plastic_unit_weight_kg": dynamic_map.get("plastic_unit_weight_kg"),
        "plastic_weight_per_box_kg": dynamic_map.get("plastic_weight_per_box_kg"),
        "plastic_per_box": dynamic_map.get("plastic_per_box"),
        "fadda_sku": dynamic_map.get("fadda_sku"),
        "fadda_unit_weight_kg": dynamic_map.get("fadda_unit_weight_kg"),
        "fadda_weight_per_box_kg": dynamic_map.get("fadda_weight_per_box_kg"),
        "fadda_per_box": dynamic_map.get("fadda_per_box"),
        "bopp_required": _display_bool(dynamic_map.get("bopp_required")),
        "box": dynamic_map.get("box_code") or dynamic_map.get("box"),
        "special_instructions": dynamic_map.get("special_instructions"),
        "packing_instructions": _packing_instructions(dynamic_map),
    }
    for key, value in flat_dynamic.items():
        if merged.get(key) is None and value not in (None, ""):
            merged[key] = value

    # Started/issued jobs keep the frozen QC revision. Live spec rev B must not leak in.
    if "qc_profile" not in merged and isinstance(base_snapshot.get("qc_profile"), dict):
        merged["qc_profile"] = dict(base_snapshot.get("qc_profile") or {})
    for key in ("qc_setup_status", "missing_qc_setup", "missing_profile_marker", "qc_profile_attach"):
        if key not in merged and key in (base_snapshot or {}):
            merged[key] = base_snapshot.get(key)
    if str(merged.get("qc_setup_status") or "").strip().lower() != "attached":
        apply_qc_setup_marker(merged)
    return merged


def _format_ref(prefix: str, value: Any) -> str:
    try:
        return f"{prefix}-{str(value).replace('-', '')[:8].upper()}"
    except Exception:
        return f"{prefix}-UNKNOWN"


def _reference_search_terms(value: str) -> list[str]:
    text = str(value or "").strip()
    if not text:
        return []
    if text.upper() in {"JC", "JOB", "JOB CARD", "JOB-CARD", "LOT", "SO", "SPEC"}:
        return []
    terms = [text]
    upper = text.upper()
    for prefix in ("JC-", "LOT-", "SO-", "LINE-", "SPEC-", "MC-"):
        if upper.startswith(prefix) and len(text) > len(prefix):
            terms.append(text[len(prefix):])
    compact = text.replace("-", "")
    if compact and compact != text:
        terms.append(compact)
    return list(dict.fromkeys(term for term in terms if term))


def _lot_number_for_job_card(job_card: JobCard) -> str:
    # One job card is one client batch/lot: the lot number is the job card number.
    if getattr(job_card, "job_card_no", None):
        return str(job_card.job_card_no)
    created_at = getattr(job_card, "created_at", None)
    created_on = created_at.date() if created_at else datetime.utcnow().date()
    short_ref = str(job_card.id).replace("-", "")[:6].upper()
    return f"{created_on.strftime('%d/%m')}/{short_ref}"


def _build_document_snapshot(
    job_card: JobCard,
    sales_order: Optional[SalesOrder],
    spec_snapshot: dict[str, Any],
    stages: list[JobCardStage],
    snapshot_mode: str,
) -> dict[str, Any]:
    missing_fields: list[str] = []

    def required_value(key: str) -> Any:
        value = _snapshot_value(spec_snapshot.get(key))
        if value is None:
            missing_fields.append(key)
        return value

    id_min = required_value("id_min_mm")
    id_max = required_value("id_max_mm")
    od_min = required_value("od_min_mm")
    od_max = required_value("od_max_mm")
    length_min = required_value("length_min_mm")
    length_max = required_value("length_max_mm")
    weight_min = required_value("weight_min_g")
    weight_max = required_value("weight_max_g")
    cs_min = required_value("cs_min_n")
    cs_max = required_value("cs_max_n")
    moisture_min = required_value("moisture_min_pct")
    moisture_max = required_value("moisture_max_pct")

    id_avg = _snapshot_float(spec_snapshot.get("id_avg_mm")) or _snapshot_midpoint(id_min, id_max)
    od_avg = _snapshot_float(spec_snapshot.get("od_avg_mm")) or _snapshot_midpoint(od_min, od_max)
    design_length_avg = _snapshot_float(spec_snapshot.get("design_length_mm")) or _snapshot_midpoint(length_min, length_max)
    actual_height = _snapshot_float(spec_snapshot.get("actual_tube_height_mm"))
    length_avg = actual_height if actual_height is not None and actual_height > 0 else design_length_avg
    weight_avg = (
        _snapshot_float(spec_snapshot.get("weight_avg_g"))
        or _snapshot_float(spec_snapshot.get("target_tube_weight"))
        or _snapshot_midpoint(weight_min, weight_max)
    )
    cs_avg = (
        _snapshot_float(spec_snapshot.get("cs_avg_n"))
        or _snapshot_float(spec_snapshot.get("approved_cs"))
        or _snapshot_float(spec_snapshot.get("required_cs"))
        or _snapshot_midpoint(cs_min, cs_max)
    )
    moisture_avg = _snapshot_float(spec_snapshot.get("moisture_avg_pct")) or _snapshot_midpoint(moisture_min, moisture_max)
    thickness = _derive_thickness(od_min, od_max, id_min, id_max)

    bamboo_plan = _resolve_bamboo_plan_for_length(
        design_length_avg,
        bamboo_min=float(spec_snapshot.get("bamboo_min_length") or 1390.0),
        bamboo_max=float(spec_snapshot.get("bamboo_max_length") or 1560.0),
        bamboo_increment=float(spec_snapshot.get("bamboo_increment_mm") or 10.0),
        cut_loss=float(spec_snapshot.get("cut_loss_mm") or 40.0),
    )
    usable_length = float(bamboo_plan["usable_length_mm"]) if bamboo_plan else None
    selected_bamboo_length = float(bamboo_plan["selected_bamboo_length_mm"]) if bamboo_plan else None
    pcs_per_bamboo = int(bamboo_plan["tubes_per_bamboo"]) if bamboo_plan else None

    order_qty = float(sales_order.order_qty) if sales_order else float(job_card.planned_qty)
    target_bamboo_count = None
    if pcs_per_bamboo and pcs_per_bamboo > 0:
        target_bamboo_count = int(math.ceil(float(job_card.planned_qty) / pcs_per_bamboo))

    shrink_percent = _snapshot_float(spec_snapshot.get("shrink_percent"))
    recovery_factor = None
    if shrink_percent is not None and shrink_percent < 100:
        recovery_factor = 1 - (shrink_percent / 100)

    oven_dry_weight = None
    if weight_avg is not None:
        if recovery_factor and recovery_factor > 0:
            oven_dry_weight = round(weight_avg / recovery_factor, 2)
        else:
            oven_dry_weight = round(weight_avg, 2)

    with_mandrel_weight = None
    if oven_dry_weight is not None:
        with_mandrel_weight = round(oven_dry_weight + max(thickness.get("avg") or 0, 0), 2)

    first_machine_id = next((str(stage.machine_id) for stage in stages if stage.machine_id), None)
    stage_lookup = {
        getattr(row, "stage_type"): row
        for row in stages
        if getattr(row, "stage_type", None)
    }
    material_plan_snapshot = dict(getattr(job_card, "material_plan_snapshot", {}) or {})
    yield_snapshot = dict(material_plan_snapshot.get("yield_snapshot") or {})
    bom_snapshot = dict(material_plan_snapshot.get("bom_snapshot") or {})
    raw_materials = dict(bom_snapshot.get("raw_materials") or {})
    expected_output = dict(bom_snapshot.get("expected_output") or {})
    weight_bridge = dict(bom_snapshot.get("weight_bridge") or {})
    calculation_references = dict(bom_snapshot.get("calculation_references") or {})
    weight_calculation = dict(calculation_references.get("weight_calculation") or {})
    parchment_snapshot = dict(raw_materials.get("parchment") or {})
    bamboo_snapshot = dict(raw_materials.get("bamboo") or {})
    adhesives_snapshot = dict(raw_materials.get("adhesives") or {})
    # Cards released before 30 Oct 2026 carry CONFLICT only because an old recipe said "no parchment":
    # they read as aligned and print the colour chosen at release (client 2026-10-30, old specs).
    parchment_resolution, parchment_conflict = _effective_parchment_resolution(spec_snapshot)
    if parchment_resolution == "CONFLICT":
        exact_parchment = spec_snapshot.get("parchment_color") or ""
    else:
        exact_parchment = (
            spec_snapshot.get("sales_order_line_parchment_color")
            or spec_snapshot.get("parchment_color")
            or ""
        )
    parchment_parts = [part.strip() for part in str(exact_parchment).split("·") if part.strip()]
    parchment_family = parchment_parts[0] if parchment_parts else ""
    parchment_pattern = parchment_parts[-1] if len(parchment_parts) > 1 else exact_parchment
    winder_stage = stage_lookup.get("WINDER")
    process_stage = stage_lookup.get("PROCESS")
    packing_stage = stage_lookup.get("PACKING")
    dispatch_stage = stage_lookup.get("DISPATCH")
    recipe_sheet_payload = _snapshot_json(spec_snapshot.get("recipe_sheet_json"), {})
    recipe_rows_raw = recipe_sheet_payload.get("rows") if isinstance(recipe_sheet_payload, dict) else []
    recipe_rows = recipe_rows_raw if isinstance(recipe_rows_raw, list) else []
    if spec_snapshot.get("entry_model")=="V2":
        frozen_recipe=material_plan_snapshot.get("recipe_snapshot") or {}
        recipe_rows=frozen_recipe.get("sheet_rows") or [{"paper_id":l.get("paper_id"),"code":l.get("paper_id"),"gsm":l.get("gsm_snapshot"),"bfPerPly":l.get("bf_snapshot"),"bulkFactor":l.get("bulk_snapshot"),"thicknessPerPly":float(l.get("gsm_snapshot") or 0)*float(l.get("bulk_snapshot") or 1)/1000,"plyCount":1,"positionsText":str(l.get("ply_no"))} for l in frozen_recipe.get("layers",[])]
    adhesive_components_raw = _snapshot_json(spec_snapshot.get("adhesive_components_json"), [])
    adhesive_components = adhesive_components_raw if isinstance(adhesive_components_raw, list) else []
    first_adhesive_component = adhesive_components[0] if adhesive_components and isinstance(adhesive_components[0], dict) else {}
    tube_dry_weight_g = _snapshot_float(weight_bridge.get("predicted_dry_tube_g")) or weight_avg
    tube_wet_weight_g = _snapshot_float(weight_bridge.get("predicted_wet_tube_g")) or oven_dry_weight
    bamboo_dry_weight_g = (
        round(float(tube_dry_weight_g) * float(pcs_per_bamboo), 2)
        if tube_dry_weight_g is not None and pcs_per_bamboo
        else None
    )
    bamboo_wet_weight_g = (
        round(float(tube_wet_weight_g) * float(pcs_per_bamboo), 2)
        if tube_wet_weight_g is not None and pcs_per_bamboo
        else _snapshot_float(weight_bridge.get("bamboo_required_wet_g"))
    )
    bamboo_trim_wet_weight_g = _snapshot_float(weight_bridge.get("bamboo_trim_wet_g"))
    bamboo_trim_dry_weight_g = _snapshot_float(weight_bridge.get("bamboo_trim_dry_g"))
    whole_bamboo_wet_weight_g = _snapshot_float(weight_bridge.get("whole_bamboo_wet_g"))
    whole_bamboo_dry_weight_g = _snapshot_float(weight_bridge.get("whole_bamboo_dry_g"))

    return {
        "header": {
            "company_name": "Hari Om Paper",
            "logo_key": "hariom",
            # A full link when the public site is known, so a phone camera opens the card; else the path.
            "qr_value": f"{os.getenv('PUBLIC_APP_ORIGIN', '').strip().rstrip('/')}/production/entry/{job_card.id}",
            "date": str(job_card.created_at.date()),
            "shift": "",
            "plant_id": str(job_card.plant_id),
            "sales_order_no": spec_snapshot.get("sales_order_po_number") or spec_snapshot.get("sales_order_order_no"),
            "po_number": spec_snapshot.get("sales_order_po_number"),
            "po_date": spec_snapshot.get("sales_order_po_date"),
            "job_card_number": getattr(job_card, "job_card_no", None) or _format_ref("JC", job_card.id),
            "lot_number": spec_snapshot.get("lot_number") or _lot_number_for_job_card(job_card),
            "customer_name": spec_snapshot.get("customer_name_snapshot") or spec_snapshot.get("customer_name") or "-",
            "product_size_label": _size_label(spec_snapshot),
            "product_code": getattr(job_card, "product_code", None) or spec_snapshot.get("product_code"),
            "spec_reference": spec_snapshot.get("spec_reference") or "",
            "color": exact_parchment,
            "parchment_family": parchment_family,
            "parchment_pattern": parchment_pattern,
            "parchment_resolution": parchment_resolution,
            "parchment_conflict": parchment_conflict,
            "approved_parchment_color": spec_snapshot.get("parchment_color"),
            "ordered_parchment_color": spec_snapshot.get("sales_order_line_parchment_color"),
            "mandrel_id": str(spec_snapshot.get("mandrel_id") or ""),
            "order_quantity_pcs": order_qty,
            "release_lot_id": str(getattr(job_card, "release_lot_id", None)) if getattr(job_card, "release_lot_id", None) else "",
            "release_qty_pcs": float(getattr(job_card, "released_qty", None) or job_card.planned_qty or 0.0),
            "assigned_winder_machine_id": str(getattr(job_card, "assigned_winder_machine_id", None)) if getattr(job_card, "assigned_winder_machine_id", None) else "",
            "required_cs": _snapshot_float(spec_snapshot.get("required_cs")),
            "pcs_per_bamboo": pcs_per_bamboo,
            "parchment_paper": exact_parchment or "WITHOUT PARCHMENT",
            "denier": str(spec_snapshot.get("denier") or ""),
            "release_remark": str(spec_snapshot.get("release_remark") or ""),
            "target_bamboo_count": material_plan_snapshot.get("target_bamboo_count") or target_bamboo_count,
            "selected_bamboo_length_mm": selected_bamboo_length,
            "usable_length_mm": usable_length,
            "trim_loss_mm": _snapshot_float(spec_snapshot.get("cut_loss_mm")) or _snapshot_float(yield_snapshot.get("cut_loss_mm")),
            "line_machine_id": first_machine_id,
            "planned_output_qty": material_plan_snapshot.get("planned_output_qty") or float(job_card.planned_qty or 0.0),
            "issued_input_qty": _snapshot_float(getattr(winder_stage, "input_qty", None)),
            "produced_output_qty": _snapshot_float(getattr(process_stage, "output_qty", None))
            or _snapshot_float(getattr(winder_stage, "output_qty", None)),
            "packed_qty": _snapshot_float(getattr(packing_stage, "output_qty", None)),
            "dispatched_qty": _snapshot_float(getattr(dispatch_stage, "output_qty", None)),
            "tube_dry_weight_g": tube_dry_weight_g,
            "tube_wet_weight_g": tube_wet_weight_g,
            "bamboo_dry_weight_g": bamboo_dry_weight_g,
            "bamboo_wet_weight_g": bamboo_wet_weight_g,
            "bamboo_trim_dry_weight_g": bamboo_trim_dry_weight_g,
            "bamboo_trim_wet_weight_g": bamboo_trim_wet_weight_g,
            "whole_bamboo_dry_weight_g": whole_bamboo_dry_weight_g,
            "whole_bamboo_wet_weight_g": whole_bamboo_wet_weight_g,
            "weight_per_mm_g": _snapshot_float(weight_bridge.get("weight_per_mm_g")),
        },
        "client_spec": {
            "id": {"avg": id_avg, "min": _snapshot_float(id_min), "max": _snapshot_float(id_max)},
            "od": {"avg": od_avg, "min": _snapshot_float(od_min), "max": _snapshot_float(od_max)},
            "length": {"avg": length_avg, "min": _snapshot_float(length_min), "max": _snapshot_float(length_max)},
            "tube_weight": {
                "avg": weight_avg,
                "min": _snapshot_float(weight_min),
                "max": _snapshot_float(weight_max),
            },
            "cs": {"avg": cs_avg, "min": _snapshot_float(cs_min), "max": _snapshot_float(cs_max)},
            "moisture": {
                "avg": moisture_avg,
                "min": _snapshot_float(moisture_min),
                "max": _snapshot_float(moisture_max),
            },
            "thickness": thickness,
        },
        "manufacturing_spec": {
            "oven_dry_weight": oven_dry_weight,
            "with_mandrel_weight": with_mandrel_weight,
            "winder_pre_dry_cs": round(cs_avg * 0.40, 2) if cs_avg is not None else None,
            "final_required_cs": cs_avg,
            "gsm_derived": None,
            "tube_dry_weight_g": tube_dry_weight_g,
            "tube_wet_weight_g": tube_wet_weight_g,
            "dry_weight_per_mm_g": _snapshot_float(weight_bridge.get("dry_weight_per_mm_g")) or _snapshot_float(weight_bridge.get("weight_per_mm_g")),
            "wet_weight_per_mm_g": _snapshot_float(weight_bridge.get("wet_weight_per_mm_g")),
            "weight_per_mm_g": _snapshot_float(weight_bridge.get("weight_per_mm_g")),
            "bamboo_dry_weight_g": bamboo_dry_weight_g,
            "bamboo_wet_weight_g": bamboo_wet_weight_g,
            "bamboo_trim_dry_weight_g": bamboo_trim_dry_weight_g,
            "bamboo_trim_wet_weight_g": bamboo_trim_wet_weight_g,
            "whole_bamboo_dry_weight_g": whole_bamboo_dry_weight_g,
            "whole_bamboo_wet_weight_g": whole_bamboo_wet_weight_g,
            "trim_loss_mm": _snapshot_float(spec_snapshot.get("cut_loss_mm")) or _snapshot_float(yield_snapshot.get("cut_loss_mm")),
            "selected_bamboo_length_mm": selected_bamboo_length,
            "usable_length_mm": usable_length,
            "pcs_per_bamboo": pcs_per_bamboo,
            "target_bamboo_count": material_plan_snapshot.get("target_bamboo_count") or target_bamboo_count,
            "moisture_limits": {
                "min": _snapshot_float(moisture_min),
                "max": _snapshot_float(moisture_max),
            },
        },
        "setup_tooling": {
            "mandrel": str(spec_snapshot.get("mandrel_id") or ""),
            "spec_reference": spec_snapshot.get("spec_reference") or "",
            "tube_direction": spec_snapshot.get("notch_direction") or spec_snapshot.get("tube_direction") or "",
            "notch_direction": spec_snapshot.get("notch_direction") or spec_snapshot.get("tube_direction") or "",
            "notch_type": spec_snapshot.get("notch_type") or "",
            "notch_distance": spec_snapshot.get("notch_distance_mm") or "",
            "notch_depth": spec_snapshot.get("notch_depth_mm") or "",
            "notching_holder": spec_snapshot.get("notching_holder") or spec_snapshot.get("holder") or "",
            "punch": spec_snapshot.get("punch") or "",
            "blade": spec_snapshot.get("notching_blade") or spec_snapshot.get("blade") or "",
            "v_flat": spec_snapshot.get("v_flat") or "",
            "tooling_usage": _notch_tooling_usage_from_snapshot(spec_snapshot),
            "bundle_type": spec_snapshot.get("bundle_type") or "",
            "bundle_code": spec_snapshot.get("bundle_code") or "",
            "packing_ply": spec_snapshot.get("packing_ply") or "",
            "qty_per_box": spec_snapshot.get("qty_per_box") or "",
            "packing_pcs": spec_snapshot.get("packing_pcs") or "",
            "box_code": spec_snapshot.get("box_code") or spec_snapshot.get("box") or "",
            "box": spec_snapshot.get("box_code") or spec_snapshot.get("box") or "",
            "box_size": spec_snapshot.get("box_size") or "",
            "box_unit_weight_kg": spec_snapshot.get("box_unit_weight_kg") or "",
            "plastic_required": spec_snapshot.get("plastic_required") or "",
            "plastic_sku": spec_snapshot.get("plastic_sku") or "",
            "plastic_size": spec_snapshot.get("plastic_size") or "",
            "plastic_unit_weight_kg": spec_snapshot.get("plastic_unit_weight_kg") or "",
            "plastic_weight_per_box_kg": spec_snapshot.get("plastic_weight_per_box_kg") or "",
            "plastic_per_box": spec_snapshot.get("plastic_per_box") or "",
            "fadda_sku": spec_snapshot.get("fadda_sku") or "",
            "fadda_unit_weight_kg": spec_snapshot.get("fadda_unit_weight_kg") or "",
            "fadda_weight_per_box_kg": spec_snapshot.get("fadda_weight_per_box_kg") or "",
            "fadda_per_box": spec_snapshot.get("fadda_per_box") or "",
            "bopp_required": spec_snapshot.get("bopp_required") or "",
            "special_instructions": spec_snapshot.get("special_instructions") or "",
            "packing_instructions": spec_snapshot.get("packing_instructions") or "",
        },
        "material_truth": {
            "planned_output_qty": material_plan_snapshot.get("planned_output_qty") or float(job_card.planned_qty or 0.0),
            "target_bamboo_count": material_plan_snapshot.get("target_bamboo_count") or target_bamboo_count,
            "pcs_per_bamboo": pcs_per_bamboo,
            "issued_input_qty": _snapshot_float(getattr(winder_stage, "input_qty", None)),
            "produced_output_qty": _snapshot_float(getattr(process_stage, "output_qty", None))
            or _snapshot_float(getattr(winder_stage, "output_qty", None)),
            "packed_qty": _snapshot_float(getattr(packing_stage, "output_qty", None)),
            "dispatched_qty": _snapshot_float(getattr(dispatch_stage, "output_qty", None)),
        },
        "recipe_summary": {
            "rows": recipe_rows,
            "adhesive_components": adhesive_components,
            "glue_base_percent": _snapshot_float(first_adhesive_component.get("base_percent")) or 12.5,
            "adhesive_total_g": _snapshot_float(weight_calculation.get("adhesive_total_g")),
            "paper_total_g": _snapshot_float(weight_calculation.get("paper_total_g"))
            or _snapshot_float(weight_bridge.get("paper_required_g")),
            "parchment_percent": _snapshot_float(parchment_snapshot.get("addition_percent")) or _snapshot_float(spec_snapshot.get("parchment_percent")),
            "parchment_weight_g": _snapshot_float(weight_calculation.get("parchment_weight_g")),
            "drying_percent": shrink_percent,
            "predicted_dry_tube_g": _snapshot_float(weight_bridge.get("predicted_dry_tube_g")),
            "predicted_wet_tube_g": _snapshot_float(weight_bridge.get("predicted_wet_tube_g")),
            "bamboo_wet_weight_g": _snapshot_float(weight_bridge.get("bamboo_required_wet_g")),
            "bamboo_trim_wet_weight_g": bamboo_trim_wet_weight_g,
            "whole_bamboo_wet_weight_g": whole_bamboo_wet_weight_g,
            "weight_match_delta_g": _snapshot_float(weight_bridge.get("weight_match_delta_g")),
        },
        "winder_section": {
            "date": str(getattr(winder_stage, "plan_date", None) or job_card.created_at.date()),
            "shift_code": getattr(winder_stage, "shift_code", None),
            "machine_id": str(getattr(winder_stage, "machine_id", "") or ""),
            "operator_name": (getattr(winder_stage, "entry_snapshot", {}) or {}).get("operator_name"),
            "supervisor_name": (getattr(winder_stage, "entry_snapshot", {}) or {}).get("supervisor_name"),
            "qc_sign": (getattr(winder_stage, "entry_snapshot", {}) or {}).get("qc_sign"),
            "output_qty": _snapshot_float(getattr(winder_stage, "output_qty", None)),
            "accepted_qty": _snapshot_float((getattr(winder_stage, "entry_snapshot", {}) or {}).get("accepted_bamboo_count")),
            "reject_qty": _snapshot_float(getattr(winder_stage, "scrap_qty", None)),
            "rejection_code": (getattr(winder_stage, "entry_snapshot", {}) or {}).get("rejection_code"),
            "start_time": getattr(winder_stage, "actual_start", None),
            "end_time": getattr(winder_stage, "actual_end", None),
            "cycle_time_minutes": (getattr(winder_stage, "entry_snapshot", {}) or {}).get("cycle_time_minutes"),
            "dimension_rows": (getattr(winder_stage, "entry_snapshot", {}) or {}).get("dimension_readings", []),
            "reel_issue_ids": list(getattr(winder_stage, "reel_issue_ids", []) or []),
        },
        "oven_section": {
            "date": str(getattr(stage_lookup.get("OVEN"), "plan_date", None) or job_card.created_at.date()),
            "shift_code": getattr(stage_lookup.get("OVEN"), "shift_code", None),
            "machine_id": str(getattr(stage_lookup.get("OVEN"), "machine_id", "") or ""),
            "operator_name": (getattr(stage_lookup.get("OVEN"), "entry_snapshot", {}) or {}).get("operator_name"),
            "supervisor_name": (getattr(stage_lookup.get("OVEN"), "entry_snapshot", {}) or {}).get("supervisor_name"),
            "qc_sign": (getattr(stage_lookup.get("OVEN"), "entry_snapshot", {}) or {}).get("qc_sign"),
            "winder_ok_qty": _snapshot_float((getattr(stage_lookup.get("OVEN"), "entry_snapshot", {}) or {}).get("bamboo_count_in"))
            or _snapshot_float(getattr(stage_lookup.get("OVEN"), "input_qty", None)),
            "output_qty": _snapshot_float(getattr(stage_lookup.get("OVEN"), "output_qty", None)),
            "reject_qty": _snapshot_float(getattr(stage_lookup.get("OVEN"), "scrap_qty", None)),
            "rejection_code": (getattr(stage_lookup.get("OVEN"), "entry_snapshot", {}) or {}).get("rejection_code"),
            "start_time": getattr(stage_lookup.get("OVEN"), "actual_start", None),
            "end_time": getattr(stage_lookup.get("OVEN"), "actual_end", None),
            "cycle_time_minutes": (getattr(stage_lookup.get("OVEN"), "entry_snapshot", {}) or {}).get("cycle_time_minutes"),
            "pre_weight": (getattr(stage_lookup.get("OVEN"), "entry_snapshot", {}) or {}).get("pre_weight"),
            "post_weight": (getattr(stage_lookup.get("OVEN"), "entry_snapshot", {}) or {}).get("post_weight"),
            "pre_moisture": (getattr(stage_lookup.get("OVEN"), "entry_snapshot", {}) or {}).get("pre_moisture"),
            "post_moisture": (getattr(stage_lookup.get("OVEN"), "entry_snapshot", {}) or {}).get("post_moisture"),
        },
        "sections_meta": {
            "legacy_notes": (
                ["Rendered with live spec fallback because this job card predates Step 7C snapshot enrichment."]
                if snapshot_mode == "legacy_fallback"
                else []
            ),
            "missing_fields": sorted(set(missing_fields)),
        },
        "qc_profile": spec_snapshot.get("qc_profile") if isinstance(spec_snapshot.get("qc_profile"), dict) else {},
        "profile_revision": (
            (spec_snapshot.get("qc_profile") or {}).get("revision")
            if isinstance(spec_snapshot.get("qc_profile"), dict)
            else None
        ),
    }


def _build_spec_snapshot(spec: dict[str, Any], priority: str) -> dict[str, Any]:
    dynamic_map = _dynamic_field_map(spec)
    profile = spec.get("profile") if isinstance(spec.get("profile"), dict) else {}
    dimensions = profile.get("dimensions") if isinstance(profile.get("dimensions"), dict) else {}
    quality = profile.get("quality_targets") if isinstance(profile.get("quality_targets"), dict) else {}

    def profile_average(section: dict[str, Any], key: str, fallback: Any) -> Optional[float]:
        band = section.get(key) if isinstance(section.get(key), dict) else {}
        return _snapshot_float(band.get("avg")) or _snapshot_float(fallback)

    id_avg = profile_average(dimensions, "id_mm", _snapshot_mid(spec.get("id_min_mm"), spec.get("id_max_mm")))
    od_avg = profile_average(dimensions, "od_mm", _snapshot_mid(spec.get("od_min_mm"), spec.get("od_max_mm")))
    length_avg = profile_average(dimensions, "length_mm", _snapshot_mid(spec.get("length_min_mm"), spec.get("length_max_mm")))
    weight_avg = profile_average(quality, "tube_weight_g", spec.get("target_tube_weight"))
    cs_avg = profile_average(quality, "cs_n", spec.get("approved_cs") or spec.get("required_cs"))
    moisture_avg = profile_average(
        quality,
        "moisture_pct",
        _snapshot_mid(spec.get("moisture_min_pct"), spec.get("moisture_max_pct")),
    )
    bamboo_plan = _resolve_bamboo_plan_for_length(
        length_avg,
        bamboo_min=float(spec.get("bamboo_min_length") or 1390.0),
        bamboo_max=float(spec.get("bamboo_max_length") or 1560.0),
        bamboo_increment=float(spec.get("bamboo_increment_mm") or 10.0),
        cut_loss=float(spec.get("cut_loss_mm") or 40.0),
    )
    slitting_hint_values = [
        dynamic_map.get("operational_requires_slitting"),
        dynamic_map.get("requires_slitting"),
        dynamic_map.get("source_material_form"),
        dynamic_map.get("source_material_type"),
        dynamic_map.get("source_reel_form"),
        dynamic_map.get("inward_form"),
        dynamic_map.get("material_form"),
        spec.get("operational_requires_slitting"),
        spec.get("requires_slitting"),
    ]
    operational_requires_slitting = False
    for hint in slitting_hint_values:
        if isinstance(hint, bool):
            operational_requires_slitting = hint
            break
        text = str(hint or "").strip().lower()
        if text in {"true", "1", "yes", "y"}:
            operational_requires_slitting = True
            break
        if any(token in text for token in ["jumbo", "roll", "mill roll"]):
            operational_requires_slitting = True
            break
        if any(token in text for token in ["reel", "slit reel", "ready reel"]):
            operational_requires_slitting = False
            break
    snapshot = {
        "spec_id": spec.get("id"),
        "spec_reference": spec.get("spec_reference"),
        "customer_id": spec.get("customer_id"),
        "customer_name_snapshot": spec.get("customer_name_snapshot", spec.get("customer_name")),
        "tube_size_id": spec.get("tube_size_id"),
        "mandrel_id": spec.get("mandrel_id"),
        "target_tube_weight": spec.get("target_tube_weight"),
        "required_cs": spec.get("required_cs"),
        "approved_cs": spec.get("approved_cs"),
        "id_min_mm": spec.get("id_min_mm"),
        "id_max_mm": spec.get("id_max_mm"),
        "od_min_mm": spec.get("od_min_mm"),
        "od_max_mm": spec.get("od_max_mm"),
        "length_min_mm": spec.get("length_min_mm"),
        "length_max_mm": spec.get("length_max_mm"),
        "id_avg_mm": id_avg,
        "od_avg_mm": od_avg,
        "design_length_mm": length_avg,
        "actual_tube_height_mm": dynamic_map.get("actual_tube_height_mm"),
        "weight_avg_g": weight_avg,
        "cs_avg_n": cs_avg,
        "moisture_avg_pct": moisture_avg,
        "weight_min_g": spec.get("weight_min_g"),
        "weight_max_g": spec.get("weight_max_g"),
        "cs_min_n": spec.get("cs_min_n"),
        "cs_max_n": spec.get("cs_max_n"),
        "moisture_min_pct": spec.get("moisture_min_pct"),
        "moisture_max_pct": spec.get("moisture_max_pct"),
        "parchment_percent": spec.get("parchment_percent"),
        "parchment_color": spec.get("parchment_color"),
        "parchment_allowed": spec.get("parchment_allowed") if spec.get("parchment_allowed") is not None else True,
        "shrink_percent": spec.get("shrink_percent"),
        "bamboo_min_length": 1390.0,
        "bamboo_max_length": spec.get("bamboo_max_length"),
        "bamboo_increment_mm": 10.0,
        "cut_loss_mm": spec.get("cut_loss_mm"),
        "selected_bamboo_length_mm": bamboo_plan.get("selected_bamboo_length_mm") if bamboo_plan else None,
        "usable_length_mm": bamboo_plan.get("usable_length_mm") if bamboo_plan else None,
        "pcs_per_bamboo": bamboo_plan.get("tubes_per_bamboo") if bamboo_plan else None,
        "status": spec.get("status"),
        "version": spec.get("version"),
        "priority": priority,
        "requires_slitting": operational_requires_slitting,
        "operational_requires_slitting": operational_requires_slitting,
        "notch_capability_required": _display_bool(dynamic_map.get("notch_required")) == "Yes",
        "top_paper_required": _display_bool(dynamic_map.get("top_paper_required")),
        "notch_type": dynamic_map.get("notch_type"),
        "notch_distance_mm": dynamic_map.get("notch_distance_mm"),
        "notch_depth_mm": dynamic_map.get("notch_depth_mm"),
        "notching_holder": dynamic_map.get("notching_holder"),
        "punch": dynamic_map.get("punch"),
        "notching_blade": dynamic_map.get("notching_blade"),
        "blade": dynamic_map.get("notching_blade"),
        "holder": dynamic_map.get("notching_holder"),
        "v_flat": dynamic_map.get("v_flat"),
        "notch_direction": dynamic_map.get("notch_direction") or dynamic_map.get("tube_direction"),
        "tube_direction": dynamic_map.get("notch_direction") or dynamic_map.get("tube_direction"),
        "tooling_usage": _notch_tooling_usage_from_values(dynamic_map),
        "bundle_type": dynamic_map.get("bundle_type"),
        "bundle_code": dynamic_map.get("bundle_code"),
        "packing_ply": dynamic_map.get("packing_ply"),
        "qty_per_box": dynamic_map.get("qty_per_box"),
        "packing_pcs": dynamic_map.get("packing_pcs"),
        "box_code": dynamic_map.get("box_code") or dynamic_map.get("box"),
        "box_size": dynamic_map.get("box_size"),
        "box_unit_weight_kg": dynamic_map.get("box_unit_weight_kg"),
        "plastic_required": _display_bool(dynamic_map.get("plastic_required")),
        "plastic_sku": dynamic_map.get("plastic_sku"),
        "plastic_size": dynamic_map.get("plastic_size"),
        "plastic_unit_weight_kg": dynamic_map.get("plastic_unit_weight_kg"),
        "plastic_weight_per_box_kg": dynamic_map.get("plastic_weight_per_box_kg"),
        "plastic_per_box": dynamic_map.get("plastic_per_box"),
        "fadda_sku": dynamic_map.get("fadda_sku"),
        "fadda_unit_weight_kg": dynamic_map.get("fadda_unit_weight_kg"),
        "fadda_weight_per_box_kg": dynamic_map.get("fadda_weight_per_box_kg"),
        "fadda_per_box": dynamic_map.get("fadda_per_box"),
        "bopp_required": _display_bool(dynamic_map.get("bopp_required")),
        "box": dynamic_map.get("box_code") or dynamic_map.get("box"),
        "special_instructions": dynamic_map.get("special_instructions"),
        "packing_instructions": _packing_instructions(dynamic_map),
        "adhesive_components_json": dynamic_map.get("adhesive_components_json"),
        "recipe_sheet_json": dynamic_map.get("recipe_sheet_json"),
        "qc_profile": spec.get("qc_profile") if isinstance(spec.get("qc_profile"), dict) else {},
    }
    return apply_qc_setup_marker(snapshot)


LEGACY_PARCHMENT_REASONS = {"parchment_not_allowed_on_recipe"}


def _effective_parchment_resolution(spec_snapshot: dict[str, Any]) -> tuple[str, Optional[dict[str, Any]]]:
    """(resolution, conflict) as the card shows it: a CONFLICT whose only reason is the old recipe
    "parchment not used" is ALIGNED (every card has a release colour since 28 Oct 2026)."""
    resolution = str(spec_snapshot.get("parchment_resolution") or "ALIGNED")
    conflict = spec_snapshot.get("parchment_conflict") or None
    if resolution == "CONFLICT":
        reasons = set((conflict or {}).get("reasons") or [])
        if reasons and reasons <= LEGACY_PARCHMENT_REASONS:
            return "ALIGNED", None
    return resolution, conflict


def _apply_commercial_parchment(spec_snapshot: dict[str, Any], line: dict[str, Any]) -> dict[str, Any]:
    """Keep the approved manufacturing parchment recipe; never silently overwrite it.

    Commercial parchment lives on sales_order_line_parchment_*. A mismatch is a
    visible CONFLICT, not a silent recipe change (COMM-08).
    """
    approved_color = spec_snapshot.get("parchment_color")
    approved_allowed = spec_snapshot.get("parchment_allowed")
    if approved_allowed is None:
        approved_allowed = True
    line_required = bool(line.get("parchment_required"))
    line_color = str(line.get("parchment_color") or "").strip() or None
    spec_snapshot["sales_order_line_parchment_required"] = line_required
    spec_snapshot["sales_order_line_parchment_color"] = line.get("parchment_color")
    reasons: list[str] = []
    # Every job card carries a parchment colour since 28 Oct 2026 (compulsory at release, "there is no
    # none"): a recipe saved "parchment not used" (old / V1 specs) is no longer a conflict, and the colour
    # chosen at release is the card colour. The recipe parchment % is never rewritten. A colour-name
    # mismatch stays a visible CONFLICT (COMM-08).
    approved_token = str(approved_color or "").strip().upper()
    ordered_token = str(line_color or "").strip().upper()
    if line_required and approved_token and ordered_token and approved_token != ordered_token:
        reasons.append("parchment_color_mismatch")
    spec_snapshot["parchment_resolution"] = "CONFLICT" if reasons else "ALIGNED"
    if reasons:
        spec_snapshot["parchment_conflict"] = {
            "approved_color": approved_color,
            "approved_allowed": approved_allowed,
            "ordered_required": line_required,
            "ordered_color": line_color,
            "reasons": reasons,
        }
    return spec_snapshot


def _line_requires_slitting(line: dict[str, Any], spec_snapshot: dict[str, Any]) -> bool:
    del line
    return bool(spec_snapshot.get("operational_requires_slitting") or spec_snapshot.get("requires_slitting"))


def _primary_recipe_snapshot(spec_id: uuid.UUID, token: str, plant_id: str) -> dict[str, Any]:
    recipes = _fetch_recipes_for_spec(spec_id, token, plant_id)
    if not recipes:
        return {}
    approved = next((row for row in recipes if str(row.get("status", "")).lower() == "approved"), recipes[0])
    return {
        "recipe_id": approved.get("id"),
        "version": approved.get("version"),
        "status": approved.get("status"),
        "layers": approved.get("layers") or [],
    }


_V2_STAGE_CODES = {"WINDER", "OVEN", "PROCESS"}


def _legacy_spec_bands(spec: dict[str, Any]) -> dict[tuple[str, str], tuple[Optional[float], Optional[float]]]:
    """Stage tolerances QC approved on the spec itself (older QC tolerance dialog), by (stage, code)."""
    profile = spec.get("qc_profile") if isinstance(spec.get("qc_profile"), dict) else {}
    if not profile or profile.get("source") == "GLOBAL_RULES":
        return {}
    from ..quality_eval import qc_profile_setup_status

    if qc_profile_setup_status(profile) not in {"approved", "attached"}:
        return {}
    bands: dict[tuple[str, str], tuple[Optional[float], Optional[float]]] = {}
    for stage, block in (profile.get("stages") or {}).items():
        for row in (block or {}).get("parameters") or []:
            if not isinstance(row, dict):
                continue
            code = str(row.get("code") or row.get("parameter") or "").strip()
            low, high = row.get("min"), row.get("max")
            if code and (low is not None or high is not None):
                bands[(str(stage).upper(), code)] = (float(low) if low is not None else None, float(high) if high is not None else None)
    return bands


def _batch_entry_profile(spec: dict[str, Any], token: str, plant_id: str) -> tuple[str, dict[str, Any]]:
    """Stage QC for a card released from a specification made before the seasonal release.

    Client rule 2026-10-25: every new job card runs the same floor flow (batch entries, Process last,
    no planning block, flags instead of stops). Its QC comes from the published stage rules for the
    active season, resolved against the spec's own values (winding height = bamboo length ± 15,
    C.S., I.D., O.D. …), with any tolerance QC approved on the spec itself taking precedence. A rule
    whose spec value is missing (or that contradicts itself) is recorded only and listed on the card.
    """
    from season_quality import fingerprint

    headers = {"Authorization": f"Bearer {token}", "X-Plant-ID": plant_id}
    try:
        season_row = httpx.get(f"{settings.SPEC_SERVICE_URL}/season", headers=headers, timeout=10)
        season = str((season_row.json() if season_row.status_code < 400 else {}).get("active_season") or "ROY")
        response = httpx.get(f"{settings.SPEC_SERVICE_URL}/specs/{spec['id']}/qc-resolved", params={"season": season}, headers=headers, timeout=20)
    except httpx.HTTPError as exc:
        raise HTTPException(503, "Stage QC rules could not be read from the specification service. Try the release again.") from exc
    if response.status_code >= 400:
        raise HTTPException(503, f"Stage QC rules for this specification could not be resolved (spec service answered {response.status_code}). Try again.")
    profile = response.json()
    approved_bands = _legacy_spec_bands(spec)
    record_only: list[dict[str, Any]] = []
    unresolved = {(row.get("stage"), row.get("parameter")) for row in profile.get("unresolved") or [] if isinstance(row, dict)}
    conflicts = {(row.get("stage"), row.get("parameter")) for row in profile.get("conflicts") or [] if isinstance(row, dict) and row.get("stage")}
    for stage, block in (profile.get("stages") or {}).items():
        for rule in (block or {}).get("parameters") or []:
            key = (stage, rule.get("code"))
            band = approved_bands.get(key)
            if band and rule.get("applicable", True):
                rule.update(mode="BAND", min=band[0], max=band[1], lower=[], upper=[], dynamic=False, band_source="SPEC_QC_APPROVED")
                continue
            if not rule.get("applicable", True) or rule.get("mode") != "BAND" or rule.get("dynamic"):
                continue
            if key in conflicts or key in unresolved or (rule.get("min") is None and rule.get("max") is None):
                reason = "the limits contradict each other" if key in conflicts else "the specification has no value for this limit"
                rule.update(mode="RECORD_ONLY", min=None, max=None, lower=[], upper=[])
                record_only.append({"stage": stage, "parameter": rule.get("code"), "label": rule.get("label"), "reason": reason})
    profile["unresolved"], profile["conflicts"] = [], []
    profile["record_only"] = record_only
    profile["provenance"] = {**(profile.get("provenance") or {}), "pre_seasonal_spec": True, "spec_qc_bands_applied": len(approved_bands)}
    profile["fingerprint"] = fingerprint({k: v for k, v in profile.items() if k != "fingerprint"})
    return season, profile


def _provisional_record_only(profile: dict[str, Any]) -> dict[str, Any]:
    """A provisional spec's QC: a limit the spec does not give yet is recorded only, never a hold or flag."""
    profile = deepcopy(profile or {})
    unresolved = {(row.get("stage"), row.get("parameter")) for row in profile.get("unresolved") or [] if isinstance(row, dict)}
    conflicts = {(row.get("stage"), row.get("parameter")) for row in profile.get("conflicts") or [] if isinstance(row, dict) and row.get("stage")}
    record_only: list[dict[str, Any]] = list(profile.get("record_only") or [])
    for stage, block in (profile.get("stages") or {}).items():
        for rule in (block or {}).get("parameters") or []:
            if not isinstance(rule, dict) or not rule.get("applicable", True) or rule.get("mode") != "BAND" or rule.get("dynamic"):
                continue
            key = (stage, rule.get("code"))
            if key in conflicts or key in unresolved or (rule.get("min") is None and rule.get("max") is None):
                rule.update(mode="RECORD_ONLY", min=None, max=None, lower=[], upper=[])
                record_only.append({"stage": stage, "parameter": rule.get("code"), "label": rule.get("label"), "reason": "provisional spec: no limit yet"})
    profile["unresolved"], profile["conflicts"], profile["record_only"] = [], [], record_only
    return profile


def _build_job_card_snapshots(
    *,
    spec: dict[str, Any],
    line: dict[str, Any],
    live_order: dict[str, Any],
    priority: str,
    token: str,
    plant_id: str,
    planned_qty: float,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], bool]:
    seasonal_bundle = None
    # Provisional spec (client 4 Dec 2026): released on the minimum until the date the spec service gives,
    # then refused; the card carries the mark so the floor and reports know its theory is not final.
    provisional = bool(spec.get("provisional"))
    provisional_until = spec.get("provisional_until")
    if provisional and provisional_until:
        try:
            closed = datetime.now(PLANT_TIMEZONE).date() > date.fromisoformat(str(provisional_until)[:10])
        except ValueError:
            closed = False
        if closed:
            raise HTTPException(409, f"This spec is still provisional and releases on incomplete specs stopped after {provisional_until}. Complete the spec and approve it fully first.")
    if spec.get("seasonal_model"):
        if not float(planned_qty).is_integer():raise HTTPException(422,"Seasonal job-card quantities must be whole pieces")
        release_key = str(line.get("_season_operation_key") or f"release:{live_order.get('id')}:{line.get('id')}:{planned_qty}")
        response = httpx.post(f"{settings.SPEC_SERVICE_URL}/specs/{spec['id']}/release-authorizations",
            headers={"Authorization": f"Bearer {token}", "X-Plant-ID": plant_id},
            json={"request_id": release_key, "quantity": int(planned_qty), "sales_order_line_id": str(line['id']), "expected_version": spec.get("write_revision")}, timeout=20)
        if response.status_code >= 400:
            raise HTTPException(response.status_code, response.json().get("detail", "Season authorization failed"))
        authorization = response.json()
        seasonal_bundle = authorization["bundle"]
        spec = seasonal_bundle["spec"]
    spec_snapshot = _build_spec_snapshot(spec, priority=priority)
    if seasonal_bundle:
        qc_profile = _provisional_record_only(seasonal_bundle["qc_profile"]) if provisional else seasonal_bundle["qc_profile"]
        spec_snapshot.update(entry_model="V2", season=seasonal_bundle["season"], season_epoch=seasonal_bundle["season_epoch"], qc_profile=qc_profile, qc_setup_status="approved", missing_qc_setup=False, release_authorization_id=authorization["authorization_id"], release_bundle_hash=authorization["bundle_hash"])
    else:
        # Older (pre-seasonal) specification: same batch-entry floor flow as every other card.
        if not float(planned_qty).is_integer():raise HTTPException(422,"Job-card quantities must be whole pieces")
        season, profile = _batch_entry_profile(spec, token, plant_id)
        spec_snapshot.update(entry_model="V2", season=season, qc_profile=profile, qc_setup_status="approved", missing_qc_setup=False, missing_profile_marker=False, qc_rules_source="PUBLISHED_STAGE_RULES")
    spec_snapshot["provisional"] = provisional
    spec_snapshot["provisional_until"] = provisional_until if provisional else None
    requires_slitting = _line_requires_slitting(line, spec_snapshot)
    spec_snapshot["requires_slitting"] = requires_slitting
    spec_snapshot["sales_order_line_id"] = str(line.get("id") or "")
    spec_snapshot["sales_order_order_no"] = live_order.get("order_no")
    spec_snapshot["sales_order_po_number"] = live_order.get("po_number")
    spec_snapshot["sales_order_po_date"] = live_order.get("po_date")
    spec_snapshot["sales_order_line_due_date"] = str(line.get("due_date") or "")
    spec_snapshot["sales_order_line_no"] = line.get("line_no")
    spec_snapshot["sales_order_line_size_label"] = line.get("size_label")
    spec_snapshot["sales_order_line_product_code"] = line.get("product_code")
    spec_snapshot["sales_order_line_rate_per_pc"] = line.get("rate_per_pc")
    _apply_commercial_parchment(spec_snapshot, line)
    spec_snapshot["product_code"] = line.get("product_code")
    spec_snapshot["sales_order_remaining_qty"] = max(
        0.0,
        float(line.get("qty") or 0.0) - float(line.get("fulfilled_qty") or 0.0),
    )
    spec_snapshot["sales_order_dispatched_qty"] = float(line.get("fulfilled_qty") or 0.0)
    spec_snapshot["lot_number"] = f"{datetime.utcnow().strftime('%d/%m')}/{str(line.get('id') or '')[:6]}".upper()
    recipe_snapshot = ({**seasonal_bundle["recipe"], "recipe_id": seasonal_bundle["recipe"]["id"]} if seasonal_bundle else _primary_recipe_snapshot(uuid.UUID(str(spec["id"])), token, plant_id))
    # Freeze the same geometry used by the job card and capacity planner.
    # Older calculation endpoints otherwise used sample 150mm/122mm defaults.
    calculation_length = spec_snapshot.get("design_length_mm") or _snapshot_mid(spec_snapshot.get("length_min_mm"), spec_snapshot.get("length_max_mm"))
    calculation_od = spec_snapshot.get("od_avg_mm") or _snapshot_mid(spec_snapshot.get("od_min_mm"), spec_snapshot.get("od_max_mm"))
    calculation_query = f"tube_length_mm={calculation_length}&tube_od_mm={calculation_od}"
    yield_snapshot = seasonal_bundle["yield"] if seasonal_bundle else _fetch_spec_calculation(f"/calculate/yield/{spec['id']}?tube_length_mm={calculation_length}", token, plant_id)
    bom_snapshot = {}
    if seasonal_bundle:
        bom_snapshot = seasonal_bundle["bom"]
    elif recipe_snapshot.get("recipe_id"):
        bom_snapshot = _fetch_spec_calculation(
            f"/calculate/bom/{recipe_snapshot['recipe_id']}?{calculation_query}",
            token,
            plant_id,
        )
    routing_stages = _routing_stages_from_snapshot(spec_snapshot)
    routing_snapshot = {
        "stages": routing_stages,
        "first_stage": routing_stages[0],
        "optional_stages": ["SLITTING"] if requires_slitting else [],
        "planning_gate": "TRUTH_GATED",
    }
    target_bamboo_count = None
    pcs_per_bamboo = spec_snapshot.get("pcs_per_bamboo")
    if pcs_per_bamboo and float(pcs_per_bamboo) > 0:
        target_bamboo_count = int(math.ceil(float(planned_qty or 0.0) / float(pcs_per_bamboo)))
    material_plan_snapshot = {
        "planned_qty": float(planned_qty or 0.0),
        "planned_output_qty": float(planned_qty or 0.0),
        "selected_bamboo_length_mm": spec_snapshot.get("selected_bamboo_length_mm"),
        "usable_length_mm": spec_snapshot.get("usable_length_mm"),
        "pcs_per_bamboo": pcs_per_bamboo,
        "target_bamboo_count": target_bamboo_count,
        "yield_snapshot": yield_snapshot,
        "recipe_snapshot": recipe_snapshot,
        "bom_snapshot": bom_snapshot,
        "theoretical_consumption": bom_snapshot,
    }
    return spec_snapshot, routing_snapshot, material_plan_snapshot, requires_slitting


def _current_actor_role(current_user: dict) -> Optional[str]:
    roles = current_user.get("roles") or []
    if isinstance(roles, list) and roles:
        return str(roles[0])
    if roles:
        return str(roles)
    return None


def _current_actor_label(current_user: dict) -> Optional[str]:
    return (
        current_user.get("name")
        or current_user.get("email")
        or current_user.get("username")
        or current_user.get("sub")
    )


def _default_plan_date_from_snapshot(spec_snapshot: dict[str, Any]) -> date:
    return _snapshot_date(spec_snapshot.get("sales_order_line_due_date")) or plant_today()


def _record_physical_tool_usage(
    *,
    stage: JobCardStage,
    segment: JobCardStageSegment,
    job_card: JobCard,
    selected_stage: str,
    token: str,
    plant_id: str,
    current_user: dict,
    usage_round: int = 0,
    on_posted: Optional[Any] = None,
) -> list[str]:
    """Post actual completed-stage output against QR asset IDs, idempotently.

    ``usage_round`` counts reopens of the stage: a stage closed again after a reopen posts under new usage
    keys (the earlier keys are reversed by the reopen's tools_reversal effect). ``on_posted(asset_id, key)``
    is told of each posting as it lands, so a failure half way still knows what reached Stores."""
    deferred = _DEFERRED_EXTERNAL.get()
    if deferred is not None:
        deferred.append({"kind": "tool_usage", "job_card_id": job_card.id, "stage_id": stage.id,
                         "segment_id": segment.id if segment is not None else None, "stage": selected_stage})
        return []
    entry = dict(stage.entry_snapshot or {})
    raw_ids = entry.get("tool_asset_ids") or []
    if isinstance(raw_ids, str):
        asset_ids = [value.strip() for value in raw_ids.replace("\n", ",").split(",") if value.strip()]
    elif isinstance(raw_ids, list):
        asset_ids = [str(value).strip() for value in raw_ids if str(value).strip()]
    else:
        asset_ids = []
    good_qty = float(stage.output_qty or 0.0)
    scrap_qty = float(stage.scrap_qty or 0.0)
    headers = {"Authorization": f"Bearer {token}", "X-Plant-ID": plant_id}
    actor = _current_actor_label(current_user)
    recorded: list[str] = []
    with httpx.Client(timeout=5.0) as client:
        if not asset_ids:
            assigned_response = client.get(
                f"{settings.INVENTORY_SERVICE_URL}/inventory/tools",
                headers=headers,
                params={"job_card_id": str(job_card.id), "stage_type": selected_stage, "limit": 1000},
            )
            if assigned_response.status_code >= 400:
                detail = assigned_response.text[:500] or "Inventory tooling assignments could not be read"
                raise HTTPException(status_code=409, detail=f"Physical tool assignments could not be verified: {detail}")
            assigned_rows = assigned_response.json()
            asset_ids = [str(row.get("id")) for row in assigned_rows if isinstance(row, dict) and row.get("id")]
        if not asset_ids:
            return []
        for asset_id in asset_ids:
            response = client.post(
                f"{settings.INVENTORY_SERVICE_URL}/inventory/tools/{asset_id}/usage",
                headers=headers,
                json={
                    "job_card_id": str(job_card.id),
                    "stage_type": selected_stage,
                    "good_qty": good_qty,
                    "scrap_qty": scrap_qty,
                    "usage_key": tool_usage_key(job_card.id, stage.id, segment.id, asset_id, usage_round),
                    "notes": f"Actual {selected_stage} output captured by {actor or 'operator'}",
                },
            )
            if response.status_code >= 400:
                detail = response.text[:500] or "Inventory tooling usage was rejected"
                raise HTTPException(status_code=409, detail=f"Tool {asset_id} usage could not be recorded: {detail}")
            recorded.append(asset_id)
            if on_posted is not None:
                on_posted(asset_id, tool_usage_key(job_card.id, stage.id, segment.id, asset_id, usage_round))
    return recorded


def tool_usage_key(job_card_id: Any, stage_id: Any, segment_id: Any, asset_id: Any, usage_round: int = 0) -> str:
    """Stores' idempotency key of one tool posting; round 0 keeps the key used before reopen reversal existed."""
    return f"{job_card_id}:{stage_id}:{segment_id}:{asset_id}" + (f":r{int(usage_round)}" if int(usage_round or 0) else "")


def _line_remaining_qty(line: dict[str, Any]) -> float:
    return max(0.0, float(line.get("qty") or 0.0) - float(line.get("fulfilled_qty") or 0.0))


def _build_carry_forward_suggestion(job_card: JobCard, stages: list[JobCardStage]) -> dict[str, Any]:
    latest_output = 0.0
    source_stage: Optional[str] = None
    for stage_name in ["DISPATCH", "PACKING", "PROCESS", "OVEN", "WINDER", "SLITTING"]:
        stage_row = next((row for row in stages if row.stage_type == stage_name and row.status == "COMPLETED"), None)
        if not stage_row:
            continue
        latest_output = float(stage_row.output_qty or 0.0)
        source_stage = stage_name
        break
    remaining_qty = max(0.0, float(job_card.planned_qty or 0.0) - latest_output)
    return {
        "suggested": remaining_qty > 0.0001 and source_stage is not None,
        "source_stage": source_stage,
        "remaining_qty": round(remaining_qty, 4),
        "reason": (
            f"{source_stage} output is short against planned quantity; planner should confirm a remainder job card."
            if remaining_qty > 0.0001 and source_stage is not None
            else None
        ),
        "sales_order_line_id": job_card.sales_order_line_id,
        "parchment_color": (job_card.spec_snapshot or {}).get("parchment_color"),
    }


def _line_due_date(line: dict[str, Any]) -> date:
    raw_value = line.get("due_date")
    try:
        return date.fromisoformat(str(raw_value)) if raw_value else plant_today()
    except ValueError:
        return plant_today()


def _order_total_qty(live_order: dict[str, Any]) -> float:
    return round(sum(float(line.get("qty") or 0.0) for line in (live_order.get("lines") or [])), 2)


def _order_due_date(live_order: dict[str, Any]) -> date:
    # Lines without a delivery date (optional since 28 Oct 2026) do not pull the order to "today".
    line_dates = [_line_due_date(line) for line in (live_order.get("lines") or []) if line.get("due_date")]
    if not line_dates:
        return plant_today()
    return min(line_dates)


def _sync_local_sales_order(
    *,
    db: Session,
    plant_uuid: uuid.UUID,
    live_order: dict[str, Any],
    line_spec_id: uuid.UUID,
    priority: str,
) -> SalesOrder:
    customer_id_raw = live_order.get("customer_id")
    if not customer_id_raw:
        raise HTTPException(status_code=400, detail="Sales order customer is missing")

    order_status = _normalize_sales_status(live_order.get("status"))
    local_status = "PLANNED" if order_status in {"partially_released", "released", "partially_dispatched"} else "OPEN"
    sales_order = (
        db.query(SalesOrder)
        .filter(
            SalesOrder.id == _to_uuid(str(live_order.get("id")), field="sales_order_id"),
            SalesOrder.plant_id == plant_uuid,
        )
        .first()
    )
    if not sales_order:
        sales_order = SalesOrder(
            id=_to_uuid(str(live_order.get("id")), field="sales_order_id"),
            plant_id=plant_uuid,
            customer_id=_to_uuid(str(customer_id_raw), field="customer_id"),
            spec_id=line_spec_id,
            order_qty=max(_order_total_qty(live_order), 0.0),
            due_date=_order_due_date(live_order),
            priority=priority,
            status=local_status,
        )
        db.add(sales_order)
        db.flush()
        return sales_order

    sales_order.customer_id = _to_uuid(str(customer_id_raw), field="customer_id")
    sales_order.order_qty = max(_order_total_qty(live_order), 0.0)
    sales_order.due_date = _order_due_date(live_order)
    sales_order.priority = priority
    if sales_order.status != "COMPLETED":
        sales_order.status = local_status
    return sales_order


def _queue_status_for_stage(machine_id: Optional[uuid.UUID]) -> str:
    return "ASSIGNED" if machine_id else "QUEUED"


def _ensure_job_card_stages(
    *,
    db: Session,
    job_card: JobCard,
    routing_stages: list[str],
    first_stage: str,
) -> bool:
    existing_rows = {
        row.stage_type: row
        for row in db.query(JobCardStage).filter(JobCardStage.job_card_id == job_card.id).all()
    }
    segment_created = False
    default_plan_date = _default_plan_date_from_snapshot(job_card.spec_snapshot or {})
    for stage_type in routing_stages:
        stage_row = existing_rows.get(stage_type)
        if stage_row is None:
            stage_row = JobCardStage(
                job_card_id=job_card.id,
                stage_type=stage_type,
                status="PLANNED",
            )
            db.add(stage_row)
            db.flush()
            existing_rows[stage_type] = stage_row
        stage_row.plan_date = stage_row.plan_date or default_plan_date
        stage_row.shift_code = stage_row.shift_code or "SHIFT_A"
        stage_row.required_capacity = _required_capacity_for_job(
            stage=stage_type,
            planned_qty=float(job_card.planned_qty or 0.0),
            spec_snapshot=job_card.spec_snapshot or {},
        )
        if stage_type == first_stage and stage_row.status == "PLANNED":
            stage_row.status = _queue_status_for_stage(stage_row.machine_id)
        if stage_type != first_stage and stage_row.status == "QUEUED":
            stage_row.status = "PLANNED"

    for stage_type in routing_stages:
        stage_row = existing_rows[stage_type]
        if stage_row.status == "COMPLETED":
            continue
        existing_segments = _all_stage_segments(db, job_card.id, stage_type)
        if not existing_segments:
            _append_stage_segment(
                db=db,
                job_card=job_card,
                stage_row=stage_row,
                machine_id=stage_row.machine_id,
                plan_date=stage_row.plan_date,
                shift_code=stage_row.shift_code if stage_row.machine_id is not None or stage_type in {"QC", "DISPATCH"} else None,
                planned_qty=float(job_card.planned_qty or 0.0),
                required_capacity=float(stage_row.required_capacity or 0.0),
                split_source="NONE",
                split_parent_segment_id=None,
                status="ASSIGNED" if stage_type == first_stage and stage_row.machine_id is not None else _queue_status_for_stage(stage_row.machine_id),
            )
            segment_created = True
        else:
            open_segments = [segment for segment in existing_segments if segment.status not in {"COMPLETED", "CANCELLED"}]
            if len(open_segments) == 1 and open_segments[0].split_source == "NONE":
                open_segment = open_segments[0]
                open_segment.planned_qty = round(float(job_card.planned_qty or 0.0), 2)
                open_segment.required_capacity = round(float(stage_row.required_capacity or 0.0), 2)
                if open_segment.status not in {"RUNNING", "COMPLETED"}:
                    open_segment.status = "ASSIGNED" if open_segment.machine_id is not None else _queue_status_for_stage(open_segment.machine_id)
            _sync_stage_row_from_segments(stage_row, existing_segments)

        existing_queue = (
            db.query(StageQueueOrder)
            .filter(
                StageQueueOrder.job_card_id == job_card.id,
                StageQueueOrder.stage_type == stage_type,
            )
            .all()
        )
        for queue_row in existing_queue:
            db.delete(queue_row)
    return segment_created


def _lifecycle_label_for(job_card: JobCard) -> str:
    """Map the raw job status + released_qty + current_stage into one
    operator-friendly token. UI uses this to show a single clear badge.
    """
    status = str(job_card.status or "").upper()
    if status == "CANCELLED":
        return "CANCELLED"
    if status == "COMPLETED":
        # Closed = job is COMPLETED AND has fg posted (use current_stage == DONE as proxy).
        if str(job_card.current_stage or "").upper() == "DONE":
            return "CLOSED"
        return "COMPLETED"
    if status == "IN_PROGRESS":
        return "IN_PROGRESS"
    if status == "PLANNED":
        if float(job_card.released_qty or 0.0) > 0:
            return "RELEASED"
        return "SCHEDULED"
    if status == "CREATED":
        return "DRAFT"
    return status or "UNKNOWN"


def _serialize_job_card_response(job_card: JobCard) -> JobCardResponse:
    return JobCardResponse(
        job_card_no=getattr(job_card, "job_card_no", None),
        parent_job_card_id=getattr(job_card, "parent_job_card_id", None),
        split_kind=getattr(job_card, "split_kind", None),
        is_emergency=bool(getattr(job_card, "is_emergency", False)),
        provisional=bool((getattr(job_card, "spec_snapshot", None) or {}).get("provisional")),
        close_mode=getattr(job_card, "close_mode", None),
        returned_qty=float(getattr(job_card, "returned_qty", 0.0) or 0.0),
        missed_slot_count=int(getattr(job_card, "missed_slot_count", 0) or 0),
        missed_slot_open=bool(getattr(job_card, "missed_slot_open", False)),
        last_missed_slot=getattr(job_card, "last_missed_slot", None),
        id=job_card.id,
        plant_id=job_card.plant_id,
        sales_order_id=job_card.sales_order_id,
        sales_order_line_id=job_card.sales_order_line_id,
        release_lot_id=job_card.release_lot_id,
        spec_id=job_card.spec_id,
        spec_snapshot=job_card.spec_snapshot or {},
        routing_snapshot=job_card.routing_snapshot or {},
        material_plan_snapshot=job_card.material_plan_snapshot or {},
        released_qty=float(job_card.released_qty or 0.0),
        assigned_winder_machine_id=job_card.assigned_winder_machine_id,
        product_code=job_card.product_code,
        planned_qty=job_card.planned_qty,
        status=job_card.status,
        current_stage=job_card.current_stage,
        requires_slitting=bool(job_card.requires_slitting),
        created_at=job_card.created_at,
        lifecycle_label=_lifecycle_label_for(job_card),
    )


def _move_or_split_segment(
    *,
    db: Session,
    job_card: JobCard,
    stage_row: JobCardStage,
    segment: JobCardStageSegment,
    stage: str,
    machine_id: Optional[uuid.UUID],
    plan_date: Optional[date],
    shift_code: Optional[str],
    desired_sequence: int,
    token: str,
    plant_id: str,
    split_source: str = "AUTO",
) -> tuple[JobCardStageSegment, int]:
    normalized_shift = shift_code or ("SHIFT_A" if machine_id is not None or stage in {"QC", "DISPATCH"} else None)
    normalized_date = plan_date or stage_row.plan_date or _default_plan_date_from_snapshot(job_card.spec_snapshot or {})
    spec_snapshot = job_card.spec_snapshot or {}
    remaining_qty = round(float(segment.planned_qty or 0.0), 2)
    remaining_capacity = round(float(segment.required_capacity or 0.0), 2)

    # A winder card whose spec has no tube length has no metres to split by: it goes onto the slot whole
    # (planning never blocks; the board shows it as "length missing").
    length_missing = stage == "WINDER" and not _winder_bamboo_plan_from_snapshot(spec_snapshot)
    if stage not in CAPACITY_SPLIT_STAGES or machine_id is None or normalized_date is None or normalized_shift is None or length_missing:
        segment.status = "ASSIGNED" if machine_id is not None else _queue_status_for_stage(machine_id)
        if length_missing:
            segment.required_capacity = 0.0  # unknown metres are not pcs
        _place_stage_segment(
            db=db,
            segment=segment,
            desired_sequence=desired_sequence,
            machine_id=machine_id,
            plan_date=normalized_date,
            shift_code=normalized_shift,
        )
        _sync_stage_row_from_segments(stage_row, _all_stage_segments(db, job_card.id, stage))
        open_count = len(_open_stage_segments(db, job_card.id, stage))
        return segment, open_count

    machine = _fetch_machine(machine_id, token, plant_id)
    _validate_machine_compatibility(
        machine=machine,
        stage=stage,
        spec_snapshot=spec_snapshot,
        plant_id=plant_id,
    )
    machine_capacity = float(machine.get("capacity_value") or 0.0)
    daily_capacity, capacity_unit = _oven_bamboo_capacity_profile(stage, machine)
    if not daily_capacity:
        daily_capacity, capacity_unit = _resolve_capacity_profile(
            db=db,
            plant_id=job_card.plant_id,
            stage=stage,
            machine_id=machine_id,
            machine_capacity=machine_capacity,
            on_day=normalized_date,
        )
    if not daily_capacity or daily_capacity <= 0 or not capacity_unit:
        segment.status = "ASSIGNED"
        _place_stage_segment(
            db=db,
            segment=segment,
            desired_sequence=desired_sequence,
            machine_id=machine_id,
            plan_date=normalized_date,
            shift_code=normalized_shift,
        )
        _sync_stage_row_from_segments(stage_row, _all_stage_segments(db, job_card.id, stage))
        open_count = len(_open_stage_segments(db, job_card.id, stage))
        return segment, open_count

    allocations: list[tuple[date, str, float, float]] = []
    next_sequence = desired_sequence
    closed_dates = _fetch_plant_closed_dates(token, plant_id, normalized_date)
    for slot_date, slot_shift in _future_stage_slots(
        normalized_date,
        normalized_shift,
        closed_dates=closed_dates,
    ):
        slot_capacity_value, slot_capacity_unit = _oven_bamboo_capacity_profile(stage, machine)
        if not slot_capacity_value:
            slot_capacity_value, slot_capacity_unit = _resolve_capacity_profile(
                db=db,
                plant_id=job_card.plant_id,
                stage=stage,
                machine_id=machine_id,
                machine_capacity=machine_capacity,
                on_day=slot_date,
            )
        if not slot_capacity_value or slot_capacity_value <= 0:
            continue
        effective_unit = slot_capacity_unit or capacity_unit
        shift_capacity = _shift_capacity_value(slot_capacity_value, slot_shift)
        used_capacity = _lane_existing_segment_load(
            db=db,
            plant_id=job_card.plant_id,
            stage=stage,
            machine_id=machine_id,
            plan_date=slot_date,
            shift_code=slot_shift,
            exclude_segment_id=segment.id,
        )
        available_capacity = max(float(shift_capacity or 0.0) - used_capacity, 0.0)
        alloc_qty, alloc_capacity = _capacity_allocation_to_qty(
            stage=stage,
            capacity_unit=effective_unit,
            spec_snapshot=spec_snapshot,
            remaining_qty=remaining_qty,
            available_capacity=available_capacity,
        )
        if alloc_qty <= 0 or alloc_capacity <= 0:
            continue
        allocations.append((slot_date, slot_shift, alloc_qty, alloc_capacity))
        remaining_qty = round(max(remaining_qty - alloc_qty, 0.0), 2)
        remaining_capacity = round(max(remaining_capacity - alloc_capacity, 0.0), 2)
        if remaining_qty <= 0.0001:
            break
        next_sequence = 1

    if not allocations:
        raise HTTPException(
            status_code=409,
            detail=(
                "No compatible capacity is available for this machine in the 30-day planning horizon. "
                "Choose another machine or add capacity before assigning the segment."
            ),
        )

    first_allocation = allocations[0]
    segment.machine_id = machine_id
    segment.plan_date = first_allocation[0]
    segment.shift_code = first_allocation[1]
    segment.planned_qty = round(first_allocation[2], 2)
    segment.required_capacity = round(first_allocation[3], 2)
    segment.split_source = split_source if len(allocations) > 1 else (segment.split_source or "NONE")
    segment.status = "ASSIGNED"
    _place_stage_segment(
        db=db,
        segment=segment,
        desired_sequence=desired_sequence,
        machine_id=machine_id,
        plan_date=first_allocation[0],
        shift_code=first_allocation[1],
    )

    for slot_index, (slot_date, slot_shift, alloc_qty, alloc_capacity) in enumerate(allocations[1:], start=1):
        new_segment = _append_stage_segment(
            db=db,
            job_card=job_card,
            stage_row=stage_row,
            machine_id=machine_id,
            plan_date=slot_date,
            shift_code=slot_shift,
            planned_qty=alloc_qty,
            required_capacity=alloc_capacity,
            split_source=split_source,
            split_parent_segment_id=segment.id,
            status="ASSIGNED",
        )
        _place_stage_segment(
            db=db,
            segment=new_segment,
            desired_sequence=1 if slot_index > 0 else desired_sequence,
            machine_id=machine_id,
            plan_date=slot_date,
            shift_code=slot_shift,
        )

    if remaining_qty > 0.0001:
        _append_stage_segment(
            db=db,
            job_card=job_card,
            stage_row=stage_row,
            machine_id=None,
            plan_date=normalized_date,
            shift_code=None,
            planned_qty=remaining_qty,
            required_capacity=remaining_capacity,
            split_source="CAPACITY_OVERFLOW",
            split_parent_segment_id=segment.id,
            status="PLANNED",
        )

    _sync_stage_row_from_segments(stage_row, _all_stage_segments(db, job_card.id, stage))
    open_count = len(_open_stage_segments(db, job_card.id, stage))
    return segment, open_count


def _sweep_missed_slots_safely(db: Session, plant_id: Any) -> None:
    """Scheduled-but-silent cards go back to the queue 36h after their shift (flagged).

    Only ever for the one concrete plant the reader selected: an ALL-plants view never writes.
    """
    from .missed_slots import sweep_missed_slots

    if not plant_id or str(plant_id).upper() == "ALL":
        return
    try:
        plant_uuid = _to_uuid(str(plant_id))
    except HTTPException:
        return
    try:
        sweep_missed_slots(db, plant_uuid)
    except Exception as exc:  # pragma: no cover - never break a read over the sweep
        db.rollback()
        logger.warning("missed-slot sweep skipped: %s", exc)


_PARCHMENT_PLACEHOLDERS = {
    "none", "no", "nil", "null", "na", "n/a", "n.a", "n.a.", "nothing", "not applicable",
    "no parchment", "without parchment", "without", "no colour", "no color", "no-parchment",
    "multiple colors", "multiple colours", "tbd", "undecided", "not decided", "0",
}


def _is_placeholder_parchment(name: Optional[str]) -> bool:
    """"None", "-", "no parchment" … are not parchment colours (client 2026-10-28, "there is no none")."""
    text = re.sub(r"\s+", " ", str(name or "").strip().lower())
    if not text:
        return False
    return text in _PARCHMENT_PLACEHOLDERS or re.fullmatch(r"[\W_]+", text) is not None


def _release_lot(line: dict[str, Any], release_lot_id: Optional[uuid.UUID]) -> Optional[dict[str, Any]]:
    for lot in line.get("release_lots") or []:
        if str(lot.get("release_lot_id") or lot.get("id")) == str(release_lot_id or ""):
            return lot
    return None


def _release_lot_color(line: dict[str, Any], release_lot_id: Optional[uuid.UUID]) -> Optional[str]:
    lot = _release_lot(line, release_lot_id)
    return (str(lot.get("parchment_color") or "").strip() or None) if lot else None


def _legacy_lot_colour_message(line: dict[str, Any]) -> str:
    return (
        f"Line {line.get('line_no') or '-'}: this release was saved before the parchment colour became "
        "compulsory, so it has no parchment colour yet. Open the order, press Release lines and pick the colour — "
        "the colour is saved on the order first, then the job card is made."
    )


def _check_parchment_master(colour: str, colour_id: Any, token: str, plant_id: str, line: dict[str, Any]) -> Optional[str]:
    """The card's colour must be an active parchment master colour (client 2026-10-28, checker 30 Oct).

    Matched by master id when the lot carries one, otherwise by "Colour / Vendor" or the colour name.
    Direct calls without a sign-in (unit tests) skip the lookup; the placeholder check still applies.
    Returns the colour + vendor stock code (PARCH-<COLOUR>-<VENDOR>, the rule the masters sync uses)
    so the card's parchment theory meets the same stock item the store issues and counts.
    """
    if not token:
        return None
    headers = {"Authorization": f"Bearer {token}", "X-Plant-ID": plant_id}
    unavailable = HTTPException(
        status_code=503,
        detail="Could not check the parchment colour list just now. No job card was made — try again in a moment.",
    )
    try:
        with httpx.Client(timeout=8.0) as client:
            colours = client.get(f"{settings.MASTERDATA_SERVICE_URL}/master/parchment/colors", headers=headers)
            vendors = client.get(f"{settings.MASTERDATA_SERVICE_URL}/master/parchment/vendors", headers=headers)
    except httpx.HTTPError as exc:
        raise unavailable from exc
    if colours.status_code != 200 or vendors.status_code != 200:
        raise unavailable
    vendor_names = {str(row.get("id")): str(row.get("name") or "").strip() for row in vendors.json() or []}
    # Box labels drop the vendor from "NAME / VENDOR" by matching these names (client 29 Nov 2026).
    from ..boxes import remember_vendor_names
    remember_vendor_names(vendor_names.values())
    wanted_id = str(colour_id or "").strip().lower()
    wanted = colour.strip().lower()
    for row in colours.json() or []:
        if row.get("active") is False:
            continue
        name = str(row.get("color_name") or "").strip()
        vendor = vendor_names.get(str(row.get("vendor_id")), "")
        label = f"{name} / {vendor}" if vendor else name
        if (wanted_id and str(row.get("id") or "").lower() == wanted_id) or wanted in {name.lower(), label.lower()}:
            return _parchment_stock_code(name, vendor, str(row.get("vendor_id") or ""))
    raise HTTPException(
        status_code=400,
        detail=(
            f"Line {line.get('line_no') or '-'}: “{colour}” is not in the active parchment colour list, so no job card "
            "was made. Ask the Admin to add or reactivate it in Masters › Parchment, then release again."
        ),
    )


def _create_or_sync_job_card_for_line(
    *,
    db: Session,
    plant_uuid: uuid.UUID,
    live_order: dict[str, Any],
    line: dict[str, Any],
    release_lot_id: uuid.UUID,
    winder_machine_id: uuid.UUID,
    planned_qty: float,
    priority: str,
    product_code: Optional[str],
    token: str,
    plant_id: str,
    current_user: dict,
    parchment_color: Optional[str] = None,
) -> tuple[JobCard, bool]:
    line_spec_id_raw = line.get("approved_spec_id")
    if not line_spec_id_raw:
        raise HTTPException(status_code=400, detail="Sales order line does not contain approved spec reference")
    line_spec_id = _to_uuid(str(line_spec_id_raw), field="approved_spec_id")
    line_id = _to_uuid(str(line.get("id")), field="sales_order_line_id")
    existing = (
        db.query(JobCard)
        .filter(
            JobCard.plant_id == plant_uuid,
            JobCard.release_lot_id == release_lot_id,
        )
        .first()
    )

    if existing is not None:
        # Release-sync is idempotent. Replaying the same release identity/payload
        # must return the existing job reference untouched — it must never rebuild
        # frozen snapshots or reset winding placement back into today's queue
        # (invariants 4/5, plan 6.3). Ordinary retry does not re-sync the local
        # sales order copy either; that would mutate identifiers on a no-op path.
        same_spec = existing.spec_id == line_spec_id
        same_qty = abs(float(existing.planned_qty or 0.0) - float(planned_qty)) <= 1e-6
        same_winder = existing.assigned_winder_machine_id == winder_machine_id
        existing_product = (existing.product_code or None)
        incoming_product = (product_code or None)
        same_product = existing_product == incoming_product

        if same_spec and same_qty and same_winder and same_product:
            _record_audit_event(
                db=db,
                plant_id=plant_uuid,
                entity_type="job_card",
                entity_id=existing.id,
                action="release_sync_replay_noop",
                actor_id=current_user.get("sub"),
                actor_role=_current_actor_role(current_user),
                job_card_id=existing.id,
                payload={
                    "sales_order_line_id": str(line_id),
                    "release_lot_id": str(release_lot_id),
                    "planned_qty": float(existing.planned_qty or 0.0),
                    "status": existing.status,
                    "current_stage": existing.current_stage,
                    "result": "noop",
                },
            )
            return existing, False

        raise HTTPException(
            status_code=409,
            detail={
                "code": "release_replay_conflict",
                "message": (
                    "Release lot is already linked to a job card with a different "
                    "quantity or specification. Use the amendment/replan workflow "
                    "instead of replaying the release sync."
                ),
                "release_lot_id": str(release_lot_id),
                "job_card_id": str(existing.id),
                "conflicts": {
                    "quantity_changed": not same_qty,
                    "spec_changed": not same_spec,
                    "winder_changed": not same_winder,
                    "product_changed": not same_product,
                },
                "existing": {
                    "planned_qty": float(existing.planned_qty or 0.0),
                    "spec_id": str(existing.spec_id),
                    "assigned_winder_machine_id": (
                        str(existing.assigned_winder_machine_id)
                        if existing.assigned_winder_machine_id
                        else None
                    ),
                    "status": existing.status,
                    "current_stage": existing.current_stage,
                },
            },
        )

    # The colour sales recorded on the release lot is the card's colour, and nothing else: a new
    # card is never made without it (client 2026-10-28, "there is no none"). A lot saved before
    # 28 Oct has no colour in sales; a colour typed into the sync request would reach only the card
    # and never the order, so it is refused and the release dialog records the colour in sales
    # first (checker 30 Oct). A different colour, a placeholder word, or a colour that is not an
    # active parchment master colour is refused too.
    recorded_lot = _release_lot(line, release_lot_id) or {}
    recorded_color = _release_lot_color(line, release_lot_id)
    requested_color = (parchment_color or "").strip()
    if not recorded_color:
        raise HTTPException(status_code=400, detail=_legacy_lot_colour_message(line))
    if requested_color and requested_color.lower() != recorded_color.lower():
        raise HTTPException(
            status_code=400,
            detail=(
                f"The parchment colour sent ({requested_color}) is not the colour released on the order "
                f"({recorded_color}). Open the order and release again."
            ),
        )
    lot_color = recorded_color
    if _is_placeholder_parchment(lot_color):
        raise HTTPException(
            status_code=400,
            detail=f"“{lot_color}” is not a parchment colour. Every job card needs a parchment colour — pick one from the parchment colour list on the order.",
        )
    parchment_stock_code = _check_parchment_master(lot_color, recorded_lot.get("parchment_color_id"), token, plant_id, line)

    sales_order = _sync_local_sales_order(
        db=db,
        plant_uuid=plant_uuid,
        live_order=live_order,
        line_spec_id=line_spec_id,
        priority=priority,
    )

    spec = _fetch_spec(line_spec_id, token, plant_id)
    line_payload = {**line, "product_code": product_code or line.get("product_code"), "_season_operation_key": f"lot:{release_lot_id}" if release_lot_id else f"line:{line.get('id')}:{planned_qty}"}
    if lot_color:
        # One job card = one color: the lot's color is the ordered color for this card,
        # and so is that color's commercial rate when the order priced it separately.
        # Every card is a parchment card now, also on a line first ordered without parchment.
        line_payload["parchment_color"] = lot_color
        line_payload["parchment_required"] = True
        color_rate = next(
            (
                split.get("rate_per_pc")
                for split in (line.get("color_splits") or [])
                if isinstance(split, dict) and split.get("rate_per_pc") is not None
                and str(split.get("color") or "").strip().lower() == lot_color.lower()
            ),
            None,
        )
        if color_rate is not None:
            line_payload["rate_per_pc"] = color_rate
    elif bool(line.get("parchment_required")) and str(line.get("parchment_color") or "") in {"", "Multiple colors"}:
        raise HTTPException(status_code=400, detail="This release has no parchment color. Choose one color per job card before release.")
    spec_snapshot, routing_snapshot, material_plan_snapshot, requires_slitting = _build_job_card_snapshots(
        spec=spec,
        line=line_payload,
        live_order=live_order,
        priority=priority,
        token=token,
        plant_id=plant_id,
        planned_qty=planned_qty,
    )
    routing_stages = list(routing_snapshot.get("stages") or _routing_stages_from_snapshot(spec_snapshot))
    first_stage = str(routing_snapshot.get("first_stage") or routing_stages[0])
    assigned_winder = _fetch_machine(winder_machine_id, token, plant_id)
    _validate_winder_queue_identity(machine=assigned_winder, plant_id=plant_id)

    def _reset_winder_to_release_queue(job_card: JobCard) -> None:
        winder_stage = next((stage for stage in job_card.stages if stage.stage_type == "WINDER"), None)
        if not winder_stage:
            return
        queue_anchor_date = datetime.now(PLANT_TIMEZONE).date()
        winder_stage.machine_id = None
        winder_stage.plan_date = queue_anchor_date
        winder_stage.shift_code = None
        winder_stage.required_capacity = _required_capacity_for_job(
            stage="WINDER",
            planned_qty=float(job_card.planned_qty or 0.0),
            spec_snapshot=job_card.spec_snapshot or {},
        )
        if winder_stage.status != "COMPLETED":
            winder_stage.status = "QUEUED"

        open_winder_segments = _open_stage_segments(db, job_card.id, "WINDER")
        target_segment = open_winder_segments[0] if open_winder_segments else _append_stage_segment(
            db=db,
            job_card=job_card,
            stage_row=winder_stage,
            machine_id=None,
            plan_date=winder_stage.plan_date,
            shift_code=None,
            planned_qty=float(job_card.planned_qty or 0.0),
            required_capacity=float(winder_stage.required_capacity or 0.0),
            split_source="NONE",
            split_parent_segment_id=None,
            status="QUEUED",
        )
        target_segment.machine_id = None
        target_segment.plan_date = winder_stage.plan_date
        target_segment.shift_code = None
        target_segment.required_capacity = round(float(winder_stage.required_capacity or 0.0), 2)
        target_segment.planned_qty = round(float(job_card.planned_qty or 0.0), 2)
        target_segment.status = "QUEUED"
        target_segment.sequence_no = 1
        _sync_stage_row_from_segments(winder_stage, _all_stage_segments(db, job_card.id, "WINDER"))

    # An existing job for this release lot is handled above as an idempotent
    # no-op (identical replay) or a structured conflict (changed identity), so
    # reaching this point always means a brand-new job card is being created.
    if parchment_stock_code:
        spec_snapshot = {**(spec_snapshot or {}), "parchment_stock_code": parchment_stock_code}
    job_card = JobCard(
        plant_id=plant_uuid,
        sales_order_id=sales_order.id,
        sales_order_line_id=line_id,
        release_lot_id=release_lot_id,
        spec_id=line_spec_id,
        spec_snapshot=spec_snapshot,
        routing_snapshot=routing_snapshot,
        material_plan_snapshot=material_plan_snapshot,
        released_qty=planned_qty,
        assigned_winder_machine_id=winder_machine_id,
        product_code=product_code,
        planned_qty=planned_qty,
        status="PLANNED",
        current_stage=first_stage,
        requires_slitting=requires_slitting,
        parchment_color=lot_color,
        job_card_no=allocate_job_card_no(db, plant_id=str(plant_uuid)),
    )
    db.add(job_card)
    db.flush()
    queue_created = _ensure_job_card_stages(
        db=db,
        job_card=job_card,
        routing_stages=routing_stages,
        first_stage=first_stage,
    )
    _record_audit_event(
        db=db,
        plant_id=plant_uuid,
        entity_type="job_card",
        entity_id=job_card.id,
        action="release_sync_create",
        actor_id=current_user.get("sub"),
        actor_role=_current_actor_role(current_user),
        job_card_id=job_card.id,
        payload={
            "sales_order_id": str(sales_order.id),
            "sales_order_line_id": str(line_id),
            "release_lot_id": str(release_lot_id),
            "first_stage": first_stage,
            "queue_created": queue_created,
            "requires_slitting": requires_slitting,
            "missing_qc_setup": bool((job_card.spec_snapshot or {}).get("missing_qc_setup")),
            "qc_setup_status": (job_card.spec_snapshot or {}).get("qc_setup_status"),
        },
        after_payload={
            "planned_qty": float(job_card.planned_qty or 0.0),
            "current_stage": job_card.current_stage,
            "status": job_card.status,
        },
    )
    _reset_winder_to_release_queue(job_card)
    return job_card, queue_created


def _quality_failures_for_stage(stage_type: str, spec_snapshot: dict[str, Any], quality_checks: dict[str, Any]) -> list[dict[str, Any]]:
    """Failures via frozen-range evaluator, with spec-snapshot typed fallback."""
    readings = {key: value for key, value in (quality_checks or {}).items() if key not in {"reasons", "sample_id"}} if isinstance(quality_checks, dict) else {}
    evaluation = evaluate_job_stage(
        stage=stage_type,
        spec_snapshot=spec_snapshot or {},
        readings=readings or quality_checks or {},
        reasons=(quality_checks or {}).get("reasons") if isinstance(quality_checks, dict) else None,
        sample_id=(quality_checks or {}).get("sample_id") if isinstance(quality_checks, dict) else None,
        require_reasons_on_fail=False,
    )
    if evaluation.failures:
        return list(evaluation.failures)
    profile = (spec_snapshot or {}).get("qc_profile")
    if str(stage_type or "").upper() in {"WINDER", "OVEN", "PROCESS"} and isinstance(profile, dict) and profile:
        # The frozen stage profile found the readings in band; the typed fallback would judge in-process
        # readings against finished-tube limits and flag good samples (old-form winder, client 2026-10-31).
        return []
    return evaluate_stage_quality(stage_type, spec_snapshot or {}, readings or quality_checks or {}).failures


def _missing_final_spec_qc_fields(spec_snapshot: dict[str, Any], readings: dict[str, Any]) -> list[str]:
    missing: list[str] = []
    for label, reading_key, min_key, max_key in FINAL_SPEC_QC_FIELDS:
        spec_has_field = spec_snapshot.get(min_key) is not None or spec_snapshot.get(max_key) is not None
        if spec_has_field and readings.get(reading_key) is None:
            missing.append(label)
    return missing


def _quality_inspections_for_stage(
    db: Session,
    job_card_id: uuid.UUID,
    stage_type: str,
    plant_id: Optional[uuid.UUID] = None,
) -> list[QualityInspection]:
    query = db.query(QualityInspection).filter(
        QualityInspection.job_card_id == job_card_id,
        QualityInspection.stage_type == stage_type,
    )
    if plant_id is not None:
        query = query.filter(QualityInspection.plant_id == plant_id)
    return query.order_by(QualityInspection.created_at.desc()).all()


def _inspection_has_full_final_spec(
    inspection: QualityInspection,
    spec_snapshot: dict[str, Any],
) -> bool:
    readings = dict(getattr(inspection, "readings", None) or {})
    return not _missing_final_spec_qc_fields(spec_snapshot, readings)


def _final_qc_flagged_not_held(inspection: QualityInspection, job_card: JobCard) -> bool:
    """A Final QC reading saved out of band that counts as accepted and flagged (QC flags, never blocks).

    Old-form cards mark it when saved; on a batch-entry (V2) card whose Final QC step still shows (older
    cards), a full out-of-band reading counts the same way, also for readings saved before 3 Nov 2026."""
    evaluation = getattr(inspection, "evaluation", None) or {}
    if evaluation.get("workflow_status") == "SUPERSEDED":
        return False
    if evaluation.get("flagged_not_held"):
        return True
    return (
        (job_card.spec_snapshot or {}).get("entry_model") == "V2"
        and str(getattr(inspection, "stage_type", "") or "").upper() == FINAL_SPEC_QC_STAGE
        and str(getattr(inspection, "status", "") or "").upper() == "FAIL"
        and _inspection_has_full_final_spec(inspection, job_card.spec_snapshot or {})
    )


def _final_spec_qc_passed(
    *,
    db: Session,
    plant_id: uuid.UUID,
    job_card: JobCard,
    inline_quality_checks: Optional[dict[str, Any]] = None,
    inline_stage: Optional[str] = None,
) -> bool:
    spec_snapshot = job_card.spec_snapshot or {}
    inline_readings = dict(inline_quality_checks or {})
    if inline_readings and inline_stage == FINAL_SPEC_QC_STAGE:
        if not _missing_final_spec_qc_fields(spec_snapshot, inline_readings):
            return not _quality_failures_for_stage(FINAL_SPEC_QC_STAGE, spec_snapshot, inline_readings)

    for inspection in _quality_inspections_for_stage(db, job_card.id, FINAL_SPEC_QC_STAGE, plant_id):
        if (getattr(inspection, "evaluation", None) or {}).get("workflow_status") == "SUPERSEDED":
            continue
        # Old-form Final QC saved out of band is flagged, not held (user 2026-10-30): its full readings count
        # as the final QC record; the flag stays on the stage and in Reports › Exceptions.
        if _final_qc_flagged_not_held(inspection, job_card):
            return _inspection_has_full_final_spec(inspection, spec_snapshot)
        # A later failed or incomplete inspection invalidates an older pass.
        if str(getattr(inspection, "status", "") or "").upper() != "PASS":
            return False
        if not _inspection_has_full_final_spec(inspection, spec_snapshot):
            return False
        return not _quality_failures_for_stage(FINAL_SPEC_QC_STAGE, spec_snapshot, getattr(inspection, "readings", {}) or {})
    return False


def _final_qc_sample_failures(spec_snapshot: dict[str, Any], quality_checks: dict[str, Any]) -> list[dict[str, Any]]:
    """Out-of-band Final QC readings across every sample the save records (the same split as
    _sync_quality_artifacts: the samples list when given, otherwise the top-level readings)."""
    return _stage_sample_failures(FINAL_SPEC_QC_STAGE, spec_snapshot, quality_checks)


def _stage_sample_failures(stage_type: str, spec_snapshot: dict[str, Any], quality_checks: dict[str, Any]) -> list[dict[str, Any]]:
    """Out-of-band readings of one stage across every sample the save records."""
    samples = quality_checks.get("samples") if isinstance(quality_checks.get("samples"), list) else None
    sample_rows = [
        sample for sample in (samples or [])
        if isinstance(sample, dict) and isinstance(sample.get("readings"), dict) and sample.get("readings")
    ]
    if not sample_rows:
        top = {key: value for key, value in quality_checks.items() if key != "samples"}
        return list(_quality_failures_for_stage(stage_type, spec_snapshot, top))
    failures: list[dict[str, Any]] = []
    for index, sample in enumerate(sample_rows):
        sample_checks = {**dict(sample.get("readings") or {}), "reasons": sample.get("reasons") or quality_checks.get("reasons") or {}}
        sample_id = str(sample.get("sample_id") or f"Sample {index + 1}")
        for failure in _quality_failures_for_stage(stage_type, spec_snapshot, sample_checks):
            row = dict(failure)
            label = str(row.get("label") or row.get("parameter") or "reading")
            row["label"] = f"{label} ({sample_id})" if len(sample_rows) > 1 else label
            row["sample_id"] = sample_id
            failures.append(row)
    return failures


OLD_FORM_READING_STAGES = {"WINDER", "OVEN", "PROCESS", FINAL_SPEC_QC_STAGE}
# Old-form stages whose out-of-band readings are saved and flagged, never held (rules that never change).
OLD_FORM_FLAG_STAGES = {"WINDER", "OVEN", "PROCESS", FINAL_SPEC_QC_STAGE}


def _reading_given(value: Any) -> bool:
    if value is None or isinstance(value, (dict, list, tuple, set)):
        return False
    if isinstance(value, str):
        return bool(value.strip())
    return True


def _old_form_readings_short(
    *,
    db: Session,
    plant_id: uuid.UUID,
    job_card: JobCard,
    selected_stage: str,
    quality_checks: dict[str, Any],
) -> list[dict[str, Any]]:
    """Old-form (V1) Winder, Oven, Process and Final QC close: at least 2 readings per required check, the same rule as the
    batch-entry cards (client rule 2026-10-18; rules that never change). The readings are the samples this
    save sends plus the stage's earlier inspections (QC page); one sample counts once per check. Out-of-band
    readings still count (flagged, not held). Optional checks (moisture) and checks the card does not carry
    are left out, as in entries.readings_short."""
    stage = str(selected_stage or "").upper()
    if stage not in OLD_FORM_READING_STAGES:
        return []
    spec = job_card.spec_snapshot or {}
    required: list[tuple[str, str, int]] = []
    if stage == FINAL_SPEC_QC_STAGE:
        required = [
            (reading_key, label, 2)
            for label, reading_key, min_key, max_key in FINAL_SPEC_QC_FIELDS
            if spec.get(min_key) is not None or spec.get(max_key) is not None
        ]
    else:
        from season_quality import is_optional

        params = (((spec.get("qc_profile") or {}).get("stages") or {}).get(stage) or {}).get("parameters") or []
        for rule in params:
            code = rule.get("code") or rule.get("parameter")
            if not code or not rule.get("applicable", True) or is_optional(rule):
                continue
            required.append((str(code), str(rule.get("label") or code), max(2, int(rule.get("min_readings") or 2))))
    if not required:
        return []

    seen: dict[str, set[str]] = {code: set() for code, _, _ in required}

    def _absorb(sample_key: str, readings: dict[str, Any]) -> None:
        for code in seen:
            if _reading_given(readings.get(code)):
                seen[code].add(sample_key)

    samples = quality_checks.get("samples") if isinstance(quality_checks.get("samples"), list) else None
    sample_rows = [sample for sample in (samples or []) if isinstance(sample, dict) and isinstance(sample.get("readings"), dict)]
    if sample_rows:
        for index, sample in enumerate(sample_rows):
            sample_id = str(sample.get("sample_id") or "").strip().upper()
            _absorb(f"sample:{sample_id}" if sample_id else f"row:{index}", sample.get("readings") or {})
    elif quality_checks:
        sample_id = str(quality_checks.get("sample_id") or "").strip().upper()
        _absorb(f"sample:{sample_id}" if sample_id else "row:top", {k: v for k, v in quality_checks.items() if k != "samples"})
    for inspection in _quality_inspections_for_stage(db, job_card.id, stage, plant_id):
        if (getattr(inspection, "evaluation", None) or {}).get("workflow_status") == "SUPERSEDED":
            continue
        sample_id = str(getattr(inspection, "sample_id", None) or "").strip().upper()
        _absorb(f"sample:{sample_id}" if sample_id else f"inspection:{inspection.id}", dict(getattr(inspection, "readings", None) or {}))

    return [
        {"parameter": code, "label": label, "have": len(seen[code]), "need": need}
        for code, label, need in required
        if len(seen[code]) < need
    ]


def _old_form_readings_short_detail(selected_stage: str, short: list[dict[str, Any]]) -> dict[str, Any]:
    stage_word = _old_form_stage_word(selected_stage)
    listed = ", ".join(f"{row['label']} {row['have']} of {row['need']}" for row in short)
    return {
        "code": "STAGE_QC_READINGS_SHORT",
        "message": (
            f"{stage_word} needs at least 2 readings for every check before it can close. Readings so far: {listed}. "
            "Type the second sample and save again. A reading outside its band still counts; it is saved and flagged."
        ),
        "missing": short,
    }


def _enforce_stage_quality_gate(
    *,
    db: Session,
    plant_id: uuid.UUID,
    job_card: JobCard,
    selected_stage: str,
    quality_checks: dict[str, Any],
    override_reason: Optional[str],
    actor_role: Optional[str] = None,
) -> None:
    normalized_stage = selected_stage.upper()
    # Critical criteria are part of the frozen job contract, including when an
    # operator submits inline readings without first creating an inspection.
    critical_evaluation = evaluate_job_stage(
        stage=normalized_stage, spec_snapshot=job_card.spec_snapshot or {},
        readings=dict(quality_checks or {}), require_reasons_on_fail=False,
    )
    if any(rule.get("non_waivable") is True for rule in critical_evaluation.frozen_rules):
        if not quality_checks:
            for inspection in _quality_inspections_for_stage(db, job_card.id, normalized_stage, plant_id):
                if (getattr(inspection, "evaluation", None) or {}).get("workflow_status") == "SUPERSEDED":
                    continue
                critical_evaluation = evaluate_job_stage(
                    stage=normalized_stage, spec_snapshot=job_card.spec_snapshot or {},
                    readings=getattr(inspection, "readings", None) or {}, require_reasons_on_fail=False,
                )
                break
        critical_detail = non_waivable_release_detail(critical_evaluation.as_dict())
        if critical_detail:
            raise HTTPException(status_code=409, detail=critical_detail)
    if normalized_stage != FINAL_SPEC_QC_STAGE:
        return

    authorized_override = bool((override_reason or "").strip()) and str(actor_role or "") in {"Owner", "Admin"}
    if authorized_override:
        return

    inline_checks = dict(quality_checks or {})
    spec_snapshot = job_card.spec_snapshot or {}
    if inline_checks:
        missing = _missing_final_spec_qc_fields(spec_snapshot, inline_checks)
        if missing:
            raise HTTPException(
                status_code=400,
                detail=f"Final QC requires full spec readings: {', '.join(missing)}",
            )
        # Out of band is flagged, not held (client 2026-10-27; old-form cards too, user 2026-10-30): the full
        # readings are saved and the stage carries the flag. No Owner/Admin override is needed.
        # Every sample is checked, as _sync_quality_artifacts records an inspection per sample: an
        # out-of-band reading in FQ-2 must be flagged the same way as one in FQ-1.
        return _final_qc_sample_failures(spec_snapshot, inline_checks) or None

    if _final_spec_qc_passed(db=db, plant_id=plant_id, job_card=job_card, inline_quality_checks=None):
        return
    raise HTTPException(
        status_code=409,
        detail="Final QC inspection is required before job card completion or FG handoff. An Owner/Admin override_reason is required to continue without inspection.",
    )


def _plain_count(value: Any) -> str:
    number = float(value or 0)
    return f"{int(number)}" if number.is_integer() else f"{number:g}"


def _old_form_stage_flags(
    *,
    stage: JobCardStage,
    selected_stage: str,
    payload: Any,
    all_stage_rows: list[JobCardStage],
    spec_snapshot: dict[str, Any],
    final_qc_flags: Optional[list[dict[str, Any]]],
    now: datetime,
) -> list[str]:
    """Old-form (V1) checks that flag, never stop the save (client 2026-10-28 decision 3; user 2026-10-30
    decision 8). The flag stays on the stage (actuals_snapshot), the card print and Reports › Exceptions."""
    warnings: list[str] = []
    actuals = {k: v for k, v in (stage.actuals_snapshot or {}).items() if k not in {"count_gap", "qc_flag"}}
    if selected_stage == "PROCESS":
        # Oven good bamboo × pcs per bamboo against the Process pieces written on the card.
        pcs = _pcs_per_bamboo_from_snapshot(spec_snapshot)
        oven = next((row for row in all_stage_rows if row.stage_type == "OVEN"), None)
        bamboo = payload.input_qty if payload.input_qty is not None else (
            oven.output_qty if oven is not None and oven.status == "COMPLETED" else None
        )
        if pcs and bamboo:
            possible = int(round(float(bamboo) * float(pcs)))
            good = int(round(float(payload.output_qty or 0)))
            rejected = int(round(float(payload.scrap_qty or 0)))
            counted = good + rejected
            if possible != counted:
                gap_words = f"{possible - counted} pcs short." if possible > counted else f"{counted - possible} pcs more than the bamboo can give."
                message = (
                    f"{_plain_count(bamboo)} bamboo × {_plain_count(pcs)} pcs = {possible} pcs, but the card counts {counted} pcs "
                    f"({good} good + {rejected} rejected). {gap_words} Saved and flagged; nothing has to be written for it."
                )
                actuals["count_gap"] = {
                    "bamboo": float(bamboo), "pcs_per_bamboo": float(pcs), "possible": possible, "counted": counted,
                    "made": good, "rejected": rejected, "gap": possible - counted, "message": message, "source": "OLD_FORM",
                }
                warnings.append(message)
    stage.actuals_snapshot = actuals
    warnings.extend(_set_old_form_qc_flag(stage=stage, selected_stage=selected_stage, flags=final_qc_flags, now=now))
    return warnings


def _old_form_stage_word(selected_stage: str) -> str:
    return "Final QC" if selected_stage == FINAL_SPEC_QC_STAGE else str(selected_stage or "").title()


def _set_old_form_qc_flag(*, stage: JobCardStage, selected_stage: str, flags: Optional[list[dict[str, Any]]], now: datetime) -> list[str]:
    """Out-of-band readings on an old-form stage: saved, and the stage carries the flag (never a hold)."""
    if not flags:
        return []
    labels = list(dict.fromkeys(str(row.get("label") or row.get("parameter") or "reading") for row in flags))
    stage_word = _old_form_stage_word(selected_stage) + ("" if selected_stage == FINAL_SPEC_QC_STAGE else " QC")
    listed = ", ".join(labels)
    message = f"{stage_word} out of band: {listed}{'' if listed.endswith('.') else '.'} Saved and flagged, not held."
    stage.actuals_snapshot = {
        **(stage.actuals_snapshot or {}),
        "qc_flag": {
            "stage": selected_stage, "count": len(flags), "parameters": labels,
            "flagged_at": now.isoformat(), "message": message,
        },
    }
    return [message]


def _flag_not_hold_old_form_qc(
    *,
    db: Session,
    job_card: JobCard,
    plant_id: uuid.UUID,
    selected_stage: str,
    quality_holds: list[QualityHold],
    earlier_inspection_ids: set,
    earlier_hold_ids: set,
) -> tuple[list[QualityHold], list[dict[str, Any]]]:
    """Old-form (V1) Winder, Oven, Process and Final QC readings out of band: the inspections keep FAIL for
    analytics but are marked flagged (not held), and the holds this save just opened for them are not kept
    (out-of-band QC is flagged, never held, on V1 and V2 cards; user 2026-10-30). Returns the holds kept
    (earlier ones, such as a plant-head hold) and the failures this save flagged."""
    stage_key = str(selected_stage or "").upper()
    flagged: list[dict[str, Any]] = []
    for inspection in _quality_inspections_for_stage(db, job_card.id, stage_key, plant_id):
        if inspection.id in earlier_inspection_ids or str(inspection.status or "").upper() not in {"FAIL", "INVALID"}:
            continue
        inspection.evaluation = {**(inspection.evaluation or {}), "flagged_not_held": True, "gating": "advisory"}
        for failure in list(getattr(inspection, "failures", None) or []):
            if isinstance(failure, dict):
                flagged.append({**failure, "sample_id": getattr(inspection, "sample_id", None)})
    kept: list[QualityHold] = []
    for hold in quality_holds:
        if hold.id not in earlier_hold_ids and str(hold.stage_type or "").upper() == stage_key:
            db.delete(hold)
        else:
            kept.append(hold)
    db.flush()
    return kept, flagged


def _stage_allows_fg_inward(*, selected_stage: str, final_qc_ready: bool) -> bool:
    return selected_stage.upper() in {"PACKING", FINAL_SPEC_QC_STAGE} and final_qc_ready


def _validate_stage_completion_payload(
    *,
    selected_stage: str,
    payload: StageOutputPayload,
    stage: JobCardStage,
) -> None:
    entry_snapshot = _canonicalize_entry_snapshot(selected_stage, dict(payload.entry_snapshot or stage.entry_snapshot or {}))
    actuals_snapshot = dict(payload.actuals or stage.actuals_snapshot or {})
    missing_fields: list[str] = []

    def _present(value: Any) -> bool:
        if value is None:
            return False
        if isinstance(value, str):
            return bool(value.strip())
        if isinstance(value, (list, dict, tuple, set)):
            return len(value) > 0
        return True

    if selected_stage == "SLITTING":
        if not _present(entry_snapshot.get("parent_reel_id")):
            missing_fields.append("entry_snapshot.parent_reel_id")
        if not _present(entry_snapshot.get("child_reels")):
            missing_fields.append("entry_snapshot.child_reels")
        if payload.scrap_qty is None and not _present(entry_snapshot.get("trim_waste_kg")):
            missing_fields.append("scrap_qty or entry_snapshot.trim_waste_kg")

    if selected_stage == "OVEN":
        if payload.input_qty is None and not _present(entry_snapshot.get("bamboo_count_in")):
            missing_fields.append("input_qty or entry_snapshot.bamboo_count_in")
        if not _present(entry_snapshot.get("pre_weight")):
            missing_fields.append("entry_snapshot.pre_weight")
        if not _present(entry_snapshot.get("post_weight")):
            missing_fields.append("entry_snapshot.post_weight")
        # Moisture is recorded when measured but never required (client rule 2026-10-17).
        if _present(entry_snapshot.get("pre_weight")) and _present(entry_snapshot.get("post_weight")):
            try:
                pre_weight = float(entry_snapshot.get("pre_weight"))
                post_weight = float(entry_snapshot.get("post_weight"))
                if post_weight > pre_weight + 1e-9:
                    raise HTTPException(status_code=400, detail="OVEN post_weight cannot exceed pre_weight")
            except (TypeError, ValueError):
                missing_fields.append("entry_snapshot.pre_weight/post_weight numeric")

    if selected_stage == "PROCESS":
        # Rejected pieces need a reason, the same rule as the batch-entry Process run (entries: "Reject reason is
        # required"). The Process count gap itself is only a flag and never asks for anything.
        rejected_raw = payload.scrap_qty if payload.scrap_qty is not None else entry_snapshot.get("reject_qty")
        try:
            rejected = float(rejected_raw or 0)
        except (TypeError, ValueError):
            rejected = 0.0
        if rejected > 0 and not (_present(entry_snapshot.get("reject_reason")) or _present(entry_snapshot.get("reject_reason_code"))):
            raise HTTPException(
                status_code=422,
                detail=f"Reject reason is required: {_plain_count(rejected)} pcs were rejected on Process. Write why they were rejected and save again.",
            )

    if missing_fields:
        raise HTTPException(
            status_code=400,
            detail=f"{selected_stage} completion is missing required fields: {', '.join(missing_fields)}",
        )


def _sync_quality_artifacts(
    *,
    db: Session,
    plant_id: uuid.UUID,
    job_card: JobCard,
    stage: JobCardStage,
    selected_stage: str,
    current_user: dict,
) -> list[QualityHold]:
    from .quality import record_stage_inspection

    quality_payload = dict(stage.quality_checks or {})
    if not quality_payload:
        return []
    readings = {
        key: value
        for key, value in quality_payload.items()
        if key not in {"reasons", "sample_id", "samples", "unit_conflicts", "checkpoint", "entry_mode", "measured_at", "measured_time", "correction_reason", "correction_reason_code", "correction_reason_note", "expected_revision", "expected_context_version", "signed_profile_fingerprint"}
    }
    samples = quality_payload.get("samples") if isinstance(quality_payload.get("samples"), list) else None
    created_holds: list[QualityHold] = []
    payloads = []
    if samples:
        for sample in samples:
            if not isinstance(sample, dict):
                continue
            sample_readings = dict(sample.get("readings") or {})
            if not sample_readings:
                continue
            payloads.append(
                {
                    "readings": sample_readings,
                    "reasons": sample.get("reasons") or quality_payload.get("reasons") or {},
                    "sample_id": sample.get("sample_id") or quality_payload.get("sample_id"),
                }
            )
    else:
        payloads.append(
            {
                "readings": readings,
                "reasons": quality_payload.get("reasons") or {},
                "sample_id": quality_payload.get("sample_id"),
            }
        )
    entry_mode = str(quality_payload.get("entry_mode") or "INLINE").strip().upper() or "INLINE"
    for item in payloads:
        recorded = record_stage_inspection(
            db=db,
            plant_id=str(plant_id),
            current_user=current_user,
            job_card_id=job_card.id,
            stage_type=selected_stage,
            readings=item["readings"],
            reasons=item["reasons"],
            sample_id=item.get("sample_id"),
            entry_mode=entry_mode,
            correction_reason=quality_payload.get("correction_reason") or item.get("correction_reason"),
            correction_reason_code=quality_payload.get("correction_reason_code") or item.get("correction_reason_code"),
            correction_reason_note=quality_payload.get("correction_reason_note") or item.get("correction_reason_note"),
            expected_revision=quality_payload.get("expected_revision"),
            expected_context_version=quality_payload.get("expected_context_version"),
            signed_profile_fingerprint=quality_payload.get("signed_profile_fingerprint"),
            measured_at=quality_payload.get("measured_at"),
            commit=False,
        )
        if recorded.hold_id:
            hold = db.query(QualityHold).filter(QualityHold.id == recorded.hold_id).first()
            if hold is not None:
                created_holds.append(hold)
    return created_holds


def _packing_consumption_snapshot(
    *,
    packed_qty: float,
    spec_snapshot: dict[str, Any],
) -> dict[str, Any]:
    """Convert floor PCS requirements to their master-weight equivalents.

    Packing is consumed in pieces on the floor while inward stock is measured in
    kilograms. Keeping both values in the immutable packing snapshot makes the
    reconciliation explicit without silently changing the stock unit.
    """
    qty_per_box = _snapshot_float(spec_snapshot.get("qty_per_box")) or 0.0
    box_count = int(math.ceil(max(packed_qty, 0.0) / qty_per_box)) if qty_per_box > 0 else 0
    plastic_per_box = _snapshot_float(spec_snapshot.get("plastic_per_box")) or 0.0
    fadda_per_box = _snapshot_float(spec_snapshot.get("fadda_per_box")) or 0.0
    plastic_unit_weight_kg = _snapshot_float(spec_snapshot.get("plastic_unit_weight_kg")) or 0.0
    fadda_unit_weight_kg = _snapshot_float(spec_snapshot.get("fadda_unit_weight_kg")) or 0.0
    plastic_pcs = int(round(box_count * plastic_per_box))
    fadda_pcs = int(round(box_count * fadda_per_box))
    return {
        "qty_per_box": qty_per_box,
        "box_count": box_count,
        "box_code": spec_snapshot.get("box_code") or spec_snapshot.get("box"),
        "plastic": {
            "sku": spec_snapshot.get("plastic_sku"),
            "consumed_pcs": plastic_pcs,
            "unit_weight_kg": plastic_unit_weight_kg,
            "consumed_weight_kg": round(plastic_pcs * plastic_unit_weight_kg, 4),
        },
        "fadda": {
            "sku": spec_snapshot.get("fadda_sku"),
            "consumed_pcs": fadda_pcs,
            "unit_weight_kg": fadda_unit_weight_kg,
            "consumed_weight_kg": round(fadda_pcs * fadda_unit_weight_kg, 4),
        },
    }


def _sync_packing_record(
    *,
    db: Session,
    plant_id: uuid.UUID,
    job_card: JobCard,
    stage: JobCardStage,
    current_user: dict,
) -> Optional[PackingRecord]:
    if stage.stage_type != "PACKING":
        return None
    snapshot = dict(stage.entry_snapshot or {})
    snapshot.setdefault("completed_at", stage.actual_end.isoformat() if stage.actual_end else None)
    existing = db.query(PackingRecord).filter(PackingRecord.job_card_id == job_card.id).first()
    packed_qty = float(stage.output_qty or snapshot.get("total_packed_qty") or 0.0)
    snapshot["packaging_consumption"] = _packing_consumption_snapshot(
        packed_qty=packed_qty,
        spec_snapshot=dict(job_card.spec_snapshot or {}),
    )
    stock_status = "QC_HOLD" if _job_has_active_hold(db, job_card.id) else str(snapshot.get("stock_status") or "UNRESTRICTED")
    if existing is None:
        existing = PackingRecord(
            plant_id=plant_id,
            job_card_id=job_card.id,
            fg_batch_no=str(snapshot.get("fg_batch_no") or f"FG-{str(job_card.id).replace('-', '')[:8].upper()}"),
            total_packed_qty=packed_qty,
            created_by=current_user.get("sub"),
        )
        db.add(existing)
    existing.fg_item_id = _nullable_uuid(snapshot.get("fg_item_id") or (job_card.spec_snapshot or {}).get("fg_item_id"))
    # The spec's qty per box is the bundle size when the floor typed none (the column is NOT NULL: never None).
    existing.qty_per_bundle = (
        _optional_positive_float(snapshot.get("qty_per_bundle") or snapshot.get("pcs_per_bundle"))
        or _optional_positive_float((job_card.spec_snapshot or {}).get("qty_per_box"))
        or existing.qty_per_bundle
        or 0.0
    )
    bundle_count = snapshot.get("bundle_count")
    try:
        existing.bundle_count = int(bundle_count) if bundle_count not in (None, "") else existing.bundle_count
    except (TypeError, ValueError):
        pass
    existing.total_packed_qty = packed_qty
    existing.location_id = stage.location_id
    existing.stock_status = stock_status
    existing.snapshot = snapshot
    return existing


def _hold_is_movement_blocking(db: Session, hold: QualityHold) -> bool:
    if str(hold.status or "").upper() not in QC_BLOCKING_STATUSES:
        return False
    if hold.source_inspection_id is None:
        return True
    inspection = (
        db.query(QualityInspection)
        .filter(QualityInspection.id == hold.source_inspection_id)
        .first()
    )
    if inspection is None:
        return True
    if non_waivable_release_detail(inspection.evaluation):
        return True
    gating = str((inspection.evaluation or {}).get("gating") or "blocking").strip().lower()
    return gating != "advisory"


def _movement_blocking_holds(db: Session, holds: list[QualityHold]) -> list[QualityHold]:
    return [hold for hold in holds if _hold_is_movement_blocking(db, hold)]


def _enforce_non_waivable_hold_override(db: Session, holds: list[QualityHold]) -> None:
    for hold in holds:
        if not hold.source_inspection_id:
            continue
        inspection = db.query(QualityInspection).filter(QualityInspection.id == hold.source_inspection_id).first()
        detail = non_waivable_release_detail(getattr(inspection, "evaluation", None))
        if detail:
            raise HTTPException(status_code=409, detail=detail)


def _job_has_active_hold(db: Session, job_card_id: uuid.UUID) -> bool:
    count = (
        db.query(func.count(QualityHold.id))
        .filter(
            QualityHold.job_card_id == job_card_id,
            QualityHold.status.in_(list(QC_BLOCKING_STATUSES)),
        )
        .scalar()
    )
    return bool(count)


def _bucket_entries(
    db: Session,
    plant_id: uuid.UUID,
    stage: str,
    machine_id: Optional[uuid.UUID],
    plan_date: Optional[date] = None,
    shift_code: Optional[str] = None,
    exclude_id: Optional[uuid.UUID] = None,
) -> list[StageQueueOrder]:
    query = db.query(StageQueueOrder).filter(
        StageQueueOrder.plant_id == plant_id,
        StageQueueOrder.stage_type == stage,
    )
    if machine_id is None:
        query = query.filter(StageQueueOrder.machine_id.is_(None))
    else:
        query = query.filter(StageQueueOrder.machine_id == machine_id)
    # Queue slot uniqueness is defined only by plant + stage + machine/null-machine + sequence.
    # Plan date and shift remain board metadata and must not fragment slot resequencing.
    if exclude_id:
        query = query.filter(StageQueueOrder.id != exclude_id)
    return query.order_by(StageQueueOrder.sequence_no.asc(), StageQueueOrder.created_at.asc()).all()


def _resequence_entries(db: Session, entries: list[StageQueueOrder]) -> None:
    # Move every row into a bucket-local temporary positive range that is higher
    # than any currently assigned slot so PostgreSQL never sees duplicate
    # sequence_no values during the two-phase resequence.
    temp_base = max((int(entry.sequence_no or 0) for entry in entries), default=0) + len(entries) + 1_000
    for idx, entry in enumerate(entries, start=1):
        entry.sequence_no = temp_base + idx
    db.flush()
    for idx, entry in enumerate(entries, start=1):
        entry.sequence_no = idx


def _temporary_sequence_for_bucket(
    db: Session,
    plant_id: uuid.UUID,
    stage: str,
    machine_id: Optional[uuid.UUID],
) -> int:
    current_max = _next_sequence_for_bucket(
        db=db,
        plant_id=plant_id,
        stage=stage,
        machine_id=machine_id,
    )
    return int(current_max or 1) + 1_000_000


def _place_queue_entry(
    db: Session,
    entry: StageQueueOrder,
    desired_sequence: int,
    machine_id: Optional[uuid.UUID],
    plan_date: Optional[date],
    shift_code: Optional[str],
) -> None:
    old_machine = entry.machine_id
    # Queue slot uniqueness is defined by plant + stage + machine/null-machine + sequence.
    # Date and shift are board metadata only, so only a machine/null-machine change requires
    # detaching the moving row before resequencing the old bucket.
    bucket_changed = old_machine != machine_id
    if bucket_changed:
        entry.machine_id = machine_id
        entry.plan_date = plan_date
        entry.shift_code = shift_code
        entry.sequence_no = _temporary_sequence_for_bucket(
            db=db,
            plant_id=entry.plant_id,
            stage=entry.stage_type,
            machine_id=machine_id,
        )
        db.flush()

        old_bucket = _bucket_entries(
            db=db,
            plant_id=entry.plant_id,
            stage=entry.stage_type,
            machine_id=old_machine,
            exclude_id=entry.id,
        )
        if old_bucket:
            _resequence_entries(db, old_bucket)

    target_bucket = _bucket_entries(
        db=db,
        plant_id=entry.plant_id,
        stage=entry.stage_type,
        machine_id=machine_id,
        plan_date=plan_date,
        shift_code=shift_code,
        exclude_id=entry.id,
    )
    position = max(1, min(desired_sequence, len(target_bucket) + 1))
    entry.machine_id = machine_id
    entry.plan_date = plan_date
    entry.shift_code = shift_code
    target_bucket.insert(position - 1, entry)
    _resequence_entries(db, target_bucket)


def _upsert_stage_queue(
    db: Session,
    plant_id: uuid.UUID,
    stage: str,
    job_card_id: uuid.UUID,
    machine_id: Optional[uuid.UUID],
    desired_sequence: int,
    plan_date: Optional[date] = None,
    shift_code: Optional[str] = None,
    required_capacity: Optional[float] = None,
) -> StageQueueOrder:
    entry = (
        db.query(StageQueueOrder)
        .filter(
            StageQueueOrder.job_card_id == job_card_id,
            StageQueueOrder.stage_type == stage,
        )
        .first()
    )
    if not entry:
        temp_sequence = _next_sequence_for_bucket(
            db=db,
            plant_id=plant_id,
            stage=stage,
            machine_id=machine_id,
            plan_date=plan_date,
            shift_code=shift_code,
        )
        entry = StageQueueOrder(
            plant_id=plant_id,
            stage_type=stage,
            machine_id=machine_id,
            job_card_id=job_card_id,
            plan_date=plan_date,
            shift_code=shift_code,
            required_capacity=required_capacity,
            sequence_no=max(1, temp_sequence),
        )
        db.add(entry)
        db.flush()

    entry.required_capacity = required_capacity
    _place_queue_entry(
        db,
        entry,
        desired_sequence=max(1, desired_sequence),
        machine_id=machine_id,
        plan_date=plan_date,
        shift_code=shift_code,
    )
    return entry


def _next_sequence_for_bucket(
    db: Session,
    plant_id: uuid.UUID,
    stage: str,
    machine_id: Optional[uuid.UUID],
    plan_date: Optional[date] = None,
    shift_code: Optional[str] = None,
) -> int:
    query = db.query(func.max(StageQueueOrder.sequence_no)).filter(
        StageQueueOrder.plant_id == plant_id,
        StageQueueOrder.stage_type == stage,
    )
    if machine_id is None:
        query = query.filter(StageQueueOrder.machine_id.is_(None))
    else:
        query = query.filter(StageQueueOrder.machine_id == machine_id)
    current_max = query.scalar()
    return int(current_max or 0) + 1


def _next_sequence_for_unassigned(
    db: Session,
    plant_id: uuid.UUID,
    stage: str,
    plan_date: Optional[date] = None,
    shift_code: Optional[str] = None,
) -> int:
    return _next_sequence_for_bucket(
        db=db,
        plant_id=plant_id,
        stage=stage,
        machine_id=None,
        plan_date=plan_date,
        shift_code=shift_code,
    )


def _derive_job_current_stage_and_status(stages: list[JobCardStage]) -> tuple[str, str]:
    for row in _sorted_stage_rows(stages):
        if row.status != "COMPLETED":
            return row.stage_type, "IN_PROGRESS"
    return "DONE", "COMPLETED"


def _planner_gate_context(
    *,
    current_stage: str,
    active_stage: Optional[JobCardStage] = None,
    active_segment: Optional[JobCardStageSegment] = None,
    today: Optional[date] = None,
    now_local: Optional[datetime] = None,
    missed_slot: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    selected_stage = str(current_stage or "WINDER").upper()
    reference = active_segment or active_stage
    machine_id = str(getattr(reference, "machine_id", None)) if getattr(reference, "machine_id", None) else None
    plan_date = getattr(reference, "plan_date", None)
    shift_code = str(getattr(reference, "shift_code", "") or "").upper() or None
    status = str(getattr(reference, "status", "") or "").upper()
    scheduled_stages = {"SLITTING", "WINDER", "OVEN", "PROCESS"}

    context = {
        "planner_gate_ready": True,
        "planner_gate_reason": None,
        "active_segment_machine_id": machine_id,
        "active_segment_plan_date": plan_date,
    }

    if selected_stage == "DONE" or selected_stage not in scheduled_stages:
        return context

    # Re-queued after a missed slot: the card really ran there, so floor entry stays open and
    # the entry puts it back on that slot (restore_missed_slot_for_late_entry).
    if missed_slot and str(missed_slot.get("stage") or "").upper() == selected_stage and missed_slot.get("machine_id"):
        context["active_segment_machine_id"] = context["active_segment_machine_id"] or str(missed_slot.get("machine_id"))
        context["late_entry_slot"] = dict(missed_slot)
        return context

    if reference is None or status in {"COMPLETED", "CANCELLED"}:
        context["planner_gate_ready"] = False
        context["planner_gate_reason"] = (
            "Schedule this stage in the planner for the next 3 days before floor entry."
        )
        return context

    if not machine_id or not shift_code or plan_date is None:
        context["planner_gate_ready"] = False
        context["planner_gate_reason"] = (
            "Schedule machine, shift, and a planner date in the next 3 days before floor entry."
        )
        return context

    normalized_today = today or datetime.now(PLANT_TIMEZONE).date()
    window_end = normalized_today + timedelta(days=2)
    if plan_date < normalized_today:
        # A slot stays enterable until its missed-slot deadline (36 h after the shift ends):
        # last night's shift is written up this morning. After that the sweep re-queues it.
        current = now_local or (datetime.combine(normalized_today, datetime.min.time()) if today else datetime.now(PLANT_TIMEZONE).replace(tzinfo=None))
        if current < missed_slot_deadline(plan_date, shift_code):
            return context
        context["planner_gate_ready"] = False
        context["planner_gate_reason"] = (
            "This slot is past its 36 h entry window. Move the stage into the next 3 days before floor entry."
        )
        return context
    if plan_date > window_end:
        context["planner_gate_ready"] = False
        context["planner_gate_reason"] = (
            "Current planner slot is outside the next 3 days. Move it into the next 3 days before floor entry."
        )
        return context

    return context


def _update_sales_order_completion(db: Session, sales_order: SalesOrder) -> None:
    packed_qty = (
        db.query(func.coalesce(func.sum(JobCardStage.output_qty), 0.0))
        .join(JobCard, JobCard.id == JobCardStage.job_card_id)
        .filter(
            JobCard.sales_order_id == sales_order.id,
            JobCardStage.stage_type == "PACKING",
            JobCardStage.status == "COMPLETED",
        )
        .scalar()
    )
    if float(packed_qty or 0.0) >= float(sales_order.order_qty):
        sales_order.status = "COMPLETED"


def _apply_plant_scope_filter(query, column, plant_scope: dict):
    if plant_scope.get("scope_all"):
        allowed_plants = plant_scope.get("allowed_plants") or []
        if not allowed_plants:
            return query.filter(column.in_([]))
        allowed_uuids = [_to_uuid(value) for value in allowed_plants]
        return query.filter(column.in_(allowed_uuids))
    selected = plant_scope.get("selected_plant_id")
    if not selected:
        raise HTTPException(status_code=400, detail="Select one concrete plant. Unresolved plant is not defaulted to Plant A")
    return query.filter(column == _to_uuid(selected))


def _carry_forward_lookup(db: Session, plant_scope: dict) -> dict[str, dict[str, Optional[str]]]:
    """Build a lookup keyed by carry-forward (top-up) job_card_id.

    Returns { str(carry_forward_job_card_id): {"source": str(job_card_id), "reason": reason_code} }
    so the planner board/queue can badge top-up cards with their originating JC. The
    lookup is built once per board/queue request and threaded into the item builders.
    """
    query = db.query(JobCardShortClose).filter(JobCardShortClose.carry_forward_job_card_id.isnot(None))
    query = _apply_plant_scope_filter(query, JobCardShortClose.plant_id, plant_scope)
    lookup: dict[str, dict[str, Optional[str]]] = {}
    for row in query.all():
        if not row.carry_forward_job_card_id:
            continue
        lookup[str(row.carry_forward_job_card_id)] = {
            "source": str(row.job_card_id),
            "reason": row.reason_code,
        }
    return lookup


def _customer_name_from_snapshot(spec_snapshot: dict[str, Any]) -> Optional[str]:
    return (
        spec_snapshot.get("customer_name_snapshot")
        or spec_snapshot.get("customer_name")
    )


def _stage_activity_date(stage_row: JobCardStage) -> Optional[date]:
    for value in [stage_row.actual_end, stage_row.entered_at, stage_row.actual_start, stage_row.created_at]:
        if value:
            return value.date()
    return None


def _segment_activity_date(segment: JobCardStageSegment) -> Optional[date]:
    if segment.plan_date:
        return segment.plan_date
    for value in [segment.completed_at, segment.started_at, segment.created_at]:
        if value:
            return value.date()
    return None


def _build_execution_snapshot(
    *,
    db: Session,
    plant_scope: dict,
    start_date: date,
    end_date: date,
) -> dict[str, Any]:
    card_rows = (
        _apply_plant_scope_filter(
            db.query(JobCard, SalesOrder).outerjoin(SalesOrder, SalesOrder.id == JobCard.sales_order_id),
            JobCard.plant_id,
            plant_scope,
        )
        .order_by(JobCard.created_at.desc())
        .all()
    )

    open_segments = _apply_plant_scope_filter(
        db.query(JobCardStageSegment).filter(JobCardStageSegment.status.notin_(["COMPLETED", "CANCELLED"])),
        JobCardStageSegment.plant_id,
        plant_scope,
    ).all()
    open_segment_map: dict[tuple[uuid.UUID, str], list[JobCardStageSegment]] = defaultdict(list)
    for segment in open_segments:
        open_segment_map[(segment.job_card_id, str(segment.stage_type or "").upper())].append(segment)
    for bucket in open_segment_map.values():
        bucket.sort(
            key=lambda row: (
                row.plan_date or date.min,
                row.shift_code or "",
                int(row.sequence_no or 1),
                row.created_at or datetime.min,
            )
        )

    live_rows: list[dict[str, Any]] = []
    wip_by_stage: dict[str, int] = defaultdict(int)
    active_cards = 0
    blocked_jobs = 0
    overdue_jobs = 0
    priority_jobs = 0
    completed_cards = 0
    today = plant_today()

    for job_card, sales_order in card_rows:
        status = str(job_card.status or "").upper()
        if status == "COMPLETED":
            completed_cards += 1
        if status in {"COMPLETED", "CANCELLED"}:
            continue
        active_cards += 1
        stage = str(job_card.current_stage or "WINDER").upper()
        wip_by_stage[stage] += 1
        scoped_segments = open_segment_map.get((job_card.id, stage), [])
        active_segment = scoped_segments[0] if scoped_segments else None
        blocked_reason = None
        due_date = _job_due_date(job_card, sales_order)
        due_bucket = classify_due_risk(due_date, today)
        if due_bucket == DUE_RISK_OVERDUE:
            overdue_jobs += 1
        elif due_bucket == DUE_RISK_PRIORITY:
            priority_jobs += 1
        if blocked_reason:
            blocked_jobs += 1
        live_rows.append(
            {
                "job_card_id": str(job_card.id),
                "job_card_ref": getattr(job_card, "job_card_no", None) or _format_ref("JC", job_card.id),
                "sales_order_ref": _format_ref("SO", sales_order.id if sales_order else job_card.sales_order_id),
                "customer_name": _customer_name_from_snapshot(job_card.spec_snapshot or {}),
                "product_code": job_card.product_code or (job_card.spec_snapshot or {}).get("product_code"),
                "current_stage": stage,
                "current_machine_id": str(active_segment.machine_id) if active_segment and active_segment.machine_id else None,
                "current_plan_date": active_segment.plan_date.isoformat() if active_segment and active_segment.plan_date else None,
                "current_shift_code": active_segment.shift_code if active_segment else None,
                "open_segment_count": len(scoped_segments),
                "released_qty": float(job_card.released_qty or 0.0),
                "blocked_reason": blocked_reason,
                "due_date": due_date.isoformat() if due_date else None,
                "due_risk_bucket": due_bucket,
                "status": job_card.status,
            }
        )

    stage_rows = (
        _apply_plant_scope_filter(
            db.query(JobCardStage, JobCard).join(JobCard, JobCard.id == JobCardStage.job_card_id),
            JobCard.plant_id,
            plant_scope,
        )
        .filter(JobCardStage.stage_type.in_(["PACKING", "PROCESS"]))
        .all()
    )
    trends_buckets: dict[str, dict[str, float]] = defaultdict(lambda: {"production": 0.0, "scrap": 0.0})
    scrap_rows: list[dict[str, Any]] = []
    for stage_row, job_card in stage_rows:
        event_day = _stage_activity_date(stage_row)
        if not event_day or event_day < start_date or event_day > end_date:
            continue
        if stage_row.stage_type == "PACKING":
            bucket = trends_buckets[event_day.isoformat()]
            bucket["production"] += float(stage_row.output_qty or 0.0)
            bucket["scrap"] += float(stage_row.scrap_qty or 0.0)
        if stage_row.stage_type == "PROCESS":
            tubes = float(stage_row.output_qty or 0.0)
            scrap_qty = float(stage_row.scrap_qty or 0.0)
            scrap_rows.append(
                {
                    "date": event_day.isoformat(),
                    "job_id": str(job_card.id),
                    "tubes_produced_qty": tubes,
                    "tube_scrap_qty": scrap_qty,
                    "scrap_percent": round((scrap_qty / tubes * 100.0), 2) if tubes else 0.0,
                    "severity": ((stage_row.entry_snapshot or {}).get("severity")),
                }
            )

    segment_rows = (
        _apply_plant_scope_filter(db.query(JobCardStageSegment), JobCardStageSegment.plant_id, plant_scope)
        .filter(JobCardStageSegment.stage_type.in_(["WINDER", "OVEN", "PROCESS", "PACKING"]))
        .all()
    )
    oee_buckets: dict[tuple[str, str], dict[str, Any]] = defaultdict(
        lambda: {
            "machine_id": None,
            "stage_type": None,
            "runtime_hours": 0.0,
            "planned_hours": 0.0,
            "planned_qty": 0.0,
            "output_qty": 0.0,
            "scrap_qty": 0.0,
            "segments": 0,
        }
    )
    for segment in segment_rows:
        machine_id = str(segment.machine_id) if segment.machine_id else None
        stage_type = str(segment.stage_type or "").upper()
        if not machine_id or not stage_type:
            continue
        activity_day = _segment_activity_date(segment)
        if not activity_day or activity_day < start_date or activity_day > end_date:
            continue
        key = (machine_id, stage_type)
        bucket = oee_buckets[key]
        bucket["machine_id"] = machine_id
        bucket["stage_type"] = stage_type
        bucket["segments"] += 1
        bucket["planned_hours"] += 12.0 if segment.shift_code else 0.0
        bucket["planned_qty"] += float(segment.planned_qty or 0.0)
        bucket["output_qty"] += float(segment.output_qty or 0.0)
        bucket["scrap_qty"] += float(segment.scrap_qty or 0.0)
        if segment.started_at and segment.completed_at and segment.completed_at >= segment.started_at:
            bucket["runtime_hours"] += (segment.completed_at - segment.started_at).total_seconds() / 3600.0

    oee_rows: list[dict[str, Any]] = []
    for (_machine_id, _stage_type), bucket in sorted(oee_buckets.items()):
        planned_hours = float(bucket["planned_hours"] or 0.0)
        runtime_hours = float(bucket["runtime_hours"] or 0.0)
        planned_qty = float(bucket["planned_qty"] or 0.0)
        output_qty = float(bucket["output_qty"] or 0.0)
        scrap_qty = float(bucket["scrap_qty"] or 0.0)
        availability = (runtime_hours / planned_hours * 100.0) if planned_hours else 0.0
        quality = (output_qty / (output_qty + scrap_qty) * 100.0) if (output_qty + scrap_qty) else 0.0
        performance = (output_qty / planned_qty * 100.0) if planned_qty else 0.0
        oee_rows.append(
            {
                "machine_id": bucket["machine_id"],
                "stage_type": bucket["stage_type"],
                "segments": bucket["segments"],
                "runtime_hours": round(runtime_hours, 2),
                "planned_hours": round(planned_hours, 2),
                "planned_qty": round(planned_qty, 2),
                "output_qty": round(output_qty, 2),
                "scrap_qty": round(scrap_qty, 2),
                "availability_percent": round(availability, 2),
                "quality_percent": round(quality, 2),
                "performance_percent": round(performance, 2),
                "oee_percent": round(availability * quality * performance / 10_000.0, 2),
            }
        )

    return {
        "trends": [
            {
                "date": bucket_date,
                "production": round(values["production"], 2),
                "scrap": round(values["scrap"], 2),
            }
            for bucket_date, values in sorted(trends_buckets.items())
        ],
        "scrap": sorted(scrap_rows, key=lambda row: row["date"]),
        "live_wip": {
            "kpis": {
                "live_jobs": active_cards,
                "blocked_jobs": blocked_jobs,
                "completed_jobs": completed_cards,
                "overdue_jobs": overdue_jobs,
                "priority_jobs": priority_jobs,
            },
            "wip_by_stage": [{"stage": stage, "jobs": count} for stage, count in sorted(wip_by_stage.items())],
            "rows": live_rows,
        },
        "oee": oee_rows,
    }


def _stage_sort_key(stage_type: str) -> int:
    try:
        return STAGE_SEQUENCE.index(stage_type)
    except ValueError:
        return 99


def _plant_today() -> date:
    return datetime.now(PLANT_TIMEZONE).date()


def _is_stale_slot(segment: JobCardStageSegment, today: Optional[date] = None) -> bool:
    return segment.plan_date is not None and segment.plan_date < (today or _plant_today())


# Planning rule (client 2026-10-26): a card's next floor stage opens for planning only once the stage
# before it has a planner slot (machine, date and shift) or has already started on the floor.
PLAN_GATED_STAGES: dict[str, tuple[str, ...]] = {"OVEN": ("WINDER",), "PROCESS": ("OVEN", "WINDER")}
PLAN_STAGE_LABEL = {"SLITTING": "Slitting", "WINDER": "Winding", "OVEN": "Oven", "PROCESS": "Process"}


def _planning_locks(db: Session, job_card_ids: list[uuid.UUID], stage: str) -> dict[uuid.UUID, str]:
    """{job_card_id: previous stage} for cards whose previous floor stage is not planned or started yet."""
    gates = PLAN_GATED_STAGES.get(stage)
    ids = list({value for value in job_card_ids if value is not None})
    if not gates or not ids:
        return {}
    stage_rows = db.query(JobCardStage.job_card_id, JobCardStage.stage_type, JobCardStage.status).filter(
        JobCardStage.job_card_id.in_(ids), JobCardStage.stage_type.in_(list(gates))
    ).all()
    planned = {
        (row[0], row[1])
        for row in db.query(JobCardStageSegment.job_card_id, JobCardStageSegment.stage_type).filter(
            JobCardStageSegment.job_card_id.in_(ids),
            JobCardStageSegment.stage_type.in_(list(gates)),
            JobCardStageSegment.status.in_(["ASSIGNED", "RUNNING", "COMPLETED"]),
            JobCardStageSegment.machine_id.isnot(None),
            JobCardStageSegment.plan_date.isnot(None),
            JobCardStageSegment.shift_code.isnot(None),
        ).all()
    }
    present: dict[uuid.UUID, dict[str, str]] = defaultdict(dict)
    for job_card_id, stage_type, status in stage_rows:
        present[job_card_id][stage_type] = str(status or "")
    locks: dict[uuid.UUID, str] = {}
    for job_card_id in ids:
        previous = next((name for name in gates if name in present.get(job_card_id, {})), None)
        if previous is None:
            continue
        started = present[job_card_id][previous] in {"RUNNING", "COMPLETED"}
        if not started and (job_card_id, previous) not in planned:
            locks[job_card_id] = previous
    return locks


def _planning_lock_message(job_card: JobCard, stage: str, previous: str) -> str:
    return (
        f"Plan {PLAN_STAGE_LABEL.get(previous, previous.title())} for {job_card.job_card_no or 'this card'} first: "
        f"{PLAN_STAGE_LABEL.get(stage, stage.title())} planning opens once {PLAN_STAGE_LABEL.get(previous, previous.title())} has a slot."
    )


def _require_planning_open(db: Session, job_card: JobCard, stage: str) -> None:
    previous = _planning_locks(db, [job_card.id], stage).get(job_card.id)
    if previous:
        raise HTTPException(status_code=409, detail=_planning_lock_message(job_card, stage, previous))


def _apply_queue_locks(db: Session, stage: str, items: list[QueueJobCardItem]) -> None:
    locks = _planning_locks(db, [item.job_card_id for item in items if not item.machine_id], stage)
    for item in items:
        previous = locks.get(item.job_card_id)
        if previous and not item.machine_id:
            item.planning_locked = True
            item.waiting_for_stage = previous
            item.planning_locked_reason = f"Waiting for the {PLAN_STAGE_LABEL.get(previous, previous.title()).lower()} plan"


def _qc_flagged_runs(db: Session, job_card_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    from ..entry_models import StageEntry

    ids = [value for value in job_card_ids if value is not None]
    if not ids:
        return {}
    rows = (
        db.query(StageEntry.job_card_id, func.count(StageEntry.id))
        .filter(StageEntry.job_card_id.in_(ids), StageEntry.status == "SUBMITTED", StageEntry.evaluation["verdict"].astext == "FAIL")
        .group_by(StageEntry.job_card_id)
        .all()
    )
    return {row[0]: int(row[1]) for row in rows}


def _plan_status(db: Session, job_card: JobCard, open_segments: list[JobCardStageSegment]) -> dict[str, Any]:
    """Where the plan stands for the card's current stage, in plain words. Information only: never a block."""
    stage = str(job_card.current_stage or "")
    if str(job_card.status or "").upper() in {"COMPLETED", "CANCELLED"} or stage == "DONE":
        return {"plan_status": "DONE", "plan_status_label": "Finished", "plan_slots": 0, "next_slot": None}
    planned = sorted(
        (row for row in open_segments if row.machine_id and row.plan_date and row.shift_code),
        key=lambda row: (row.plan_date, row.shift_code or "", row.sequence_no or 0),
    )
    when = lambda row: f"{row.plan_date:%d %b} · {_shift_label(row.shift_code)}"
    nxt = {"plan_date": planned[0].plan_date.isoformat(), "shift_code": planned[0].shift_code, "machine_id": str(planned[0].machine_id)} if planned else None
    label = PLAN_STAGE_LABEL.get(stage, stage.title())
    if getattr(job_card, "missed_slot_open", False) and not planned:
        return {"plan_status": "MISSED", "plan_status_label": f"{label}: slot passed with nothing logged, back in the queue", "plan_slots": 0, "next_slot": None}
    if not planned:
        waiting = _planning_locks(db, [job_card.id], stage).get(job_card.id) if stage in PLAN_GATED_STAGES else None
        if waiting:
            return {"plan_status": "WAITING", "plan_status_label": f"{label}: waiting for the {PLAN_STAGE_LABEL.get(waiting, waiting.title()).lower()} plan", "plan_slots": 0, "next_slot": None}
        if stage in {"PACKING", "QC", "DISPATCH"}:
            return {"plan_status": "NO_PLAN_NEEDED", "plan_status_label": f"{label}: follows Process", "plan_slots": 0, "next_slot": None}
        return {"plan_status": "NOT_PLANNED", "plan_status_label": f"{label}: not planned yet", "plan_slots": 0, "next_slot": None}
    today = _plant_today()
    if any(row.status == "RUNNING" for row in planned):
        return {"plan_status": "RUNNING", "plan_status_label": f"{label}: running · planned {when(planned[0])}", "plan_slots": len(planned), "next_slot": nxt}
    if len(planned) > 1:
        return {"plan_status": "SPLIT", "plan_status_label": f"{label}: plan in {len(planned)} parts · next {when(planned[0])}", "plan_slots": len(planned), "next_slot": nxt}
    if planned[0].plan_date < today:
        return {"plan_status": "PAST", "plan_status_label": f"{label}: slot {when(planned[0])} passed", "plan_slots": 1, "next_slot": nxt}
    return {"plan_status": "PLANNED", "plan_status_label": f"{label}: planned {when(planned[0])}", "plan_slots": 1, "next_slot": nxt}


_CUSTOMER_CODE_CACHE: dict[str, tuple[float, dict[str, str]]] = {}


def _customer_codes(token: str, plant_id: Optional[str]) -> dict[str, str]:
    """customer_id → customer code from Masters (cached 5 min per plant), for planner search and chips."""
    import time as _clock

    key = str(plant_id or "")
    cached = _CUSTOMER_CODE_CACHE.get(key)
    if cached and _clock.monotonic() - cached[0] < 300:
        return cached[1]
    codes: dict[str, str] = {}
    try:
        headers = {"Authorization": f"Bearer {token}"}
        if plant_id:
            headers["X-Plant-ID"] = str(plant_id)
        with httpx.Client(timeout=5.0) as client:
            response = client.get(f"{settings.MASTERDATA_SERVICE_URL}/master/customers/", params={"include_inactive": True}, headers=headers)
        if response.status_code == 200:
            for row in response.json() or []:
                if isinstance(row, dict) and row.get("id") and row.get("customer_code"):
                    codes[str(row["id"])] = str(row["customer_code"])
    except Exception:  # pragma: no cover - codes are a convenience; the planner works without them
        logger.warning("customer codes for the planner could not be loaded", exc_info=True)
    _CUSTOMER_CODE_CACHE[key] = (_clock.monotonic(), codes)
    return codes


def _apply_customer_codes(items: list[QueueJobCardItem], token: str, plant_id: Optional[str]) -> None:
    codes = _customer_codes(token, plant_id) if items else {}
    for item in items:
        if item.customer_id and not item.customer_code:
            item.customer_code = codes.get(str(item.customer_id))


def _query_stage_queue_rows(
    *,
    db: Session,
    stage: str,
    plan_date: Optional[date],
    include_unscheduled: bool,
    plant_scope: dict,
):
    query = (
        db.query(JobCardStageSegment, JobCard, JobCardStage, SalesOrder)
        .join(JobCard, JobCard.id == JobCardStageSegment.job_card_id)
        .join(
            JobCardStage,
            and_(
                JobCardStage.job_card_id == JobCard.id,
                JobCardStage.stage_type == JobCardStageSegment.stage_type,
            ),
        )
        .outerjoin(SalesOrder, SalesOrder.id == JobCard.sales_order_id)
        .filter(
            JobCardStageSegment.stage_type == stage,
            JobCardStageSegment.status.notin_(["COMPLETED", "CANCELLED"]),
        )
    )
    query = _apply_plant_scope_filter(query, JobCardStageSegment.plant_id, plant_scope)
    if plan_date:
        if include_unscheduled:
            query = query.filter(
                or_(
                    JobCardStageSegment.plan_date == plan_date,
                    JobCardStageSegment.plan_date.is_(None),
                    and_(
                        JobCardStageSegment.machine_id.is_(None),
                        JobCardStageSegment.shift_code.is_(None),
                    ),
                    # Stale slots (before today) never match a live board date;
                    # without this they vanish from both queue and canvas.
                    JobCardStageSegment.plan_date < _plant_today(),
                )
            )
        else:
            query = query.filter(JobCardStageSegment.plan_date == plan_date)
    elif not include_unscheduled:
        query = query.filter(JobCardStageSegment.plan_date.isnot(None))
    return query.order_by(
        JobCardStageSegment.machine_id.asc().nullsfirst(),
        JobCardStageSegment.plan_date.asc().nullsfirst(),
        JobCardStageSegment.shift_code.asc().nullsfirst(),
        JobCardStageSegment.sequence_no.asc(),
        JobCard.created_at.asc(),
    ).all()


def _planner_job_math(
    *,
    job_card: JobCard,
    planned_qty: float,
    spec_snapshot: dict[str, Any],
) -> dict[str, Any]:
    pcs_per_bamboo = _pcs_per_bamboo_from_snapshot(spec_snapshot)
    qty = max(float(planned_qty or 0.0), 0.0)
    material_snapshot = job_card.material_plan_snapshot or {}

    target_bamboo_count = None
    if pcs_per_bamboo and pcs_per_bamboo > 0:
        target_bamboo_count = int(math.ceil(qty / pcs_per_bamboo))
    elif material_snapshot.get("target_bamboo_count") is not None:
        try:
            target_bamboo_count = int(math.ceil(float(material_snapshot.get("target_bamboo_count"))))
        except (TypeError, ValueError):
            target_bamboo_count = None

    tube_weight_g = (
        _snapshot_float(spec_snapshot.get("target_tube_weight"))
        or _snapshot_midpoint(spec_snapshot.get("weight_min_g"), spec_snapshot.get("weight_max_g"))
    )
    planned_weight_kg = round((tube_weight_g * qty) / 1000.0, 3) if tube_weight_g is not None else None
    bamboo_weight_kg = (
        round((tube_weight_g * pcs_per_bamboo) / 1000.0, 3)
        if tube_weight_g is not None and pcs_per_bamboo
        else None
    )

    return {
        "pcs_per_bamboo": pcs_per_bamboo,
        "target_bamboo_count": target_bamboo_count,
        "tube_weight_g": tube_weight_g,
        "planned_weight_kg": planned_weight_kg,
        "bamboo_weight_kg": bamboo_weight_kg,
        "product_size_label": _size_label(spec_snapshot),
    }


def _queue_item_from_stage_row(
    queue_entry: JobCardStageSegment,
    job_card: JobCard,
    stage_row: JobCardStage,
    sales_order: Optional[SalesOrder],
    remaining_segments: int = 1,
    carry_forward_lookup: Optional[dict[str, dict[str, Optional[str]]]] = None,
) -> QueueJobCardItem:
    spec_snapshot = job_card.spec_snapshot or {}
    carry_forward_entry = (carry_forward_lookup or {}).get(str(job_card.id))
    segment_qty = float(queue_entry.planned_qty or job_card.planned_qty or 0.0)
    math_context = _planner_job_math(
        job_card=job_card,
        planned_qty=segment_qty,
        spec_snapshot=spec_snapshot,
    )
    winding_m = _winder_metres_or_none(segment_qty, spec_snapshot) if stage_row.stage_type == "WINDER" else None
    length_missing = stage_row.stage_type == "WINDER" and winding_m is None and segment_qty > 0
    required_capacity = (
        winding_m
        if stage_row.stage_type == "WINDER"
        else float(queue_entry.required_capacity or 0.0) if queue_entry.required_capacity is not None else None
    )
    return QueueJobCardItem(
        job_card_no=getattr(job_card, "job_card_no", None),
        sales_order_no=spec_snapshot.get("sales_order_order_no"),
        po_number=spec_snapshot.get("sales_order_po_number"),
        is_emergency=bool(getattr(job_card, "is_emergency", False)),
        provisional=bool((getattr(job_card, "spec_snapshot", None) or {}).get("provisional")),
        missed_slot_open=bool(getattr(job_card, "missed_slot_open", False)),
        missed_slot_count=int(getattr(job_card, "missed_slot_count", 0) or 0),
        split_kind=getattr(job_card, "split_kind", None),
        queue_id=queue_entry.id,
        segment_id=queue_entry.id,
        job_card_id=job_card.id,
        sales_order_id=job_card.sales_order_id,
        sales_order_line_id=job_card.sales_order_line_id,
        release_lot_id=job_card.release_lot_id,
        job_card_ref=getattr(job_card, "job_card_no", None) or _format_ref("JC", job_card.id),
        stage_id=stage_row.id,
        stage_type=stage_row.stage_type,
        status=stage_row.status,
        segment_status=queue_entry.status,
        segment_no=int(queue_entry.segment_no or 1),
        split_source=str(queue_entry.split_source or "NONE"),
        split_parent_segment_id=queue_entry.split_parent_segment_id,
        sequence_no=queue_entry.sequence_no,
        slot_order=queue_entry.sequence_no,
        machine_id=str(queue_entry.machine_id) if queue_entry.machine_id else None,
        plan_date=queue_entry.plan_date,
        shift_code=queue_entry.shift_code,
        required_capacity=required_capacity,
        segment_planned_qty=segment_qty,
        remaining_segments=max(int(remaining_segments or 1), 1),
        planned_qty=segment_qty,
        priority=spec_snapshot.get("priority"),
        current_stage=job_card.current_stage,
        product_code=job_card.product_code or spec_snapshot.get("product_code"),
        product_size_label=math_context["product_size_label"],
        parchment_color=getattr(job_card, "parchment_color", None) or spec_snapshot.get("sales_order_line_parchment_color") or spec_snapshot.get("parchment_color"),
        released_qty=float(job_card.released_qty or 0.0),
        assigned_winder_machine_id=str(job_card.assigned_winder_machine_id) if job_card.assigned_winder_machine_id else None,
        customer_id=spec_snapshot.get("customer_id"),
        customer_name=_customer_name_from_snapshot(spec_snapshot),
        tube_size_id=spec_snapshot.get("tube_size_id"),
        spec_id=spec_snapshot.get("spec_id"),
        spec_reference=spec_snapshot.get("spec_reference"),
        spec_version=spec_snapshot.get("version"),
        required_cs=spec_snapshot.get("required_cs"),
        target_tube_weight=spec_snapshot.get("target_tube_weight"),
        tube_weight_g=math_context["tube_weight_g"],
        planned_weight_kg=math_context["planned_weight_kg"],
        bamboo_weight_kg=math_context["bamboo_weight_kg"],
        pcs_per_bamboo=math_context["pcs_per_bamboo"],
        target_bamboo_count=math_context["target_bamboo_count"],
        selected_bamboo_length_mm=_snapshot_float(spec_snapshot.get("selected_bamboo_length_mm")),
        usable_length_mm=_snapshot_float(spec_snapshot.get("usable_length_mm")),
        due_date=_snapshot_due_date(spec_snapshot, sales_order),
        planned_start=stage_row.planned_start,
        planned_end=stage_row.planned_end,
        created_at=job_card.created_at,
        is_carry_forward=carry_forward_entry is not None,
        carry_forward_source_job_card_id=(
            _nullable_uuid(carry_forward_entry.get("source")) if carry_forward_entry else None
        ),
        carry_forward_reason_code=(carry_forward_entry.get("reason") if carry_forward_entry else None),
        stale_slot=_is_stale_slot(queue_entry),
        stale_plan_date=queue_entry.plan_date if _is_stale_slot(queue_entry) else None,
        winding_m=winding_m,
        length_missing=length_missing,
    )


def _lane_constraints_from_machine(machine: Optional[dict[str, Any]]) -> PlanningBoardMachineConstraint:
    if not machine:
        return PlanningBoardMachineConstraint()
    return PlanningBoardMachineConstraint(
        id_min_mm=_snapshot_float(machine.get("id_min_mm")),
        id_max_mm=_snapshot_float(machine.get("id_max_mm")),
        od_min_mm=_snapshot_float(machine.get("od_min_mm")),
        od_max_mm=_snapshot_float(machine.get("od_max_mm")),
        length_min_mm=_snapshot_float(machine.get("length_min_mm")),
        length_max_mm=_snapshot_float(machine.get("length_max_mm")),
        supported_mandrel_ids=[str(value) for value in (machine.get("supported_mandrel_ids") or [])],
        supported_mandrels=list(machine.get("supported_mandrels") or []),
    )


def _lane_load(stage: str, capacity_unit: str, jobs: list[QueueJobCardItem], spec_lookup: dict[str, dict[str, Any]]) -> float:
    total = 0.0
    for job in jobs:
        if getattr(job, "length_missing", False):
            continue  # metres unknown: counted in length_missing_cards, never as 0 m or as pcs
        if job.required_capacity is not None:
            total += float(job.required_capacity or 0.0)
            continue
        spec_snapshot = spec_lookup.get(str(job.job_card_id), {})
        total += _planned_load_for_capacity(
            stage=stage,
            capacity_unit=capacity_unit,
            planned_qty=float(job.planned_qty or 0.0),
            spec_snapshot=spec_snapshot,
        )
    return round(total, 2)


def _lane_counts(jobs: list[QueueJobCardItem]) -> dict[str, Any]:
    """Pieces, cards and cards without a tube length on one lane (shown beside the metres)."""
    missing = [job for job in jobs if getattr(job, "length_missing", False)]
    return {
        "planned_pcs": round(sum(float(job.planned_qty or 0.0) for job in jobs), 2),
        "cards": len(jobs),
        "length_missing_cards": len(missing),
        "length_missing_pcs": round(sum(float(job.planned_qty or 0.0) for job in missing), 2),
    }


def _suggest_lane_for_job(
    *,
    stage: str,
    job: QueueJobCardItem,
    lanes: list[PlanningBoardLane],
    machine_map: dict[str, dict[str, Any]],
    spec_snapshot: dict[str, Any],
    plant_id: str,
) -> Optional[PlanningSuggestion]:
    required_capacity = float(
        job.required_capacity
        if job.required_capacity is not None
        else 0.0 if getattr(job, "length_missing", False)
        else _required_capacity_for_job(
            stage=stage,
            planned_qty=float(job.planned_qty or 0.0),
            spec_snapshot=spec_snapshot,
        )
    )
    candidates: list[PlanningBoardLane] = []
    flagged: list[PlanningBoardLane] = []
    for lane in lanes:
        if lane.lane_id.endswith("UNSCHEDULED"):
            continue
        if stage in STAGE_TO_MACHINE_DEPARTMENT:
            if not lane.machine_id:
                continue
            machine = machine_map.get(lane.machine_id)
            if not machine:
                continue
            try:
                if stage == "PACKING":
                    _validate_machine_presence_for_packing(machine, plant_id)
                elif _validate_machine_compatibility(machine=machine, stage=stage, spec_snapshot=spec_snapshot, plant_id=plant_id):
                    flagged.append(lane)  # suggest a machine the spec fits first; a flagged one only if none fits
                    continue
            except HTTPException:
                continue
        candidates.append(lane)
    candidates = candidates or flagged
    if not candidates:
        return None

    def _score(lane: PlanningBoardLane) -> tuple[float, float]:
        capacity = float(lane.capacity_value or 0.0)
        projected = float(lane.current_load or 0.0) + required_capacity
        utilization = projected / capacity if capacity > 0 else projected
        overage = max(projected - capacity, 0.0) if capacity > 0 else projected
        return (overage, utilization)

    lane = min(candidates, key=_score)
    return PlanningSuggestion(
        stage=stage,
        job_card_id=job.job_card_id,
        lane_id=lane.lane_id,
        machine_id=lane.machine_id,
        plan_date=lane.plan_date,
        shift_code=lane.shift_code,
        sequence_no=len(lane.jobs) + 1,
        required_capacity=required_capacity,
        reason="Lowest projected capacity pressure for this route stage.",
    )


def _build_stage_board_view(
    *,
    db: Session,
    stage: str,
    plan_date: Optional[date],
    include_unscheduled: bool,
    plant_scope: dict,
    token: str,
    plant_id: str,
    carry_forward_lookup: Optional[dict[str, dict[str, Optional[str]]]] = None,
) -> tuple[PlanningBoardStageView, list[PlanningSuggestion]]:
    rows = _query_stage_queue_rows(
        db=db,
        stage=stage,
        plan_date=plan_date,
        include_unscheduled=include_unscheduled,
        plant_scope=plant_scope,
    )
    plant_uuid = _to_uuid(plant_id)
    closed_dates = _fetch_plant_closed_dates(token, plant_id, plan_date or plant_today())
    machine_rows = _fetch_stage_machines(stage, token, plant_id) if stage in STAGE_TO_MACHINE_DEPARTMENT else []
    machine_map = {str(row.get("id")): row for row in machine_rows}
    spec_lookup: dict[str, dict[str, Any]] = {}
    bucket_map: dict[str, list[QueueJobCardItem]] = {f"{stage}:UNSCHEDULED": []}

    for queue_entry, job_card, stage_row, sales_order in rows:
        spec_lookup[str(job_card.id)] = job_card.spec_snapshot or {}
        remaining_segments = len(_open_stage_segments(db, job_card.id, stage_row.stage_type))
        item = _queue_item_from_stage_row(
            queue_entry,
            job_card,
            stage_row,
            sales_order,
            remaining_segments,
            carry_forward_lookup=carry_forward_lookup,
        )
        if item.stale_slot and queue_entry.plan_date != plan_date:
            lane_key = f"{stage}:UNSCHEDULED"
        elif queue_entry.machine_id:
            lane_key = f"{stage}:{str(queue_entry.machine_id)}:{queue_entry.shift_code or 'SHIFT_A'}"
        elif stage in {"QC", "DISPATCH"} and queue_entry.shift_code:
            lane_key = f"{stage}:SHIFT:{queue_entry.shift_code}"
        else:
            lane_key = f"{stage}:UNSCHEDULED"
        bucket_map.setdefault(lane_key, []).append(item)
    board_items = [item for jobs in bucket_map.values() for item in jobs]
    _apply_queue_locks(db, stage, bucket_map.get(f"{stage}:UNSCHEDULED", []))
    _apply_customer_codes(board_items, token, plant_id)

    lanes: list[PlanningBoardLane] = []
    summary_unit = STAGE_DEFAULT_CAPACITY_UNITS.get(stage, "TUBES_PER_DAY")
    if include_unscheduled:
        unscheduled_jobs = bucket_map.get(f"{stage}:UNSCHEDULED", [])
        lanes.append(
            PlanningBoardLane(
                lane_id=f"{stage}:UNSCHEDULED",
                stage=stage,
                plan_date=plan_date,
                shift_code=None,
                shift_label=None,
                machine_id=None,
                machine_code=None,
                machine_name="Unscheduled",
                machine_department=stage,
                capacity_value=None,
                capacity_unit=summary_unit,
                current_load=_lane_load(stage, summary_unit, unscheduled_jobs, spec_lookup), **_lane_counts(unscheduled_jobs),
                warning="Suggestion pool",
                constraints=PlanningBoardMachineConstraint(),
                jobs=unscheduled_jobs,
            )
        )

    if stage in STAGE_TO_MACHINE_DEPARTMENT:
        for machine in sorted(machine_rows, key=lambda row: (str(row.get("code") or ""), str(row.get("name") or ""))):
            machine_id = str(machine.get("id"))
            capacity_value, capacity_unit = _oven_bamboo_capacity_profile(stage, machine)
            if not capacity_value:
                capacity_value, capacity_unit = _resolve_capacity_profile(
                    db=db,
                    plant_id=plant_uuid,
                    stage=stage,
                    machine_id=_to_uuid(machine_id, field="machine_id"),
                    machine_capacity=_snapshot_float(machine.get("capacity_value")),
                    on_day=plan_date,
                )
            resolved_unit = capacity_unit
            for shift_code in _shift_codes():
                lane_id = f"{stage}:{machine_id}:{shift_code}"
                machine_jobs = bucket_map.get(lane_id, [])
                shift_capacity = _shift_capacity_value(capacity_value, shift_code)
                lane_unit = resolved_unit or summary_unit
                lanes.append(
                    PlanningBoardLane(
                        lane_id=lane_id,
                        stage=stage,
                        plan_date=plan_date,
                        shift_code=shift_code,
                        shift_label=_shift_label(shift_code),
                        machine_id=machine_id,
                        machine_code=str(machine.get("code") or ""),
                        machine_name=str(machine.get("name") or machine.get("code") or "Machine"),
                        machine_department=str(machine.get("department") or ""),
                        capacity_value=shift_capacity,
                        capacity_unit=lane_unit if shift_capacity else resolved_unit,
                        batch_bamboo_capacity=_snapshot_float(machine.get("batch_bamboo_capacity")),
                        cycle_time_hours=_snapshot_float(machine.get("cycle_time_hours")),
                        current_load=_lane_load(stage, lane_unit, machine_jobs, spec_lookup), **_lane_counts(machine_jobs),
                        warning=_capacity_warning_message(
                            db=db,
                            plant_id=plant_uuid,
                            stage=stage,
                            machine_id=_to_uuid(machine_id, field="machine_id"),
                            machine_capacity=_snapshot_float(machine.get("capacity_value")),
                            plan_date=plan_date,
                            shift_code=shift_code,
                            closed_dates=closed_dates,
                            resolved_capacity=shift_capacity,
                            resolved_unit=resolved_unit,
                            use_resolved=True,
                            machine=machine,
                        ),
                        constraints=_lane_constraints_from_machine(machine),
                        jobs=machine_jobs,
                    )
                )
    else:
        for shift_code in _shift_codes():
            lane_id = f"{stage}:SHIFT:{shift_code}"
            shift_jobs = bucket_map.get(lane_id, [])
            lanes.append(
                PlanningBoardLane(
                    lane_id=lane_id,
                    stage=stage,
                    plan_date=plan_date,
                    shift_code=shift_code,
                    shift_label=_shift_label(shift_code),
                    machine_id=None,
                    machine_code=None,
                    machine_name=f"{stage.title()} { _shift_label(shift_code) }",
                    machine_department=stage,
                    capacity_value=_shift_capacity_value(VIRTUAL_STAGE_CAPACITY.get(stage), shift_code),
                    capacity_unit=summary_unit,
                    current_load=_lane_load(stage, summary_unit, shift_jobs, spec_lookup), **_lane_counts(shift_jobs),
                    warning=None,
                    constraints=PlanningBoardMachineConstraint(),
                    jobs=shift_jobs,
                )
            )

    suggestions: list[PlanningSuggestion] = []
    if include_unscheduled:
        for unscheduled_job in bucket_map.get(f"{stage}:UNSCHEDULED", []):
            spec_snapshot = spec_lookup.get(str(unscheduled_job.job_card_id), {})
            suggestion = _suggest_lane_for_job(
                stage=stage,
                job=unscheduled_job,
                lanes=lanes,
                machine_map=machine_map,
                spec_snapshot=spec_snapshot,
                plant_id=plant_id,
            )
            if suggestion:
                suggestions.append(suggestion)

    all_jobs = [job for lane in lanes for job in lane.jobs]
    return (
        PlanningBoardStageView(
            stage=stage,
            summary=PlanningBoardStageSummary(
                jobs=len(all_jobs),
                planned_qty=round(sum(float(job.planned_qty or 0.0) for job in all_jobs), 2),
                capacity_load=round(sum(float(lane.current_load or 0.0) for lane in lanes), 2),
                capacity_unit=summary_unit,
            ),
            lanes=lanes,
        ),
        suggestions,
    )


@router.post("/sales-orders", response_model=SalesOrderResponse)
def create_sales_order(
    payload: SalesOrderCreate,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin", "PlantManager", "Planner"])),
):
    token = current_user.get("token", "")
    _fetch_spec(payload.spec_id, token, plant_id)

    sales_order = SalesOrder(
        plant_id=_to_uuid(plant_id),
        customer_id=payload.customer_id,
        spec_id=payload.spec_id,
        order_qty=payload.order_qty,
        due_date=payload.due_date,
        priority=payload.priority,
        status="OPEN",
    )
    db.add(sales_order)
    db.commit()
    db.refresh(sales_order)
    return sales_order


@router.post("/job-cards", response_model=JobCardResponse)
def create_job_card(
    payload: JobCardCreate,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin", "PlantManager", "Planner"])),
):
    plant_uuid = _to_uuid(plant_id)
    token = current_user.get("token", "")
    live_order = _fetch_sales_order(payload.sales_order_id, token, plant_id)
    order_status = _normalize_sales_status(live_order.get("status"))
    if order_status not in {"partially_released", "released", "partially_dispatched"}:
        raise HTTPException(status_code=400, detail="Sales order must be released before planning job cards")

    lines = live_order.get("lines") or []
    selected_line = next((line for line in lines if str(line.get("id")) == str(payload.sales_order_line_id)), None)
    if selected_line is None:
        raise HTTPException(status_code=400, detail="sales_order_line_id does not belong to sales_order_id")
    if not bool(selected_line.get("is_released")):
        raise HTTPException(status_code=400, detail="sales order line must be released before planning job cards")
    release_lots = list(selected_line.get("release_lots") or [])
    selected_release_lot = next((row for row in release_lots if not row.get("job_card_id")), release_lots[-1] if release_lots else None)
    if not selected_release_lot:
        raise HTTPException(status_code=400, detail="No release lot is available for this sales-order line")

    remaining_qty = _line_remaining_qty(selected_line)
    if payload.planned_qty > remaining_qty + 1e-9:
        raise HTTPException(
            status_code=400,
            detail=f"Planned qty exceeds remaining sales quantity ({remaining_qty:.2f})",
        )

    priority = str(payload.priority or live_order.get("priority") or "NORMAL").upper()
    job_card, _queue_created = _create_or_sync_job_card_for_line(
        db=db,
        plant_uuid=plant_uuid,
        live_order=live_order,
        line=selected_line,
        release_lot_id=_to_uuid(str(selected_release_lot.get("id")), field="release_lot_id"),
        winder_machine_id=_to_uuid(str(selected_release_lot.get("winder_machine_id")), field="winder_machine_id"),
        planned_qty=payload.planned_qty,
        priority=priority,
        product_code=selected_line.get("product_code"),
        token=token,
        plant_id=plant_id,
        current_user=current_user,
    )
    db.commit()
    db.refresh(job_card)
    return _serialize_job_card_response(job_card)


def _release_machine_summary(machine: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": machine.get("id"),
        "code": machine.get("code"),
        "name": machine.get("name"),
        "status": machine.get("status"),
        "capacity_value": machine.get("capacity_value"),
        "capacity_unit": machine.get("capacity_unit") or machine.get("capacity_type"),
        "id_min_mm": machine.get("id_min_mm"),
        "id_max_mm": machine.get("id_max_mm"),
        "od_min_mm": machine.get("od_min_mm"),
        "od_max_mm": machine.get("od_max_mm"),
        "length_min_mm": machine.get("length_min_mm"),
        "length_max_mm": machine.get("length_max_mm"),
    }


@router.post(
    "/sales-orders/{sales_order_id}/release-preflight",
    response_model=ReleasePreflightResponse,
)
def preflight_sales_order_release(
    sales_order_id: uuid.UUID,
    payload: ReleasePreflightPayload,
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin", "Sales", "PlantManager", "Planner"])),
):
    token = current_user.get("token", "")
    live_order = _fetch_sales_order(sales_order_id, token, plant_id)
    order_status = _normalize_sales_status(live_order.get("status"))
    if order_status not in {"approved", "partially_released", "released", "partially_dispatched"}:
        raise HTTPException(status_code=400, detail="Sales order must be approved before release")

    line_map = {str(line.get("id")): line for line in (live_order.get("lines") or [])}
    plant_winders = _fetch_stage_machines("WINDER", token, plant_id)
    results: list[ReleasePreflightLineResult] = []

    for requested_row in payload.release_rows:
        line = line_map.get(str(requested_row.sales_order_line_id))
        if line is None:
            raise HTTPException(status_code=400, detail="sales_order_line_id does not belong to sales_order_id")

        line_label = f"Line {line.get('line_no') or '-'}"
        release_lot = None
        if requested_row.release_lot_id:
            release_lot = next(
                (
                    lot
                    for lot in (line.get("release_lots") or [])
                    if str(lot.get("release_lot_id") or lot.get("id")) == str(requested_row.release_lot_id)
                ),
                None,
            )
            if release_lot is None:
                raise HTTPException(status_code=400, detail=f"{line_label}: pending release lot was not found")
            if release_lot.get("job_card_id"):
                raise HTTPException(status_code=409, detail=f"{line_label}: release lot is already linked to planning")
            persisted_qty = float(release_lot.get("release_qty") or 0.0)
            if abs(persisted_qty - float(requested_row.release_qty)) > 0.0001:
                raise HTTPException(status_code=409, detail=f"{line_label}: pending release quantity cannot be changed")
        else:
            available_qty = float(line.get("release_remaining_qty") or 0.0)
            if float(requested_row.release_qty) > available_qty + 0.0001:
                raise HTTPException(
                    status_code=400,
                    detail=f"{line_label}: release quantity exceeds available balance ({available_qty:.2f})",
                )

        approved_spec_id = line.get("approved_spec_id")
        if not approved_spec_id:
            raise HTTPException(status_code=400, detail=f"{line_label}: approved specification is missing")
        spec = _fetch_spec(_to_uuid(str(approved_spec_id), field="approved_spec_id"), token, plant_id)
        spec_snapshot = _build_spec_snapshot(spec, str(live_order.get("priority") or "NORMAL").upper())

        authorized_winders: list[dict[str, Any]] = []
        compatible_winders: list[dict[str, Any]] = []
        identity_error_by_id: dict[str, str] = {}
        incompatibility_by_id: dict[str, str] = {}
        for machine in plant_winders:
            machine_id = str(machine.get("id") or "")
            try:
                _validate_winder_queue_identity(machine, plant_id)
            except HTTPException as exc:
                identity_error_by_id[machine_id] = str(exc.detail)
                continue
            summary = _release_machine_summary(machine)
            authorized_winders.append(summary)
            warning = _compatibility_warning_for_machine(machine, spec_snapshot, plant_id)
            if warning:
                incompatibility_by_id[machine_id] = warning
            else:
                compatible_winders.append(summary)

        selected_machine_id = str(requested_row.winder_machine_id or "")
        selected_is_authorized = bool(selected_machine_id) and any(
            str(machine.get("id")) == selected_machine_id for machine in authorized_winders
        )
        selected_is_compatible = bool(selected_machine_id) and any(
            str(machine.get("id")) == selected_machine_id for machine in compatible_winders
        )
        blocker = None
        compatibility_warning = None
        if not authorized_winders:
            blocker = f"{line_label}: no authorized same-plant winder queue is available"
        elif selected_machine_id and not selected_is_authorized:
            blocker = f"{line_label}: {identity_error_by_id.get(selected_machine_id, 'selected machine is not an authorized same-plant winder queue')}"
        elif not selected_machine_id:
            blocker = f"{line_label}: select a winder queue"
        elif selected_machine_id and not selected_is_compatible:
            compatibility_warning = incompatibility_by_id.get(
                selected_machine_id,
                "Selected winder is outside the specification geometry range; queued anyway",
            )
        if not blocker and spec.get("seasonal_model"):
            # Never let Sales commit a lot that production would refuse (e.g. recipe still pending).
            not_ready = _seasonal_release_blockers(str(approved_spec_id), token, plant_id)
            if not_ready:
                blocker = f"{line_label}: specification not ready for production — " + "; ".join(not_ready)

        results.append(
            ReleasePreflightLineResult(
                sales_order_line_id=requested_row.sales_order_line_id,
                release_lot_id=requested_row.release_lot_id,
                release_qty=float(requested_row.release_qty),
                authorized_winders=authorized_winders,
                compatible_winders=compatible_winders,
                selected_winder_compatible=selected_is_compatible,
                compatibility_warning=compatibility_warning,
                blocker=blocker,
                missing_qc_setup=bool(spec_snapshot.get("missing_qc_setup")),
                qc_setup_status=str(spec_snapshot.get("qc_setup_status") or "missing"),
            )
        )

    return ReleasePreflightResponse(
        order_id=sales_order_id,
        ready=all(not row.blocker for row in results),
        line_results=results,
    )


@router.post("/sales-orders/{sales_order_id}/release-sync", response_model=ReleaseSyncResponse)
def sync_released_sales_order(
    sales_order_id: uuid.UUID,
    payload: Optional[ReleaseSyncPayload] = None,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin", "Sales", "PlantManager", "Planner"])),
):
    plant_uuid = _to_uuid(plant_id)
    token = current_user.get("token", "")
    # Always read the order from sales: the lot's parchment colour, quantity and line come from the
    # order itself, never from a caller-supplied order_snapshot (kept in the schema, ignored).
    live_order = _fetch_sales_order(sales_order_id, token, plant_id)
    order_status = _normalize_sales_status(live_order.get("status"))
    if order_status not in {"partially_released", "released", "partially_dispatched"}:
        raise HTTPException(status_code=400, detail="Sales order must be released before sync")

    line_results: list[ReleaseSyncLineResult] = []
    requested_release_rows = list(payload.release_rows or []) if payload else []
    if not requested_release_rows:
        raise HTTPException(status_code=400, detail="release_rows payload is required for release sync")

    line_map = {str(line.get("id")): line for line in (live_order.get("lines") or [])}
    try:
        for requested_row in requested_release_rows:
            line = line_map.get(str(requested_row.sales_order_line_id))
            if line is None:
                raise HTTPException(status_code=400, detail="sales_order_line_id does not belong to sales_order_id")
            # Parchment colour is compulsory at release (client 2026-10-28, "there is no none"): a new
            # job card needs the colour recorded on its lot in sales. A colour sent only in this request
            # is not enough (it would never reach the order). Replays of cards that already exist are
            # left alone.
            if not _release_lot_color(line, requested_row.release_lot_id):
                already_made = (
                    db.query(JobCard.id)
                    .filter(JobCard.plant_id == plant_uuid, JobCard.release_lot_id == requested_row.release_lot_id)
                    .first()
                )
                if already_made is None:
                    raise HTTPException(
                        status_code=400,
                        detail=(
                            _legacy_lot_colour_message(line)
                            if (requested_row.parchment_color or "").strip()
                            else (
                                f"Line {line.get('line_no') or '-'}: this release has no parchment colour. "
                                "Open Release lines, pick the colour and release again — every job card needs one."
                            )
                        ),
                    )
            priority = str(live_order.get("priority") or "NORMAL").upper()
            job_card, queue_created = _create_or_sync_job_card_for_line(
                db=db,
                plant_uuid=plant_uuid,
                live_order=live_order,
                line=line,
                release_lot_id=requested_row.release_lot_id,
                winder_machine_id=requested_row.winder_machine_id,
                planned_qty=float(requested_row.release_qty or 0.0),
                priority=priority,
                product_code=requested_row.product_code or line.get("product_code"),
                token=token,
                plant_id=plant_id,
                current_user=current_user,
                parchment_color=requested_row.parchment_color,
            )
            _apply_release_denier(db, job_card, requested_row.denier, current_user, plant_uuid)
            lot_remark = requested_row.release_remark
            if not (lot_remark or "").strip():
                lot_row = next((r for r in (line.get("release_lots") or []) if str(r.get("id") or r.get("release_lot_id")) == str(requested_row.release_lot_id)), None)
                lot_remark = (lot_row or {}).get("release_remark")
            _apply_release_remark(db, job_card, lot_remark, current_user, plant_uuid)
            line_results.append(
                ReleaseSyncLineResult(
                    sales_order_line_id=job_card.sales_order_line_id,
                    release_lot_id=requested_row.release_lot_id,
                    job_card_id=job_card.id,
                    first_stage=str((job_card.routing_snapshot or {}).get("first_stage") or job_card.current_stage),
                    queue_created=queue_created,
                    missing_qc_setup=bool((job_card.spec_snapshot or {}).get("missing_qc_setup")),
                    qc_setup_status=str((job_card.spec_snapshot or {}).get("qc_setup_status") or "missing"),
                )
            )
            if (job_card.spec_snapshot or {}).get("release_authorization_id"):
                from ..entry_models import CompletionEffect
                key=f"{job_card.id}:release:acknowledge"
                if not db.query(CompletionEffect).filter_by(effect_key=key).first():
                    db.add(CompletionEffect(job_card_id=job_card.id,effect_key=key,kind="release_ack",payload={"stage":"WINDER","authorization_id":job_card.spec_snapshot["release_authorization_id"],"bundle_hash":job_card.spec_snapshot["release_bundle_hash"]}))
        # The production transaction is durable before any cross-service link is written.
        # If sales linking fails, retrying the same release lot safely repairs the handoff.
        db.commit()
    except Exception:
        db.rollback()
        raise

    for row in line_results:
        _sync_sales_release_lot_job_card(row.release_lot_id, row.job_card_id, token, plant_id)
    return ReleaseSyncResponse(
        order_id=sales_order_id,
        order_status=str(live_order.get("status") or "").upper(),
        line_results=line_results,
    )


@router.post("/sales-orders/{sales_order_id}/customer-po-sync")
def sync_sales_order_customer_po(
    sales_order_id: uuid.UUID,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin", "Sales", "PlantManager", "Planner"])),
):
    """Copy the order's customer PO onto its job cards (client 2026-10-28).

    A card keeps the PO it was released with. After the one-time PO change, or when an internal
    order is confirmed by its customer PO, the card page, the card print and the planning overview
    must show the new PO. The PO is read from the sales order itself, never from the caller, so a
    replay only repeats the same copy.
    """
    plant_uuid = _to_uuid(plant_id)
    token = current_user.get("token", "")
    live_order = _fetch_sales_order(sales_order_id, token, plant_id)
    po_number = str(live_order.get("po_number") or "").strip() or None
    po_date = str(live_order.get("po_date") or "").strip() or None
    cards = (
        db.query(JobCard)
        .filter(JobCard.plant_id == plant_uuid, JobCard.sales_order_id == sales_order_id)
        .all()
    )
    updated: list[str] = []
    for card in cards:
        snapshot = dict(card.spec_snapshot or {})
        if snapshot.get("sales_order_po_number") == po_number and snapshot.get("sales_order_po_date") == po_date:
            continue
        snapshot["sales_order_po_number"] = po_number
        snapshot["sales_order_po_date"] = po_date
        card.spec_snapshot = snapshot
        updated.append(str(card.job_card_no or card.id))
    db.commit()
    return {
        "sales_order_id": str(sales_order_id),
        "po_number": po_number,
        "po_date": po_date,
        "job_cards": len(cards),
        "updated": updated,
    }


@router.get("/analytics/execution-snapshot")
def get_execution_snapshot(
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(require_role(["Owner", "Admin", "PlantManager", "Planner", "Store", "Sales", "Dispatch"])),
):
    del current_user
    today = datetime.now(PLANT_TIMEZONE).date()
    scoped_end = end_date or today
    scoped_start = start_date or (scoped_end - timedelta(days=29))
    if scoped_end < scoped_start:
        raise HTTPException(status_code=400, detail="end_date must be on or after start_date")
    return _build_execution_snapshot(
        db=db,
        plant_scope=plant_scope,
        start_date=scoped_start,
        end_date=scoped_end,
    )


@router.get("/planning/queues", response_model=PlanningQueueResponse)
def get_stage_queue(
    stage: str = Query(...),
    plan_date: Optional[date] = Query(None),
    include_unscheduled: bool = Query(True),
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(require_role(["Owner", "Admin", "PlantManager", "Planner"])),
):
    selected_stage = _normalize_stage(stage)
    rows = _query_stage_queue_rows(
        db=db,
        stage=selected_stage,
        plan_date=plan_date,
        include_unscheduled=include_unscheduled,
        plant_scope=plant_scope,
    )

    carry_forward_lookup = _carry_forward_lookup(db, plant_scope)
    bucket_map: dict[str, list[QueueJobCardItem]] = {}
    for queue_entry, job_card, stage_row, sales_order in rows:
        machine_key = str(queue_entry.machine_id) if queue_entry.machine_id else "UNASSIGNED"
        remaining_segments = len(_open_stage_segments(db, job_card.id, stage_row.stage_type))
        bucket_map.setdefault(machine_key, []).append(
            _queue_item_from_stage_row(
                queue_entry,
                job_card,
                stage_row,
                sales_order,
                remaining_segments,
                carry_forward_lookup=carry_forward_lookup,
            )
        )

    queue_items = [item for jobs in bucket_map.values() for item in jobs]
    _apply_queue_locks(db, selected_stage, bucket_map.get("UNASSIGNED", []))
    _apply_customer_codes(queue_items, current_user.get("token", ""), plant_scope.get("selected_plant_id"))
    buckets: list[QueueMachineBucket] = []
    for key in sorted(bucket_map.keys(), key=lambda value: (value != "UNASSIGNED", value)):
        buckets.append(
            QueueMachineBucket(
                machine_id=None if key == "UNASSIGNED" else key,
                jobs=bucket_map[key],
            )
        )

    return PlanningQueueResponse(
        stage=selected_stage,
        scope_all=bool(plant_scope.get("scope_all")),
        buckets=buckets,
    )


@router.get("/planning/board", response_model=PlanningBoardResponse)
def get_planning_board(
    stage: Optional[str] = Query(None),
    plan_date: Optional[date] = Query(None),
    include_unscheduled: bool = Query(True),
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(require_role(["Owner", "Admin", "PlantManager", "Planner"])),
):
    _sweep_missed_slots_safely(db, None if plant_scope.get("scope_all") else plant_scope.get("selected_plant_id"))
    selected_stage = _normalize_stage(stage) if stage else None
    if plant_scope.get("scope_all"):
        return PlanningBoardResponse(
            plan_date=plan_date,
            include_unscheduled=include_unscheduled,
            scope_all=True,
            requires_explicit_plant=True,
            allowed_plants=list(plant_scope.get("allowed_plants") or []),
            shifts=[PlanningShift(**shift) for shift in SHIFT_CALENDAR],
            summary=PlanningBoardStageSummary(
                jobs=0,
                planned_qty=0.0,
                capacity_load=0.0,
                capacity_unit="MIXED",
            ),
            stages=[],
            suggestions=[],
        )

    machine_scope_plant = plant_scope.get("selected_plant_id")
    if not machine_scope_plant:
        raise HTTPException(status_code=400, detail="Select one concrete plant before opening the planning board")
    stage_order = [selected_stage] if selected_stage else [stage_name for stage_name in STAGE_SEQUENCE if stage_name != "SLITTING"]
    if selected_stage == "SLITTING" and "SLITTING" not in stage_order:
        stage_order = ["SLITTING"]
    stage_views: list[PlanningBoardStageView] = []
    suggestions: list[PlanningSuggestion] = []
    carry_forward_lookup = _carry_forward_lookup(db, plant_scope)
    for stage_name in stage_order:
        stage_view, stage_suggestions = _build_stage_board_view(
            db=db,
            stage=stage_name,
            plan_date=plan_date,
            include_unscheduled=include_unscheduled,
            plant_scope=plant_scope,
            token=current_user.get("token", ""),
            plant_id=machine_scope_plant,
            carry_forward_lookup=carry_forward_lookup,
        )
        stage_views.append(stage_view)
        suggestions.extend(stage_suggestions)

    all_jobs = [job for stage_view in stage_views for lane in stage_view.lanes for job in lane.jobs]
    return PlanningBoardResponse(
        plan_date=plan_date,
        include_unscheduled=include_unscheduled,
        scope_all=bool(plant_scope.get("scope_all")),
        requires_explicit_plant=False,
        allowed_plants=list(plant_scope.get("allowed_plants") or []),
        shifts=[PlanningShift(**shift) for shift in SHIFT_CALENDAR],
        summary=PlanningBoardStageSummary(
            jobs=len(all_jobs),
            planned_qty=round(sum(float(job.planned_qty or 0.0) for job in all_jobs), 2),
            capacity_load=round(
                sum(float(lane.current_load or 0.0) for stage_view in stage_views for lane in stage_view.lanes),
                2,
            ),
            capacity_unit="MIXED",
        ),
        stages=stage_views,
        suggestions=suggestions,
    )


@router.get("/planning/export")
def export_planning_board(
    stage: str = Query(...),
    plan_date: Optional[date] = Query(None),
    include_unscheduled: bool = Query(True),
    format: str = Query(default="csv", pattern="^(csv|print)$"),
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(require_role(["Owner", "Admin", "PlantManager", "Planner"])),
):
    selected_stage = _normalize_stage(stage)
    rows = _query_stage_queue_rows(
        db=db,
        stage=selected_stage,
        plan_date=plan_date,
        include_unscheduled=include_unscheduled,
        plant_scope=plant_scope,
    )

    export_rows: list[dict[str, Any]] = []
    today = plant_today()
    for queue_entry, job_card, stage_row, sales_order in rows:
        due_date = _job_due_date(job_card, sales_order)
        export_rows.append(
            {
                "sequence_no": queue_entry.sequence_no,
                "machine_id": str(queue_entry.machine_id) if queue_entry.machine_id else "UNASSIGNED",
                "job_card_id": str(job_card.id),
                "sales_order_id": str(job_card.sales_order_id),
                "sales_order_line_id": str(job_card.sales_order_line_id) if job_card.sales_order_line_id else "",
                "customer_name": _customer_name_from_snapshot(job_card.spec_snapshot or {}) or "",
                "planned_qty": float(job_card.planned_qty or 0.0),
                "current_stage": job_card.current_stage,
                "stage_status": stage_row.status,
                "planned_start": stage_row.planned_start.isoformat() if stage_row.planned_start else "",
                "planned_end": stage_row.planned_end.isoformat() if stage_row.planned_end else "",
                "due_date": str(due_date or ""),
                "due_risk_bucket": classify_due_risk(due_date, today) or "",
            }
        )

    if format == "print":
        lines = [
            f"Planning Export - {selected_stage}",
            f"Plan Date: {plan_date.isoformat() if plan_date else 'ALL'}",
            "",
            "SEQ | MACHINE | JOB CARD | SALES ORDER | CUSTOMER | QTY | STAGE STATUS | DUE DATE | DUE RISK",
        ]
        for row in export_rows:
            lines.append(
                " | ".join(
                    [
                        str(row["sequence_no"]),
                        row["machine_id"],
                        row["job_card_id"][:8],
                        row["sales_order_id"][:8],
                        row["customer_name"] or "-",
                        f"{row['planned_qty']:.2f}",
                        row["stage_status"],
                        row["due_date"] or "-",
                        row["due_risk_bucket"] or "-",
                    ]
                )
            )
        return StreamingResponse(
            io.StringIO("\n".join(lines)),
            media_type="text/plain; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="planning-{selected_stage.lower()}-{plan_date or "all"}.txt"'
            },
        )

    buffer = io.StringIO()
    writer = csv.DictWriter(
        buffer,
        fieldnames=[
            "sequence_no",
            "machine_id",
            "job_card_id",
            "sales_order_id",
            "sales_order_line_id",
            "customer_name",
            "planned_qty",
            "current_stage",
            "stage_status",
            "planned_start",
            "planned_end",
            "due_date",
            "due_risk_bucket",
        ],
    )
    writer.writeheader()
    writer.writerows(export_rows)
    buffer.seek(0)
    return StreamingResponse(
        buffer,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="planning-{selected_stage.lower()}-{plan_date or "all"}.csv"'},
    )


@router.get("/planning/time-reconciliation", response_model=dict[str, Any])
def list_stage_time_reconciliation(
    date_from: Optional[date] = Query(None, description="Entry date (plant local) from, inclusive"),
    date_to: Optional[date] = Query(None, description="Entry date (plant local) to, inclusive"),
    stage: Optional[str] = Query(None),
    late_only: bool = Query(False),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(require_role(["Owner", "Admin", "PlantManager", "Planner"])),
):
    """Card time vs. system entry time for every entered stage.

    The paper job card is filled on the floor and typed in later; this lists
    the physical Start (A)/End (B) against when and by whom it was entered so
    supervisors can reconcile late or suspicious entries.
    """
    lag_expr = JobCardStage.entered_at - func.coalesce(JobCardStage.actual_end, JobCardStage.actual_start)
    query = (
        db.query(JobCardStage, JobCard)
        .join(JobCard, JobCard.id == JobCardStage.job_card_id)
        .filter(JobCardStage.entered_at.isnot(None))
    )
    query = _apply_plant_scope_filter(query, JobCard.plant_id, plant_scope)
    if stage:
        selected_stage = stage.strip().upper()
        if selected_stage not in STAGE_SEQUENCE:
            raise HTTPException(status_code=400, detail="Invalid stage filter")
        query = query.filter(JobCardStage.stage_type == selected_stage)
    if date_from:
        query = query.filter(JobCardStage.entered_at >= _today_utc_window(_plant_day_anchor_utc(date_from))[0])
    if date_to:
        query = query.filter(JobCardStage.entered_at < _today_utc_window(_plant_day_anchor_utc(date_to))[1])
    if late_only:
        query = query.filter(lag_expr > timedelta(hours=LATE_ENTRY_THRESHOLD_HOURS))

    total = query.count()
    rows = query.order_by(JobCardStage.entered_at.desc()).offset(offset).limit(limit).all()
    items: list[dict[str, Any]] = []
    for stage_row, job_card in rows:
        record = dict((stage_row.actuals_snapshot or {}).get("time_reconciliation") or {})
        anchor = stage_row.actual_end or stage_row.actual_start
        lag_minutes = (
            round(max(0.0, (stage_row.entered_at - anchor).total_seconds() / 60.0), 1)
            if anchor and stage_row.entered_at
            else None
        )
        cycle_minutes = (
            round((stage_row.actual_end - stage_row.actual_start).total_seconds() / 60.0, 1)
            if stage_row.actual_start and stage_row.actual_end
            else None
        )
        items.append(
            {
                "job_card_id": str(job_card.id),
                "job_card_ref": getattr(job_card, "job_card_no", None) or _format_ref("JC", job_card.id),
                "customer_name": (job_card.spec_snapshot or {}).get("customer_name_snapshot")
                or (job_card.spec_snapshot or {}).get("customer_name"),
                "stage_type": stage_row.stage_type,
                "status": stage_row.status,
                "machine_id": str(stage_row.machine_id) if stage_row.machine_id else None,
                "plan_date": stage_row.plan_date,
                "shift_code": stage_row.shift_code,
                "card_shift_code": (stage_row.entry_snapshot or {}).get("shift_code") or None,
                "card_start_time": _fmt_utc(stage_row.actual_start),
                "card_end_time": _fmt_utc(stage_row.actual_end),
                "cycle_time_minutes": cycle_minutes,
                "entered_at": _fmt_utc(stage_row.entered_at),
                "entered_by": stage_row.entered_by,
                "entry_lag_minutes": lag_minutes,
                "late_entry": bool(lag_minutes is not None and lag_minutes > LATE_ENTRY_THRESHOLD_HOURS * 60),
                "time_source": record.get("time_source") or "LEGACY",
                "output_qty": stage_row.output_qty,
            }
        )
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "late_threshold_hours": LATE_ENTRY_THRESHOLD_HOURS,
        "items": items,
    }


def _job_card_dispatch_history(db: Session, job_card: JobCard) -> list[dict[str, Any]]:
    """Sealed shipments for the job card, oldest first, with running pending qty."""
    rows = (
        db.query(Dispatch)
        .filter(Dispatch.job_card_id == job_card.id, Dispatch.status == "SEALED")
        .order_by(Dispatch.created_at.asc())
        .all()
    )
    target_qty = float(job_card.released_qty or job_card.planned_qty or 0.0)
    shipped = 0.0
    history: list[dict[str, Any]] = []
    for row in rows:
        snapshot = dict(row.dispatch_snapshot or {})
        qty = _snapshot_float(snapshot.get("dispatch_qty")) or _snapshot_float(snapshot.get("qty")) or 0.0
        shipped += qty
        dispatch_date = snapshot.get("dispatch_date") or (
            row.created_at.replace(tzinfo=ZoneInfo("UTC")).astimezone(PLANT_TIMEZONE).date().isoformat()
            if row.created_at
            else None
        )
        history.append(
            {
                "id": str(row.id),
                "dispatch_date": dispatch_date,
                "dispatch_qty": round(qty, 3),
                "cumulative_qty": round(shipped, 3),
                "pending_qty": round(max(0.0, target_qty - shipped), 3),
                "vehicle_no": snapshot.get("vehicle_no"),
                "invoice_no": snapshot.get("invoice_no"),
            }
        )
    return history


def _plant_day_anchor_utc(value: date) -> datetime:
    """Naive-UTC instant at local noon of a plant calendar day."""
    local_noon = datetime(value.year, value.month, value.day, 12, tzinfo=PLANT_TIMEZONE)
    return local_noon.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)


@router.get("/job-cards", response_model=list[JobCardPlannerSummary])
def list_planning_job_cards(
    search: Optional[str] = Query(None),
    sales_order_id: Optional[uuid.UUID] = Query(None),
    sales_order_line_id: Optional[uuid.UUID] = Query(None),
    release_lot_id: Optional[uuid.UUID] = Query(None),
    status: Optional[str] = Query(None),
    current_stage: Optional[str] = Query(None),
    stage: Optional[str] = Query(None, description="Alias for current_stage; used by URL-driven stage tiles"),
    due_risk: Optional[str] = Query(None, description="PRIORITY or OVERDUE using the plant-local 3-day predicate"),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    # Operators pick their card on the floor picker (read-only; detail already allows them).
    current_user: dict = Depends(require_role(["Owner", "Admin", "PlantManager", "Planner", "Store", "Sales", "Dispatch", "QC", "InProcessQC", "RMIssue", "Operator"])),
):
    _sweep_missed_slots_safely(db, None if plant_scope.get("scope_all") else plant_scope.get("selected_plant_id"))
    query = (
        db.query(JobCard, SalesOrder)
        .options(selectinload(JobCard.stages))
        .outerjoin(SalesOrder, SalesOrder.id == JobCard.sales_order_id)
    )
    query = _apply_plant_scope_filter(query, JobCard.plant_id, plant_scope)

    if status:
        query = query.filter(JobCard.status == status.strip().upper())

    stage_filter = (current_stage or stage or "").strip().upper() or None
    if stage_filter:
        if stage_filter not in [*STAGE_SEQUENCE, "DONE"]:
            raise HTTPException(status_code=400, detail="Invalid current_stage filter")
        query = query.filter(JobCard.current_stage == stage_filter)
        if not status:
            query = query.filter(~JobCard.status.in_(["COMPLETED", "CANCELLED"]))

    due_risk_value = (due_risk or "").strip().upper() or None
    if due_risk_value:
        if due_risk_value not in {DUE_RISK_PRIORITY, DUE_RISK_OVERDUE}:
            raise HTTPException(status_code=400, detail="due_risk must be PRIORITY or OVERDUE")
        query = query.filter(~JobCard.status.in_(["COMPLETED", "CANCELLED"]))

    if sales_order_id:
        query = query.filter(JobCard.sales_order_id == sales_order_id)

    if sales_order_line_id:
        query = query.filter(JobCard.sales_order_line_id == sales_order_line_id)

    if release_lot_id:
        query = query.filter(JobCard.release_lot_id == release_lot_id)

    if search and search.strip():
        raw_search = search.strip()
        matched_uuid = None
        try:
            matched_uuid = uuid.UUID(raw_search)
        except ValueError:
            matched_uuid = None
        if matched_uuid is not None:
            # Exact id lookup: cast(id) ILIKE cannot use the UUID primary key and
            # timed out Stage QC when the operator pasted a job UUID (QCT-051/053).
            query = query.filter(JobCard.id == matched_uuid)
        else:
            terms = _reference_search_terms(raw_search)
            if terms:
                ref_conditions = []
                for term in terms:
                    needle = f"%{term}%"
                    ref_conditions.extend(
                        [
                            cast(JobCard.id, String).ilike(needle),
                            JobCard.job_card_no.ilike(needle),
                            JobCard.parchment_color.ilike(needle),
                            cast(JobCard.release_lot_id, String).ilike(needle),
                            cast(JobCard.sales_order_id, String).ilike(needle),
                            JobCard.product_code.ilike(needle),
                            JobCard.spec_snapshot["customer_name_snapshot"].astext.ilike(needle),
                            JobCard.spec_snapshot["customer_name"].astext.ilike(needle),
                        ]
                    )
                query = query.filter(
                    or_(*ref_conditions)
                )

    ordered = query.order_by(JobCard.created_at.desc())
    today = plant_today()
    if due_risk_value:
        matched_rows = [
            (job_card, sales_order)
            for job_card, sales_order in ordered.all()
            if classify_due_risk(_job_due_date(job_card, sales_order), today) == due_risk_value
        ]
        rows = matched_rows[offset : offset + limit]
    else:
        rows = ordered.offset(offset).limit(limit).all()

    response: list[JobCardPlannerSummary] = []
    flagged_runs = _qc_flagged_runs(db, [job_card.id for job_card, _ in rows])
    for job_card, sales_order in rows:
        spec_snapshot = job_card.spec_snapshot or {}
        active_stage = next((stage for stage in (job_card.stages or []) if stage.stage_type == job_card.current_stage), None)
        active_segment = None
        blocked_reason = None
        open_segment_count = 0
        if job_card.current_stage != "DONE":
            open_segments = _open_stage_segments(db, job_card.id, job_card.current_stage)
            open_segment_count = len(open_segments)
            active_segment = open_segments[0] if open_segments else None
        else:
            open_segments = []
        planner_gate = _planner_gate_context(
            current_stage=job_card.current_stage,
            active_stage=active_stage,
            active_segment=active_segment,
            missed_slot=job_card.last_missed_slot if getattr(job_card, "missed_slot_open", False) else None,
        )
        # Planning never blocks the floor (client 2026-10-26): its state is the plan status below.
        plan_state = _plan_status(db, job_card, open_segments)
        math_context = _planner_job_math(
            job_card=job_card,
            planned_qty=float(job_card.planned_qty or job_card.released_qty or 0.0),
            spec_snapshot=spec_snapshot,
        )
        response.append(
            JobCardPlannerSummary(
                job_card_no=getattr(job_card, "job_card_no", None),
                parent_job_card_id=getattr(job_card, "parent_job_card_id", None),
                split_kind=getattr(job_card, "split_kind", None),
                is_emergency=bool(getattr(job_card, "is_emergency", False)),
                provisional=bool((getattr(job_card, "spec_snapshot", None) or {}).get("provisional")),
                close_mode=getattr(job_card, "close_mode", None),
                returned_qty=float(getattr(job_card, "returned_qty", 0.0) or 0.0),
                missed_slot_count=int(getattr(job_card, "missed_slot_count", 0) or 0),
                missed_slot_open=bool(getattr(job_card, "missed_slot_open", False)),
                last_missed_slot=getattr(job_card, "last_missed_slot", None),
                entry_model=(job_card.spec_snapshot or {}).get("entry_model") if isinstance(job_card.spec_snapshot, dict) else None,
                id=job_card.id,
                plant_id=job_card.plant_id,
                sales_order_id=job_card.sales_order_id,
                sales_order_line_id=job_card.sales_order_line_id,
                release_lot_id=job_card.release_lot_id,
                job_card_ref=getattr(job_card, "job_card_no", None) or _format_ref("JC", job_card.id),
                spec_id=job_card.spec_id,
                released_qty=float(job_card.released_qty or 0.0),
                assigned_winder_machine_id=str(job_card.assigned_winder_machine_id) if job_card.assigned_winder_machine_id else None,
                product_code=job_card.product_code or spec_snapshot.get("product_code"),
                product_size_label=math_context["product_size_label"],
                parchment_color=getattr(job_card, "parchment_color", None) or spec_snapshot.get("sales_order_line_parchment_color") or spec_snapshot.get("parchment_color"),
                active_segment_id=str(active_segment.id) if active_segment else None,
                active_segment_status=str(active_segment.status) if active_segment else None,
                active_segment_machine_id=planner_gate["active_segment_machine_id"],
                active_segment_plan_date=planner_gate["active_segment_plan_date"],
                open_segment_count=open_segment_count,
                blocked_reason=blocked_reason,
                **plan_state,
                qc_flagged_runs=flagged_runs.get(job_card.id, 0),
                planner_gate_ready=planner_gate["planner_gate_ready"],
                planner_gate_reason=planner_gate["planner_gate_reason"],
                current_machine_id=str(active_segment.machine_id) if active_segment and active_segment.machine_id else (str(active_stage.machine_id) if active_stage and active_stage.machine_id else None),
                current_plan_date=active_segment.plan_date if active_segment else (active_stage.plan_date if active_stage else None),
                current_shift_code=active_segment.shift_code if active_segment else (active_stage.shift_code if active_stage else None),
                planned_qty=job_card.planned_qty,
                status=job_card.status,
                current_stage=job_card.current_stage,
                priority=spec_snapshot.get("priority"),
                customer_id=spec_snapshot.get("customer_id"),
                customer_name=_customer_name_from_snapshot(spec_snapshot),
                tube_size_id=spec_snapshot.get("tube_size_id"),
                spec_reference=spec_snapshot.get("spec_reference"),
                spec_version=spec_snapshot.get("version"),
                required_cs=spec_snapshot.get("required_cs"),
                target_tube_weight=spec_snapshot.get("target_tube_weight"),
                tube_weight_g=math_context["tube_weight_g"],
                planned_weight_kg=math_context["planned_weight_kg"],
                bamboo_weight_kg=math_context["bamboo_weight_kg"],
                pcs_per_bamboo=math_context["pcs_per_bamboo"],
                target_bamboo_count=math_context["target_bamboo_count"],
                selected_bamboo_length_mm=_snapshot_float(spec_snapshot.get("selected_bamboo_length_mm")),
                usable_length_mm=_snapshot_float(spec_snapshot.get("usable_length_mm")),
                due_date=_job_due_date(job_card, sales_order),
                due_risk_bucket=classify_due_risk(_job_due_date(job_card, sales_order), today) if is_open_job_status(job_card.status) else None,
                created_at=job_card.created_at,
            )
        )
    return response


@router.get("/job-cards/aggregates", response_model=JobCardAggregatesResponse)
def get_job_card_aggregates(
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(require_role(["Owner", "Admin", "PlantManager", "Planner", "Store", "Sales", "Dispatch"])),
):
    del current_user
    today = plant_today()
    priority_start, priority_end = priority_window(today)
    query = (
        db.query(JobCard, SalesOrder)
        .outerjoin(SalesOrder, SalesOrder.id == JobCard.sales_order_id)
    )
    query = _apply_plant_scope_filter(query, JobCard.plant_id, plant_scope)
    rows = query.all()

    hold_query = db.query(QualityHold.job_card_id, func.count(QualityHold.id)).filter(QualityHold.status == "HOLD")
    hold_query = hold_query.join(JobCard, JobCard.id == QualityHold.job_card_id)
    hold_query = _apply_plant_scope_filter(hold_query, JobCard.plant_id, plant_scope)
    hold_counts = {job_id: int(count) for job_id, count in hold_query.group_by(QualityHold.job_card_id).all()}

    stage_counts = {stage: 0 for stage in STAGE_SEQUENCE}
    open_cards = 0
    completed_cards = 0
    due_priority = 0
    due_overdue = 0
    dispatch_ready = 0
    qc_holds = 0
    blocked = 0
    priority_job_ids: list[str] = []
    overdue_job_ids: list[str] = []

    for job_card, sales_order in rows:
        if str(job_card.status or "").upper() == "COMPLETED":
            completed_cards += 1
        if not is_open_job_status(job_card.status):
            continue
        open_cards += 1
        stage = str(job_card.current_stage or "UNASSIGNED").upper()
        if stage in stage_counts:
            stage_counts[stage] += 1
        due_bucket = classify_due_risk(_job_due_date(job_card, sales_order), today)
        if due_bucket == DUE_RISK_PRIORITY:
            due_priority += 1
            priority_job_ids.append(str(job_card.id))
        elif due_bucket == DUE_RISK_OVERDUE:
            due_overdue += 1
            overdue_job_ids.append(str(job_card.id))
        if stage == "DISPATCH":
            dispatch_ready += 1
        active_holds = int(hold_counts.get(job_card.id, 0))
        qc_holds += active_holds
        if active_holds > 0 or stage == "QC":
            blocked += 1

    return JobCardAggregatesResponse(
        as_of=datetime.now(PLANT_TIMEZONE),
        timezone="Asia/Kolkata",
        plant_today=today,
        priority_start=priority_start,
        priority_end=priority_end,
        priority_label=due_risk_label(today),
        overdue_label=overdue_label(),
        open_cards=open_cards,
        completed_cards=completed_cards,
        due_priority=due_priority,
        due_overdue=due_overdue,
        dispatch_ready=dispatch_ready,
        qc_holds=qc_holds,
        blocked=blocked,
        stage_counts=[JobCardStageCount(stage=stage, count=count) for stage, count in stage_counts.items()],
        priority_job_ids=priority_job_ids,
        overdue_job_ids=overdue_job_ids,
    )


@router.get("/job-cards/pending-by-order", response_model=PendingJobCardByOrderResponse)
def get_job_cards_pending_by_order(
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(require_role(["Owner", "Admin", "PlantManager", "Planner", "Store", "Sales", "Dispatch"])),
):
    del current_user
    today = plant_today()
    query = (
        db.query(JobCard, SalesOrder)
        .outerjoin(SalesOrder, SalesOrder.id == JobCard.sales_order_id)
    )
    query = _apply_plant_scope_filter(query, JobCard.plant_id, plant_scope)
    rows = query.all()

    hold_query = db.query(QualityHold.job_card_id, func.count(QualityHold.id)).filter(QualityHold.status == "HOLD")
    hold_query = hold_query.join(JobCard, JobCard.id == QualityHold.job_card_id)
    hold_query = _apply_plant_scope_filter(hold_query, JobCard.plant_id, plant_scope)
    hold_counts = {job_id: int(count) for job_id, count in hold_query.group_by(QualityHold.job_card_id).all()}

    jobs = []
    due_lookup = {}
    for job_card, sales_order in rows:
        jobs.append(job_card)
        due_lookup[str(job_card.id)] = _job_due_date(job_card, sales_order)

    items, summary = summarize_job_cards_by_sales_order(
        jobs,
        hold_counts=hold_counts,
        today=today,
        due_date_of=lambda job: due_lookup.get(str(job.id)),
        classify_due_risk=classify_due_risk,
        is_open_status=is_open_job_status,
    )
    return PendingJobCardByOrderResponse(
        as_of=datetime.now(PLANT_TIMEZONE),
        timezone="Asia/Kolkata",
        plant_today=today,
        coverage="production_overlay",
        summary=summary,
        items=[PendingJobCardByOrderItem(**item) for item in items],
    )


@router.get("/job-cards/export")
def export_job_cards(
    search: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    current_stage: Optional[str] = Query(None),
    stage: Optional[str] = Query(None),
    due_risk: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(require_role(["Owner", "Admin", "PlantManager", "Planner", "Store", "Sales", "Dispatch"])),
):
    page_size = 500
    offset = 0
    all_rows: list[JobCardPlannerSummary] = []
    while True:
        page = list_planning_job_cards(
            search=search,
            sales_order_id=None,
            sales_order_line_id=None,
            release_lot_id=None,
            status=status,
            current_stage=current_stage,
            stage=stage,
            due_risk=due_risk,
            limit=page_size,
            offset=offset,
            db=db,
            plant_scope=plant_scope,
            current_user=current_user,
        )
        all_rows.extend(page)
        if len(page) < page_size:
            break
        offset += page_size
    rows = all_rows
    buffer = io.StringIO()
    writer = csv.DictWriter(
        buffer,
        fieldnames=[
            "job_card_id",
            "job_card_ref",
            "current_stage",
            "status",
            "due_date",
            "due_risk_bucket",
            "planned_qty",
            "product_code",
            "customer_name",
        ],
    )
    writer.writeheader()
    for row in rows:
        writer.writerow(
            {
                "job_card_id": str(row.id),
                "job_card_ref": row.job_card_ref or "",
                "current_stage": row.current_stage,
                "status": row.status,
                "due_date": str(row.due_date or ""),
                "due_risk_bucket": row.due_risk_bucket or "",
                "planned_qty": row.planned_qty,
                "product_code": row.product_code or "",
                "customer_name": row.customer_name or "",
            }
        )
    buffer.seek(0)
    return StreamingResponse(
        buffer,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="job-cards.csv"'},
    )


def _demand_made_pcs(job: JobCard) -> float:
    """Most good pieces any floor stage has made, winder and oven bamboos converted to pcs. Paper and
    adhesive are used at winding, so this is the share of the BOM already used.

    The conversion is the one the card lifecycle uses (lifecycle._made_pcs): whenever the card knows
    its pcs per bamboo, whatever its entry model. Older cards carry no entry_model but still count the
    winder in bamboos (checker 2026-10-29: 26/10/24 wound 80 bamboos x 10 = 800 of 800 pcs, and was
    read as 80 pcs, so 90% of its paper still looked needed)."""
    from ..lifecycle_rules import stage_units_to_pcs

    pcs_per_bamboo = _pcs_per_bamboo_from_snapshot(job.spec_snapshot or {})
    made = 0.0
    for stage in job.stages or []:
        stage_type = str(stage.stage_type or "").upper()
        qty = float(stage.output_qty or 0)
        if stage_type in {"SLITTING", "DISPATCH"} or qty <= 0:
            continue
        made = max(made, stage_units_to_pcs(stage_type, qty, pcs_per_bamboo))
    return round(made, 3)


def _demand_packing(job: JobCard) -> dict:
    """How far a card is packed, for packing-material demand (boxes, plastic, fadda).

    Packing material is consumed when Packing closes (by hand, or auto-closed after Process since
    29036ab), not at dispatch. A route with no Packing step consumes it when Process closes.
    packed_pcs is the pieces packed so far on an open Packing step."""
    stages = {str(stage.stage_type or "").upper(): stage for stage in job.stages or []}
    packing = stages.get("PACKING")
    final = packing or stages.get("PROCESS")
    closed = bool(final is not None and str(final.status or "").upper() == "COMPLETED")
    packed = float(packing.output_qty or 0) if packing is not None else 0.0
    return {"packing_closed": closed, "packed_pcs": round(max(0.0, packed), 3)}


def _demand_winding_closed(job: JobCard) -> bool:
    """Paper, adhesive and parchment are used at the Winder. Once the Winder is closed (a normal or a
    short close) the card needs no more of them, however few pieces it made (checker 2026-10-30:
    26/10/45 short-closed at 690 of 1,440 pcs still asked for 233 kg of paper). A closed Process or
    Packing step means winding is over too, also on a route without a Winder step."""
    stages = {str(stage.stage_type or "").upper(): stage for stage in job.stages or []}
    return any(stages.get(kind) is not None and str(stages[kind].status or "").upper() == "COMPLETED"
               for kind in ("WINDER", "PROCESS", "PACKING"))


@router.get("/material-demand-snapshots")
def material_demand_snapshots(db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    # GRN reads the RM inward calendar (spec 2.8), whose demand comes from here (read-only).
    current_user: dict = Depends(require_role(["Owner", "Admin", "PlantManager", "Planner", "Store", "Sales", "RMIssue", "GRN"]))):
    query = _apply_plant_scope_filter(db.query(JobCard).options(selectinload(JobCard.stages)), JobCard.plant_id, plant_scope)
    jobs = query.filter(JobCard.status != "CANCELLED", JobCard.sales_order_line_id.isnot(None)).all()
    # Production date = the earliest open first-stage slot on the planner (material must be there
    # before winding starts). Cards still in the queue have none and keep their customer date.
    first_slots: dict[uuid.UUID, date] = {}
    if jobs:
        rows = (
            db.query(JobCardStageSegment.job_card_id, func.min(JobCardStageSegment.plan_date))
            .filter(
                JobCardStageSegment.job_card_id.in_([job.id for job in jobs]),
                JobCardStageSegment.stage_type.in_(["SLITTING", "WINDER"]),
                JobCardStageSegment.status.notin_(["COMPLETED", "CANCELLED"]),
                JobCardStageSegment.machine_id.isnot(None),
                JobCardStageSegment.shift_code.isnot(None),
                JobCardStageSegment.plan_date.isnot(None),
            )
            .group_by(JobCardStageSegment.job_card_id)
            .all()
        )
        first_slots = {job_id: plan_date for job_id, plan_date in rows}
    return {"coverage": "all_linked_jobs", "jobs": [{
        "id": str(job.id), "sales_order_line_id": str(job.sales_order_line_id),
        "job_card_no": getattr(job, "job_card_no", None),
        "production_plan_date": first_slots[job.id].isoformat() if job.id in first_slots else None,
        "release_lot_id": str(job.release_lot_id) if job.release_lot_id else None,
        "status": job.status, "planned_qty": job.planned_qty,
        "parchment_color": getattr(job, "parchment_color", None),
        "started": any(stage.actual_start is not None or float(stage.output_qty or 0) > 0 for stage in job.stages),
        # Good pieces made so far (RM inward calendar, spec 3): the material still needed is
        # BOM x (planned - made) / planned, not BOM minus attributed issues (floor issues are by shift).
        "made_pcs": _demand_made_pcs(job),
        # Packing material is needed only until the card is packed (client 2026-10-30).
        **_demand_packing(job),
        # Winding material (paper, adhesive, parchment) is needed only until the Winder closes.
        "winding_closed": _demand_winding_closed(job),
        "material_plan_snapshot": job.material_plan_snapshot or {},
        "spec_snapshot": job.spec_snapshot or {},
        "reel_issue_ids": sorted({str(issue) for stage in job.stages for issue in (stage.reel_issue_ids or [])}),
    } for job in jobs]}


@router.get("/job-cards/{job_card_id}", response_model=JobCardPlanningDetail)
def get_planning_job_card(
    job_card_id: uuid.UUID,
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    # Operators read the card they scan on the floor; their entries stay drafts until a supervisor submits.
    current_user: dict = Depends(require_role(["Owner", "Admin", "PlantManager", "Planner", "Sales", "Dispatch", "Store", "QC", "InProcessQC", "RMIssue", "Operator"])),
):
    query = (
        db.query(JobCard, SalesOrder)
        .outerjoin(SalesOrder, SalesOrder.id == JobCard.sales_order_id)
        .filter(JobCard.id == job_card_id)
    )
    query = _apply_plant_scope_filter(query, JobCard.plant_id, plant_scope)
    row = query.first()
    if not row:
        raise HTTPException(status_code=404, detail="Job card not found")

    job_card, sales_order = row
    stored_snapshot = dict(job_card.spec_snapshot or {})
    effective_snapshot = dict(stored_snapshot)
    snapshot_mode = "stored" if _is_stored_snapshot(stored_snapshot) else "legacy_fallback"

    if snapshot_mode == "legacy_fallback":
        try:
            live_spec = _fetch_spec(
                job_card.spec_id,
                current_user.get("token", ""),
                str(job_card.plant_id),
                require_approved_active=False,
            )
            effective_snapshot = _merge_spec_snapshot(effective_snapshot, live_spec)
        except HTTPException:
            pass

    stages = (
        db.query(JobCardStage)
        .filter(JobCardStage.job_card_id == job_card.id)
        .all()
    )
    stage_segments = (
        db.query(JobCardStageSegment)
        .filter(JobCardStageSegment.job_card_id == job_card.id)
        .order_by(
            JobCardStageSegment.stage_type.asc(),
            JobCardStageSegment.segment_no.asc(),
            JobCardStageSegment.sequence_no.asc(),
            JobCardStageSegment.created_at.asc(),
        )
        .all()
    )
    packing_record = db.query(PackingRecord).filter(PackingRecord.job_card_id == job_card.id).first()
    quality_inspections = (
        db.query(QualityInspection)
        .filter(QualityInspection.job_card_id == job_card.id)
        .order_by(QualityInspection.created_at.asc())
        .all()
    )
    quality_holds = (
        db.query(QualityHold)
        .filter(QualityHold.job_card_id == job_card.id)
        .order_by(QualityHold.created_at.asc())
        .all()
    )
    audit_events = (
        db.query(AuditEvent)
        .filter(AuditEvent.job_card_id == job_card.id)
        .order_by(AuditEvent.event_ts.asc())
        .all()
    )
    sorted_stages = sorted(stages, key=lambda item: _stage_sort_key(item.stage_type))
    document_snapshot = _build_document_snapshot(
        job_card=job_card,
        sales_order=sales_order,
        spec_snapshot=effective_snapshot,
        stages=sorted_stages,
        snapshot_mode=snapshot_mode,
    )
    dispatch_history = _job_card_dispatch_history(db, job_card)
    open_active_segments = _open_stage_segments(db, job_card.id, job_card.current_stage) if job_card.current_stage != "DONE" else []
    active_segment = open_active_segments[0] if open_active_segments else None
    planner_gate = _planner_gate_context(
        current_stage=job_card.current_stage,
        active_stage=next((stage for stage in sorted_stages if stage.stage_type == job_card.current_stage), None),
        active_segment=active_segment,
        missed_slot=job_card.last_missed_slot if getattr(job_card, "missed_slot_open", False) else None,
    )
    blocked_reason = None
    plan_state = _plan_status(db, job_card, open_active_segments)

    return JobCardPlanningDetail(
        job_card_no=getattr(job_card, "job_card_no", None),
        parent_job_card_id=getattr(job_card, "parent_job_card_id", None),
        split_kind=getattr(job_card, "split_kind", None),
        is_emergency=bool(getattr(job_card, "is_emergency", False)),
        provisional=bool((getattr(job_card, "spec_snapshot", None) or {}).get("provisional")),
        close_mode=getattr(job_card, "close_mode", None),
        returned_qty=float(getattr(job_card, "returned_qty", 0.0) or 0.0),
        missed_slot_count=int(getattr(job_card, "missed_slot_count", 0) or 0),
        missed_slot_open=bool(getattr(job_card, "missed_slot_open", False)),
        last_missed_slot=getattr(job_card, "last_missed_slot", None),
        id=job_card.id,
        plant_id=job_card.plant_id,
        sales_order_id=job_card.sales_order_id,
        sales_order_line_id=job_card.sales_order_line_id,
        release_lot_id=job_card.release_lot_id,
        spec_id=job_card.spec_id,
        planned_qty=job_card.planned_qty,
        released_qty=float(job_card.released_qty or 0.0),
        assigned_winder_machine_id=str(job_card.assigned_winder_machine_id) if job_card.assigned_winder_machine_id else None,
        product_code=job_card.product_code or effective_snapshot.get("product_code"),
        status=job_card.status,
        current_stage=job_card.current_stage,
        requires_slitting=bool(job_card.requires_slitting),
        job_card_ref=getattr(job_card, "job_card_no", None) or _format_ref("JC", job_card.id),
        sales_order_ref=_format_ref("SO", sales_order.id if sales_order else job_card.sales_order_id),
        spec_snapshot=effective_snapshot,
        routing_snapshot=job_card.routing_snapshot or {},
        material_plan_snapshot=job_card.material_plan_snapshot or {},
        snapshot_mode=snapshot_mode,
        document_snapshot=document_snapshot,
        sales_order={
            "id": str(sales_order.id) if sales_order else str(job_card.sales_order_id),
            "line_id": str(job_card.sales_order_line_id) if job_card.sales_order_line_id else None,
            "order_no": effective_snapshot.get("sales_order_order_no"),
            "status": sales_order.status if sales_order else None,
            "priority": sales_order.priority if sales_order else None,
            "order_qty": sales_order.order_qty if sales_order else None,
            "due_date": _snapshot_due_date(effective_snapshot, sales_order),
            "customer_id": str(sales_order.customer_id) if sales_order else None,
            "spec_id": str(sales_order.spec_id) if sales_order else str(job_card.spec_id),
        },
        active_segment_id=str(active_segment.id) if active_segment else None,
        active_segment_status=str(active_segment.status) if active_segment else None,
        active_segment_machine_id=planner_gate["active_segment_machine_id"],
        active_segment_plan_date=planner_gate["active_segment_plan_date"],
        open_segment_count=len(open_active_segments),
        blocked_reason=blocked_reason,
        **plan_state,
        qc_flagged_runs=_qc_flagged_runs(db, [job_card.id]).get(job_card.id, 0),
        planner_gate_ready=planner_gate["planner_gate_ready"],
        planner_gate_reason=planner_gate["planner_gate_reason"],
        carry_forward_suggestion=_build_carry_forward_suggestion(job_card, sorted_stages),
        stages=[
            JobCardPlanningStage(
                stage_type=stage_row.stage_type,
                status=stage_row.status,
                machine_id=str(stage_row.machine_id) if stage_row.machine_id else None,
                plan_date=stage_row.plan_date,
                shift_code=stage_row.shift_code,
                planned_start=stage_row.planned_start,
                planned_end=stage_row.planned_end,
                actual_start=stage_row.actual_start,
                actual_end=stage_row.actual_end,
                input_qty=stage_row.input_qty,
                output_qty=stage_row.output_qty,
                scrap_qty=stage_row.scrap_qty,
                remarks=stage_row.remarks,
                reel_issue_ids=[str(value) for value in (stage_row.reel_issue_ids or [])],
                entry_snapshot=stage_row.entry_snapshot or {},
                actuals_snapshot=stage_row.actuals_snapshot or {},
                quality_checks=stage_row.quality_checks or {},
                material_allocations=stage_row.material_allocations or [],
                location_id=str(stage_row.location_id) if stage_row.location_id else None,
                required_capacity=stage_row.required_capacity,
                entered_by=stage_row.entered_by,
                entered_at=stage_row.entered_at,
            )
            for stage_row in sorted_stages
        ],
        stage_segments=[
            JobCardStageSegmentResponse(
                id=segment.id,
                stage_type=segment.stage_type,
                segment_no=int(segment.segment_no or 1),
                machine_id=str(segment.machine_id) if segment.machine_id else None,
                plan_date=segment.plan_date,
                shift_code=segment.shift_code,
                planned_qty=float(segment.planned_qty or 0.0),
                input_qty=segment.input_qty,
                output_qty=segment.output_qty,
                scrap_qty=segment.scrap_qty,
                required_capacity=float(segment.required_capacity or 0.0),
                status=segment.status,
                split_source=str(segment.split_source or "NONE"),
                split_parent_segment_id=str(segment.split_parent_segment_id) if segment.split_parent_segment_id else None,
                sequence_no=int(segment.sequence_no or 1),
                created_at=segment.created_at,
                started_at=segment.started_at,
                completed_at=segment.completed_at,
            )
            for segment in stage_segments
        ],
        packing_record=(
            {
                "id": str(packing_record.id),
                "fg_item_id": str(packing_record.fg_item_id) if packing_record.fg_item_id else None,
                "fg_batch_no": packing_record.fg_batch_no,
                "qty_per_bundle": packing_record.qty_per_bundle,
                "bundle_count": packing_record.bundle_count,
                "total_packed_qty": packing_record.total_packed_qty,
                "location_id": str(packing_record.location_id) if packing_record.location_id else None,
                "stock_status": packing_record.stock_status,
                "snapshot": packing_record.snapshot or {},
            }
            if packing_record
            else None
        ),
        quality_inspections=[_serialize_job_quality_inspection(row) for row in quality_inspections],
        quality_holds=[
            {
                "id": str(row.id),
                "stage_type": row.stage_type,
                "batch_id": row.batch_id,
                "reason": row.reason,
                "status": row.status,
                "source_inspection_id": str(row.source_inspection_id) if row.source_inspection_id else None,
                "created_by": row.created_by,
                "released_by": row.released_by,
                "created_at": row.created_at,
                "released_at": row.released_at,
            }
            for row in quality_holds
        ],
        dispatch_history=dispatch_history,
        audit_events=[
            {
                "id": str(row.id),
                "entity_type": row.entity_type,
                "entity_id": str(row.entity_id),
                "action": row.action,
                "actor_id": row.actor_id,
                "actor_role": row.actor_role,
                "request_id": row.request_id,
                "payload": row.payload or {},
                "event_ts": row.event_ts,
            }
            for row in audit_events
        ],
        created_at=job_card.created_at,
    )


def _service_json_for_genealogy(
    *,
    base_url: str,
    path: str,
    token: str,
    plant_id: str,
    params: Optional[dict[str, Any]] = None,
) -> Any:
    try:
        with httpx.Client(timeout=10.0) as client:
            response = client.get(
                f"{base_url}{path}",
                params=params or None,
                headers={"Authorization": f"Bearer {token}", "X-Plant-ID": plant_id},
            )
    except httpx.RequestError as exc:
        return {"_error": str(exc), "_status": "service_unreachable"}
    if response.status_code >= 400:
        return {"_error": response.text, "_status": response.status_code}
    try:
        return response.json()
    except ValueError:
        return {}


def _payload_list(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, list):
        return [row for row in value if isinstance(row, dict)]
    if isinstance(value, dict):
        for key in ["items", "rows", "ledger", "results"]:
            nested = value.get(key)
            if isinstance(nested, list):
                return [row for row in nested if isinstance(row, dict)]
    return []


def _stage_genealogy_row(stage: JobCardStage) -> dict[str, Any]:
    return {
        "id": str(stage.id),
        "stage_type": stage.stage_type,
        "status": stage.status,
        "machine_id": str(stage.machine_id) if stage.machine_id else None,
        "plan_date": stage.plan_date,
        "shift_code": stage.shift_code,
        "input_qty": float(stage.input_qty or 0.0),
        "output_qty": float(stage.output_qty or 0.0),
        "scrap_qty": float(stage.scrap_qty or 0.0),
        "reel_issue_ids": [str(value) for value in (stage.reel_issue_ids or [])],
        "entry_snapshot": stage.entry_snapshot or {},
        "actuals_snapshot": stage.actuals_snapshot or {},
        "quality_checks": stage.quality_checks or {},
        "material_allocations": stage.material_allocations or [],
        "actual_start": stage.actual_start,
        "actual_end": stage.actual_end,
        "entered_at": stage.entered_at,
    }


def _segment_genealogy_row(segment: JobCardStageSegment) -> dict[str, Any]:
    return {
        "id": str(segment.id),
        "stage_type": segment.stage_type,
        "segment_no": int(segment.segment_no or 1),
        "sequence_no": int(segment.sequence_no or 1),
        "machine_id": str(segment.machine_id) if segment.machine_id else None,
        "plan_date": segment.plan_date,
        "shift_code": segment.shift_code,
        "planned_qty": float(segment.planned_qty or 0.0),
        "input_qty": float(segment.input_qty or 0.0),
        "output_qty": float(segment.output_qty or 0.0),
        "scrap_qty": float(segment.scrap_qty or 0.0),
        "required_capacity": float(segment.required_capacity or 0.0),
        "status": segment.status,
        "split_source": segment.split_source,
        "started_at": segment.started_at,
        "completed_at": segment.completed_at,
    }


def _flow_step(code: str, label: str, status: str, detail: str, metrics: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    return {
        "code": code,
        "label": label,
        "status": status,
        "detail": detail,
        "metrics": metrics or {},
    }


def _genealogy_gap(gaps: list[dict[str, Any]], severity: str, code: str, message: str) -> None:
    gaps.append({"severity": severity, "code": code, "message": message})


def _collect_reel_issue_ids(stages: list[JobCardStage]) -> list[str]:
    collected: list[str] = []
    seen: set[str] = set()
    for stage in stages:
        for raw in stage.reel_issue_ids or []:
            text = str(raw)
            if text and text not in seen:
                seen.add(text)
                collected.append(text)
    return collected


@router.get("/genealogy/job-cards/{job_card_id}", response_model=dict[str, Any])
def get_job_card_genealogy(
    job_card_id: uuid.UUID,
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(require_role(["Owner", "Admin", "PlantManager", "Planner", "Sales", "Dispatch", "Store", "QC", "InProcessQC", "Production", "RMIssue"])),
):
    query = (
        db.query(JobCard, SalesOrder)
        .outerjoin(SalesOrder, SalesOrder.id == JobCard.sales_order_id)
        .filter(JobCard.id == job_card_id)
    )
    query = _apply_plant_scope_filter(query, JobCard.plant_id, plant_scope)
    row = query.first()
    if not row:
        raise HTTPException(status_code=404, detail="Job card not found")

    job_card, local_sales_order = row
    token = current_user.get("token", "")
    plant_id = str(job_card.plant_id)
    stages = (
        db.query(JobCardStage)
        .filter(JobCardStage.job_card_id == job_card.id)
        .all()
    )
    sorted_stages = sorted(stages, key=lambda item: _stage_sort_key(item.stage_type))
    segments = (
        db.query(JobCardStageSegment)
        .filter(JobCardStageSegment.job_card_id == job_card.id)
        .order_by(
            JobCardStageSegment.stage_type.asc(),
            JobCardStageSegment.sequence_no.asc(),
            JobCardStageSegment.segment_no.asc(),
            JobCardStageSegment.created_at.asc(),
        )
        .all()
    )
    packing_record = db.query(PackingRecord).filter(PackingRecord.job_card_id == job_card.id).first()
    quality_inspections = (
        db.query(QualityInspection)
        .filter(QualityInspection.job_card_id == job_card.id)
        .order_by(QualityInspection.created_at.asc())
        .all()
    )
    quality_holds = (
        db.query(QualityHold)
        .filter(QualityHold.job_card_id == job_card.id)
        .order_by(QualityHold.created_at.asc())
        .all()
    )
    shipments = db.query(Dispatch).filter(Dispatch.job_card_id == job_card.id).order_by(Dispatch.created_at.desc()).all()
    dispatch = shipments[0] if shipments else None
    recent_shift_ledgers = (
        db.query(ShiftMaterialLedger)
        .filter(ShiftMaterialLedger.plant_id == job_card.plant_id)
        .order_by(ShiftMaterialLedger.work_date.desc(), ShiftMaterialLedger.created_at.desc())
        .limit(250)
        .all()
    )
    shift_ledgers = [
        row
        for row in recent_shift_ledgers
        if str(job_card.id) in {str(value) for value in (row.actual_job_card_ids or [])}
    ]
    audit_events = (
        db.query(AuditEvent)
        .filter(AuditEvent.job_card_id == job_card.id)
        .order_by(AuditEvent.event_ts.asc())
        .all()
    )

    external_sales_order = None
    if job_card.sales_order_id:
        external_sales_order = _service_json_for_genealogy(
            base_url=settings.SALES_SERVICE_URL,
            path=f"/sales-orders/{job_card.sales_order_id}",
            token=token,
            plant_id=plant_id,
        )

    packing_snapshot = dict(packing_record.snapshot or {}) if packing_record else {}
    dispatch_snapshot = dict(dispatch.dispatch_snapshot or {}) if dispatch else {}
    inventory_batch_id = dispatch_snapshot.get("inventory_batch_id") or packing_snapshot.get("inventory_batch_id")
    fg_production_ledger = _service_json_for_genealogy(
        base_url=settings.INVENTORY_SERVICE_URL,
        path="/ledger",
        token=token,
        plant_id=plant_id,
        params={"reference_type": "PRODUCTION_JOB", "reference_id": str(job_card.id), "limit": 100},
    )
    fg_batch_ledger = (
        _service_json_for_genealogy(
            base_url=settings.INVENTORY_SERVICE_URL,
            path="/ledger",
            token=token,
            plant_id=plant_id,
            params={"batch_id": str(inventory_batch_id), "limit": 100},
        )
        if inventory_batch_id
        else {"ledger": []}
    )
    dispatch_ledger = (
        _service_json_for_genealogy(
            base_url=settings.INVENTORY_SERVICE_URL,
            path="/ledger",
            token=token,
            plant_id=plant_id,
            params={"external_ref": f"PROD-DISPATCH-{dispatch.id}", "limit": 25},
        )
        if dispatch
        else {"ledger": []}
    )

    reel_issue_ids = _collect_reel_issue_ids(sorted_stages)
    reel_issues_response = (
        _service_json_for_genealogy(
            base_url=settings.INVENTORY_SERVICE_URL,
            path="/reel-issues",
            token=token,
            plant_id=plant_id,
            params={"issue_ids": ",".join(reel_issue_ids), "limit": 500},
        )
        if reel_issue_ids
        else []
    )
    reel_issues = _payload_list(reel_issues_response)
    reel_ids = sorted({str(row.get("reel_id")) for row in reel_issues if row.get("reel_id")})
    reels_response = (
        _service_json_for_genealogy(
            base_url=settings.INVENTORY_SERVICE_URL,
            path="/reels",
            token=token,
            plant_id=plant_id,
            params={"reel_ids": ",".join(reel_ids), "limit": 500},
        )
        if reel_ids
        else []
    )
    reels = _payload_list(reels_response)

    active_holds = [row for row in quality_holds if row.status in QC_BLOCKING_STATUSES]
    stage_map = {stage.stage_type: stage for stage in sorted_stages}
    winder_segments = [segment for segment in segments if segment.stage_type == "WINDER"]
    scheduled_winder = next((segment for segment in winder_segments if segment.machine_id and segment.plan_date), None)
    winder_warning = (
        _winder_override_for(job_card, scheduled_winder.machine_id, token, plant_id)
        if scheduled_winder and scheduled_winder.machine_id
        else None
    )
    production_stages = [stage for stage in ["SLITTING", "WINDER", "OVEN", "PROCESS", "PACKING"] if stage in stage_map]
    completed_stage_count = sum(1 for stage in production_stages if stage_map[stage].status == "COMPLETED")
    packing_completed = bool(stage_map.get("PACKING") and stage_map["PACKING"].status == "COMPLETED")
    quality_evidence = bool(quality_inspections) or any(bool(stage.quality_checks) for stage in sorted_stages)
    material_evidence = bool(reel_issue_ids) or bool(shift_ledgers) or any(bool(stage.material_allocations) for stage in sorted_stages)
    fg_posted = bool(packing_record and packing_snapshot.get("inventory_batch_id") and packing_snapshot.get("inventory_transaction_id"))
    inventory_dispatched = bool(
        dispatch_snapshot.get("inventory_dispatch_transaction_id")
        or dispatch_snapshot.get("inventory_transaction_id")
        or _payload_list(dispatch_ledger)
    )

    gaps: list[dict[str, Any]] = []
    flow_steps = [
        _flow_step(
            "SALES_ORDER",
            "Sales order",
            "COMPLETE" if (local_sales_order or (isinstance(external_sales_order, dict) and not external_sales_order.get("_error"))) else "WARNING",
            "Commercial demand is linked to the job card." if job_card.sales_order_id else "Job card is not linked to a sales order.",
            {"sales_order_id": str(job_card.sales_order_id) if job_card.sales_order_id else None},
        ),
        _flow_step(
            "RELEASE_TO_PLANNER",
            "Release to planner",
            "COMPLETE" if job_card.release_lot_id else "WARNING",
            "Sales release lot gates this job into the planner." if job_card.release_lot_id else "No release lot is linked; planner genealogy is weaker.",
            {
                "release_lot_id": str(job_card.release_lot_id) if job_card.release_lot_id else None,
                "assigned_winder_machine_id": str(job_card.assigned_winder_machine_id) if job_card.assigned_winder_machine_id else None,
            },
        ),
        _flow_step(
            "PLANNER_SCHEDULE",
            "Planner schedule",
            "WARNING" if winder_warning else ("COMPLETE" if scheduled_winder else "PENDING"),
            winder_warning or ("Winder schedule is fixed with machine, date, and shift." if scheduled_winder else "Winder scheduling is still pending."),
            {
                "machine_id": str(scheduled_winder.machine_id) if scheduled_winder and scheduled_winder.machine_id else None,
                "plan_date": scheduled_winder.plan_date if scheduled_winder else None,
                "shift_code": scheduled_winder.shift_code if scheduled_winder else None,
            },
        ),
        _flow_step(
            "PRODUCTION_OUTPUT",
            "Production output logs",
            "COMPLETE" if production_stages and completed_stage_count == len(production_stages) else "PENDING",
            f"{completed_stage_count}/{len(production_stages)} production stage(s) completed with output logs.",
            {"completed_stage_count": completed_stage_count, "stage_count": len(production_stages)},
        ),
        _flow_step(
            "QUALITY",
            "Quality and inspection",
            "BLOCKED" if active_holds else ("COMPLETE" if quality_evidence else "WARNING"),
            f"{len(active_holds)} active hold(s) block dispatch." if active_holds else ("Inspection evidence exists." if quality_evidence else "No inspection evidence is attached yet."),
            {"inspection_count": len(quality_inspections), "active_hold_count": len(active_holds)},
        ),
        _flow_step(
            "PACKING_FG",
            "Packing and FG creation",
            "COMPLETE" if packing_completed and fg_posted else ("WARNING" if packing_completed else "PENDING"),
            "Packing created FG stock and inventory batch." if fg_posted else "Packing is complete but FG stock posting is missing." if packing_completed else "Packing output is not complete yet.",
            {
                "packed_qty": float(packing_record.total_packed_qty or 0.0) if packing_record else 0.0,
                "inventory_batch_id": str(inventory_batch_id) if inventory_batch_id else None,
            },
        ),
        _flow_step(
            "DISPATCH",
            "Dispatch and sales close",
            "COMPLETE" if dispatch and dispatch.status == "SEALED" and inventory_dispatched else ("WARNING" if dispatch and dispatch.status == "SEALED" else "PENDING"),
            "Dispatch is sealed, inventory is reduced, and sales fulfillment is updated." if dispatch and dispatch.status == "SEALED" and inventory_dispatched else "Dispatch is sealed but inventory dispatch proof is missing." if dispatch and dispatch.status == "SEALED" else "Dispatch is not sealed yet.",
            {
                "dispatch_id": str(dispatch.id) if dispatch else None,
                "status": dispatch.status if dispatch else None,
                "inventory_dispatched": inventory_dispatched,
            },
        ),
    ]

    if not job_card.sales_order_id:
        _genealogy_gap(gaps, "high", "SALES_LINK_MISSING", "Job card has no sales order link.")
    if not job_card.release_lot_id:
        _genealogy_gap(gaps, "medium", "RELEASE_LOT_MISSING", "Job card was not created from a sales release lot.")
    if winder_warning:
        _genealogy_gap(gaps, "info", "OTHER_WINDER_USED", winder_warning)
    if production_stages and completed_stage_count != len(production_stages):
        _genealogy_gap(gaps, "medium", "PRODUCTION_OUTPUT_INCOMPLETE", "Not all production stage outputs are completed.")
    if active_holds:
        _genealogy_gap(gaps, "high", "QUALITY_HOLD_ACTIVE", "Active quality holds must be released before dispatch.")
    if not quality_evidence:
        _genealogy_gap(gaps, "medium", "QUALITY_EVIDENCE_MISSING", "Add inspection or stage quality checks before client handoff.")
    if packing_completed and not fg_posted:
        _genealogy_gap(gaps, "high", "FG_INWARD_MISSING", "Packing completed but FG inventory inward is not posted.")
    if dispatch and dispatch.status == "SEALED" and not inventory_dispatched:
        _genealogy_gap(gaps, "high", "DISPATCH_INVENTORY_MISSING", "Dispatch is sealed without inventory dispatch proof.")
    if not material_evidence:
        _genealogy_gap(gaps, "medium", "MATERIAL_PROOF_MISSING", "No reel issue, shift material ledger, or stage material allocation proof is attached.")

    return {
        "job_card": {
            "id": str(job_card.id),
            "job_card_ref": getattr(job_card, "job_card_no", None) or _format_ref("JC", job_card.id),
            "plant_id": str(job_card.plant_id),
            "sales_order_id": str(job_card.sales_order_id) if job_card.sales_order_id else None,
            "sales_order_line_id": str(job_card.sales_order_line_id) if job_card.sales_order_line_id else None,
            "release_lot_id": str(job_card.release_lot_id) if job_card.release_lot_id else None,
            "spec_id": str(job_card.spec_id),
            "product_code": job_card.product_code or (job_card.spec_snapshot or {}).get("product_code"),
            "status": job_card.status,
            "current_stage": job_card.current_stage,
            "planned_qty": float(job_card.planned_qty or 0.0),
            "released_qty": float(job_card.released_qty or 0.0),
            "assigned_winder_machine_id": str(job_card.assigned_winder_machine_id) if job_card.assigned_winder_machine_id else None,
            "created_at": job_card.created_at,
        },
        "sales_order": {
            "local": {
                "id": str(local_sales_order.id) if local_sales_order else None,
                "status": local_sales_order.status if local_sales_order else None,
                "order_qty": float(local_sales_order.order_qty or 0.0) if local_sales_order else None,
                "due_date": local_sales_order.due_date if local_sales_order else None,
            } if local_sales_order else None,
            "external": external_sales_order,
        },
        "flow_steps": flow_steps,
        "gaps": gaps,
        "stages": [_stage_genealogy_row(stage) for stage in sorted_stages],
        "stage_segments": [_segment_genealogy_row(segment) for segment in segments],
        "quality": {
            "inspections": [_serialize_job_quality_inspection(row) for row in quality_inspections],
            "holds": [
                {
                    "id": str(row.id),
                    "stage_type": row.stage_type,
                    "batch_id": str(row.batch_id) if row.batch_id else None,
                    "reason": row.reason,
                    "status": row.status,
                    "source_inspection_id": str(row.source_inspection_id) if row.source_inspection_id else None,
                    "created_by": row.created_by,
                    "released_by": row.released_by,
                    "created_at": row.created_at,
                    "released_at": row.released_at,
                }
                for row in quality_holds
            ],
            "active_hold_count": len(active_holds),
        },
        "packing": (
            {
                "id": str(packing_record.id),
                "fg_item_id": str(packing_record.fg_item_id) if packing_record.fg_item_id else None,
                "fg_batch_no": packing_record.fg_batch_no,
                "qty_per_bundle": float(packing_record.qty_per_bundle or 0.0),
                "bundle_count": int(packing_record.bundle_count or 0),
                "total_packed_qty": float(packing_record.total_packed_qty or 0.0),
                "location_id": str(packing_record.location_id) if packing_record.location_id else None,
                "stock_status": packing_record.stock_status,
                "snapshot": packing_snapshot,
            }
            if packing_record
            else None
        ),
        "fg_inventory": {
            "batch_id": str(inventory_batch_id) if inventory_batch_id else None,
            "production_ledger": _payload_list(fg_production_ledger),
            "batch_ledger": _payload_list(fg_batch_ledger),
            "dispatch_ledger": _payload_list(dispatch_ledger),
        },
        "dispatches": [{"id": str(shipment.id), "status": shipment.status, "dispatch_snapshot": dict(shipment.dispatch_snapshot or {}), "created_at": shipment.created_at} for shipment in shipments],
        "dispatch": (
            {
                "id": str(dispatch.id),
                "status": dispatch.status,
                "dispatch_snapshot": dispatch_snapshot,
                "created_at": dispatch.created_at,
            }
            if dispatch
            else None
        ),
        "materials": {
            "reel_issue_ids": reel_issue_ids,
            "reel_issues": reel_issues,
            "reels": reels,
            "shift_ledgers": [
                {
                    "id": str(row.id),
                    "stage_type": row.stage_type,
                    "work_date": row.work_date,
                    "shift_code": row.shift_code,
                    "issue_section": row.issue_section,
                    "machine_id": str(row.machine_id) if row.machine_id else None,
                    "reel_issue_ids": [str(value) for value in (row.reel_issue_ids or [])],
                    "parent_reel_id": row.parent_reel_id,
                    "child_reel_ids": row.child_reel_ids or [],
                    "issued_weight_kg": float(row.issued_weight_kg or 0.0),
                    "consumed_weight_kg": float(row.consumed_weight_kg or 0.0),
                    "wastage_weight_kg": float(row.wastage_weight_kg or 0.0),
                    "remaining_weight_kg": float(row.remaining_weight_kg or 0.0),
                    "actual_job_card_ids": [str(value) for value in (row.actual_job_card_ids or [])],
                    "transfer_snapshot": row.transfer_snapshot or {},
                    "notes": row.notes,
                }
                for row in shift_ledgers
            ],
        },
        "audit_events": [
            {
                "id": str(row.id),
                "entity_type": row.entity_type,
                "entity_id": str(row.entity_id),
                "action": row.action,
                "actor_id": row.actor_id,
                "actor_role": row.actor_role,
                "payload": row.payload or {},
                "event_ts": row.event_ts,
            }
            for row in audit_events
        ],
    }


@router.patch("/planning/queues/reorder", response_model=StageActionResponse)
def reorder_stage_queue(
    payload: ReorderQueuePayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin", "PlantManager", "Planner"])),
):
    response = _reorder_stage_queue_core(payload=payload, db=db, plant_id=plant_id, current_user=current_user)
    db.commit()
    return response


def _reorder_stage_queue_core(
    *,
    payload: ReorderQueuePayload,
    db: Session,
    plant_id: str,
    current_user: dict,
) -> StageActionResponse:
    """One queue/board placement without committing (the single move and the multi-card move share it)."""
    plant_uuid = _to_uuid(plant_id)
    selected_stage = _normalize_stage(payload.stage)

    if payload.segment_id is not None:
        segment = (
            db.query(JobCardStageSegment)
            .join(JobCard, JobCard.id == JobCardStageSegment.job_card_id)
            .filter(
                JobCardStageSegment.id == payload.segment_id,
                JobCard.plant_id == plant_uuid,
            )
            .first()
        )
        if not segment:
            raise HTTPException(status_code=404, detail="Stage segment not found")
        job_card = segment.job_card
    else:
        job_card = (
            db.query(JobCard)
            .filter(
                JobCard.id == payload.job_card_id,
                JobCard.plant_id == plant_uuid,
            )
            .first()
        )
        if not job_card:
            raise HTTPException(status_code=404, detail="Job card not found")
        segment = None
    if not job_card:
        raise HTTPException(status_code=404, detail="Job card not found")
    if job_card.status in ["COMPLETED", "CANCELLED"]:
        raise HTTPException(status_code=400, detail="Job card is not reorderable")

    stage = (
        db.query(JobCardStage)
        .filter(
            JobCardStage.job_card_id == job_card.id,
            JobCardStage.stage_type == selected_stage,
        )
        .first()
    )
    if not stage:
        raise HTTPException(status_code=400, detail="Selected stage row is missing")
    if stage.status == "COMPLETED":
        raise HTTPException(status_code=400, detail="Cannot reorder a completed stage")
    segment = segment or _resolve_active_segment(
        db,
        job_card=job_card,
        stage=selected_stage,
        segment_id=payload.segment_id,
    )

    warnings: list[str] = []
    machine: Optional[dict[str, Any]] = None
    if selected_stage == "PACKING":
        machine_uuid = payload.machine_id
        machine_capacity = None
        if machine_uuid is not None:
            machine = _fetch_machine(machine_uuid, current_user.get("token", ""), plant_id)
            _validate_machine_presence_for_packing(machine, plant_id)
            machine_capacity = machine.get("capacity_value")
    else:
        machine_uuid = payload.machine_id
        machine_capacity = None
        if selected_stage in {"QC", "DISPATCH"}:
            machine_uuid = None
        elif machine_uuid is not None:
            machine = _fetch_machine(machine_uuid, current_user.get("token", ""), plant_id)
            if selected_stage == "WINDER":
                warning = _winder_override_for(job_card, machine_uuid, current_user.get("token", ""), plant_id, planned_machine=machine)
                if warning:
                    warnings.append(warning)
                    # The release winder is a queue hint; planning may use another winder,
                    # but every such move is flagged on the card and written to the audit trail.
                    _record_audit_event(
                        db=db,
                        plant_id=plant_uuid,
                        entity_type="job_card",
                        entity_id=job_card.id,
                        action="winder_override",
                        actor_id=current_user.get("sub"),
                        actor_role=_current_actor_role(current_user),
                        job_card_id=job_card.id,
                        payload={
                            "release_winder_machine_id": str(job_card.assigned_winder_machine_id) if job_card.assigned_winder_machine_id else None,
                            "planned_winder_machine_id": str(machine_uuid),
                            "plan_date": str(payload.plan_date) if payload.plan_date else None,
                            "shift_code": payload.shift_code,
                            "note": warning,
                        },
                    )
            capability_warning = _validate_machine_compatibility(
                machine=machine,
                stage=selected_stage,
                spec_snapshot=job_card.spec_snapshot,
                plant_id=plant_id,
            )
            if capability_warning:
                warnings.append(capability_warning)
            machine_capacity = machine.get("capacity_value")

    if machine_uuid is not None and selected_stage in PLAN_GATED_STAGES:
        _require_planning_open(db, job_card, selected_stage)
    stage.machine_id = machine_uuid
    stage.plan_date = payload.plan_date or stage.plan_date or _default_plan_date_from_snapshot(job_card.spec_snapshot or {})
    stage.shift_code = payload.shift_code or stage.shift_code or (
        "SHIFT_A" if machine_uuid is not None or selected_stage in {"QC", "DISPATCH"} else None
    )
    stage.required_capacity = _required_capacity_for_job(
        stage=selected_stage,
        planned_qty=float(job_card.planned_qty or 0.0),
        spec_snapshot=job_card.spec_snapshot or {},
    )
    moved_segment, open_count = _move_or_split_segment(
        db=db,
        job_card=job_card,
        stage_row=stage,
        segment=segment,
        stage=selected_stage,
        machine_id=machine_uuid,
        plan_date=stage.plan_date,
        shift_code=stage.shift_code if machine_uuid is not None or selected_stage in {"QC", "DISPATCH"} else None,
        desired_sequence=payload.sequence_no,
        token=current_user.get("token", ""),
        plant_id=plant_id,
    )
    stage.status = "ASSIGNED" if machine_uuid else stage.status

    if job_card.status == "CREATED":
        job_card.status = "PLANNED"

    warning_message = _capacity_warning_message(
        db=db,
        plant_id=plant_uuid,
        stage=selected_stage,
        machine_id=machine_uuid,
        machine_capacity=float(machine_capacity or 0.0) if machine_uuid else None,
        plan_date=stage.plan_date,
        shift_code=stage.shift_code,
        closed_dates=_fetch_plant_closed_dates(
            current_user.get("token", ""),
            plant_id,
            stage.plan_date or plant_today(),
        ),
        machine=machine if machine_uuid is not None else None,
    )
    if warning_message:
        warnings.append(warning_message)
    message = "Queue order updated"
    if warnings:
        message = f"{message}. {' '.join(warnings)}"
    # Every planner placement is on the card's history (client 2026-10-27: easy to trace and audit).
    _record_audit_event(
        db=db, plant_id=plant_uuid, entity_type="job_card", entity_id=job_card.id, action="planned",
        actor_id=current_user.get("sub"), actor_role=_current_actor_role(current_user), job_card_id=job_card.id,
        payload={"stage": selected_stage, "after": {"plan_date": str(stage.plan_date) if stage.plan_date else None, "shift_code": stage.shift_code, "machine_id": str(machine_uuid) if machine_uuid else None},
                 "summary": (f"{stage.plan_date:%d %b} · {_shift_label(stage.shift_code)}" if machine_uuid and stage.plan_date else "Back to the queue (no machine)")},
    )
    db.flush()
    return StageActionResponse(
        message=message,
        job_card_id=job_card.id,
        stage=selected_stage,
        segment_id=moved_segment.id,
        job_card_status=job_card.status,
        current_stage=job_card.current_stage,
        stage_status=stage.status,
        remaining_open_segments=open_count,
        warnings=warnings,
        reel_issue_ids=[str(value) for value in (stage.reel_issue_ids or [])],
    )


@router.patch("/planning/board/move", response_model=StageActionResponse)
def move_planning_board_card(
    payload: BoardMovePayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin", "PlantManager", "Planner"])),
):
    reorder_payload = ReorderQueuePayload(
        job_card_id=payload.job_card_id,
        segment_id=payload.segment_id,
        stage=payload.stage,
        machine_id=payload.machine_id,
        sequence_no=payload.sequence_no,
        plan_date=payload.plan_date,
        shift_code=payload.shift_code,
    )
    return reorder_stage_queue(
        payload=reorder_payload,
        db=db,
        plant_id=plant_id,
        current_user=current_user,
    )


@router.post("/planning/segments/split", response_model=StageActionResponse)
def split_planning_segment(
    payload: StageSegmentSplitPayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin", "PlantManager", "Planner"])),
):
    plant_uuid = _to_uuid(plant_id)
    selected_stage = _normalize_stage(payload.stage)
    if selected_stage not in {"WINDER", "PROCESS"}:
        raise HTTPException(status_code=400, detail="Manual split is available only for WINDER and PROCESS")

    segment = (
        db.query(JobCardStageSegment)
        .join(JobCard, JobCard.id == JobCardStageSegment.job_card_id)
        .filter(
            JobCardStageSegment.id == payload.segment_id,
            JobCard.plant_id == plant_uuid,
        )
        .first()
    )
    if not segment:
        raise HTTPException(status_code=404, detail="Stage segment not found")
    if segment.stage_type != selected_stage:
        raise HTTPException(status_code=400, detail="Segment does not belong to the selected stage")
    if segment.status in {"COMPLETED", "CANCELLED", "RUNNING"}:
        raise HTTPException(status_code=400, detail="Only planned or assigned segments can be split")

    job_card = segment.job_card
    if not job_card or job_card.status in {"COMPLETED", "CANCELLED"}:
        raise HTTPException(status_code=400, detail="Job card is not split-ready")

    stage = (
        db.query(JobCardStage)
        .filter(
            JobCardStage.job_card_id == job_card.id,
            JobCardStage.stage_type == selected_stage,
        )
        .first()
    )
    if not stage:
        raise HTTPException(status_code=400, detail="Selected stage row is missing")

    total_qty = round(float(segment.planned_qty or 0.0), 2)
    primary_qty = round(float(payload.primary_qty or 0.0), 2)
    if total_qty <= 0:
        raise HTTPException(status_code=400, detail="Segment has no planned quantity to split")
    if primary_qty <= 0 or primary_qty >= total_qty:
        raise HTTPException(
            status_code=400,
            detail=f"primary_qty must be greater than 0 and less than the current segment qty ({total_qty:.2f})",
        )

    secondary_qty = round(total_qty - primary_qty, 2)
    primary_capacity, secondary_capacity = _split_segment_capacity(segment, primary_qty)

    segment.planned_qty = primary_qty
    segment.required_capacity = primary_capacity
    segment.split_source = "MANUAL"

    split_segment = _append_stage_segment(
        db=db,
        job_card=job_card,
        stage_row=stage,
        machine_id=segment.machine_id,
        plan_date=segment.plan_date,
        shift_code=segment.shift_code,
        planned_qty=secondary_qty,
        required_capacity=secondary_capacity,
        split_source="MANUAL",
        split_parent_segment_id=segment.id,
        status=segment.status,
    )
    _place_stage_segment(
        db=db,
        segment=split_segment,
        desired_sequence=(segment.sequence_no or 1) + 1,
        machine_id=segment.machine_id,
        plan_date=segment.plan_date,
        shift_code=segment.shift_code,
    )
    _sync_stage_row_from_segments(stage, _all_stage_segments(db, job_card.id, selected_stage))
    _record_audit_event(
        db=db, plant_id=plant_uuid, entity_type="job_card", entity_id=job_card.id, action="plan_split",
        actor_id=current_user.get("sub"), actor_role=_current_actor_role(current_user), job_card_id=job_card.id,
        payload={"stage": selected_stage, "summary": f"Plan split into {primary_qty:,.0f} + {secondary_qty:,.0f} pcs"},
    )
    db.commit()
    db.refresh(job_card)

    return StageActionResponse(
        message=f"Plan split into {primary_qty:.0f} + {secondary_qty:.0f} pcs",
        job_card_id=job_card.id,
        stage=selected_stage,
        segment_id=segment.id,
        job_card_status=job_card.status,
        current_stage=job_card.current_stage,
        stage_status=stage.status,
        remaining_open_segments=len(_open_stage_segments(db, job_card.id, selected_stage)),
        reel_issue_ids=[str(value) for value in (stage.reel_issue_ids or [])],
    )


@router.post("/job-cards/{job_card_id}/assign-machine", response_model=StageActionResponse)
def assign_machine_to_current_stage(
    job_card_id: uuid.UUID,
    payload: AssignMachinePayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin", "PlantManager", "Planner"])),
):
    plant_uuid = _to_uuid(plant_id)
    job_card = (
        db.query(JobCard)
        .filter(
            JobCard.id == job_card_id,
            JobCard.plant_id == plant_uuid,
        )
        .first()
    )
    if not job_card:
        raise HTTPException(status_code=404, detail="Job card not found")
    if job_card.status in ["COMPLETED", "CANCELLED"] or job_card.current_stage == "DONE":
        raise HTTPException(status_code=400, detail="Job card is not assignable")

    selected_stage = payload.stage or job_card.current_stage
    selected_stage = _normalize_stage(selected_stage)

    stage = (
        db.query(JobCardStage)
        .filter(
            JobCardStage.job_card_id == job_card.id,
            JobCardStage.stage_type == selected_stage,
        )
        .first()
    )
    if not stage:
        raise HTTPException(status_code=400, detail="Selected stage row is missing")
    segment = _resolve_active_segment(
        db,
        job_card=job_card,
        stage=selected_stage,
        segment_id=None,
    )

    warnings: list[str] = []
    machine: Optional[dict[str, Any]] = None
    if selected_stage == "WINDER":
        hint_warning = _winder_override_for(job_card, payload.machine_id, current_user.get("token", ""), plant_id)
        if hint_warning:
            warnings.append(hint_warning)

    if selected_stage == "PACKING":
        machine_uuid = payload.machine_id
        machine_capacity = None
        if machine_uuid is not None:
            machine = _fetch_machine(machine_uuid, current_user.get("token", ""), plant_id)
            _validate_machine_presence_for_packing(machine, plant_id)
            machine_capacity = machine.get("capacity_value")
    else:
        if selected_stage in {"QC", "DISPATCH"}:
            machine_uuid = None
            machine_capacity = None
        else:
            if payload.machine_id is None:
                raise HTTPException(status_code=400, detail="machine_id is required for this stage")
            machine_uuid = payload.machine_id
            machine = _fetch_machine(machine_uuid, current_user.get("token", ""), plant_id)
            capability_warning = _validate_machine_compatibility(
                machine=machine,
                stage=selected_stage,
                spec_snapshot=job_card.spec_snapshot,
                plant_id=plant_id,
            )
            if capability_warning:
                warnings.append(capability_warning)
            machine_capacity = machine.get("capacity_value")

    if machine_uuid is not None and selected_stage in PLAN_GATED_STAGES:
        _require_planning_open(db, job_card, selected_stage)
    stage.machine_id = machine_uuid
    stage.plan_date = payload.plan_date or stage.plan_date or _default_plan_date_from_snapshot(job_card.spec_snapshot or {})
    stage.shift_code = payload.shift_code or stage.shift_code or (
        "SHIFT_A" if machine_uuid is not None or selected_stage in {"QC", "DISPATCH"} else None
    )
    stage.required_capacity = _required_capacity_for_job(
        stage=selected_stage,
        planned_qty=float(job_card.planned_qty or 0.0),
        spec_snapshot=job_card.spec_snapshot or {},
    )
    stage.planned_start = payload.planned_start if payload.planned_start is not None else stage.planned_start
    stage.planned_end = payload.planned_end if payload.planned_end is not None else stage.planned_end
    moved_segment, open_count = _move_or_split_segment(
        db=db,
        job_card=job_card,
        stage_row=stage,
        segment=segment,
        stage=selected_stage,
        machine_id=machine_uuid,
        plan_date=stage.plan_date,
        shift_code=stage.shift_code if machine_uuid is not None or selected_stage in {"QC", "DISPATCH"} else None,
        desired_sequence=payload.sequence_no,
        token=current_user.get("token", ""),
        plant_id=plant_id,
    )
    if stage.status != "COMPLETED":
        stage.status = "ASSIGNED" if machine_uuid is not None else stage.status

    if job_card.status == "CREATED":
        job_card.status = "PLANNED"

    warning_message = _capacity_warning_message(
        db=db,
        plant_id=plant_uuid,
        stage=selected_stage,
        machine_id=machine_uuid,
        machine_capacity=float(machine_capacity or 0.0) if machine_uuid else None,
        plan_date=stage.plan_date,
        shift_code=stage.shift_code,
        closed_dates=_fetch_plant_closed_dates(
            current_user.get("token", ""),
            plant_id,
            stage.plan_date or plant_today(),
        ),
        machine=machine if machine_uuid is not None else None,
    )
    if warning_message:
        warnings.append(warning_message)
    db.commit()
    db.refresh(job_card)
    return StageActionResponse(
        message="Machine assignment planned" + (". " + " ".join(warnings) if warnings else ""),
        warnings=warnings,
        job_card_id=job_card.id,
        stage=stage.stage_type,
        segment_id=moved_segment.id,
        job_card_status=job_card.status,
        current_stage=job_card.current_stage,
        stage_status=stage.status,
        remaining_open_segments=open_count,
        reel_issue_ids=[str(value) for value in (stage.reel_issue_ids or [])],
    )


class _FlushOnCommit:
    """Session stand-in for a batch: each stage's commit becomes a flush; the batch commits once."""

    def __init__(self, session: Session):
        self._session = session

    def commit(self) -> None:
        self._session.flush()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._session, name)


def _run_deferred_external(db: Session, deferred: list[dict[str, Any]], *, token: str, plant_id: str, current_user: dict) -> list[str]:
    """After the batch commit: FG inward and tool usage (both idempotent). Failures come back as warnings."""
    problems: list[str] = []
    for call in deferred:
        try:
            job_card = db.get(JobCard, call["job_card_id"])
            stage = db.get(JobCardStage, call["stage_id"])
            if call["kind"] == "fg_inward":
                record = db.get(PackingRecord, call["packing_record_id"]) if call.get("packing_record_id") else None
                result = _post_fg_inward_if_configured(job_card=job_card, final_stage_row=stage, packing_record=record, token=token, plant_id=plant_id)
                _apply_fg_inward_snapshot(record, result)
                db.commit()
            else:
                segment = db.get(JobCardStageSegment, call["segment_id"]) if call.get("segment_id") else None
                _record_physical_tool_usage(stage=stage, segment=segment, job_card=job_card, selected_stage=call["stage"],
                                            token=token, plant_id=plant_id, current_user=current_user)
        except Exception as exc:  # the stage data is saved; report what still needs posting
            db.rollback()
            detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
            label = "Finished-goods inward" if call["kind"] == "fg_inward" else f"{call['stage']} tool usage"
            problems.append(f"{label} not posted yet: {detail}. Retry from the job card.")
    return problems


@router.post("/job-cards/{job_card_id}/stage-outputs/batch")
def capture_stage_outputs_batch(
    job_card_id: uuid.UUID,
    payload: StageOutputBatchPayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin", "PlantManager"])),
):
    """A whole card handed in at once: complete every filled stage in route order, all or nothing.

    All stages are saved in one database transaction. If any stage is rejected, none is saved
    and the error names that stage. Calls to other services (FG inward, tool usage) run only
    after the commit. A repeated request_id returns the first result instead of posting twice.
    """
    plant_uuid = _to_uuid(plant_id)
    job_card = db.query(JobCard).filter(JobCard.id == job_card_id, JobCard.plant_id == plant_uuid).first()
    if not job_card:
        raise HTTPException(status_code=404, detail="Job card not found")
    if payload.request_id:
        earlier = (
            db.query(AuditEvent)
            .filter(AuditEvent.job_card_id == job_card.id, AuditEvent.action == "stage_batch_completed", AuditEvent.request_id == payload.request_id)
            .first()
        )
        if earlier is not None:
            return {**(earlier.payload or {}), "replayed": True}
    routing = list((job_card.routing_snapshot or {}).get("stages") or _routing_stages_from_snapshot(job_card.spec_snapshot or {}))
    stages = [_normalize_stage(entry.stage or "") for entry in payload.entries]
    if len(set(stages)) != len(stages):
        raise HTTPException(status_code=400, detail="Each stage can appear only once in a whole-card entry")
    if any(stage not in routing for stage in stages):
        raise HTTPException(status_code=400, detail="Every stage must be on this job card's route")
    if stages != sorted(stages, key=routing.index):
        raise HTTPException(status_code=400, detail=f"Enter stages in route order: {' → '.join(stage for stage in routing if stage in stages)}")
    if any((entry.save_mode or "complete") != "complete" for entry in payload.entries):
        raise HTTPException(status_code=400, detail="Whole-card entry completes stages; save drafts one stage at a time")

    deferred: list[dict[str, Any]] = []
    marker = _DEFERRED_EXTERNAL.set(deferred)
    batch_db = _FlushOnCommit(db)
    results: list[dict[str, Any]] = []
    try:
        for stage, entry in zip(stages, payload.entries):
            try:
                response = capture_stage_output(job_card.id, entry.model_copy(update={"stage": stage}), batch_db, plant_id, current_user)
            except HTTPException as exc:
                detail = exc.detail if isinstance(exc.detail, str) else (exc.detail or {}).get("message") if isinstance(exc.detail, dict) else str(exc.detail)
                raise HTTPException(status_code=exc.status_code, detail=f"{_stage_word(stage)}: {detail} Nothing on this card was saved.") from exc
            results.append({"stage": stage, "stage_status": response.stage_status, "segment_id": str(response.segment_id) if response.segment_id else None,
                            "quality_hold_ids": [str(value) for value in (response.quality_hold_ids or [])], "warnings": list(response.warnings or [])})
        db.refresh(job_card)
        summary = {"job_card_id": str(job_card.id), "saved_stages": stages, "results": results,
                   "current_stage": job_card.current_stage, "job_card_status": job_card.status}
        _record_audit_event(db=db, plant_id=plant_uuid, entity_type="job_card", entity_id=job_card.id,
                            action="stage_batch_completed", actor_id=current_user.get("sub"),
                            actor_role=_current_actor_role(current_user), job_card_id=job_card.id,
                            request_id=payload.request_id, payload=summary)
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        _DEFERRED_EXTERNAL.reset(marker)
    pending = _run_deferred_external(db, deferred, token=current_user.get("token", ""), plant_id=plant_id, current_user=current_user)
    return {**summary, "external_pending": pending}


@router.post("/job-cards/{job_card_id}/fg-inward/retry")
def retry_fg_inward(
    job_card_id: uuid.UUID,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin", "PlantManager", "Store"])),
):
    """Post a completed card's finished goods to stock if that step did not go through (idempotent)."""
    job_card = db.query(JobCard).filter(JobCard.id == job_card_id, JobCard.plant_id == _to_uuid(plant_id)).first()
    if not job_card:
        raise HTTPException(status_code=404, detail="Job card not found")
    packing = db.query(JobCardStage).filter(JobCardStage.job_card_id == job_card.id, JobCardStage.stage_type == "PACKING").first()
    if (job_card.spec_snapshot or {}).get("entry_model") == "V2":
        raise HTTPException(status_code=409, detail="Use the job card's Production postings panel to retry finished-goods inward after final QC close")
    if packing is None or packing.status != "COMPLETED":
        raise HTTPException(status_code=409, detail="Packing is not completed on this card")
    record = db.query(PackingRecord).filter(PackingRecord.job_card_id == job_card.id).order_by(PackingRecord.created_at.desc()).first()
    if record is not None and (record.snapshot or {}).get("inventory_transaction_id"):
        return {"posted": False, "already_posted": True, "inventory_transaction_id": record.snapshot["inventory_transaction_id"]}
    result = _post_fg_inward_if_configured(job_card=job_card, final_stage_row=packing, packing_record=record,
                                           token=current_user.get("token", ""), plant_id=plant_id)
    _apply_fg_inward_snapshot(record, result)
    db.commit()
    return {"posted": bool(result), "inventory_transaction_id": (result or {}).get("transaction_id")}


@router.post("/job-cards/{job_card_id}/batch-entry")
def switch_to_batch_entry(
    job_card_id: uuid.UUID,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin", "PlantManager", "Planner", "Operator"])),
):
    """Move a card released on the old entry form to batch entry (client 2026-10-25).

    Only while no production stage was closed on the old form. Stage QC is resolved from the published
    stage rules (as for a new release); what was typed on the old form stays on the card as
    "old_drafts" so it can be entered again as a batch. Idempotent.
    """
    from sqlalchemy.orm.attributes import flag_modified

    job_card = db.query(JobCard).filter(JobCard.id == job_card_id, JobCard.plant_id == _to_uuid(plant_id)).with_for_update().first()
    if not job_card:
        raise HTTPException(status_code=404, detail="Job card not found")
    snapshot = dict(job_card.spec_snapshot or {})
    if snapshot.get("entry_model") == "V2":
        return {"job_card_id": str(job_card.id), "entry_model": "V2", "switched": False}
    if job_card.status in ("COMPLETED", "CANCELLED"):
        raise HTTPException(status_code=409, detail="This job card is closed.")
    stages = db.query(JobCardStage).filter(JobCardStage.job_card_id == job_card.id).all()
    closed = [row.stage_type for row in stages if row.status == "COMPLETED" and row.stage_type != "SLITTING"]
    if closed:
        raise HTTPException(status_code=409, detail=f"{', '.join(closed)} was already closed on the old form; finish this card there.")
    spec = _fetch_spec(job_card.spec_id, current_user.get("token", ""), plant_id, require_approved_active=False)
    season, profile = _batch_entry_profile(spec, current_user.get("token", ""), plant_id)
    drafts = {
        row.stage_type: {key: value for key, value in (row.entry_snapshot or {}).items() if value not in (None, "", [], {})}
        for row in stages
        if row.status != "COMPLETED" and row.entry_snapshot
    }
    drafts = {stage: values for stage, values in drafts.items() if values}
    snapshot.update(
        entry_model="V2", season=season, qc_profile=profile, qc_setup_status="approved", missing_qc_setup=False,
        missing_profile_marker=False, qc_rules_source="PUBLISHED_STAGE_RULES",
        switched_to_batch_entry={"at": datetime.utcnow().isoformat(), "by": current_user.get("sub"), "old_drafts": drafts},
    )
    job_card.spec_snapshot = snapshot
    flag_modified(job_card, "spec_snapshot")
    first_stage = (job_card.routing_snapshot or {}).get("first_stage")
    for row in stages:
        if row.status == "COMPLETED":
            continue
        row.entry_snapshot, row.actuals_snapshot, row.quality_checks = {}, {}, {}
        row.input_qty, row.output_qty, row.scrap_qty = None, 0.0, 0.0
        if row.status == "RUNNING":
            row.status = _queue_status_for_stage(row.machine_id) if row.stage_type == first_stage else "PLANNED"
    for segment in db.query(JobCardStageSegment).filter(JobCardStageSegment.job_card_id == job_card.id).all():
        if segment.status == "RUNNING":
            segment.status = "ASSIGNED" if segment.machine_id and segment.shift_code else "QUEUED"
            segment.input_qty, segment.output_qty, segment.scrap_qty = None, 0.0, 0.0
    _record_audit_event(
        db=db, plant_id=job_card.plant_id, entity_type="job_card", entity_id=job_card.id, action="switched_to_batch_entry",
        actor_id=current_user.get("sub"), actor_role=_current_actor_role(current_user), job_card_id=job_card.id,
        payload={"season": season, "old_draft_stages": sorted(drafts), "record_only": profile.get("record_only") or []},
    )
    db.commit()
    return {"job_card_id": str(job_card.id), "entry_model": "V2", "switched": True, "old_drafts": drafts, "record_only": profile.get("record_only") or []}


V1_SHORT_STAGES = ("WINDER", "OVEN", "PROCESS", "PACKING", "QC")


OLD_FORM_REJECT_STAGES = {"WINDER", "OVEN", "PROCESS"}
OLD_FORM_REJECT_COUNT_KEYS = {"WINDER": "reject_bamboo_count", "OVEN": "reject_bamboo_count", "PROCESS": "reject_qty"}


def _old_form_reject_reason(*, payload, stage, selected_stage, job_card, current_user):
    """Owner decision 4 (2026-11-01): rejected pieces on an old-form Winder, Oven or Process completion need a
    SCRAP ("Floor rejection") code: entry_snapshot.reject_reason_code (or rejection_code), note in
    reject_reason_note (or the old reject_reason text). The old "OT" is RJ-OTHER. The entry snapshot keeps
    reject_reason_code, reject_reason_label, reject_reason_note and reject_reason = "Label — note"."""
    if selected_stage not in OLD_FORM_REJECT_STAGES:
        return None
    entry = dict(stage.entry_snapshot or {})
    raw = payload.scrap_qty if payload.scrap_qty is not None else entry.get(OLD_FORM_REJECT_COUNT_KEYS[selected_stage])
    try:
        rejected = float(raw or 0)
    except (TypeError, ValueError):
        rejected = 0.0
    if rejected <= 0:
        return None
    code = str(entry.get("reject_reason_code") or (entry.get("rejection_code") if selected_stage != "PROCESS" else "") or "").strip().upper()
    code = "RJ-OTHER" if code == "OT" else code
    if "reject_reason_note" in entry or entry.get("reject_reason_label"):
        note = str(entry.get("reject_reason_note") or "").strip() or None
    else:
        old = str(entry.get("reject_reason") or "").strip()
        note = old if old and old.upper() != code else None
    from ..reasons import resolve_reason
    choice = resolve_reason(category="SCRAP", code=code, note=note, plant_id=job_card.plant_id, token=current_user.get("token"),
                            what=f"the {_plain_count(rejected)} rejected on {_stage_word(selected_stage)}")
    entry.update(reject_reason_code=choice.code, reject_reason_label=choice.label, reject_reason_note=choice.note, reject_reason=choice.text, rejection_code=choice.code)
    stage.entry_snapshot = entry
    return choice


def _old_form_override_choice(payload, job_card, current_user):
    """Owner decision 4 (2026-11-01): an old-form override (out of sequence, QC hold, capacity, card times,
    final QC) is an OVERRIDE code (+ note). A request with only override_reason text gets 422."""
    from ..reasons import resolve_reason
    return resolve_reason(category="OVERRIDE", code=getattr(payload, "override_reason_code", None), note=getattr(payload, "override_reason_note", None),
                          plant_id=job_card.plant_id, token=current_user.get("token"), what="the override")


def _old_form_short_completion(*, db, job_card, stage, segment, selected_stage, routing_stages, output_qty, reason_code, reason_note, current_user, reason=None):
    """Old-form stage completed below what it had to make (owner decision 2026-11-01): a reason and a
    Plant Manager / Admin / Owner are required, as for a batch-entry short close. Returns the short-close
    facts, or None when the stage made its plan."""
    if selected_stage not in V1_SHORT_STAGES:
        return None
    ppb = _pcs_per_bamboo_from_snapshot(job_card.spec_snapshot or {})
    done_before = sum(float(row.output_qty or 0.0) for row in _all_stage_segments(db, job_card.id, selected_stage) if row.status == "COMPLETED" and row.id != segment.id)
    total = done_before + float(output_qty or 0.0)
    effective = (stage.actuals_snapshot or {}).get("effective_target")
    plan = float(effective) if effective is not None else planned_in_stage_units(selected_stage, float(job_card.planned_qty or 0.0), ppb)
    index = routing_stages.index(selected_stage) if selected_stage in routing_stages else -1
    previous = routing_stages[index - 1] if index > 0 else None
    if previous and previous != "SLITTING":
        prior = db.query(JobCardStage).filter(JobCardStage.job_card_id == job_card.id, JobCardStage.stage_type == previous).first()
        if prior is not None and prior.status == "COMPLETED" and prior.output_qty is not None:
            passed = float(prior.output_qty or 0.0)
            if previous in BAMBOO_STAGES and selected_stage not in BAMBOO_STAGES and ppb:
                passed *= ppb
            plan = min(plan, passed)
    if total + 1e-6 >= plan:
        return None
    roles = set(current_user.get("roles") or [])
    if not roles & {"Owner", "Admin", "PlantManager"}:
        raise HTTPException(status_code=403, detail=f"{selected_stage.title()} made {total:,.0f} of {plan:,.0f}: completing it below plan needs a Plant Manager, Admin or Owner, with a reason.")
    # Owner decision 4 (2026-11-01): the reason is a STAGE_SHORT_CLOSE code (+ note). Nothing chosen: the form
    # is told to ask (409 SHORT_REASON_REQUIRED); free text alone is refused (422) by the reason check.
    if not str(reason_code or "").strip() and not str(reason or "").strip():
        raise HTTPException(status_code=409, detail={"code": "SHORT_REASON_REQUIRED", "message": f"{selected_stage.title()} made {total:,.0f} of {plan:,.0f}: completing now is a short close. Choose why it closes short; the balance goes back to the order.", "made": total, "plan": plan})
    from ..reasons import resolve_reason
    choice = resolve_reason(category="STAGE_SHORT_CLOSE", code=reason_code, note=reason_note, plant_id=job_card.plant_id,
                            token=current_user.get("token"), what=f"completing {selected_stage.title()} short")
    return {"good": total, "target": plan, "reason": choice.text, "reason_code": choice.code, "reason_label": choice.label, "reason_note": choice.note}


@router.post("/job-cards/{job_card_id}/stage-output", response_model=StageActionResponse)
def capture_stage_output(
    job_card_id: uuid.UUID,
    payload: StageOutputPayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin", "PlantManager", "Operator"])),
):
    plant_uuid = _to_uuid(plant_id)
    save_mode = payload.save_mode or "complete"
    token = current_user.get("token", "")
    actor_role = _current_actor_role(current_user)
    job_card = (
        db.query(JobCard)
        .filter(
            JobCard.id == job_card_id,
            JobCard.plant_id == plant_uuid,
        )
        .first()
    )
    if not job_card:
        raise HTTPException(status_code=404, detail="Job card not found")
    if job_card.status in ["COMPLETED", "CANCELLED"] or job_card.current_stage == "DONE":
        raise HTTPException(status_code=400, detail="Job card is not in executable state")
    if save_mode == "complete" and (payload.end_time or payload.start_time):
        # Old-form stage outputs carry their own times: one dated inside a CLOSED month is refused like
        # a V2 floor entry (spec 2.5). Without times the output is dated now, which is never closed.
        from ..services.consumption import ist_day as _ist_day
        from .entries import validate_books_day

        validate_books_day(db, job_card.plant_id, _ist_day(payload.end_time or payload.start_time))
    quality_checks_payload = dict(payload.quality_checks or {})
    if missing_qc_setup_blocks_checkpoint(job_card.spec_snapshot or {}) and (
        save_mode == "complete" or any(
            key not in {"reasons", "sample_id", "samples", "entry_mode", "checkpoint"}
            and value not in (None, "", [], {})
            for key, value in quality_checks_payload.items()
        )
    ):
        raise HTTPException(
            status_code=409,
            detail=missing_qc_setup_detail(job_card.spec_snapshot or {}),
        )

    # P1.2 / QCT-057 — Active QC hold gates stage advancement, not physical
    # output recording. Record actuals as restricted QC_HOLD; do not 409 the form
    # on the held/current stage. PlantManager+ may override to advance.
    active_holds = (
        db.query(QualityHold)
        .filter(
            QualityHold.job_card_id == job_card.id,
            QualityHold.status.in_(list(QC_BLOCKING_STATUSES)),
        )
        .all()
    )
    movement_holds = _movement_blocking_holds(db, active_holds)
    # Owner decision 4 (2026-11-01): an override is an OVERRIDE code from Masters › Reason codes (+ note);
    # override_reason keeps the "Label — note" text everywhere it was stored. Free text alone is refused.
    override_requested = bool(str(getattr(payload, "override_reason", None) or "").strip() or str(getattr(payload, "override_reason_code", None) or "").strip())
    if actor_role == "Operator" and override_requested:
        raise HTTPException(status_code=403, detail="Operator cannot use override_reason")
    override_choice = _old_form_override_choice(payload, job_card, current_user) if override_requested else None
    override_reason = override_choice.text if override_choice else ""
    if override_reason:
        _enforce_non_waivable_hold_override(db, active_holds)
    qc_hold_override_roles = {"Owner", "Admin", "PlantManager"}
    if movement_holds and override_reason and actor_role not in qc_hold_override_roles:
        raise HTTPException(
            status_code=403,
            detail="Only Owner, Admin, or PlantManager can override an active QC hold.",
        )

    if (job_card.spec_snapshot or {}).get("entry_model") == "V2" and str(payload.stage or job_card.current_stage).upper() != "SLITTING":
        raise HTTPException(409, {"code": "CLIENT_UPGRADE_REQUIRED", "message": "Use continuous entries for this card"})
    selected_stage = payload.stage or job_card.current_stage
    selected_stage = _normalize_stage(selected_stage)
    instrument_readings = dict(quality_checks_payload)
    has_qc_measurements = any(
        str(key).strip().lower()
        not in {
            "reasons",
            "sample_id",
            "samples",
            "entry_mode",
            "checkpoint",
            "oven_checkpoint",
            "instrument",
            "instrument_id",
            "instrument_status",
            "calibration_status",
            "calibration_due",
            "calibration_certificate",
            "calibration_evidence",
            "evidence_ref",
            "instrument_evidence",
        }
        and value not in (None, "", [], {})
        for key, value in instrument_readings.items()
    )
    if has_qc_measurements:
        instrument_state = instrument_readiness_for_snapshot(
            job_card.spec_snapshot or {},
            selected_stage,
            instrument_readings,
        )
        if instrument_state.get("required") and not instrument_state.get("ready"):
            raise HTTPException(
                status_code=409,
                detail=instrument_not_ready_detail(instrument_state),
            )
    if movement_holds and not override_reason:
        hold_stages = {str(hold.stage_type or "").upper() for hold in movement_holds}
        current = str(job_card.current_stage or "").upper()
        if selected_stage not in hold_stages and selected_stage != current:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "JOB_HAS_ACTIVE_QC_HOLD",
                    "message": (
                        f"Job has {len(movement_holds)} active QC hold(s) blocking stage advancement. "
                        "Physical output on the held stage is recorded as restricted. "
                        "Release the hold(s) or provide an override_reason (PlantManager+ only) to advance."
                    ),
                    "holds": _active_hold_summaries(movement_holds),
                },
            )
    if actor_role == "Operator" and selected_stage != job_card.current_stage:
        raise HTTPException(status_code=403, detail="Operator can only enter data for the current stage")
    routing_stages = list((job_card.routing_snapshot or {}).get("stages") or _routing_stages_from_snapshot(job_card.spec_snapshot or {}))
    if selected_stage not in routing_stages:
        raise HTTPException(status_code=400, detail="Selected stage is not active for this job card")

    stage = (
        db.query(JobCardStage)
        .filter(
            JobCardStage.job_card_id == job_card.id,
            JobCardStage.stage_type == selected_stage,
        )
        .first()
    )
    if not stage:
        raise HTTPException(status_code=400, detail="Selected stage row is missing")
    if stage.status == "COMPLETED":
        if save_mode == "draft":
            raise HTTPException(status_code=400, detail="Completed stage cannot be edited")
        raise HTTPException(status_code=400, detail="Duplicate output entry is not allowed for this stage")
    from .missed_slots import restore_missed_slot_for_late_entry

    # A late entry for a slot that went back to the queue returns the card to the slot it ran in; that run
    # counts as planned (late entry), not as run before planning.
    restored_late_slot = restore_missed_slot_for_late_entry(db, job_card, selected_stage, current_user.get("sub"), actor_role)
    # The plan never makes the floor pick a slot (client 2026-10-26): with several open slots the entry
    # goes to the one on its own date and shift, else the earliest; a completed stage closes them all.
    open_capture_segments = _open_stage_segments(db, job_card.id, selected_stage)
    if payload.segment_id is None and len(open_capture_segments) > 1:
        moment = payload.end_time or payload.start_time
        entry_day = (moment.astimezone(PLANT_TIMEZONE).date() if moment.tzinfo else moment.date()) if moment else _plant_today()
        entry_shift = payload.shift_code
        same = [row for row in open_capture_segments if row.plan_date == entry_day and (row.shift_code or None) == entry_shift]
        segment = same[0] if same else min(open_capture_segments, key=lambda row: (row.plan_date or date.max, row.shift_code or "~", row.sequence_no or 0))
    else:
        segment = _resolve_active_segment(
            db,
            job_card=job_card,
            stage=selected_stage,
            segment_id=payload.segment_id,
        )
    # The old form always sends the machine the stage ran on (preselected to the planned or release machine).
    # Planning never blocks the floor (client 2026-10-25/26), so an Operator may name it, as on the new floor
    # forms: the same machine changes nothing, an unplanned stage takes it, and another machine than the planned
    # one is saved and flagged for the owner (fixed 2026-10-28: an Operator could never complete an old-form stage).
    planned_machine_id = segment.machine_id or stage.machine_id
    old_form_machine_changed = (
        # segment_id lets Reports › Plan vs actual keep the planned machine (the slot follows the machine used).
        {"from": str(planned_machine_id), "to": str(payload.machine_id), "segment_id": str(segment.id)}
        if payload.machine_id is not None and planned_machine_id and str(payload.machine_id) != str(planned_machine_id)
        else None
    )
    if actor_role == "Operator" and override_requested:
        raise HTTPException(status_code=403, detail="Operator cannot use override_reason")

    machine_warnings: list[str] = []
    if payload.machine_id is not None:
        machine = _fetch_machine(payload.machine_id, current_user.get("token", ""), plant_id)
        if selected_stage == "PACKING":
            _validate_machine_presence_for_packing(machine, plant_id)
        else:
            capability_warning = _validate_machine_compatibility(
                machine=machine,
                stage=selected_stage,
                spec_snapshot=job_card.spec_snapshot,
                plant_id=plant_id,
            )
            if capability_warning:
                machine_warnings.append(capability_warning)
        stage.machine_id = payload.machine_id
        segment.machine_id = payload.machine_id

    # Client rule 2026-10-25: a stage can be entered before the planner places it. The stage takes
    # the machine and shift written on the card and today's date as its slot; the run is flagged.
    unscheduled_entry = None
    planned_slot = None
    if selected_stage in {"SLITTING", "WINDER", "OVEN", "PROCESS"}:
        gate = _planner_gate_context(current_stage=selected_stage, active_stage=stage, active_segment=segment)
        # "Before planning" only when the stage has no slot at all; an entry on another day keeps the plan
        # and is matched to it as earlier / later (client 2026-10-26).
        if segment.machine_id and segment.plan_date and segment.shift_code:
            gate = {**gate, "planner_gate_ready": True}
        if (gate["planner_gate_ready"] or restored_late_slot) and segment.plan_date:
            planned_slot = {"plan_date": segment.plan_date.isoformat(), "shift_code": segment.shift_code, "machine_id": str(segment.machine_id) if segment.machine_id else None}
        if not gate["planner_gate_ready"] and not restored_late_slot:
            # The business day of the running shift (shift rule): 01:30 IST is Shift B of the day before.
            entry_shift = payload.shift_code or segment.shift_code or stage.shift_code or shift_slot()[1]
            today_local = shift_business_date(entry_shift)
            unscheduled_entry = {
                "reason": gate["planner_gate_reason"],
                "placed_on": today_local.isoformat(),
                "shift_code": entry_shift,
                "machine_id": str(segment.machine_id or stage.machine_id) if (segment.machine_id or stage.machine_id) else None,
                "planned": {"plan_date": segment.plan_date.isoformat() if segment.plan_date else None, "shift_code": segment.shift_code, "machine_id": str(segment.machine_id) if segment.machine_id else None},
            }
            segment.plan_date = today_local
            stage.plan_date = today_local
            if entry_shift:
                segment.shift_code = entry_shift
                stage.shift_code = entry_shift
            if segment.machine_id and segment.status in ("QUEUED", "PLANNED"):
                segment.status = "ASSIGNED"

    # Validate card times before touching any stage state.
    override_reason_for_times = override_reason or None
    now = datetime.utcnow()
    card_start = _parse_execution_timestamp(payload.start_time)
    card_end = _parse_execution_timestamp(payload.end_time)
    time_record, time_warnings = _reconcile_card_times(
        stage=selected_stage,
        save_mode=save_mode,
        card_start=card_start,
        card_end=card_end,
        now=now,
        job_card_created_at=job_card.created_at,
        override_reason=override_reason_for_times,
    )
    # Odd card times stay on the reconciliation record (with a warning) but never become the
    # stage's actual timestamps: a future or reversed time falls back to the entry time.
    if card_start and card_start > now + FUTURE_TIME_TOLERANCE:
        card_start = None
    if card_end and card_end > now + FUTURE_TIME_TOLERANCE:
        card_end = None
    if card_start and card_end and card_end < card_start:
        card_end = None

    before_payload = {
        "status": stage.status,
        "segment_status": segment.status,
        "segment_id": str(segment.id),
        "machine_id": str(stage.machine_id) if stage.machine_id else None,
        "input_qty": stage.input_qty,
        "output_qty": stage.output_qty,
        "scrap_qty": stage.scrap_qty,
        "location_id": str(stage.location_id) if stage.location_id else None,
    }
    previous_actuals = dict(stage.actuals_snapshot or {})
    stage.entry_snapshot = _canonicalize_entry_snapshot(selected_stage, payload.entry_snapshot or {})
    # Keep the card's literal wall-clock text if the client sent it; the
    # normalised UTC value lives on segment/stage actual_start/actual_end.
    if payload.start_time is not None and not stage.entry_snapshot.get("start_time"):
        stage.entry_snapshot["start_time"] = payload.start_time.isoformat()
    if payload.end_time is not None and not stage.entry_snapshot.get("end_time"):
        stage.entry_snapshot["end_time"] = payload.end_time.isoformat()
    if payload.shift_code and not stage.entry_snapshot.get("shift_code"):
        stage.entry_snapshot["shift_code"] = payload.shift_code
    stage.actuals_snapshot = payload.actuals or {}
    if unscheduled_entry or previous_actuals.get("unscheduled_entry"):
        stage.actuals_snapshot = {**stage.actuals_snapshot, "unscheduled_entry": unscheduled_entry or previous_actuals.get("unscheduled_entry")}
    if planned_slot or previous_actuals.get("planned_slot"):
        stage.actuals_snapshot = {**stage.actuals_snapshot, "planned_slot": previous_actuals.get("planned_slot") or planned_slot}
    if old_form_machine_changed or previous_actuals.get("machine_changed"):
        # Run on another machine than planned: saved, flagged for the owner (as on the new floor forms).
        stage.actuals_snapshot = {**stage.actuals_snapshot, "machine_changed": old_form_machine_changed or previous_actuals.get("machine_changed")}
    if active_holds and not override_reason:
        stage.actuals_snapshot = _restricted_stock_actuals(stage.actuals_snapshot)
    quality_checks = dict(payload.quality_checks or {})
    if getattr(payload, "entry_mode", None):
        quality_checks.setdefault("entry_mode", payload.entry_mode)
    stage.quality_checks = quality_checks
    stage.material_allocations = list(payload.material_allocations or [])
    if payload.location_id is not None:
        stage.location_id = payload.location_id

    if payload.input_qty is not None:
        stage.input_qty = payload.input_qty
        segment.input_qty = payload.input_qty

    if payload.remarks is not None:
        stage.remarks = payload.remarks

    if payload.reel_issue_ids:
        stage.reel_issue_ids = [str(value) for value in payload.reel_issue_ids]
    override_reason = override_reason or None
    all_stage_rows = (
        db.query(JobCardStage)
        .filter(JobCardStage.job_card_id == job_card.id)
        .all()
    )

    time_record["segment_id"] = str(segment.id)
    time_record["entered_by"] = current_user.get("sub")
    reconciliation_log = [
        row
        for row in list(previous_actuals.get("time_reconciliation_log") or [])
        if isinstance(row, dict)
    ][-(TIME_RECONCILIATION_LOG_LIMIT - 1):] + [time_record]
    stage.actuals_snapshot = {
        **(stage.actuals_snapshot or {}),
        "time_reconciliation": time_record,
        "time_reconciliation_log": reconciliation_log,
    }
    # A card time always wins over an earlier draft's system timestamp.
    actual_start_value = card_start or segment.started_at or stage.actual_start or now
    actual_end_value = card_end
    stage.entered_by = current_user.get("sub")
    stage.entered_at = now

    if save_mode == "draft":
        if card_start or not segment.started_at:
            segment.started_at = actual_start_value
        segment.status = "RUNNING"
        stage.actual_start = stage.actual_start or segment.started_at
        _sync_stage_row_from_segments(stage, _all_stage_segments(db, job_card.id, selected_stage))
        if payload.output_qty is not None:
            stage.output_qty = float(payload.output_qty)
            segment.output_qty = float(payload.output_qty)
        if payload.scrap_qty is not None:
            stage.scrap_qty = float(payload.scrap_qty)
            segment.scrap_qty = float(payload.scrap_qty)
        if active_holds and not override_reason and selected_stage == "PACKING":
            _sync_packing_record(
                db=db,
                plant_id=plant_uuid,
                job_card=job_card,
                stage=stage,
                current_user=current_user,
            )
        job_card.status = "IN_PROGRESS"
        job_card.current_stage = selected_stage
        hold_warnings = (
            [
                "Physical output recorded as restricted pending quality review.",
                "Failed quantity is not unrestricted good stock.",
            ]
            if active_holds and not override_reason
            else []
        )
        _record_audit_event(
            db=db,
            plant_id=plant_uuid,
            entity_type="job_card_stage",
            entity_id=stage.id,
            action="draft_saved",
            actor_id=current_user.get("sub"),
            actor_role=actor_role,
            job_card_id=job_card.id,
            payload={
                "stage": selected_stage,
                "save_mode": save_mode,
                "location_id": str(stage.location_id) if stage.location_id else None,
                "quality_hold_ids": [str(hold.id) for hold in active_holds],
                "time_reconciliation": time_record,
            },
            before_payload=before_payload,
            after_payload={
                "status": stage.status,
                "machine_id": str(stage.machine_id) if stage.machine_id else None,
                "input_qty": stage.input_qty,
                "output_qty": stage.output_qty,
                "scrap_qty": stage.scrap_qty,
                "location_id": str(stage.location_id) if stage.location_id else None,
                "stock_status": (stage.actuals_snapshot or {}).get("stock_status"),
            },
        )
        db.commit()
        db.refresh(job_card)
        db.refresh(stage)
        return StageActionResponse(
            message=(
                "Physical output recorded as restricted pending quality review"
                if hold_warnings
                else "Stage draft saved"
            ),
            job_card_id=job_card.id,
            stage=selected_stage,
            segment_id=segment.id,
            job_card_status=job_card.status,
            current_stage=job_card.current_stage,
            save_mode=save_mode,
            stage_status=stage.status,
            remaining_open_segments=len(_open_stage_segments(db, job_card.id, selected_stage)),
            entry_saved=True,
            warnings=hold_warnings + machine_warnings + time_warnings,
            reel_issue_ids=[str(value) for value in (stage.reel_issue_ids or [])],
            quality_hold_ids=[str(hold.id) for hold in active_holds],
        )

    if payload.output_qty is None:
        raise HTTPException(status_code=400, detail="output_qty is required when save_mode is complete")
    if selected_stage == "DISPATCH":
        raise HTTPException(
            status_code=400,
            detail="Dispatch completion is sealed from the dispatch module so inventory and sales stay synchronized",
        )

    if active_holds and not override_reason:
        if not segment.started_at:
            segment.started_at = actual_start_value
        segment.status = "RUNNING"
        segment.output_qty = float(payload.output_qty or 0.0)
        segment.scrap_qty = float(payload.scrap_qty or 0.0)
        if payload.input_qty is not None:
            segment.input_qty = payload.input_qty
        stage.actual_start = stage.actual_start or segment.started_at
        _sync_stage_row_from_segments(stage, _all_stage_segments(db, job_card.id, selected_stage))
        stage.output_qty = float(payload.output_qty or 0.0)
        stage.scrap_qty = float(payload.scrap_qty or 0.0)
        stage.actuals_snapshot = _restricted_stock_actuals(stage.actuals_snapshot)
        packing_record = None
        if selected_stage == "PACKING":
            packing_record = _sync_packing_record(
                db=db,
                plant_id=plant_uuid,
                job_card=job_card,
                stage=stage,
                current_user=current_user,
            )
        job_card.status = "IN_PROGRESS"
        warnings = [
            "Physical output recorded as restricted pending quality review.",
            "Failed quantity is not unrestricted good stock.",
        ]
        _record_audit_event(
            db=db,
            plant_id=plant_uuid,
            entity_type="job_card_stage",
            entity_id=stage.id,
            action="physical_output_recorded_restricted",
            actor_id=current_user.get("sub"),
            actor_role=actor_role,
            job_card_id=job_card.id,
            payload={
                "stage": selected_stage,
                "save_mode": save_mode,
                "quality_hold_ids": [str(hold.id) for hold in active_holds],
                "location_id": str(stage.location_id) if stage.location_id else None,
                "packing_record_id": str(packing_record.id) if packing_record else None,
                "stock_status": "QC_HOLD",
            },
            before_payload=before_payload,
            after_payload={
                "status": stage.status,
                "machine_id": str(stage.machine_id) if stage.machine_id else None,
                "input_qty": stage.input_qty,
                "output_qty": stage.output_qty,
                "scrap_qty": stage.scrap_qty,
                "location_id": str(stage.location_id) if stage.location_id else None,
                "stock_status": (stage.actuals_snapshot or {}).get("stock_status"),
            },
        )
        db.commit()
        db.refresh(job_card)
        db.refresh(stage)
        return StageActionResponse(
            message="Physical output recorded as restricted pending quality review",
            job_card_id=job_card.id,
            stage=selected_stage,
            segment_id=segment.id,
            job_card_status=job_card.status,
            current_stage=job_card.current_stage,
            save_mode=save_mode,
            stage_status=stage.status,
            remaining_open_segments=len(_open_stage_segments(db, job_card.id, selected_stage)),
            entry_saved=True,
            warnings=warnings + machine_warnings + time_warnings,
            reel_issue_ids=[str(value) for value in (stage.reel_issue_ids or [])],
            quality_hold_ids=[str(hold.id) for hold in active_holds],
        )

    selected_index = routing_stages.index(selected_stage)
    prior_incomplete: list[str] = []
    for prior_stage in routing_stages[:selected_index]:
        prior_row = next((row for row in all_stage_rows if row.stage_type == prior_stage), None)
        if prior_row and prior_row.status != "COMPLETED":
            prior_incomplete.append(prior_stage)
    if prior_incomplete and not override_reason:
        raise HTTPException(
            status_code=409,
            detail=f"Cannot complete {selected_stage} before {', '.join(prior_incomplete)}. Provide override_reason to continue.",
        )
    # Reels and coils go to the floor by shift, never to a card (client rule 2026-10-18), so a winding
    # close does not need a linked reel issue; paper is settled by the month-end stock count.
    # At least 2 readings per required check before Winder, Oven, Process or Final QC closes, as on batch-entry cards. No
    # override skips it; an old-form card that truly cannot be measured is force-closed from the manager.
    readings_short = _old_form_readings_short(
        db=db,
        plant_id=plant_uuid,
        job_card=job_card,
        selected_stage=selected_stage,
        quality_checks=payload.quality_checks or {},
    )
    if readings_short:
        raise HTTPException(status_code=409, detail=_old_form_readings_short_detail(selected_stage, readings_short))
    final_qc_flags = _enforce_stage_quality_gate(
        db=db,
        plant_id=plant_uuid,
        job_card=job_card,
        selected_stage=selected_stage,
        quality_checks=payload.quality_checks or {},
        override_reason=override_reason,
        actor_role=actor_role,
    )
    _old_form_reject_reason(payload=payload, stage=stage, selected_stage=selected_stage, job_card=job_card, current_user=current_user)
    _validate_stage_completion_payload(
        selected_stage=selected_stage,
        payload=payload,
        stage=stage,
    )
    if override_reason:
        stage.actuals_snapshot = {
            **(stage.actuals_snapshot or {}),
            "override_reason": override_reason,
            "override_reason_code": override_choice.code if override_choice else None,
            "override_reason_label": override_choice.label if override_choice else None,
            "override_reason_note": override_choice.note if override_choice else None,
            "override_stage": selected_stage,
            "override_ts": now.isoformat(),
        }
    old_form_card = (job_card.spec_snapshot or {}).get("entry_model") != "V2"
    stage_qc_flags = final_qc_flags
    if not stage_qc_flags and old_form_card and selected_stage in OLD_FORM_FLAG_STAGES and selected_stage != FINAL_SPEC_QC_STAGE and payload.quality_checks:
        stage_qc_flags = _stage_sample_failures(selected_stage, job_card.spec_snapshot or {}, dict(payload.quality_checks or {})) or None
    old_form_flag_warnings = _old_form_stage_flags(
        stage=stage,
        selected_stage=selected_stage,
        payload=payload,
        all_stage_rows=all_stage_rows,
        spec_snapshot=job_card.spec_snapshot or {},
        final_qc_flags=stage_qc_flags,
        now=now,
    )

    machine_for_capacity: Optional[dict[str, Any]] = None
    if selected_stage in STAGE_TO_MACHINE_DEPARTMENT and selected_stage != "PACKING":
        effective_machine_id = payload.machine_id or segment.machine_id or stage.machine_id
        if effective_machine_id is None:
            raise HTTPException(
                status_code=400,
                detail=f"{selected_stage} stage requires machine selection at execution or planning time",
            )
        stage.machine_id = effective_machine_id
        segment.machine_id = effective_machine_id
        machine_for_capacity = _fetch_machine(effective_machine_id, token, plant_id)
        capability_warning = _validate_machine_compatibility(
            machine=machine_for_capacity,
            stage=selected_stage,
            spec_snapshot=job_card.spec_snapshot,
            plant_id=plant_id,
        )
        if capability_warning and capability_warning not in machine_warnings:
            machine_warnings.append(capability_warning)
        _validate_execution_capacity(
            db=db,
            stage_row=stage,
            stage=selected_stage,
            machine=machine_for_capacity,
            output_qty=float(payload.output_qty or 0.0),
            entry_snapshot=stage.entry_snapshot or {},
            reference_time=actual_end_value or actual_start_value,
            card_cycle_hours=(
                time_record["cycle_time_minutes"] / 60.0
                if time_record.get("cycle_time_minutes") is not None
                else None
            ),
            override_reason=override_reason,
            warnings=time_warnings,
        )

    # Completing the stage closes every open part of its plan, so the output is checked against them all.
    stage_open_parts = [row for row in _open_stage_segments(db, job_card.id, selected_stage) if row.id != segment.id] if save_mode == "complete" else []
    segment_planned = planned_in_stage_units(
        selected_stage,
        float(segment.planned_qty or 0.0) + sum(float(row.planned_qty or 0.0) for row in stage_open_parts),
        _pcs_per_bamboo_from_snapshot(job_card.spec_snapshot or {}),
    )
    if segment_planned > 0 and not within_output_tolerance(segment_planned, float(payload.output_qty or 0.0)) and not override_reason:
        raise HTTPException(
            status_code=409,
            detail=(
                f"{selected_stage} output {float(payload.output_qty or 0.0):,.0f} is more than +{int(OUTPUT_TOLERANCE * 100)}% "
                f"over the planned {segment_planned:,.0f}{' for this stage' if stage_open_parts else ' for this shift'}. Add an override reason if this is real."
            ),
        )
    v1_short = _old_form_short_completion(
        db=db, job_card=job_card, stage=stage, segment=segment, selected_stage=selected_stage, routing_stages=routing_stages,
        output_qty=float(payload.output_qty or 0.0), reason_code=getattr(payload, "short_reason_code", None),
        reason_note=getattr(payload, "short_reason_note", None), reason=getattr(payload, "short_reason", None), current_user=current_user,
    ) if save_mode == "complete" else None
    segment.started_at = actual_start_value
    segment.completed_at = actual_end_value or now
    segment.input_qty = payload.input_qty if payload.input_qty is not None else segment.input_qty
    segment.output_qty = float(payload.output_qty or 0.0)
    segment.scrap_qty = float(payload.scrap_qty or 0.0)
    segment.status = "COMPLETED"
    for other in _open_stage_segments(db, job_card.id, selected_stage):
        if other.id != segment.id:
            other.status = "COMPLETED"
            other.completed_at = segment.completed_at
    # The session does not autoflush; without this the open-segment queries
    # below still see this segment as open, so the next-stage handover
    # (input qty, default plan date/shift, segment creation) is skipped.
    db.flush()
    if stage.input_qty is None and stage.actuals_snapshot.get("input_qty") is not None:
        try:
            stage.input_qty = float(stage.actuals_snapshot.get("input_qty"))
        except (TypeError, ValueError):
            pass
    _sync_stage_row_from_segments(stage, _all_stage_segments(db, job_card.id, selected_stage))

    # Old-form (V1) stage QC: out-of-band readings are saved and flagged, never held (as on V2 cards).
    flag_not_hold = old_form_card and selected_stage in OLD_FORM_FLAG_STAGES
    earlier_inspection_ids = {
        row.id for row in _quality_inspections_for_stage(db, job_card.id, selected_stage, plant_uuid)
    } if flag_not_hold else set()
    earlier_hold_ids = {
        row.id for row in db.query(QualityHold).filter(QualityHold.job_card_id == job_card.id).all()
    } if flag_not_hold else set()
    quality_holds = _sync_quality_artifacts(
        db=db,
        plant_id=plant_uuid,
        job_card=job_card,
        stage=stage,
        selected_stage=selected_stage,
        current_user=current_user,
    )
    if flag_not_hold:
        quality_holds, flagged_now = _flag_not_hold_old_form_qc(
            db=db,
            job_card=job_card,
            plant_id=plant_uuid,
            selected_stage=selected_stage,
            quality_holds=quality_holds,
            earlier_inspection_ids=earlier_inspection_ids,
            earlier_hold_ids=earlier_hold_ids,
        )
        if flagged_now and not stage_qc_flags:
            # The inspection found a reading out of band that the pre-check did not: flag it the same way.
            old_form_flag_warnings.extend(
                _set_old_form_qc_flag(stage=stage, selected_stage=selected_stage, flags=flagged_now, now=now)
            )
    if quality_holds:
        stage.remarks = (
            f"{stage.remarks}\n" if stage.remarks else ""
        ) + "Progression blocked until active quality hold is released."
    packing_record = _sync_packing_record(
        db=db,
        plant_id=plant_uuid,
        job_card=job_card,
        stage=stage,
        current_user=current_user,
    )
    if selected_stage == FINAL_SPEC_QC_STAGE and packing_record is None:
        packing_record = db.query(PackingRecord).filter(PackingRecord.job_card_id == job_card.id).first()
    if selected_stage in {"PACKING", "QC"} and stage.status == "COMPLETED":
        _upsert_monthly_provisional_theory(
            db=db,
            job_card=job_card,
            selected_stage=selected_stage,
            token=token,
            plant_id=plant_id,
            current_user=current_user,
        )
    final_qc_ready = bool(final_qc_flags) or _final_spec_qc_passed(
        db=db,
        plant_id=plant_uuid,
        job_card=job_card,
        inline_quality_checks=stage.quality_checks or {},
        inline_stage=selected_stage,
    )
    if _stage_allows_fg_inward(selected_stage=selected_stage, final_qc_ready=final_qc_ready) and stage.status == "COMPLETED":
        fg_stage_for_posting = stage
        if selected_stage == FINAL_SPEC_QC_STAGE:
            fg_stage_for_posting = next((row for row in all_stage_rows if row.stage_type == "PACKING"), stage)
        fg_inward_result = _post_fg_inward_if_configured(
            job_card=job_card,
            final_stage_row=fg_stage_for_posting,
            packing_record=packing_record,
            token=token,
            plant_id=plant_id,
        )
        _apply_fg_inward_snapshot(packing_record, fg_inward_result)

    remaining_open_segments = len(_open_stage_segments(db, job_card.id, selected_stage))
    if remaining_open_segments == 0 and not quality_holds:
        next_stage = _next_stage(selected_stage, routing_stages)
        if next_stage != "DONE":
            next_stage_row = (
                db.query(JobCardStage)
                .filter(
                    JobCardStage.job_card_id == job_card.id,
                    JobCardStage.stage_type == next_stage,
                )
                .first()
            )
            if next_stage_row:
                next_stage_row.plan_date = next_stage_row.plan_date or stage.plan_date or _default_plan_date_from_snapshot(job_card.spec_snapshot or {})
                next_stage_row.shift_code = next_stage_row.shift_code or stage.shift_code or (
                    "SHIFT_A" if next_stage in {"QC", "DISPATCH"} else None
                )
                next_stage_row.required_capacity = _required_capacity_for_job(
                    stage=next_stage,
                    planned_qty=float(job_card.planned_qty or 0.0),
                    spec_snapshot=job_card.spec_snapshot or {},
                )
                if next_stage_row.input_qty is None:
                    next_stage_row.input_qty = float(stage.output_qty or 0.0)
                next_segments = _all_stage_segments(db, job_card.id, next_stage)
                if not next_segments:
                    _append_stage_segment(
                        db=db,
                        job_card=job_card,
                        stage_row=next_stage_row,
                        machine_id=next_stage_row.machine_id,
                        plan_date=next_stage_row.plan_date,
                        shift_code=next_stage_row.shift_code if next_stage_row.machine_id or next_stage in {"QC", "DISPATCH"} else None,
                        planned_qty=float(job_card.planned_qty or 0.0),
                        required_capacity=float(next_stage_row.required_capacity or 0.0),
                        split_source="NONE",
                        split_parent_segment_id=None,
                        status=_queue_status_for_stage(next_stage_row.machine_id),
                    )
                    next_segments = _all_stage_segments(db, job_card.id, next_stage)
                _sync_stage_row_from_segments(next_stage_row, next_segments)

    if v1_short:
        # Old-form card completed below plan: the balance goes back to the order and the stages after it
        # are cut to what was made (the same rule as a batch-entry short close).
        from ..short_close import apply_short_close
        db.flush()
        apply_short_close(db, job_card, selected_stage, stage, good=v1_short["good"], target=v1_short["target"], routing=routing_stages,
                          ppb=_pcs_per_bamboo_from_snapshot(job_card.spec_snapshot or {}), reason=v1_short["reason"], user=current_user,
                          reason_code=v1_short.get("reason_code"), reason_label=v1_short.get("reason_label"), reason_note=v1_short.get("reason_note"))
    all_stages = (
        db.query(JobCardStage)
        .filter(JobCardStage.job_card_id == job_card.id)
        .all()
    )
    derived_stage, derived_status = _derive_job_current_stage_and_status(all_stages)
    job_card.current_stage = derived_stage
    job_card.status = derived_status
    if derived_status == "COMPLETED":
        sales_order = db.query(SalesOrder).filter(SalesOrder.id == job_card.sales_order_id).first()
        if sales_order:
            _update_sales_order_completion(db, sales_order)
        final_packing = next((row for row in all_stages if row.stage_type == "PACKING"), None)
        if (
            final_packing
            and final_packing.status == "COMPLETED"
            and packing_record
            and final_qc_ready
            and not (packing_record.snapshot or {}).get("inventory_transaction_id")
        ):
            fg_inward_result = _post_fg_inward_if_configured(
                job_card=job_card,
                final_stage_row=final_packing,
                packing_record=packing_record,
                token=token,
                plant_id=plant_id,
            )
            _apply_fg_inward_snapshot(packing_record, fg_inward_result)

    physical_tool_asset_ids: list[str] = []
    if save_mode == "complete":
        physical_tool_asset_ids = _record_physical_tool_usage(
            stage=stage,
            segment=segment,
            job_card=job_card,
            selected_stage=selected_stage,
            token=token,
            plant_id=plant_id,
            current_user=current_user,
        )

    _record_audit_event(
        db=db,
        plant_id=plant_uuid,
        entity_type="job_card_stage",
        entity_id=stage.id,
        action="completed" if save_mode == "complete" else "draft_saved",
        actor_id=current_user.get("sub"),
        actor_role=actor_role,
        job_card_id=job_card.id,
        payload={
            "stage": selected_stage,
            "save_mode": save_mode,
            "quality_hold_ids": [str(hold.id) for hold in quality_holds],
            "location_id": str(stage.location_id) if stage.location_id else None,
            "packing_record_id": str(packing_record.id) if packing_record else None,
            "override_reason": override_reason,
            "override_reason_code": override_choice.code if override_choice else None,
            "override_reason_label": override_choice.label if override_choice else None,
            "prior_incomplete": prior_incomplete,
            "physical_tool_asset_ids": physical_tool_asset_ids,
            "time_reconciliation": time_record,
        },
        before_payload=before_payload,
        after_payload={
            "status": stage.status,
            "machine_id": str(stage.machine_id) if stage.machine_id else None,
            "input_qty": stage.input_qty,
            "output_qty": stage.output_qty,
            "scrap_qty": stage.scrap_qty,
            "location_id": str(stage.location_id) if stage.location_id else None,
        },
    )

    db.commit()
    db.refresh(job_card)
    return StageActionResponse(
        message="Stage output captured with supervisor override" if override_reason else "Stage output captured",
        job_card_id=job_card.id,
        stage=selected_stage,
        segment_id=segment.id,
        job_card_status=job_card.status,
        current_stage=job_card.current_stage,
        save_mode=save_mode,
        stage_status=stage.status,
        remaining_open_segments=remaining_open_segments,
        entry_saved=True,
        override_used=bool(override_reason),
        override_reason=override_reason,
        warnings=old_form_flag_warnings + machine_warnings + time_warnings,
        reel_issue_ids=[str(value) for value in (stage.reel_issue_ids or [])],
        quality_hold_ids=[str(hold.id) for hold in quality_holds],
    )
