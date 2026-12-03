"""Controlled Job Card Log Editing — Owner-Approved with Two Strict Windows.

Rules enforced directly in code (verified against live TubeOS architecture):
1. Two Edit Windows (only while the entry's month books are OPEN):
   - WITHIN_7_DAYS    : now_utc <= (entry.submitted_at or entry.created_at) + 7 days
   - OPEN_STOCK_COUNT : age > 7 days, re-opened ONLY while a MONTH_END Stock Count
                        for that entry's month (YYYY-MM) is DRAFT or SUBMITTED in Inventory.
2. Strict Governance:
   - Non-Owner roles submit a JobCardEditRequest (status = PENDING_OWNER) with mandatory reason.
   - Only an actual Owner (role "Owner") can approve or reject requests.
   - Owner self-edit: Owner may set `apply_immediately=True` to execute in 1 step after viewing
     the live Impact Preview (still logged identically in job_card_edit_requests + EntryRevision).
3. Bundled Multi-Stage Support:
   - One request may edit 1 or multiple StageEntries across WINDER / OVEN / PROCESS on the same
     Job Card atomically (so upstream->downstream mistakes fix together in one Owner approval).
4. Full 8-Layer Atomic Reversal & Re-Application:
   - StageEntry update + immutable EntryRevision (never silent delete)
   - Upstream->Downstream InputAllocation rebuild + WIP recalculation
   - Un-dispatched FgBox LIFO voiding + fresh part-box/full-box QR minting (hard block on DISPATCHED!)
   - Inventory fg_box_reverse + box_packaging_reverse (on original business_date, clean ISSUE_PRODUCTION bucket!)
   - Synchronous MonthlyMaterialProvisional theory recomputation (Paper, Adhesive, Parchment, Packing)
   - Physical Tool usage reversal (tools_reversal) + fresh next-round tools posting
   - Issued RM (Paper/Adhesive/Parchment) NEVER auto-reversed (Rule 0.1); Floor Gap updates via Theory!
"""
from __future__ import annotations

import logging
import math
import uuid
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from typing import Any, Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func
from sqlalchemy.orm import Session

from .. import boxes as box_rules
from ..completion_worker import deliver_keys, packaging_masters, service_actor
from ..database import get_db
from ..entry_models import (
    CompletionEffect,
    EntryRevision,
    FgBox,
    InputAllocation,
    JobCardEditRequest,
    ResidualWip,
    StageEntry,
)
from ..lifecycle_rules import canonical_shift, latest_entry_date
from ..models import (
    JobCard,
    JobCardStage,
    MonthlyMaterialClose,
    MonthlyMaterialProvisional,
)
from ..utils.auth import get_current_plant, get_current_user, require_role
from . import entries as entries_router
from . import planning

log = logging.getLogger(__name__)
router = APIRouter(tags=["job-card-log-edits"])

EDIT_WINDOW_DAYS = 7
REQUEST_ROLES = ["Owner", "Admin", "PlantManager", "Production", "SupervisorEntry", "Operator"]
STAGE_ORDER = {"SLITTING": 0, "WINDER": 1, "OVEN": 2, "PROCESS": 3}


def is_actual_owner(user: dict) -> bool:
    roles = {str(r).strip() for r in (user.get("roles") or [])}
    return "Owner" in roles


def require_strict_owner(user: dict = Depends(get_current_user)) -> dict:
    if not is_actual_owner(user):
        raise HTTPException(
            status_code=403,
            detail="Only the Owner can approve or reject Job Card log edit requests.",
        )
    return user


def _actor_name(user: dict) -> str:
    return str(user.get("name") or user.get("email") or user.get("sub") or "unknown")


def _actor_role(user: dict) -> str:
    roles = user.get("roles") or []
    if "Owner" in roles:
        return "Owner"
    return str(roles[0]) if roles else str(user.get("role") or "")


def _tube_weight_kg(job: JobCard) -> float:
    snap = job.spec_snapshot or {}
    for key in ("tube_weight_kg", "weight_kg"):
        val = snap.get(key)
        try:
            f = float(val)
            if math.isfinite(f) and f > 0:
                return f
        except (TypeError, ValueError):
            pass
    for key in ("tube_weight_g", "design_weight_g", "weight_g", "weight_grams", "target_weight_g"):
        val = snap.get(key)
        try:
            f = float(val)
            if math.isfinite(f) and f > 0:
                return f / 1000.0
        except (TypeError, ValueError):
            pass
    return 0.0


def _pcs_per_bamboo(job: JobCard) -> int:
    val = planning._pcs_per_bamboo_from_snapshot(job.spec_snapshot or {})
    try:
        n = int(round(float(val or 0)))
        return n if n > 0 else 1
    except (TypeError, ValueError):
        return 1


def fetch_open_month_end_counts(plant_id: str, token: Optional[str] = None) -> dict[str, dict[str, Any]]:
    """Query Inventory Service for active (DRAFT / SUBMITTED) MONTH_END stock counts keyed by YYYY-MM."""
    auth_token = token or service_actor(plant_id)["token"]
    try:
        resp = httpx.get(
            f"{planning.settings.INVENTORY_SERVICE_URL}/inventory/counts",
            params={"brief": "true", "kind": "MONTH_END", "status": "DRAFT,SUBMITTED", "limit": 20},
            headers={"Authorization": f"Bearer {auth_token}", "X-Plant-ID": str(plant_id)},
            timeout=6,
        )
        if resp.status_code >= 400:
            log.warning("Inventory open-counts check returned %s", resp.status_code)
            return {}
        data = resp.json() or {}
        by_month: dict[str, dict[str, Any]] = {}
        for row in data.get("items") or []:
            month = str(row.get("month") or "").strip()
            status = str(row.get("status") or "").upper()
            if month and status in {"DRAFT", "SUBMITTED"} and month not in by_month:
                by_month[month] = row
        return by_month
    except Exception as exc:
        log.warning("Could not fetch open stock counts from inventory-service: %s", exc)
        return {}


def _closed_months_for_plant(db: Session, plant_id: uuid.UUID) -> set[str]:
    rows = (
        db.query(MonthlyMaterialClose.month_start)
        .filter(
            MonthlyMaterialClose.plant_id == plant_id,
            MonthlyMaterialClose.status == "APPROVED",
        )
        .all()
    )
    return {m.strftime("%Y-%m") for (m,) in rows if m is not None}


def evaluate_entry_eligibility(
    *,
    job: JobCard,
    entry: StageEntry,
    closed_months: set[str],
    open_counts_by_month: dict[str, dict[str, Any]],
    now_utc: Optional[datetime] = None,
) -> dict[str, Any]:
    """Return exact edit window eligibility for one StageEntry."""
    now = now_utc or datetime.utcnow()
    base = {
        "entry_id": str(entry.id),
        "stage": entry.stage,
        "entry_no": entry.entry_no,
        "row_version": entry.row_version,
        "business_date": entry.business_date.isoformat() if entry.business_date else None,
        "saved_at": (entry.submitted_at or entry.created_at).isoformat() if (entry.submitted_at or entry.created_at) else None,
        "eligible": False,
        "window_type": None,
        "days_remaining": None,
        "stock_count": None,
        "lock_reason": None,
    }
    if str(job.status or "").upper() == "CANCELLED" or str(job.close_mode or "").upper() == "CANCELLED":
        base["lock_reason"] = "Job card is cancelled."
        return base
    if str(entry.status or "").upper() != "SUBMITTED":
        base["lock_reason"] = (
            "Draft entries can be edited directly without Owner approval."
            if str(entry.status or "").upper() == "DRAFT"
            else "Voided entries cannot be edited."
        )
        return base
    if str(entry.kind or "").upper() == "QC_ONLY":
        base["lock_reason"] = "Use QC reading correction for QC-only observations."
        return base
    if str(entry.stage or "").upper() not in {"WINDER", "OVEN", "PROCESS"}:
        base["lock_reason"] = f"{entry.stage} logs are managed outside stage log edits."
        return base

    entry_month = entry.business_date.strftime("%Y-%m") if entry.business_date else None
    if entry_month and entry_month in closed_months:
        base["lock_reason"] = f"Books for {entry_month} are CLOSED. Ask the Owner to reopen that month's close first."
        return base

    saved_at = entry.submitted_at or entry.created_at or now
    elapsed_days = max(0.0, (now - saved_at).total_seconds() / 86400.0)
    if elapsed_days <= float(EDIT_WINDOW_DAYS):
        base["eligible"] = True
        base["window_type"] = "WITHIN_7_DAYS"
        base["days_remaining"] = round(max(0.0, float(EDIT_WINDOW_DAYS) - elapsed_days), 1)
        return base

    open_count = open_counts_by_month.get(entry_month) if entry_month else None
    if open_count is not None:
        base["eligible"] = True
        base["window_type"] = "OPEN_STOCK_COUNT"
        base["stock_count"] = {
            "id": open_count.get("id"),
            "count_no": open_count.get("count_no"),
            "month": open_count.get("month"),
            "status": open_count.get("status"),
        }
        return base

    base["lock_reason"] = (
        f"Edit window closed ({int(elapsed_days)} days since saved; limit is {EDIT_WINDOW_DAYS} days). "
        f"Editing re-opens automatically while the {entry_month or 'month-end'} Stock Count is OPEN."
    )
    return base


# ── Request Schemas ───────────────────────────────────────────────────────────────────────────

class EntryPatchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entry_id: uuid.UUID
    expected_version: int = Field(ge=1)
    produced: Optional[int] = Field(default=None, ge=0)
    accepted: Optional[int] = Field(default=None, ge=0)
    input_quantity: Optional[int] = Field(default=None, ge=0)
    cutting_loss_pcs: Optional[int] = Field(default=None, ge=0)
    carry_in_pcs: Optional[int] = Field(default=None, ge=0)
    carry_out_pcs: Optional[int] = Field(default=None, ge=0)
    business_date: Optional[date] = None
    shift_code: Optional[str] = None
    operator_name: Optional[str] = Field(default=None, max_length=200)
    machine_id: Optional[uuid.UUID] = None
    remarks: Optional[str] = Field(default=None, max_length=500)

    @field_validator("shift_code")
    @classmethod
    def _norm_shift(cls, value):
        return canonical_shift(value) if value is not None else None


class EditPreviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    patches: list[EntryPatchInput] = Field(min_length=1, max_length=25)


class CreateEditRequestInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    patches: list[EntryPatchInput] = Field(min_length=1, max_length=25)
    reason_code: Optional[str] = Field(default="ENTRY_CORRECTION", max_length=40)
    reason_label: Optional[str] = Field(default=None, max_length=200)
    reason_note: str = Field(min_length=3, max_length=1000)
    apply_immediately: bool = False  # Honored ONLY when caller is actual Owner


class OwnerDecisionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision_note: Optional[str] = Field(default=None, max_length=1000)


# ── Core Simulation / Validation / Execution Helpers ──────────────────────────────────────────

def _patch_entry_state(entry: StageEntry, patch: EntryPatchInput) -> dict[str, Any]:
    produced = entry.produced if patch.produced is None else int(patch.produced)
    accepted = entry.accepted if patch.accepted is None else int(patch.accepted)
    if accepted > produced:
        raise HTTPException(
            status_code=422,
            detail=f"{entry.stage} entry #{entry.entry_no}: accepted ({accepted}) cannot exceed produced ({produced}).",
        )
    rejected = produced - accepted
    input_qty = entry.input_quantity if patch.input_quantity is None else int(patch.input_quantity)
    cut_loss = entry.cutting_loss_pcs if patch.cutting_loss_pcs is None else int(patch.cutting_loss_pcs)
    carry_in = entry.carry_in_pcs if patch.carry_in_pcs is None else int(patch.carry_in_pcs)
    carry_out = entry.carry_out_pcs if patch.carry_out_pcs is None else int(patch.carry_out_pcs)
    bdate = entry.business_date if patch.business_date is None else patch.business_date
    if bdate is not None and bdate > latest_entry_date():
        raise HTTPException(status_code=422, detail=f"{bdate:%d %b %Y} is in the future.")
    shift = entry.shift_code if patch.shift_code is None else patch.shift_code
    if shift and shift not in ("SHIFT_A", "SHIFT_B"):
        raise HTTPException(status_code=422, detail="Shift must be SHIFT_A or SHIFT_B.")
    op_name = entry.operator_name if patch.operator_name is None else patch.operator_name.strip()
    machine_id = entry.machine_id if patch.machine_id is None else patch.machine_id
    details = dict(entry.details or {})
    if patch.remarks is not None:
        details["remarks"] = patch.remarks.strip()

    changed_fields: list[str] = []
    if produced != entry.produced:
        changed_fields.append("produced")
    if accepted != entry.accepted:
        changed_fields.append("accepted")
    if rejected != entry.rejected:
        changed_fields.append("rejected")
    if input_qty != entry.input_quantity:
        changed_fields.append("input_quantity")
    if cut_loss != entry.cutting_loss_pcs:
        changed_fields.append("cutting_loss_pcs")
    if carry_in != entry.carry_in_pcs:
        changed_fields.append("carry_in_pcs")
    if carry_out != entry.carry_out_pcs:
        changed_fields.append("carry_out_pcs")
    if bdate != entry.business_date:
        changed_fields.append("business_date")
    if shift != entry.shift_code:
        changed_fields.append("shift_code")
    if op_name != entry.operator_name:
        changed_fields.append("operator_name")
    if machine_id != entry.machine_id:
        changed_fields.append("machine_id")
    if patch.remarks is not None and (entry.details or {}).get("remarks") != details.get("remarks"):
        changed_fields.append("remarks")

    return {
        "entry_id": str(entry.id),
        "stage": entry.stage,
        "entry_no": entry.entry_no,
        "expected_version": patch.expected_version,
        "produced": produced,
        "accepted": accepted,
        "rejected": rejected,
        "input_quantity": input_qty,
        "cutting_loss_pcs": cut_loss,
        "carry_in_pcs": carry_in,
        "carry_out_pcs": carry_out,
        "business_date": bdate.isoformat() if bdate else None,
        "shift_code": shift,
        "operator_name": op_name,
        "machine_id": str(machine_id) if machine_id else None,
        "details": details,
        "changed_fields": changed_fields,
    }


def _plan_box_adjustments(
    *,
    job: JobCard,
    live_boxes: list[FgBox],
    after_entries_by_id: dict[str, dict[str, Any]],
    all_process_entries: list[StageEntry],
    process_closed: bool,
) -> dict[str, Any]:
    """Compute exact un-dispatched boxes to VOID and new full/part boxes to mint for a Process edit.

    Enforces Decision 2: never silently mutate a printed box QR's qty — void the tail un-dispatched
    box(es) and mint a brand-new QR (part box or full boxes) for any remaining unboxed pcs.
    Hard-blocks if any dispatched box would be violated.
    """
    dispatched_boxes = [b for b in live_boxes if b.status == "DISPATCHED" or b.dispatch_id is not None]
    dispatched_total = sum(int(b.qty or 0) for b in dispatched_boxes)

    after_process_accepted_by_entry: dict[str, int] = {}
    for e in all_process_entries:
        if e.kind == "QC_ONLY":
            continue
        eid = str(e.id)
        after_process_accepted_by_entry[eid] = int(
            after_entries_by_id[eid]["accepted"] if eid in after_entries_by_id else (e.accepted or 0)
        )
    new_total_accepted = sum(after_process_accepted_by_entry.values())

    if new_total_accepted < dispatched_total:
        codes = ", ".join(b.box_code for b in dispatched_boxes[:6])
        raise HTTPException(
            status_code=409,
            detail=(
                f"Cannot reduce Process accepted qty to {new_total_accepted} pcs because "
                f"{dispatched_total} pcs are already DISPATCHED ({codes}). Reverse dispatch first."
            ),
        )

    # Check per-entry dispatched floor (a specific run's already-dispatched pcs cannot drop below dispatched).
    dispatched_by_entry: dict[str, int] = {}
    for b in dispatched_boxes:
        for alloc in b.allocations or []:
            eid = str(alloc.get("entry_id") or "")
            dispatched_by_entry[eid] = dispatched_by_entry.get(eid, 0) + int(alloc.get("pcs") or 0)
    for eid, disp_pcs in dispatched_by_entry.items():
        if eid in after_process_accepted_by_entry and after_process_accepted_by_entry[eid] < disp_pcs:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Cannot reduce this Process run to {after_process_accepted_by_entry[eid]} pcs because "
                    f"{disp_pcs} pcs from it are already DISPATCHED on a challan."
                ),
            )

    # Identify boxes that MUST be voided (LIFO from highest seq_no among un-dispatched boxes)
    # whenever total live boxed pcs > new_total_accepted OR any single entry's allocated pcs > its new accepted.
    kept: list[FgBox] = list(live_boxes)
    voided: list[FgBox] = []

    def alloc_by_entry(boxes_list: list[FgBox]) -> dict[str, int]:
        out: dict[str, int] = {}
        for b in boxes_list:
            for a in b.allocations or []:
                k = str(a.get("entry_id") or "")
                out[k] = out.get(k, 0) + int(a.get("pcs") or 0)
        return out

    while True:
        current_boxed = sum(int(b.qty or 0) for b in kept)
        by_e = alloc_by_entry(kept)
        over_entries = {
            eid for eid, alloc_pcs in by_e.items()
            if eid in after_process_accepted_by_entry and alloc_pcs > after_process_accepted_by_entry[eid]
        }
        if current_boxed <= new_total_accepted and not over_entries:
            break
        # Pick the highest-seq un-dispatched box (preferring one referencing an over-allocated entry).
        candidates = [b for b in reversed(kept) if b.status != "DISPATCHED" and b.dispatch_id is None]
        if not candidates:
            raise HTTPException(
                status_code=409,
                detail="All remaining packed boxes are already dispatched; cannot adjust Process quantity further.",
            )
        pick = None
        if over_entries:
            for b in candidates:
                b_eids = {str(a.get("entry_id") or "") for a in (b.allocations or [])}
                if b_eids & over_entries:
                    pick = b
                    break
        pick = pick or candidates[0]
        kept.remove(pick)
        voided.append(pick)

    # Calculate unboxed pcs remaining after voiding and how many fresh full/part boxes should be minted.
    kept_boxed_pcs = sum(int(b.qty or 0) for b in kept)
    kept_by_entry = alloc_by_entry(kept)
    unboxed_pool: list[tuple[str, int, int]] = []  # (entry_id, entry_no, unboxed_pcs)
    for e in sorted(all_process_entries, key=lambda x: x.entry_no):
        if e.kind == "QC_ONLY":
            continue
        eid = str(e.id)
        avail = max(0, after_process_accepted_by_entry[eid] - kept_by_entry.get(eid, 0))
        if avail > 0:
            unboxed_pool.append((eid, e.entry_no, avail))

    total_unboxed = sum(p[2] for p in unboxed_pool)
    size = box_rules.qty_per_box(job)
    new_boxes_plan: list[dict[str, Any]] = []
    # Only pack fresh boxes if Process stage is already COMPLETED, OR boxes already existed & we have full box(es).
    should_pack = bool(live_boxes) or process_closed
    if should_pack and total_unboxed > 0:
        pool_mut = [[eid, eno, qty] for eid, eno, qty in unboxed_pool]
        next_seq = max((int(b.seq_no or 0) for b in live_boxes), default=0)

        def plan_take(qty_take: int, is_part: bool) -> None:
            nonlocal next_seq
            next_seq += 1
            allocs = []
            need = qty_take
            for row in pool_mut:
                if need <= 0:
                    break
                if row[2] <= 0:
                    continue
                take = min(need, row[2])
                row[2] -= take
                need -= take
                allocs.append({"entry_id": row[0], "entry_no": row[1], "pcs": take})
            new_boxes_plan.append({
                "seq_no": next_seq,
                "qty": qty_take,
                "is_part": is_part,
                "allocations": allocs,
            })

        if size:
            while sum(r[2] for r in pool_mut) >= size:
                plan_take(size, False)
        if process_closed:
            rem = sum(r[2] for r in pool_mut)
            if rem > 0:
                plan_take(rem, True)

    after_boxed_pcs = kept_boxed_pcs + sum(b["qty"] for b in new_boxes_plan)
    return {
        "before_boxed_pcs": sum(int(b.qty or 0) for b in live_boxes),
        "after_boxed_pcs": after_boxed_pcs,
        "before_box_count": len(live_boxes),
        "after_box_count": len(kept) + len(new_boxes_plan),
        "voided_boxes": voided,
        "new_boxes_plan": new_boxes_plan,
        "remaining_unboxed_pcs": max(0, new_total_accepted - after_boxed_pcs),
    }


def _compute_theory_snapshot_map(
    *,
    job: JobCard,
    produced_qty: float,
    box_count: int,
    packaging_one_box: dict[str, Any],
    paper_catalog: dict[str, dict[str, Any]],
    inventory_items: list[dict[str, Any]],
    adhesive_catalog: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Pure theoretical consumption computation for a given (produced_qty, box_count) without mutating DB."""
    material_snapshot = dict(getattr(job, "material_plan_snapshot", {}) or {})
    bom_snapshot = dict(material_snapshot.get("bom_snapshot") or material_snapshot.get("theoretical_consumption") or {})
    paper_rows = list((((bom_snapshot.get("raw_materials") or {}).get("papers")) or []))
    adhesive_rows = list(((((bom_snapshot.get("raw_materials") or {}).get("adhesives")) or {}).get("components")) or [])
    parchment_row = dict((((bom_snapshot.get("raw_materials") or {}).get("parchment")) or {}))

    out: dict[str, dict[str, Any]] = {}
    planned_output_qty = float(material_snapshot.get("planned_output_qty") or getattr(job, "planned_qty", 0.0) or 0.0)
    if produced_qty > 0 and planned_output_qty > 0:
        ratio = max(0.0, min(1.5, produced_qty / planned_output_qty))
        target_bamboo = material_snapshot.get("target_bamboo_count")
        pcs_per_b = material_snapshot.get("pcs_per_bamboo")
        prov_b = None
        try:
            if target_bamboo:
                prov_b = float(target_bamboo) * ratio
            elif pcs_per_b:
                prov_b = produced_qty / max(float(pcs_per_b), 1.0)
        except (TypeError, ValueError):
            prov_b = None

        if prov_b and prov_b > 0:
            def add_row(code: str, name: str, category: str, qty: float, uom: str):
                key = code.strip().upper()
                if not key or qty <= 0:
                    return
                row = out.setdefault(key, {"item_code": key, "item_name": name, "category": category, "qty": 0.0, "uom": uom})
                row["qty"] = round(row["qty"] + qty, 4)

            for pr in paper_rows:
                pid = str(pr.get("paper_id") or "")
                cat = paper_catalog.get(pid, {})
                code = str(cat.get("code") or pid or "PAPER").strip().upper()
                name = str(cat.get("variety") or code)
                add_row(code, name, "PAPER", float(pr.get("weight_kg") or 0.0) * prov_b, "KG")

            for ar in adhesive_rows:
                cname = str(ar.get("name") or "Adhesive").strip()
                master = adhesive_catalog.get(str(ar.get("adhesive_id") or ""))
                code = str(ar.get("item_code") or (master or {}).get("internal_code") or (master or {}).get("code") or cname).strip().upper()
                add_row(code, cname, "ADHESIVE", float(ar.get("weight_kg") or 0.0) * prov_b, "KG")

            ordered_without_parch = (job.spec_snapshot or {}).get("sales_order_line_parchment_required") is False
            if parchment_row and not ordered_without_parch:
                color = str(parchment_row.get("color") or "").strip()
                stock_code = str((job.spec_snapshot or {}).get("parchment_stock_code") or "").strip().upper()
                code = stock_code or (planning._parchment_item_code(color.split(" / ")[0].strip()) if color else "PARCHMENT")
                add_row(code, f"Parchment · {color}" if color else "Parchment", "PARCHMENT", float(parchment_row.get("weight_kg") or 0.0) * prov_b, "KG")

    # Packing theory across box_count boxes
    if box_count > 0:
        by_code = {str(r.get("item_code") or "").strip().upper(): r for r in inventory_items}
        for line in (packaging_one_box or {}).get("lines") or []:
            code = str(line.get("code") or "").strip().upper()
            pcs = float(line.get("pcs") or 0.0) * box_count
            if not code or pcs <= 0:
                continue
            kind = str(line.get("kind") or "PACKING").upper()
            unit_wt = float(line.get("unit_weight_kg") or 0.0)
            inv = by_code.get(code) or {}
            in_kg = (kind != "BOX") and unit_wt > 0
            if inv and str(inv.get("uom") or "").upper() == "KG" and unit_wt > 0:
                in_kg = True
            qty = round(pcs * unit_wt, 4) if in_kg else round(pcs, 4)
            uom = "KG" if in_kg else "PCS"
            row = out.setdefault(code, {"item_code": code, "item_name": str(inv.get("name") or f"{kind.title()} {code}"), "category": "PACKING", "qty": 0.0, "uom": uom})
            row["qty"] = round(row["qty"] + qty, 4)

    return out


def _validate_and_preview_plan(
    *,
    db: Session,
    job: JobCard,
    plant: str,
    patches: list[EntryPatchInput],
    token: str,
    now_utc: Optional[datetime] = None,
) -> dict[str, Any]:
    """Validate every window, version, allocation, box, and book rule; return full Impact Preview."""
    entries_router.refuse_cancelled(job)
    if not patches:
        raise HTTPException(status_code=422, detail="At least one stage entry patch is required.")

    seen_ids: set[uuid.UUID] = set()
    for p in patches:
        if p.entry_id in seen_ids:
            raise HTTPException(status_code=422, detail=f"Duplicate entry_id in bundle: {p.entry_id}")
        seen_ids.add(p.entry_id)

    closed_months = _closed_months_for_plant(db, job.plant_id)
    open_counts = fetch_open_month_end_counts(plant, token=token)

    all_submitted = (
        db.query(StageEntry)
        .filter(StageEntry.job_card_id == job.id, StageEntry.status == "SUBMITTED")
        .order_by(StageEntry.entry_no.asc())
        .all()
    )
    entry_by_id = {e.id: e for e in all_submitted}

    # Validate each patched entry's existence, optimistic lock version, edit window, and books lock
    before_snapshots: list[dict[str, Any]] = []
    after_states: dict[str, dict[str, Any]] = {}
    window_types: set[str] = set()
    used_stock_count: Optional[dict[str, Any]] = None
    affected_stages: set[str] = set()

    for p in patches:
        e = entry_by_id.get(p.entry_id)
        if e is None:
            raise HTTPException(status_code=404, detail=f"Submitted stage entry {p.entry_id} not found on this Job Card.")
        if e.row_version != p.expected_version:
            raise HTTPException(
                status_code=409,
                detail=f"{e.stage} entry #{e.entry_no} changed since you opened it (version {e.row_version} vs {p.expected_version}). Refresh and try again.",
            )
        elig = evaluate_entry_eligibility(
            job=job,
            entry=e,
            closed_months=closed_months,
            open_counts_by_month=open_counts,
            now_utc=now_utc,
        )
        if not elig["eligible"]:
            raise HTTPException(status_code=409, detail=elig["lock_reason"] or "Entry is not eligible for editing.")

        window_types.add(elig["window_type"])
        if elig["stock_count"] and used_stock_count is None:
            used_stock_count = elig["stock_count"]

        after = _patch_entry_state(e, p)
        if not after["changed_fields"]:
            raise HTTPException(
                status_code=422,
                detail=f"{e.stage} entry #{e.entry_no} has no modified fields.",
            )
        # Validate target business_date month books are also open if business_date changed
        if p.business_date is not None and p.business_date != e.business_date:
            entries_router.validate_books_day(db, job.plant_id, p.business_date)

        before_snapshots.append({
            "entry_id": str(e.id),
            "stage": e.stage,
            "entry_no": e.entry_no,
            "row_version": e.row_version,
            "produced": e.produced,
            "accepted": e.accepted,
            "rejected": e.rejected,
            "input_quantity": e.input_quantity,
            "cutting_loss_pcs": e.cutting_loss_pcs,
            "carry_in_pcs": e.carry_in_pcs,
            "carry_out_pcs": e.carry_out_pcs,
            "business_date": e.business_date.isoformat() if e.business_date else None,
            "shift_code": e.shift_code,
            "operator_name": e.operator_name,
            "machine_id": str(e.machine_id) if e.machine_id else None,
            "remarks": (e.details or {}).get("remarks"),
        })
        after_states[str(e.id)] = after
        affected_stages.add(e.stage)

    # Pick dominant window type: if any entry needed OPEN_STOCK_COUNT, record OPEN_STOCK_COUNT
    effective_window = "OPEN_STOCK_COUNT" if "OPEN_STOCK_COUNT" in window_types else "WITHIN_7_DAYS"

    # Compute stage-level before/after sums & validate upstream -> downstream supply invariants
    residuals = (
        db.query(ResidualWip)
        .filter(ResidualWip.job_card_id == job.id, ResidualWip.status == "RESOLVED")
        .all()
    )
    resolved_res = {"WINDER": 0, "OVEN": 0, "PROCESS": 0}
    for r in residuals:
        stg = str(r.stage or "").upper()
        if stg in resolved_res:
            resolved_res[stg] += int(r.quantity or 0)

    def stage_sum(stage_name: str, field: str, use_after: bool) -> int:
        total = 0
        for e in all_submitted:
            if e.stage != stage_name or e.kind == "QC_ONLY":
                continue
            eid = str(e.id)
            if use_after and eid in after_states:
                total += int(after_states[eid][field] or 0)
            else:
                total += int(getattr(e, field) or 0)
        return total

    before_w_acc = stage_sum("WINDER", "accepted", False)
    after_w_acc = stage_sum("WINDER", "accepted", True)
    before_o_in = stage_sum("OVEN", "input_quantity", False)
    after_o_in = stage_sum("OVEN", "input_quantity", True)
    before_o_acc = stage_sum("OVEN", "accepted", False)
    after_o_acc = stage_sum("OVEN", "accepted", True)
    before_p_in = stage_sum("PROCESS", "input_quantity", False)
    after_p_in = stage_sum("PROCESS", "input_quantity", True)
    before_p_acc = stage_sum("PROCESS", "accepted", False)
    after_p_acc = stage_sum("PROCESS", "accepted", True)

    if after_w_acc - resolved_res["WINDER"] < after_o_in:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Winder accepted ({after_w_acc}) minus disposed residual ({resolved_res['WINDER']}) "
                f"cannot be less than Oven consumed input ({after_o_in}). "
                "Bundle an Oven entry edit in the same request to adjust both stages together."
            ),
        )
    if after_o_acc - resolved_res["OVEN"] < after_p_in:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Oven accepted ({after_o_acc}) minus disposed residual ({resolved_res['OVEN']}) "
                f"cannot be less than Process consumed input ({after_p_in}). "
                "Bundle a Process entry edit in the same request to adjust both stages together."
            ),
        )

    # Check FG boxes & plan voids / new part-box minting (Decision 2)
    live_boxes = [b for b in box_rules.card_boxes(db, job.id) if b.status != "VOID"]
    process_stage = db.query(JobCardStage).filter_by(job_card_id=job.id, stage_type="PROCESS").first()
    process_closed = bool(process_stage is not None and process_stage.status == "COMPLETED")
    process_entries = [e for e in all_submitted if e.stage == "PROCESS"]

    box_plan = _plan_box_adjustments(
        job=job,
        live_boxes=live_boxes,
        after_entries_by_id=after_states,
        all_process_entries=process_entries,
        process_closed=process_closed,
    )

    # Compute WIP before vs after
    pcs_per_b = _pcs_per_bamboo(job)
    tube_kg = _tube_weight_kg(job)

    def wip_snapshot(w_acc: int, o_in: int, o_acc: int, p_in: int, p_acc: int, boxed: int) -> dict[str, Any]:
        w_wip_b = max(0, w_acc - o_in - resolved_res["WINDER"])
        o_wip_b = max(0, o_acc - p_in - resolved_res["OVEN"])
        p_unboxed = max(0, p_acc - boxed)
        total_pcs = (w_wip_b + o_wip_b) * pcs_per_b + p_unboxed
        return {
            "winder_to_oven_bamboos": w_wip_b,
            "oven_to_process_bamboos": o_wip_b,
            "process_unboxed_pcs": p_unboxed,
            "total_wip_pcs": total_pcs,
            "total_wip_kg": round(total_pcs * tube_kg, 3),
        }

    wip_before = wip_snapshot(before_w_acc, before_o_in, before_o_acc, before_p_in, before_p_acc, box_plan["before_boxed_pcs"])
    wip_after = wip_snapshot(after_w_acc, after_o_in, after_o_acc, after_p_in, after_p_acc, box_plan["after_boxed_pcs"])

    # Compute BOM Theory & Auto-Consumed Packing Before vs After
    actor = service_actor(plant)
    try:
        paper_catalog = planning._fetch_paper_catalog_for_theory(actor["token"], plant)
    except Exception:
        paper_catalog = {}
    try:
        inventory_items = planning._fetch_inventory_item_catalog_for_theory(actor["token"], plant)
    except Exception:
        inventory_items = []
    try:
        adhesive_catalog = planning._fetch_adhesive_catalog_for_theory(actor["token"], plant)
    except Exception:
        adhesive_catalog = {}
    try:
        pkg_masters = packaging_masters(actor, plant)
    except Exception:
        pkg_masters = {}

    one_box_pkg = box_rules.box_packaging(job, pkg_masters)
    before_produced_for_theory = float(box_plan["before_boxed_pcs"] if live_boxes else before_p_acc)
    after_produced_for_theory = float(box_plan["after_boxed_pcs"] if (live_boxes or box_plan["new_boxes_plan"]) else after_p_acc)

    theory_before_map = _compute_theory_snapshot_map(
        job=job,
        produced_qty=before_produced_for_theory,
        box_count=box_plan["before_box_count"],
        packaging_one_box=one_box_pkg,
        paper_catalog=paper_catalog,
        inventory_items=inventory_items,
        adhesive_catalog=adhesive_catalog,
    )
    theory_after_map = _compute_theory_snapshot_map(
        job=job,
        produced_qty=after_produced_for_theory,
        box_count=box_plan["after_box_count"],
        packaging_one_box=one_box_pkg,
        paper_catalog=paper_catalog,
        inventory_items=inventory_items,
        adhesive_catalog=adhesive_catalog,
    )
    all_codes = sorted(set(theory_before_map.keys()) | set(theory_after_map.keys()))
    theory_deltas: list[dict[str, Any]] = []
    for code in all_codes:
        b = theory_before_map.get(code)
        a = theory_after_map.get(code)
        b_qty = float((b or {}).get("qty") or 0.0)
        a_qty = float((a or {}).get("qty") or 0.0)
        delta = round(a_qty - b_qty, 4)
        theory_deltas.append({
            "item_code": code,
            "item_name": (a or b or {}).get("item_name") or code,
            "category": (a or b or {}).get("category") or "OTHER",
            "uom": (a or b or {}).get("uom") or "KG",
            "before_qty": b_qty,
            "after_qty": a_qty,
            "delta_qty": delta,
        })

    # Packing auto-consumption stock deltas (for voided boxes vs newly minted boxes)
    net_box_delta = len(box_plan["new_boxes_plan"]) - len(box_plan["voided_boxes"])
    packing_stock_deltas: list[dict[str, Any]] = []
    if net_box_delta != 0 or box_plan["voided_boxes"] or box_plan["new_boxes_plan"]:
        for line in (one_box_pkg or {}).get("lines") or []:
            code = str(line.get("code") or "").strip().upper()
            kind = str(line.get("kind") or "PACKING").upper()
            pcs_per_box = float(line.get("pcs") or 0.0)
            unit_wt = float(line.get("unit_weight_kg") or 0.0)
            if not code or pcs_per_box <= 0:
                continue
            in_kg = (kind != "BOX") and unit_wt > 0
            per_box_qty = round(pcs_per_box * unit_wt, 6) if in_kg else round(pcs_per_box, 6)
            restore_qty = round(per_box_qty * len(box_plan["voided_boxes"]), 4)
            consume_qty = round(per_box_qty * len(box_plan["new_boxes_plan"]), 4)
            packing_stock_deltas.append({
                "kind": kind,
                "item_code": code,
                "uom": "KG" if in_kg else "PCS",
                "reversed_from_voided_boxes": restore_qty,
                "consumed_by_new_boxes": consume_qty,
                "net_store_stock_delta": round(restore_qty - consume_qty, 4),
            })

    # Tool usage stages that will reverse & re-post
    tool_stages_affected: list[str] = []
    for stg in sorted(affected_stages, key=lambda s: STAGE_ORDER.get(s, 99)):
        srow = db.query(JobCardStage).filter_by(job_card_id=job.id, stage_type=stg).first()
        if srow is not None and srow.status == "COMPLETED":
            tool_stages_affected.append(stg)

    warnings: list[str] = []
    planned_qty = float(getattr(job, "planned_qty", 0.0) or 0.0)
    if planned_qty > 0 and after_produced_for_theory > planned_qty * 1.5:
        warnings.append(
            f"Updated output ({after_produced_for_theory:g} pcs) exceeds 150% of planned qty ({planned_qty:g} pcs); RM theory caps at 1.5x."
        )
    if box_plan["voided_boxes"]:
        warnings.append(
            f"{len(box_plan['voided_boxes'])} un-dispatched box QR(s) will be VOIDED "
            f"({', '.join(b.box_code for b in box_plan['voided_boxes'])}). Discard their printed labels."
        )
    if box_plan["new_boxes_plan"]:
        warnings.append(
            f"{len(box_plan['new_boxes_plan'])} new box QR(s) will be minted automatically — print & affix the new label(s)."
        )
    warnings.append(
        "Rule 0.1: Physical RM floor issues (Paper reels, Adhesive barrels, Parchment) are NOT reversed; "
        "Month-End Theory updates immediately so Floor Gap = Issued − Expected reflects the fix."
    )

    impact_preview = {
        "window_type": effective_window,
        "stock_count": used_stock_count,
        "stages_affected": sorted(affected_stages, key=lambda s: STAGE_ORDER.get(s, 99)),
        "stage_totals": {
            "WINDER": {"before_accepted": before_w_acc, "after_accepted": after_w_acc, "delta": after_w_acc - before_w_acc},
            "OVEN": {"before_input": before_o_in, "after_input": after_o_in, "before_accepted": before_o_acc, "after_accepted": after_o_acc, "delta": after_o_acc - before_o_acc},
            "PROCESS": {"before_input": before_p_in, "after_input": after_p_in, "before_accepted": before_p_acc, "after_accepted": after_p_acc, "delta": after_p_acc - before_p_acc},
        },
        "fg_boxes": {
            "before_boxed_pcs": box_plan["before_boxed_pcs"],
            "after_boxed_pcs": box_plan["after_boxed_pcs"],
            "net_fg_pcs_delta": box_plan["after_boxed_pcs"] - box_plan["before_boxed_pcs"],
            "before_box_count": box_plan["before_box_count"],
            "after_box_count": box_plan["after_box_count"],
            "voided_boxes": [
                {"id": str(b.id), "box_code": b.box_code, "seq_no": b.seq_no, "qty": b.qty, "is_part": bool(b.is_part)}
                for b in box_plan["voided_boxes"]
            ],
            "new_boxes": [
                {"seq_no": nb["seq_no"], "box_code": box_rules.box_code_for(job, nb["seq_no"], db=db), "qty": nb["qty"], "is_part": nb["is_part"]}
                for nb in box_plan["new_boxes_plan"]
            ],
            "remaining_unboxed_pcs": box_plan["remaining_unboxed_pcs"],
        },
        "theory_deltas": theory_deltas,
        "packing_stock_deltas": packing_stock_deltas,
        "wip": {"before": wip_before, "after": wip_after, "delta_pcs": wip_after["total_wip_pcs"] - wip_before["total_wip_pcs"], "delta_kg": round(wip_after["total_wip_kg"] - wip_before["total_wip_kg"], 3)},
        "tool_usage_stages": tool_stages_affected,
        "warnings": warnings,
    }

    return {
        "window_type": effective_window,
        "stock_count": used_stock_count,
        "before_snapshots": before_snapshots,
        "after_states": after_states,
        "affected_stages": sorted(affected_stages, key=lambda s: STAGE_ORDER.get(s, 99)),
        "box_plan": box_plan,
        "one_box_pkg": one_box_pkg,
        "impact_preview": impact_preview,
        "process_closed": process_closed,
    }


def _rebuild_stage_allocations(db: Session, job: JobCard, consumer_stage: str, source_stage: str) -> None:
    """Rebuild FIFO InputAllocation links from source_stage -> consumer_stage after a bundled/stage edit."""
    sources = (
        db.query(StageEntry)
        .filter(StageEntry.job_card_id == job.id, StageEntry.stage == source_stage, StageEntry.status == "SUBMITTED", StageEntry.kind != "QC_ONLY")
        .order_by(StageEntry.entry_no.asc())
        .all()
    )
    consumers = (
        db.query(StageEntry)
        .filter(StageEntry.job_card_id == job.id, StageEntry.stage == consumer_stage, StageEntry.status == "SUBMITTED", StageEntry.kind != "QC_ONLY")
        .order_by(StageEntry.entry_no.asc())
        .all()
    )
    consumer_ids = [c.id for c in consumers]
    if consumer_ids:
        db.query(InputAllocation).filter(
            InputAllocation.job_card_id == job.id,
            InputAllocation.consumer_entry_id.in_(consumer_ids),
        ).delete(synchronize_session=False)
        db.flush()

    resolved_by_src: dict[uuid.UUID, int] = {}
    for r in db.query(ResidualWip).filter(
        ResidualWip.job_card_id == job.id,
        ResidualWip.stage == source_stage,
        ResidualWip.status == "RESOLVED",
    ).all():
        resolved_by_src[r.source_entry_id] = resolved_by_src.get(r.source_entry_id, 0) + int(r.quantity or 0)

    pool = [[s, max(0, int(s.accepted or 0) - resolved_by_src.get(s.id, 0))] for s in sources]
    for c in consumers:
        need = int(c.input_quantity or 0)
        if need <= 0:
            continue
        for row in pool:
            if need <= 0:
                break
            if row[1] <= 0:
                continue
            take = min(need, row[1])
            row[1] -= take
            need -= take
            db.add(InputAllocation(job_card_id=job.id, source_entry_id=row[0].id, consumer_entry_id=c.id, quantity=take))
    db.flush()


def _execute_approved_edit(
    *,
    db: Session,
    job: JobCard,
    edit_req: JobCardEditRequest,
    plan: dict[str, Any],
    plant: str,
    owner_user: dict,
) -> dict[str, Any]:
    """Execute the full 8-layer atomic reversal & re-application for an Owner-approved edit."""
    after_states: dict[str, dict[str, Any]] = plan["after_states"]
    affected_stages: list[str] = plan["affected_stages"]
    box_plan: dict[str, Any] = plan["box_plan"]
    one_box_pkg: dict[str, Any] = plan["one_box_pkg"]
    actor = service_actor(plant)
    reason_full = f"{edit_req.reason_label or edit_req.reason_code or 'Entry correction'} — {edit_req.reason_note}"
    effect_keys_to_deliver: list[str] = []
    applied_revisions: list[dict[str, Any]] = []

    # 1. Update each patched StageEntry & append immutable EntryRevision
    patched_entries = (
        db.query(StageEntry)
        .filter(StageEntry.id.in_([uuid.UUID(eid) for eid in after_states.keys()]))
        .all()
    )
    for e in patched_entries:
        st = after_states[str(e.id)]
        e.produced = st["produced"]
        e.accepted = st["accepted"]
        e.rejected = st["rejected"]
        e.input_quantity = st["input_quantity"]
        e.cutting_loss_pcs = st["cutting_loss_pcs"]
        e.carry_in_pcs = st["carry_in_pcs"]
        e.carry_out_pcs = st["carry_out_pcs"]
        if st["business_date"]:
            e.business_date = date.fromisoformat(st["business_date"])
        if st["shift_code"]:
            e.shift_code = st["shift_code"]
        if st["operator_name"] is not None:
            e.operator_name = st["operator_name"]
        if st["machine_id"]:
            e.machine_id = uuid.UUID(st["machine_id"])
        e.details = {
            **st["details"],
            "last_owner_edit_request_id": str(edit_req.id),
            "last_owner_edited_by": _actor_name(owner_user),
            "last_owner_edited_at": datetime.utcnow().isoformat(),
        }
        e.row_version += 1
        db.flush()
        db.add(
            EntryRevision(
                entry_id=e.id,
                row_version=e.row_version,
                payload=jsonable_encoder(entries_router.entry_dict(e)),
                actor=_actor_name(owner_user),
                reason=reason_full,
                reason_code=edit_req.reason_code or "ENTRY_CORRECTION",
                reason_label=edit_req.reason_label or "Owner-approved log edit",
            )
        )
        applied_revisions.append({"entry_id": str(e.id), "stage": e.stage, "entry_no": e.entry_no, "new_version": e.row_version})

    db.flush()

    # 2. Rebuild InputAllocations & sync stage totals / process count gaps
    if "WINDER" in affected_stages or "OVEN" in affected_stages:
        _rebuild_stage_allocations(db, job, "OVEN", "WINDER")
    if "OVEN" in affected_stages or "PROCESS" in affected_stages:
        _rebuild_stage_allocations(db, job, "PROCESS", "OVEN")

    for stg in affected_stages:
        entries_router.sync_totals(db, job, stg)
    if "PROCESS" in affected_stages:
        entries_router.refresh_process_gaps(db, job)
    db.flush()

    # 3 & 4 & 5. Void affected un-dispatched FgBoxes -> enqueue fg_box_reverse + box_packaging_reverse
    voided_box_records: list[dict[str, Any]] = []
    for box in box_plan["voided_boxes"]:
        box.status = "VOID"
        box.row_version = int(box.row_version or 1) + 1
        # Cancel any still-pending/failed effects for this voided box so they never deliver late
        for eff in db.query(CompletionEffect).filter(
            CompletionEffect.job_card_id == job.id,
            CompletionEffect.effect_key.in_([
                f"{job.id}:BOX:{box.id}:fg_box",
                f"{job.id}:BOX:{box.id}:box_theory",
                f"{job.id}:BOX:{box.id}:box_packaging_consume",
            ]),
        ).all():
            if eff.status != "DELIVERED":
                eff.status = "CANCELLED"

        eff_date_str = box.business_date.isoformat() if box.business_date else None
        fg_rev_key = f"{job.id}:EDIT:{edit_req.id}:BOX:{box.id}:fg_box_reverse"[:180]
        db.add(
            CompletionEffect(
                job_card_id=job.id,
                effect_key=fg_rev_key,
                kind="fg_box_reverse",
                payload={
                    "stage": "PROCESS",
                    "plant_id": str(job.plant_id),
                    "box_id": str(box.id),
                    "box_code": box.box_code,
                    "inventory_batch_id": str(box.inventory_batch_id) if box.inventory_batch_id else None,
                    "effective_date": eff_date_str,
                    "reason": reason_full,
                },
            )
        )
        effect_keys_to_deliver.append(fg_rev_key)

        pkg_rev_key = f"{job.id}:EDIT:{edit_req.id}:BOX:{box.id}:box_packaging_reverse"[:180]
        db.add(
            CompletionEffect(
                job_card_id=job.id,
                effect_key=pkg_rev_key,
                kind="box_packaging_reverse",
                payload={
                    "stage": "PROCESS",
                    "plant_id": str(job.plant_id),
                    "box_id": str(box.id),
                    "original_effect_key": f"{job.id}:BOX:{box.id}:box_packaging_consume",
                    "effective_date": eff_date_str,
                    "reason": reason_full,
                },
            )
        )
        effect_keys_to_deliver.append(pkg_rev_key)
        voided_box_records.append({"id": str(box.id), "box_code": box.box_code, "qty": box.qty})

    # Mint brand-new full / part-box QRs for any newly unboxed Process pcs (Decision 2)
    minted_box_records: list[dict[str, Any]] = []
    if box_plan["new_boxes_plan"]:
        process_runs_by_id = {
            str(e.id): e
            for e in db.query(StageEntry)
            .filter(StageEntry.job_card_id == job.id, StageEntry.stage == "PROCESS", StageEntry.status == "SUBMITTED")
            .all()
        }
        size = box_rules.qty_per_box(job)
        for nb in box_plan["new_boxes_plan"]:
            last_entry = None
            if nb["allocations"]:
                last_entry = process_runs_by_id.get(str(nb["allocations"][-1]["entry_id"]))
            new_box = FgBox(
                plant_id=job.plant_id,
                job_card_id=job.id,
                seq_no=nb["seq_no"],
                box_code=box_rules.box_code_for(job, nb["seq_no"], db=db),
                qty=nb["qty"],
                qty_per_box=size,
                is_part=bool(nb["is_part"]),
                box_master_code=str((job.spec_snapshot or {}).get("box_code") or "") or None,
                status=box_rules.OPEN_BOX,
                allocations=nb["allocations"],
                business_date=getattr(last_entry, "business_date", None),
                shift_code=getattr(last_entry, "shift_code", None),
                operator_name=getattr(last_entry, "operator_name", None),
                machine_id=getattr(last_entry, "machine_id", None),
                qc_flagged=False,
                qc_flags=[],
                packaging=dict(one_box_pkg or {}),
                fg_status="PENDING",
                packed_by=_actor_name(owner_user),
                packed_at=datetime.utcnow(),
            )
            db.add(new_box)
            db.flush()
            for kind in ("fg_box", "box_theory", "box_packaging_consume"):
                key = f"{job.id}:BOX:{new_box.id}:{kind}"
                db.add(
                    CompletionEffect(
                        job_card_id=job.id,
                        effect_key=key,
                        kind=kind,
                        payload={"stage": "PROCESS", "plant_id": str(job.plant_id), "box_id": str(new_box.id)},
                    )
                )
                effect_keys_to_deliver.append(key)
            minted_box_records.append({"id": str(new_box.id), "box_code": new_box.box_code, "qty": new_box.qty, "is_part": bool(new_box.is_part)})

    db.flush()

    # 6. Synchronous BOM Theory Recomputation (MonthlyMaterialProvisional)
    has_existing_theory = (
        db.query(MonthlyMaterialProvisional.id)
        .filter(MonthlyMaterialProvisional.plant_id == job.plant_id, MonthlyMaterialProvisional.job_card_id == job.id)
        .first()
        is not None
    )
    theory_refreshed = False
    if plan["process_closed"] or has_existing_theory or voided_box_records or minted_box_records:
        try:
            planning._upsert_monthly_provisional_theory(
                db=db,
                job_card=job,
                selected_stage="PROCESS",
                token=actor["token"],
                plant_id=plant,
                current_user=owner_user,
            )
            theory_refreshed = True
        except Exception as exc:
            # Queue durable outbox retry if masterdata/inventory catalog lookup blipped
            log.warning("Immediate theory refresh failed for %s (%s); queuing outbox retry", job.id, exc)
            t_key = f"{job.id}:EDIT:{edit_req.id}:theory"[:180]
            db.add(
                CompletionEffect(
                    job_card_id=job.id,
                    effect_key=t_key,
                    kind="theory",
                    payload={"stage": "PROCESS", "plant_id": str(job.plant_id)},
                )
            )
            effect_keys_to_deliver.append(t_key)

    # 7. Tool Usage Delta Reversal + Fresh Round Posting for closed edited stages
    choice_obj = SimpleNamespace(
        code=edit_req.reason_code or "ENTRY_CORRECTION",
        label=edit_req.reason_label or "Owner-approved log edit",
        note=edit_req.reason_note,
        text=reason_full,
    )
    tool_stages_requeued: list[str] = []
    for stg in affected_stages:
        srow = db.query(JobCardStage).filter_by(job_card_id=job.id, stage_type=stg).first()
        if srow is None or srow.status != "COMPLETED":
            continue
        stage_tool_effects = (
            db.query(CompletionEffect)
            .filter(
                CompletionEffect.job_card_id == job.id,
                CompletionEffect.kind == "tools",
            )
            .all()
        )
        matching = [ef for ef in stage_tool_effects if (ef.payload or {}).get("stage") == stg]
        if matching:
            rev_keys = entries_router.reverse_tool_usage(db, job, stg, srow, matching, choice_obj, owner_user)
            effect_keys_to_deliver.extend(rev_keys)
            # Re-arm fresh tool usage round with updated totals
            latest = max(matching, key=lambda ef: int((ef.payload or {}).get("usage_round") or 0))
            next_round = int((latest.payload or {}).get("usage_round") or 0) + 1
            new_tool_key = f"{job.id}:{stg}:tools:r{next_round}:{str(edit_req.id)[:8]}"[:180]
            db.add(
                CompletionEffect(
                    job_card_id=job.id,
                    effect_key=new_tool_key,
                    kind="tools",
                    payload={"stage": stg, "plant_id": str(job.plant_id), "usage_round": next_round},
                )
            )
            effect_keys_to_deliver.append(new_tool_key)
            tool_stages_requeued.append(stg)

    # 8. Immutable Job Card AuditEvent
    execution_result = {
        "applied_at": datetime.utcnow().isoformat(),
        "applied_by": _actor_name(owner_user),
        "revisions": applied_revisions,
        "voided_boxes": voided_box_records,
        "minted_boxes": minted_box_records,
        "theory_refreshed": theory_refreshed,
        "tool_stages_requeued": tool_stages_requeued,
        "outbox_effect_keys": effect_keys_to_deliver,
    }
    planning._record_audit_event(
        db=db,
        plant_id=job.plant_id,
        entity_type="job_card",
        entity_id=job.id,
        action="job_card_log_edit_applied",
        actor_id=owner_user.get("sub"),
        actor_role="Owner",
        job_card_id=job.id,
        payload={
            "edit_request_id": str(edit_req.id),
            "window_type": edit_req.window_type,
            "stock_count_no": edit_req.stock_count_no,
            "owner_direct": bool(edit_req.owner_direct),
            "reason": reason_full,
            "execution_result": execution_result,
        },
    )
    return execution_result


def _serialize_request(req: JobCardEditRequest) -> dict[str, Any]:
    return {
        "id": str(req.id),
        "plant_id": str(req.plant_id),
        "job_card_id": str(req.job_card_id),
        "job_card_no": req.job_card_no,
        "window_type": req.window_type,
        "stock_count_session_id": str(req.stock_count_session_id) if req.stock_count_session_id else None,
        "stock_count_no": req.stock_count_no,
        "stock_count_month": req.stock_count_month,
        "status": req.status,
        "entry_ids": req.entry_ids or [],
        "stages": req.stages or [],
        "before_snapshot": req.before_snapshot or [],
        "proposed_patches": req.proposed_patches or [],
        "impact_preview": req.impact_preview or {},
        "execution_result": req.execution_result,
        "reason_code": req.reason_code,
        "reason_label": req.reason_label,
        "reason_note": req.reason_note,
        "owner_direct": bool(req.owner_direct),
        "requested_by": req.requested_by,
        "requested_by_name": req.requested_by_name,
        "requested_by_role": req.requested_by_role,
        "requested_at": req.requested_at.isoformat() if req.requested_at else None,
        "decided_by": req.decided_by,
        "decided_by_name": req.decided_by_name,
        "decided_at": req.decided_at.isoformat() if req.decided_at else None,
        "decision_note": req.decision_note,
    }


# ── API Endpoints ─────────────────────────────────────────────────────────────────────────────

@router.get("/job-cards/{card_id}/edit-eligibility")
def get_job_card_edit_eligibility(
    card_id: uuid.UUID,
    db: Session = Depends(get_db),
    plant: str = Depends(get_current_plant),
    user: dict = Depends(require_role(REQUEST_ROLES)),
):
    """Per-entry edit window eligibility + pending/recent edit requests for one Job Card."""
    job = entries_router.card(db, card_id, plant)
    closed_months = _closed_months_for_plant(db, job.plant_id)
    open_counts = fetch_open_month_end_counts(plant, token=user.get("token"))
    submitted = (
        db.query(StageEntry)
        .filter(StageEntry.job_card_id == job.id, StageEntry.status == "SUBMITTED")
        .order_by(StageEntry.stage.asc(), StageEntry.entry_no.asc())
        .all()
    )
    now = datetime.utcnow()
    entry_rows = [
        evaluate_entry_eligibility(
            job=job,
            entry=e,
            closed_months=closed_months,
            open_counts_by_month=open_counts,
            now_utc=now,
        )
        for e in submitted
    ]
    requests = (
        db.query(JobCardEditRequest)
        .filter(JobCardEditRequest.plant_id == job.plant_id, JobCardEditRequest.job_card_id == job.id)
        .order_by(JobCardEditRequest.requested_at.desc())
        .limit(30)
        .all()
    )
    return {
        "job_card_id": str(job.id),
        "job_card_no": job.job_card_no,
        "edit_window_days": EDIT_WINDOW_DAYS,
        "is_owner": is_actual_owner(user),
        "open_month_end_counts": list(open_counts.values()),
        "entries": entry_rows,
        "eligible_count": sum(1 for r in entry_rows if r["eligible"]),
        "requests": [_serialize_request(r) for r in requests],
    }


@router.post("/job-cards/{card_id}/edit-requests/preview")
def preview_job_card_edit(
    card_id: uuid.UUID,
    payload: EditPreviewInput,
    db: Session = Depends(get_db),
    plant: str = Depends(get_current_plant),
    user: dict = Depends(require_role(REQUEST_ROLES)),
):
    """Dry-run Impact Preview for a single-entry or bundled multi-stage Job Card edit."""
    job = entries_router.card(db, card_id, plant)
    plan = _validate_and_preview_plan(
        db=db,
        job=job,
        plant=plant,
        patches=payload.patches,
        token=user.get("token", ""),
    )
    return {
        "job_card_id": str(job.id),
        "job_card_no": job.job_card_no,
        "can_apply_directly": is_actual_owner(user),
        "before_snapshot": plan["before_snapshots"],
        "after_snapshot": list(plan["after_states"].values()),
        "impact_preview": plan["impact_preview"],
    }


@router.post("/job-cards/{card_id}/edit-requests")
def create_job_card_edit_request(
    card_id: uuid.UUID,
    payload: CreateEditRequestInput,
    db: Session = Depends(get_db),
    plant: str = Depends(get_current_plant),
    user: dict = Depends(require_role(REQUEST_ROLES)),
):
    """Submit a single-entry or bundled multi-stage Job Card edit request.

    - Non-Owner: creates a PENDING_OWNER request awaiting Owner approval.
    - Owner with apply_immediately=True: executes atomically in 1 step (still full audit trail).
    """
    owner = is_actual_owner(user)
    if payload.apply_immediately and not owner:
        raise HTTPException(
            status_code=403,
            detail="Only the Owner can apply Job Card log edits immediately. Submit a request for Owner approval instead.",
        )

    job = entries_router.card(db, card_id, plant, lock=True)
    plan = _validate_and_preview_plan(
        db=db,
        job=job,
        plant=plant,
        patches=payload.patches,
        token=user.get("token", ""),
    )

    sc = plan["stock_count"] or {}
    sc_id = uuid.UUID(str(sc["id"])) if sc.get("id") else None
    req = JobCardEditRequest(
        plant_id=job.plant_id,
        job_card_id=job.id,
        job_card_no=job.job_card_no,
        window_type=plan["window_type"],
        stock_count_session_id=sc_id,
        stock_count_no=sc.get("count_no"),
        stock_count_month=sc.get("month"),
        status="APPROVED" if (owner and payload.apply_immediately) else "PENDING_OWNER",
        entry_ids=[str(p.entry_id) for p in payload.patches],
        stages=plan["affected_stages"],
        before_snapshot=plan["before_snapshots"],
        proposed_patches=[jsonable_encoder(p.model_dump()) for p in payload.patches],
        impact_preview=plan["impact_preview"],
        reason_code=payload.reason_code or "ENTRY_CORRECTION",
        reason_label=payload.reason_label or "Job card log correction",
        reason_note=payload.reason_note.strip(),
        owner_direct=bool(owner and payload.apply_immediately),
        requested_by=str(user.get("sub") or "unknown"),
        requested_by_name=_actor_name(user),
        requested_by_role=_actor_role(user),
    )
    db.add(req)
    db.flush()

    effect_keys: list[str] = []
    if owner and payload.apply_immediately:
        req.decided_by = str(user.get("sub") or "unknown")
        req.decided_by_name = _actor_name(user)
        req.decided_at = datetime.utcnow()
        req.decision_note = "Applied directly by Owner after live impact preview."
        exec_res = _execute_approved_edit(
            db=db,
            job=job,
            edit_req=req,
            plan=plan,
            plant=plant,
            owner_user=user,
        )
        req.execution_result = exec_res
        effect_keys = list(exec_res.get("outbox_effect_keys") or [])

    db.commit()
    db.refresh(req)
    if effect_keys:
        try:
            deliver_keys(effect_keys)
        except Exception as exc:
            log.warning("Immediate outbox delivery failed (worker will retry): %s", exc)

    return {
        "request": _serialize_request(req),
        "applied": req.status == "APPROVED",
        "flow": entries_router.flow(db, job) if req.status == "APPROVED" else None,
    }


@router.get("/job-card-edit-requests")
def list_job_card_edit_requests(
    status: Optional[str] = Query(default="PENDING_OWNER"),
    job_card_id: Optional[uuid.UUID] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=300),
    db: Session = Depends(get_db),
    plant: str = Depends(get_current_plant),
    user: dict = Depends(require_role(REQUEST_ROLES)),
):
    """List Job Card log edit requests (Owner Approval Queue & Audit History)."""
    plant_uuid = planning._to_uuid(plant)
    query = db.query(JobCardEditRequest).filter(JobCardEditRequest.plant_id == plant_uuid)
    if job_card_id is not None:
        query = query.filter(JobCardEditRequest.job_card_id == job_card_id)
    if status and status.upper() != "ALL":
        statuses = [s.strip().upper() for s in status.split(",") if s.strip()]
        query = query.filter(JobCardEditRequest.status.in_(statuses))

    rows = query.order_by(JobCardEditRequest.requested_at.desc()).limit(limit).all()

    counts_raw = (
        db.query(JobCardEditRequest.status, func.count(JobCardEditRequest.id))
        .filter(JobCardEditRequest.plant_id == plant_uuid)
        .group_by(JobCardEditRequest.status)
        .all()
    )
    summary = {"PENDING_OWNER": 0, "APPROVED": 0, "REJECTED": 0, "CANCELLED": 0}
    for st, cnt in counts_raw:
        summary[str(st)] = int(cnt or 0)

    return {
        "is_owner": is_actual_owner(user),
        "summary": summary,
        "items": [_serialize_request(r) for r in rows],
    }


@router.post("/job-card-edit-requests/{request_id}/approve")
def approve_job_card_edit_request(
    request_id: uuid.UUID,
    payload: OwnerDecisionInput,
    db: Session = Depends(get_db),
    plant: str = Depends(get_current_plant),
    owner_user: dict = Depends(require_strict_owner),
):
    """Owner-only approval: re-checks eligibility, locks & boxes, then executes the full 8-layer cascade."""
    plant_uuid = planning._to_uuid(plant)
    req = (
        db.query(JobCardEditRequest)
        .filter(JobCardEditRequest.id == request_id, JobCardEditRequest.plant_id == plant_uuid)
        .with_for_update()
        .first()
    )
    if req is None:
        raise HTTPException(status_code=404, detail="Edit request not found.")
    if req.status == "APPROVED":
        return {"request": _serialize_request(req), "idempotent": True}
    if req.status != "PENDING_OWNER":
        raise HTTPException(status_code=409, detail=f"Request is already {req.status} and cannot be approved.")

    job = entries_router.card(db, req.job_card_id, plant, lock=True)
    patches = [EntryPatchInput(**row) for row in (req.proposed_patches or [])]
    # Re-validate eligibility, books, optimistic versions, allocations, and un-dispatched boxes right now!
    plan = _validate_and_preview_plan(
        db=db,
        job=job,
        plant=plant,
        patches=patches,
        token=owner_user.get("token", ""),
    )

    req.status = "APPROVED"
    req.window_type = plan["window_type"]
    sc = plan["stock_count"] or {}
    if sc.get("id"):
        req.stock_count_session_id = uuid.UUID(str(sc["id"]))
        req.stock_count_no = sc.get("count_no")
        req.stock_count_month = sc.get("month")
    req.impact_preview = plan["impact_preview"]
    req.decided_by = str(owner_user.get("sub") or "unknown")
    req.decided_by_name = _actor_name(owner_user)
    req.decided_at = datetime.utcnow()
    req.decision_note = (payload.decision_note or "").strip() or "Approved by Owner"

    exec_res = _execute_approved_edit(
        db=db,
        job=job,
        edit_req=req,
        plan=plan,
        plant=plant,
        owner_user=owner_user,
    )
    req.execution_result = exec_res
    effect_keys = list(exec_res.get("outbox_effect_keys") or [])

    db.commit()
    db.refresh(req)
    if effect_keys:
        try:
            deliver_keys(effect_keys)
        except Exception as exc:
            log.warning("Immediate outbox delivery failed (worker will retry): %s", exc)

    return {
        "request": _serialize_request(req),
        "idempotent": False,
        "flow": entries_router.flow(db, job),
    }


@router.post("/job-card-edit-requests/{request_id}/reject")
def reject_job_card_edit_request(
    request_id: uuid.UUID,
    payload: OwnerDecisionInput,
    db: Session = Depends(get_db),
    plant: str = Depends(get_current_plant),
    owner_user: dict = Depends(require_strict_owner),
):
    """Owner-only rejection: zero mutation to logs, boxes, stock, or theory."""
    plant_uuid = planning._to_uuid(plant)
    req = (
        db.query(JobCardEditRequest)
        .filter(JobCardEditRequest.id == request_id, JobCardEditRequest.plant_id == plant_uuid)
        .with_for_update()
        .first()
    )
    if req is None:
        raise HTTPException(status_code=404, detail="Edit request not found.")
    if req.status != "PENDING_OWNER":
        raise HTTPException(status_code=409, detail=f"Request is already {req.status}.")

    note = (payload.decision_note or "").strip()
    if len(note) < 3:
        raise HTTPException(status_code=422, detail="Please enter a short rejection reason (at least 3 characters).")

    req.status = "REJECTED"
    req.decided_by = str(owner_user.get("sub") or "unknown")
    req.decided_by_name = _actor_name(owner_user)
    req.decided_at = datetime.utcnow()
    req.decision_note = note
    planning._record_audit_event(
        db=db,
        plant_id=req.plant_id,
        entity_type="job_card",
        entity_id=req.job_card_id,
        action="job_card_log_edit_rejected",
        actor_id=owner_user.get("sub"),
        actor_role="Owner",
        job_card_id=req.job_card_id,
        payload={"edit_request_id": str(req.id), "decision_note": note},
    )
    db.commit()
    db.refresh(req)
    return {"request": _serialize_request(req)}
