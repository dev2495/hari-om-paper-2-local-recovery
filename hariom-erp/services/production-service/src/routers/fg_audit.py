"""FG Box QR Audit, Separate FG Audit Ledger, and Read-Only Floor WIP Snapshot endpoints."""
from __future__ import annotations

import math
import re
import uuid
from datetime import datetime
from typing import Any, Optional
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..database import get_db
from ..entry_models import FgBox, InputAllocation, ResidualWip, StageEntry
from ..models import JobCard, SalesOrder
from ..models_fg_audit import FgAuditLedger, FgAuditScan, FgAuditSession
from ..utils.auth import get_current_plant, require_role

router = APIRouter(tags=["fg-audit-and-wip"])

IST = ZoneInfo("Asia/Kolkata")
AUDIT_VIEW_ROLES = ["Owner", "Admin", "PlantManager", "Dispatch", "Store", "Planner", "Accounts", "QC"]
AUDIT_WRITE_ROLES = ["Owner", "Admin", "PlantManager", "Dispatch", "Store"]
AUDIT_SIGN_OFF_ROLES = ["Owner", "Admin", "PlantManager", "Dispatch"]

MISSING_RECONCILE_ACTIONS = {
    "FOUND_LATE": ("Found late & verified", 0),
    "DISPATCHED_PENDING_CHALLAN": ("Dispatched — challan pending", -1),
    "MISPLACED_HOLD": ("Misplaced — on hold / investigating", -1),
    "DAMAGED_WRITE_OFF": ("Damaged / write-off", -1),
    "ACCEPTED_VARIANCE": ("Accepted month-end variance", -1),
}

EXCEPTION_RECONCILE_ACTIONS = {
    "RETURNED_TO_DISPATCH": ("Returned to dispatch floor", 1),
    "CHALLAN_RECHECK": ("Challan status to recheck", 0),
    "SCRAP_VOID_BOX": ("Void / scrap box removed", 0),
    "ACCEPTED_VARIANCE": ("Accepted exception", 0),
}


def _to_uuid(raw: Any) -> uuid.UUID:
    try:
        return raw if isinstance(raw, uuid.UUID) else uuid.UUID(str(raw))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid UUID")


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        num = float(value)
        return num if math.isfinite(num) else default
    except (TypeError, ValueError):
        return default


def _tube_weight_kg(job: JobCard) -> float:
    """Dry weight of one finished tube in kg from spec_snapshot (or BOM material fallback)."""
    spec = dict(job.spec_snapshot or {})
    for key in ("tube_dry_weight_g", "dry_weight_g", "weight_avg", "target_weight_g", "weight_g"):
        val = _safe_float(spec.get(key))
        if val > 0:
            return val / 1000.0
    w_min = _safe_float(spec.get("weight_min"))
    w_max = _safe_float(spec.get("weight_max"))
    if w_min > 0 and w_max > 0:
        return ((w_min + w_max) / 2.0) / 1000.0
    if w_min > 0:
        return w_min / 1000.0
    if w_max > 0:
        return w_max / 1000.0
    # Fallback: BOM total raw material kg per bamboo / pcs_per_bamboo
    pcs_per_b = _pcs_per_bamboo(job)
    bom = _bom_materials_per_bamboo(job)
    total_b_kg = sum(item["kg_per_bamboo"] for item in bom)
    if total_b_kg > 0 and pcs_per_b > 0:
        return total_b_kg / pcs_per_b
    return 0.0


def _pcs_per_bamboo(job: JobCard) -> int:
    mat = dict(job.material_plan_snapshot or {})
    spec = dict(job.spec_snapshot or {})
    for raw in (
        mat.get("pcs_per_bamboo"),
        mat.get("tubes_per_bamboo"),
        spec.get("pcs_per_bamboo"),
        spec.get("tubes_per_bamboo"),
    ):
        val = _safe_float(raw)
        if val >= 1:
            return int(round(val))
    usable = _safe_float(spec.get("usable_bamboo_length_mm") or spec.get("bamboo_length_mm") or 1560)
    tube_len = _safe_float(spec.get("length_mm") or spec.get("design_length_mm") or spec.get("length_min_mm"))
    if usable > 0 and tube_len > 0:
        return max(1, int(math.floor(usable / tube_len)))
    return 1


def _bom_materials_per_bamboo(job: JobCard) -> list[dict[str, Any]]:
    """Extract per-bamboo material usage (kg) from frozen BOM snapshot for WIP ₹ valuation."""
    mat = dict(job.material_plan_snapshot or {})
    bom = dict(mat.get("bom_snapshot") or mat.get("theoretical_consumption") or {})
    raw = dict(bom.get("raw_materials") or {})
    out: list[dict[str, Any]] = []
    for p in list(raw.get("papers") or []):
        kg = _safe_float(p.get("weight_kg"))
        if kg <= 0:
            continue
        out.append(
            {
                "category": "RAW_PAPER",
                "code": str(p.get("code") or p.get("item_code") or p.get("paper_code") or "").strip().upper(),
                "paper_id": str(p.get("paper_id") or "").strip(),
                "gsm": _safe_float(p.get("gsm")),
                "kg_per_bamboo": kg,
            }
        )
    adh = raw.get("adhesives") or {}
    for a in list(adh.get("components") or []):
        kg = _safe_float(a.get("weight_kg"))
        if kg <= 0:
            continue
        out.append(
            {
                "category": "ADHESIVE",
                "code": str(a.get("item_code") or a.get("code") or "").strip().upper(),
                "name": str(a.get("name") or "").strip().upper(),
                "kg_per_bamboo": kg,
            }
        )
    parch = dict(raw.get("parchment") or {})
    parch_kg = _safe_float(parch.get("weight_kg"))
    if parch_kg > 0:
        out.append(
            {
                "category": "PARCHMENT",
                "code": str(parch.get("item_code") or "").strip().upper(),
                "color": str(job.parchment_color or parch.get("color") or "").strip().upper(),
                "kg_per_bamboo": parch_kg,
            }
        )
    return out


def _job_size_label(job: JobCard) -> str:
    spec = dict(job.spec_snapshot or {})
    if spec.get("size_label"):
        return str(spec["size_label"]).strip()
    parts = [
        spec.get("id_avg_mm") or spec.get("id_mm") or spec.get("id_min_mm"),
        spec.get("od_avg_mm") or spec.get("od_mm") or spec.get("od_min_mm"),
        spec.get("length_mm") or spec.get("design_length_mm") or spec.get("length_min_mm"),
    ]
    if any(p is not None for p in parts):
        return " × ".join("?" if p is None else str(p) for p in parts)
    return str(job.product_code or "—")


def _job_customer_name(job: JobCard, so: Optional[SalesOrder]) -> str:
    spec = dict(job.spec_snapshot or {})
    for cand in (
        spec.get("customer_name"),
        spec.get("customer_name_snapshot"),
        getattr(so, "customer_name", None) if so else None,
    ):
        text_val = str(cand or "").strip()
        if text_val:
            return text_val
    return "Customer"


def _extract_box_code(raw: str) -> str:
    """Parse raw QR scan text or URL (/scan?c=B261201-001 or /boxes/B261201-001) into canonical box_code."""
    cleaned = str(raw or "").strip()
    if not cleaned:
        return ""
    if cleaned.startswith("http://") or cleaned.startswith("https://") or "/" in cleaned:
        parsed = urlparse(cleaned)
        qs = parse_qs(parsed.query)
        for key in ("c", "code", "box", "box_code"):
            if qs.get(key):
                return str(qs[key][0]).strip().upper()
        segments = [seg for seg in parsed.path.split("/") if seg]
        if segments:
            return segments[-1].strip().upper()
    return re.sub(r"\s+", "", cleaned).upper()


def _next_fg_audit_no(db: Session, plant_id: uuid.UUID, audit_month: str) -> str:
    ym = audit_month.replace("-", "")[-4:]  # YYMM
    prefix = f"FGA-{ym}-"
    existing = (
        db.query(FgAuditSession.audit_no)
        .filter(FgAuditSession.plant_id == plant_id, FgAuditSession.audit_no.like(f"{prefix}%"))
        .all()
    )
    max_seq = 0
    for (code,) in existing:
        try:
            max_seq = max(max_seq, int(str(code).rsplit("-", 1)[-1]))
        except (ValueError, IndexError):
            continue
    return f"{prefix}{max_seq + 1:03d}"


def _recompute_session_counts(db: Session, session: FgAuditSession) -> None:
    expected = list(session.snapshot_json or [])
    reconciliations = dict(session.reconciliations_json or {})
    scans = db.query(FgAuditScan).filter(FgAuditScan.session_id == session.id).all()
    verified_codes = {s.box_code for s in scans if s.result == "VERIFIED"}
    for code, rec in reconciliations.items():
        if rec.get("action") == "FOUND_LATE":
            verified_codes.add(code)

    verified_boxes = 0
    verified_pcs = 0
    missing_boxes = 0
    missing_pcs = 0
    reconciled_missing = 0
    for item in expected:
        code = str(item.get("box_code") or "")
        qty = int(item.get("qty") or 0)
        if code in verified_codes:
            verified_boxes += 1
            verified_pcs += qty
        else:
            missing_boxes += 1
            missing_pcs += qty
            if code in reconciliations:
                reconciled_missing += 1

    exception_scans = [s for s in scans if s.result not in {"VERIFIED", "DUPLICATE"}]
    reconciled_exceptions = sum(1 for s in exception_scans if s.reconciled)

    session.verified_boxes = verified_boxes
    session.verified_pcs = verified_pcs
    session.missing_boxes = missing_boxes
    session.missing_pcs = missing_pcs
    session.unexpected_scans = len(exception_scans)
    session.reconciled_count = reconciled_missing + reconciled_exceptions


def _serialize_session_summary(session: FgAuditSession) -> dict[str, Any]:
    exp_boxes = int(session.expected_boxes or 0)
    ver_boxes = int(session.verified_boxes or 0)
    pct = round((ver_boxes / exp_boxes) * 100.0, 1) if exp_boxes > 0 else 100.0
    return {
        "id": str(session.id),
        "audit_no": session.audit_no,
        "audit_month": session.audit_month,
        "status": session.status,
        "expected_boxes": exp_boxes,
        "expected_pcs": int(session.expected_pcs or 0),
        "expected_weight_kg": round(float(session.expected_weight_kg or 0.0), 3),
        "verified_boxes": ver_boxes,
        "verified_pcs": int(session.verified_pcs or 0),
        "verified_pct": pct,
        "missing_boxes": int(session.missing_boxes or 0),
        "missing_pcs": int(session.missing_pcs or 0),
        "unexpected_scans": int(session.unexpected_scans or 0),
        "reconciled_count": int(session.reconciled_count or 0),
        "notes": session.notes,
        "started_by": session.started_by,
        "started_at": session.started_at.isoformat() if session.started_at else None,
        "completed_by": session.completed_by,
        "completed_at": session.completed_at.isoformat() if session.completed_at else None,
    }


def _serialize_session_detail(db: Session, session: FgAuditSession) -> dict[str, Any]:
    scans = (
        db.query(FgAuditScan)
        .filter(FgAuditScan.session_id == session.id)
        .order_by(FgAuditScan.scanned_at.desc())
        .all()
    )
    verified_scan_by_code: dict[str, FgAuditScan] = {}
    exception_scans: list[dict[str, Any]] = []
    recent_scans: list[dict[str, Any]] = []

    for s in scans:
        scan_row = {
            "id": str(s.id),
            "box_id": str(s.box_id) if s.box_id else None,
            "box_code": s.box_code,
            "job_card_no": s.job_card_no,
            "customer_name": s.customer_name,
            "product_code": s.product_code,
            "qty": int(s.qty or 0),
            "weight_kg": round(float(s.weight_kg or 0.0), 3),
            "result": s.result,
            "scanned_by": s.scanned_by,
            "scanned_at": s.scanned_at.isoformat() if s.scanned_at else None,
            "reconciled": bool(s.reconciled),
            "reconcile_action": s.reconcile_action,
            "reconcile_note": s.reconcile_note,
            "reconciled_by": s.reconciled_by,
            "reconciled_at": s.reconciled_at.isoformat() if s.reconciled_at else None,
        }
        recent_scans.append(scan_row)
        if s.result == "VERIFIED" and s.box_code not in verified_scan_by_code:
            verified_scan_by_code[s.box_code] = s
        elif s.result not in {"VERIFIED", "DUPLICATE"}:
            exception_scans.append(scan_row)

    reconciliations = dict(session.reconciliations_json or {})
    expected_rows: list[dict[str, Any]] = []
    by_card: dict[str, dict[str, Any]] = {}

    for item in list(session.snapshot_json or []):
        code = str(item.get("box_code") or "")
        scan = verified_scan_by_code.get(code)
        rec = reconciliations.get(code)
        is_found_late = bool(rec and rec.get("action") == "FOUND_LATE")
        state = "VERIFIED" if (scan is not None or is_found_late) else ("RECONCILED" if rec else "MISSING")
        row = {
            **item,
            "state": state,
            "verified": state == "VERIFIED",
            "scanned_by": scan.scanned_by if scan else (rec.get("actor") if is_found_late else None),
            "scanned_at": scan.scanned_at.isoformat() if scan and scan.scanned_at else (rec.get("at") if is_found_late else None),
            "reconciled": bool(rec),
            "reconcile_action": rec.get("action") if rec else None,
            "reconcile_label": rec.get("label") if rec else None,
            "reconcile_note": rec.get("note") if rec else None,
            "reconciled_by": rec.get("actor") if rec else None,
            "reconciled_at": rec.get("at") if rec else None,
        }
        expected_rows.append(row)

        card_key = str(item.get("job_card_no") or item.get("job_card_id") or "UNLINKED")
        grp = by_card.setdefault(
            card_key,
            {
                "job_card_id": item.get("job_card_id"),
                "job_card_no": item.get("job_card_no") or "—",
                "customer_name": item.get("customer_name") or "Customer",
                "product_code": item.get("product_code") or "—",
                "colour": item.get("colour") or "",
                "size_label": item.get("size_label") or "",
                "expected_boxes": 0,
                "expected_pcs": 0,
                "expected_weight_kg": 0.0,
                "verified_boxes": 0,
                "missing_boxes": 0,
                "reconciled_boxes": 0,
            },
        )
        grp["expected_boxes"] += 1
        grp["expected_pcs"] += int(item.get("qty") or 0)
        grp["expected_weight_kg"] = round(grp["expected_weight_kg"] + float(item.get("weight_kg") or 0.0), 3)
        if state == "VERIFIED":
            grp["verified_boxes"] += 1
        elif state == "RECONCILED":
            grp["reconciled_boxes"] += 1
        else:
            grp["missing_boxes"] += 1

    unreconciled_missing = sum(1 for r in expected_rows if r["state"] == "MISSING")
    unreconciled_exceptions = sum(1 for s in exception_scans if not s["reconciled"])

    return {
        **_serialize_session_summary(session),
        "unreconciled_missing": unreconciled_missing,
        "unreconciled_exceptions": unreconciled_exceptions,
        "expected_rows": expected_rows,
        "exception_scans": exception_scans,
        "recent_scans": recent_scans[:40],
        "by_job_card": sorted(by_card.values(), key=lambda x: (-x["missing_boxes"], str(x["job_card_no"]))),
        "reconcile_actions": {
            "missing": [{"code": k, "label": v[0]} for k, v in MISSING_RECONCILE_ACTIONS.items()],
            "exception": [{"code": k, "label": v[0]} for k, v in EXCEPTION_RECONCILE_ACTIONS.items()],
        },
    }


class StartFgAuditPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    audit_month: Optional[str] = Field(default=None, max_length=7)
    notes: Optional[str] = Field(default=None, max_length=500)


class ScanFgBoxPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(..., min_length=1, max_length=240)


class ReconcileFgItemPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_type: str = Field(..., pattern="^(MISSING_BOX|EXCEPTION_SCAN)$")
    box_code: Optional[str] = Field(default=None, max_length=80)
    scan_id: Optional[str] = None
    action: str = Field(..., min_length=2, max_length=40)
    note: str = Field(..., min_length=3, max_length=500)


class CompleteFgAuditPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    notes: Optional[str] = Field(default=None, max_length=500)


@router.get("/production/fg-audits")
def list_fg_audits(
    db: Session = Depends(get_db),
    plant: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(AUDIT_VIEW_ROLES)),
):
    plant_id = _to_uuid(plant)
    sessions = (
        db.query(FgAuditSession)
        .filter(FgAuditSession.plant_id == plant_id)
        .order_by(FgAuditSession.started_at.desc())
        .limit(50)
        .all()
    )
    packed_count, packed_pcs = (
        db.query(func.count(FgBox.id), func.coalesce(func.sum(FgBox.qty), 0))
        .filter(FgBox.plant_id == plant_id, FgBox.status == "PACKED")
        .first()
        or (0, 0)
    )
    open_session = next((s for s in sessions if s.status == "OPEN"), None)
    return {
        "live_packed_boxes": int(packed_count or 0),
        "live_packed_pcs": int(packed_pcs or 0),
        "open_session": _serialize_session_summary(open_session) if open_session else None,
        "sessions": [_serialize_session_summary(s) for s in sessions],
    }


@router.post("/production/fg-audits")
def start_fg_audit(
    payload: StartFgAuditPayload,
    db: Session = Depends(get_db),
    plant: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(AUDIT_WRITE_ROLES)),
):
    plant_id = _to_uuid(plant)
    existing_open = (
        db.query(FgAuditSession)
        .filter(FgAuditSession.plant_id == plant_id, FgAuditSession.status == "OPEN")
        .first()
    )
    if existing_open is not None:
        return _serialize_session_detail(db, existing_open)

    month = (payload.audit_month or datetime.now(IST).strftime("%Y-%m")).strip()
    if not re.match(r"^\d{4}-(0[1-9]|1[0-2])$", month):
        raise HTTPException(status_code=422, detail="Audit month must be YYYY-MM")

    boxes = (
        db.query(FgBox)
        .filter(FgBox.plant_id == plant_id, FgBox.status == "PACKED")
        .order_by(FgBox.packed_at.asc(), FgBox.box_code.asc())
        .all()
    )
    card_ids = list({b.job_card_id for b in boxes})
    cards = {c.id: c for c in db.query(JobCard).filter(JobCard.id.in_(card_ids)).all()} if card_ids else {}
    so_ids = list({c.sales_order_id for c in cards.values() if c.sales_order_id})
    orders = {o.id: o for o in db.query(SalesOrder).filter(SalesOrder.id.in_(so_ids)).all()} if so_ids else {}

    snapshot: list[dict[str, Any]] = []
    total_pcs = 0
    total_kg = 0.0
    for b in boxes:
        card = cards.get(b.job_card_id)
        so = orders.get(card.sales_order_id) if card else None
        tube_kg = _tube_weight_kg(card) if card else 0.0
        box_kg = round(int(b.qty or 0) * tube_kg, 3)
        total_pcs += int(b.qty or 0)
        total_kg += box_kg
        snapshot.append(
            {
                "box_id": str(b.id),
                "box_code": b.box_code,
                "seq_no": int(b.seq_no or 0),
                "is_part": bool(b.is_part),
                "qty": int(b.qty or 0),
                "weight_kg": box_kg,
                "job_card_id": str(b.job_card_id),
                "job_card_no": card.job_card_no if card else None,
                "customer_name": _job_customer_name(card, so) if card else "Customer",
                "product_code": card.product_code if card else None,
                "colour": (card.parchment_color or "") if card else "",
                "size_label": _job_size_label(card) if card else "",
                "packed_at": b.packed_at.isoformat() if b.packed_at else None,
                "qc_flagged": bool(b.qc_flagged),
            }
        )

    actor = str(current_user.get("sub") or "unknown")
    audit_no = _next_fg_audit_no(db, plant_id, month)
    session = FgAuditSession(
        plant_id=plant_id,
        audit_no=audit_no,
        audit_month=month,
        status="OPEN",
        expected_boxes=len(snapshot),
        expected_pcs=total_pcs,
        expected_weight_kg=round(total_kg, 3),
        verified_boxes=0,
        verified_pcs=0,
        missing_boxes=len(snapshot),
        missing_pcs=total_pcs,
        unexpected_scans=0,
        reconciled_count=0,
        snapshot_json=snapshot,
        reconciliations_json={},
        notes=(payload.notes or "").strip() or None,
        started_by=actor,
        started_at=datetime.utcnow(),
    )
    db.add(session)
    db.flush()

    db.add(
        FgAuditLedger(
            plant_id=plant_id,
            session_id=session.id,
            audit_no=audit_no,
            audit_month=month,
            entry_type="AUDIT_STARTED",
            delta_boxes=0,
            delta_pcs=0,
            delta_weight_kg=0.0,
            reason_note=f"Snapshotted {len(snapshot)} PACKED FG boxes ({total_pcs:,} pcs · {round(total_kg, 2)} kg)",
            actor=actor,
            occurred_at=datetime.utcnow(),
        )
    )
    db.commit()
    db.refresh(session)
    return _serialize_session_detail(db, session)


@router.get("/production/fg-audits/ledger")
def list_fg_audit_ledger(
    month: Optional[str] = Query(default=None),
    entry_type: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None),
    limit: int = Query(default=300, ge=1, le=1000),
    db: Session = Depends(get_db),
    plant: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(AUDIT_VIEW_ROLES)),
):
    plant_id = _to_uuid(plant)
    query = db.query(FgAuditLedger).filter(FgAuditLedger.plant_id == plant_id)
    if month and re.match(r"^\d{4}-(0[1-9]|1[0-2])$", month.strip()):
        query = query.filter(FgAuditLedger.audit_month == month.strip())
    if entry_type and entry_type.strip().upper() != "ALL":
        query = query.filter(FgAuditLedger.entry_type == entry_type.strip().upper())
    rows = query.order_by(FgAuditLedger.occurred_at.desc()).limit(limit).all()

    needle = (q or "").strip().lower()
    items = []
    for r in rows:
        if needle:
            hay = " ".join(
                filter(
                    None,
                    [
                        r.audit_no,
                        r.box_code,
                        r.job_card_no,
                        r.customer_name,
                        r.product_code,
                        r.reconcile_action,
                        r.reason_note,
                        r.actor,
                    ],
                )
            ).lower()
            if needle not in hay:
                continue
        action_label = (
            MISSING_RECONCILE_ACTIONS.get(r.reconcile_action or "", (None, 0))[0]
            or EXCEPTION_RECONCILE_ACTIONS.get(r.reconcile_action or "", (None, 0))[0]
            or r.reconcile_action
        )
        items.append(
            {
                "id": str(r.id),
                "session_id": str(r.session_id),
                "audit_no": r.audit_no,
                "audit_month": r.audit_month,
                "entry_type": r.entry_type,
                "box_id": str(r.box_id) if r.box_id else None,
                "box_code": r.box_code,
                "job_card_no": r.job_card_no,
                "customer_name": r.customer_name,
                "product_code": r.product_code,
                "delta_boxes": int(r.delta_boxes or 0),
                "delta_pcs": int(r.delta_pcs or 0),
                "delta_weight_kg": round(float(r.delta_weight_kg or 0.0), 3),
                "reconcile_action": r.reconcile_action,
                "reconcile_label": action_label,
                "reason_note": r.reason_note,
                "actor": r.actor,
                "occurred_at": r.occurred_at.isoformat() if r.occurred_at else None,
            }
        )

    signed_off = sum(1 for i in items if i["entry_type"] == "AUDIT_SIGNED_OFF")
    reconciled_entries = [i for i in items if i["entry_type"] in {"MISSING_RECONCILED", "EXCEPTION_RECONCILED"}]
    net_boxes = sum(i["delta_boxes"] for i in reconciled_entries)
    net_pcs = sum(i["delta_pcs"] for i in reconciled_entries)
    net_kg = round(sum(i["delta_weight_kg"] for i in reconciled_entries), 3)

    return {
        "summary": {
            "total_entries": len(items),
            "audits_signed_off": signed_off,
            "reconciled_boxes": len(reconciled_entries),
            "net_delta_boxes": net_boxes,
            "net_delta_pcs": net_pcs,
            "net_delta_weight_kg": net_kg,
        },
        "items": items,
    }


@router.get("/production/fg-audits/{session_id}")
def get_fg_audit(
    session_id: str,
    db: Session = Depends(get_db),
    plant: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(AUDIT_VIEW_ROLES)),
):
    plant_id = _to_uuid(plant)
    session = (
        db.query(FgAuditSession)
        .filter(FgAuditSession.id == _to_uuid(session_id), FgAuditSession.plant_id == plant_id)
        .first()
    )
    if session is None:
        raise HTTPException(status_code=404, detail="FG audit session not found")
    return _serialize_session_detail(db, session)


@router.post("/production/fg-audits/{session_id}/scan")
def scan_fg_audit_box(
    session_id: str,
    payload: ScanFgBoxPayload,
    db: Session = Depends(get_db),
    plant: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(AUDIT_WRITE_ROLES)),
):
    plant_id = _to_uuid(plant)
    session = (
        db.query(FgAuditSession)
        .filter(FgAuditSession.id == _to_uuid(session_id), FgAuditSession.plant_id == plant_id)
        .first()
    )
    if session is None:
        raise HTTPException(status_code=404, detail="FG audit session not found")
    if session.status != "OPEN":
        raise HTTPException(status_code=409, detail="This FG audit session is already closed")

    code = _extract_box_code(payload.code)
    if not code:
        raise HTTPException(status_code=422, detail="Could not read a box code from that scan")

    actor = str(current_user.get("sub") or "unknown")
    expected_map = {str(item.get("box_code") or "").upper(): item for item in list(session.snapshot_json or [])}

    already_verified = (
        db.query(FgAuditScan)
        .filter(
            FgAuditScan.session_id == session.id,
            FgAuditScan.box_code == code,
            FgAuditScan.result == "VERIFIED",
        )
        .first()
    )

    if code in expected_map:
        exp = expected_map[code]
        result = "DUPLICATE" if already_verified is not None else "VERIFIED"
        scan = FgAuditScan(
            session_id=session.id,
            plant_id=plant_id,
            box_id=_to_uuid(exp["box_id"]) if exp.get("box_id") else None,
            box_code=code,
            job_card_no=exp.get("job_card_no"),
            customer_name=exp.get("customer_name"),
            product_code=exp.get("product_code"),
            qty=int(exp.get("qty") or 0),
            weight_kg=float(exp.get("weight_kg") or 0.0),
            result=result,
            scanned_by=actor,
            scanned_at=datetime.utcnow(),
        )
        db.add(scan)
        db.flush()
        _recompute_session_counts(db, session)
        db.commit()
        message = (
            f"{code} already verified earlier ({exp.get('qty')} pcs)"
            if result == "DUPLICATE"
            else f"Verified {code} · {exp.get('qty')} pcs ({exp.get('customer_name')})"
        )
        return {"result": result, "box_code": code, "message": message, "session": _serialize_session_detail(db, session)}

    # Not in expected PACKED snapshot — inspect live FgBox table to diagnose status mismatch vs unknown
    live_box = db.query(FgBox).filter(FgBox.plant_id == plant_id, FgBox.box_code == code).first()
    card = db.get(JobCard, live_box.job_card_id) if live_box else None
    so = db.get(SalesOrder, card.sales_order_id) if card and card.sales_order_id else None
    box_kg = round(int(live_box.qty or 0) * _tube_weight_kg(card), 3) if (live_box and card) else 0.0

    if live_box is None:
        result = "UNKNOWN"
        message = f"{code} is not a registered FG box in this plant — reconcile or inspect sticker."
    elif live_box.status == "DISPATCHED":
        result = "DISPATCHED_ON_FLOOR"
        message = f"{code} is marked DISPATCHED in ERP but was scanned on the floor!"
    elif live_box.status == "VOID":
        result = "VOID_ON_FLOOR"
        message = f"{code} is marked VOID in ERP but was scanned on the floor!"
    elif live_box.status == "RETAINED":
        result = "RETAINED_ON_FLOOR"
        message = f"{code} is marked RETAINED surplus stock — verify rack placement."
    else:
        # Packed AFTER the audit started — treat as verified and append to expected snapshot!
        result = "VERIFIED"
        new_exp = {
            "box_id": str(live_box.id),
            "box_code": live_box.box_code,
            "seq_no": int(live_box.seq_no or 0),
            "is_part": bool(live_box.is_part),
            "qty": int(live_box.qty or 0),
            "weight_kg": box_kg,
            "job_card_id": str(live_box.job_card_id),
            "job_card_no": card.job_card_no if card else None,
            "customer_name": _job_customer_name(card, so) if card else "Customer",
            "product_code": card.product_code if card else None,
            "colour": (card.parchment_color or "") if card else "",
            "size_label": _job_size_label(card) if card else "",
            "packed_at": live_box.packed_at.isoformat() if live_box.packed_at else None,
            "qc_flagged": bool(live_box.qc_flagged),
        }
        updated_snap = list(session.snapshot_json or [])
        updated_snap.append(new_exp)
        session.snapshot_json = updated_snap
        session.expected_boxes = len(updated_snap)
        session.expected_pcs = int(session.expected_pcs or 0) + int(live_box.qty or 0)
        session.expected_weight_kg = round(float(session.expected_weight_kg or 0.0) + box_kg, 3)
        message = f"Verified newly packed box {code} ({live_box.qty} pcs)"

    scan = FgAuditScan(
        session_id=session.id,
        plant_id=plant_id,
        box_id=live_box.id if live_box else None,
        box_code=code,
        job_card_no=card.job_card_no if card else None,
        customer_name=_job_customer_name(card, so) if card else None,
        product_code=card.product_code if card else None,
        qty=int(live_box.qty or 0) if live_box else 0,
        weight_kg=box_kg,
        result=result,
        scanned_by=actor,
        scanned_at=datetime.utcnow(),
    )
    db.add(scan)
    db.flush()
    _recompute_session_counts(db, session)
    db.commit()
    return {"result": result, "box_code": code, "message": message, "session": _serialize_session_detail(db, session)}


@router.post("/production/fg-audits/{session_id}/reconcile")
def reconcile_fg_audit_item(
    session_id: str,
    payload: ReconcileFgItemPayload,
    db: Session = Depends(get_db),
    plant: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(AUDIT_WRITE_ROLES)),
):
    """Reconcile a missing FG box or unexpected/mismatched floor scan and record to FG Audit Ledger."""
    plant_id = _to_uuid(plant)
    session = (
        db.query(FgAuditSession)
        .filter(FgAuditSession.id == _to_uuid(session_id), FgAuditSession.plant_id == plant_id)
        .first()
    )
    if session is None:
        raise HTTPException(status_code=404, detail="FG audit session not found")
    if session.status != "OPEN":
        raise HTTPException(status_code=409, detail="This FG audit session is already closed")

    actor = str(current_user.get("sub") or "unknown")
    now = datetime.utcnow()
    action = payload.action.strip().upper()
    note = payload.note.strip()

    if payload.target_type == "MISSING_BOX":
        if action not in MISSING_RECONCILE_ACTIONS:
            raise HTTPException(status_code=422, detail=f"Invalid missing-box reconciliation action: {action}")
        code = _extract_box_code(payload.box_code or "")
        exp = next((item for item in list(session.snapshot_json or []) if str(item.get("box_code") or "").upper() == code), None)
        if exp is None:
            raise HTTPException(status_code=404, detail=f"Box {code} is not in this audit snapshot")

        label, sign = MISSING_RECONCILE_ACTIONS[action]
        recs = dict(session.reconciliations_json or {})
        recs[code] = {
            "action": action,
            "label": label,
            "note": note,
            "actor": actor,
            "at": now.isoformat(),
        }
        session.reconciliations_json = recs

        if action == "FOUND_LATE":
            # Also log a verified scan row so scan history reflects the late find
            db.add(
                FgAuditScan(
                    session_id=session.id,
                    plant_id=plant_id,
                    box_id=_to_uuid(exp["box_id"]) if exp.get("box_id") else None,
                    box_code=code,
                    job_card_no=exp.get("job_card_no"),
                    customer_name=exp.get("customer_name"),
                    product_code=exp.get("product_code"),
                    qty=int(exp.get("qty") or 0),
                    weight_kg=float(exp.get("weight_kg") or 0.0),
                    result="VERIFIED",
                    scanned_by=actor,
                    scanned_at=now,
                    reconciled=True,
                    reconcile_action=action,
                    reconcile_note=note,
                    reconciled_by=actor,
                    reconciled_at=now,
                )
            )

        qty = int(exp.get("qty") or 0)
        wt = float(exp.get("weight_kg") or 0.0)
        db.add(
            FgAuditLedger(
                plant_id=plant_id,
                session_id=session.id,
                audit_no=session.audit_no,
                audit_month=session.audit_month,
                entry_type="MISSING_RECONCILED",
                box_id=_to_uuid(exp["box_id"]) if exp.get("box_id") else None,
                box_code=code,
                job_card_no=exp.get("job_card_no"),
                customer_name=exp.get("customer_name"),
                product_code=exp.get("product_code"),
                delta_boxes=sign,
                delta_pcs=sign * qty,
                delta_weight_kg=round(sign * wt, 3),
                reconcile_action=action,
                reason_note=note,
                actor=actor,
                occurred_at=now,
            )
        )
    else:
        if action not in EXCEPTION_RECONCILE_ACTIONS:
            raise HTTPException(status_code=422, detail=f"Invalid exception reconciliation action: {action}")
        if not payload.scan_id:
            raise HTTPException(status_code=422, detail="scan_id is required to reconcile an exception scan")
        scan = (
            db.query(FgAuditScan)
            .filter(FgAuditScan.id == _to_uuid(payload.scan_id), FgAuditScan.session_id == session.id)
            .first()
        )
        if scan is None:
            raise HTTPException(status_code=404, detail="Scan record not found")
        _label, sign = EXCEPTION_RECONCILE_ACTIONS[action]
        scan.reconciled = True
        scan.reconcile_action = action
        scan.reconcile_note = note
        scan.reconciled_by = actor
        scan.reconciled_at = now
        db.add(
            FgAuditLedger(
                plant_id=plant_id,
                session_id=session.id,
                audit_no=session.audit_no,
                audit_month=session.audit_month,
                entry_type="EXCEPTION_RECONCILED",
                box_id=scan.box_id,
                box_code=scan.box_code,
                job_card_no=scan.job_card_no,
                customer_name=scan.customer_name,
                product_code=scan.product_code,
                delta_boxes=sign,
                delta_pcs=sign * int(scan.qty or 0),
                delta_weight_kg=round(sign * float(scan.weight_kg or 0.0), 3),
                reconcile_action=action,
                reason_note=note,
                actor=actor,
                occurred_at=now,
            )
        )

    db.flush()
    _recompute_session_counts(db, session)
    db.commit()
    db.refresh(session)
    return _serialize_session_detail(db, session)


@router.post("/production/fg-audits/{session_id}/complete")
def complete_fg_audit(
    session_id: str,
    payload: CompleteFgAuditPayload,
    db: Session = Depends(get_db),
    plant: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(AUDIT_SIGN_OFF_ROLES)),
):
    plant_id = _to_uuid(plant)
    session = (
        db.query(FgAuditSession)
        .filter(FgAuditSession.id == _to_uuid(session_id), FgAuditSession.plant_id == plant_id)
        .first()
    )
    if session is None:
        raise HTTPException(status_code=404, detail="FG audit session not found")
    if session.status != "OPEN":
        raise HTTPException(status_code=409, detail="This FG audit session is already closed")

    _recompute_session_counts(db, session)
    actor = str(current_user.get("sub") or "unknown")
    now = datetime.utcnow()
    session.status = "COMPLETED"
    session.completed_by = actor
    session.completed_at = now
    if payload.notes and payload.notes.strip():
        session.notes = (f"{session.notes}\n{payload.notes.strip()}" if session.notes else payload.notes.strip())

    summary_note = (
        f"Signed off: {session.verified_boxes}/{session.expected_boxes} boxes verified "
        f"({session.verified_pcs:,} pcs), {session.missing_boxes} missing, "
        f"{session.unexpected_scans} exceptions, {session.reconciled_count} reconciled."
    )
    if payload.notes and payload.notes.strip():
        summary_note = f"{summary_note} Note: {payload.notes.strip()}"

    db.add(
        FgAuditLedger(
            plant_id=plant_id,
            session_id=session.id,
            audit_no=session.audit_no,
            audit_month=session.audit_month,
            entry_type="AUDIT_SIGNED_OFF",
            delta_boxes=-int(session.missing_boxes or 0),
            delta_pcs=-int(session.missing_pcs or 0),
            delta_weight_kg=0.0,
            reason_note=summary_note,
            actor=actor,
            occurred_at=now,
        )
    )
    db.commit()
    db.refresh(session)
    return _serialize_session_detail(db, session)


@router.post("/production/fg-audits/{session_id}/cancel")
def cancel_fg_audit(
    session_id: str,
    db: Session = Depends(get_db),
    plant: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(AUDIT_SIGN_OFF_ROLES)),
):
    plant_id = _to_uuid(plant)
    session = (
        db.query(FgAuditSession)
        .filter(FgAuditSession.id == _to_uuid(session_id), FgAuditSession.plant_id == plant_id)
        .first()
    )
    if session is None:
        raise HTTPException(status_code=404, detail="FG audit session not found")
    if session.status != "OPEN":
        raise HTTPException(status_code=409, detail="Only OPEN audit sessions can be cancelled")
    session.status = "CANCELLED"
    session.completed_by = str(current_user.get("sub") or "unknown")
    session.completed_at = datetime.utcnow()
    db.commit()
    return _serialize_session_summary(session)


@router.get("/production/wip-summary")
def get_wip_summary(
    db: Session = Depends(get_db),
    plant: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(AUDIT_VIEW_ROLES)),
):
    """Read-only Floor WIP Snapshot: strictly produced-not-boxed qty ONLY (never unstarted released qty).

    Shown ONLY inside an open Stock Count session (read-only page with stage breakdown, kgs, and ₹ value).
    The BFF enriches ``est_wip_value_inr`` using live RM standard/average unit costs per material in the BOM.
    """
    plant_id = _to_uuid(plant)
    cards = (
        db.query(JobCard)
        .filter(
            JobCard.plant_id == plant_id,
            JobCard.status.notin_(["CANCELLED", "CLOSED", "COMPLETED", "DONE"]),
        )
        .order_by(JobCard.created_at.asc())
        .all()
    )
    if not cards:
        return {
            "generated_at": datetime.utcnow().isoformat(),
            "totals": {
                "cards_with_wip": 0,
                "total_stuck_pcs": 0,
                "total_stuck_bamboos": 0.0,
                "total_stuck_kg": 0.0,
                "total_est_value_inr": 0.0,
            },
            "stages": [
                {"stage_key": "WINDER_TO_OVEN", "label": "After Winder → Waiting for Oven", "bamboos": 0, "pcs": 0, "weight_kg": 0.0, "est_value_inr": 0.0, "card_count": 0},
                {"stage_key": "OVEN_TO_PROCESS", "label": "After Oven → Waiting for Process", "bamboos": 0, "pcs": 0, "weight_kg": 0.0, "est_value_inr": 0.0, "card_count": 0},
                {"stage_key": "PROCESS_UNBOXED", "label": "In Process → Unboxed Tubes", "bamboos": 0.0, "pcs": 0, "weight_kg": 0.0, "est_value_inr": 0.0, "card_count": 0},
            ],
            "cards": [],
        }

    card_ids = [c.id for c in cards]
    so_ids = list({c.sales_order_id for c in cards if c.sales_order_id})
    orders = {o.id: o for o in db.query(SalesOrder).filter(SalesOrder.id.in_(so_ids)).all()} if so_ids else {}

    # Aggregate submitted production entries by (job_card_id, stage)
    entries = (
        db.query(StageEntry)
        .filter(
            StageEntry.job_card_id.in_(card_ids),
            StageEntry.status == "SUBMITTED",
            StageEntry.kind == "PRODUCTION",
        )
        .all()
    )
    entry_stage_by_id: dict[uuid.UUID, str] = {}
    accepted_by_card_stage: dict[tuple[uuid.UUID, str], int] = {}
    for e in entries:
        stg = str(e.stage or "").upper()
        entry_stage_by_id[e.id] = stg
        key = (e.job_card_id, stg)
        accepted_by_card_stage[key] = accepted_by_card_stage.get(key, 0) + int(e.accepted or 0)

    # Downstream allocations (WINDER -> OVEN, OVEN -> PROCESS)
    allocs = db.query(InputAllocation).filter(InputAllocation.job_card_id.in_(card_ids)).all()
    allocated_by_card_source_stage: dict[tuple[uuid.UUID, str], int] = {}
    for a in allocs:
        src_stg = entry_stage_by_id.get(a.source_entry_id)
        if src_stg:
            key = (a.job_card_id, src_stg)
            allocated_by_card_source_stage[key] = allocated_by_card_source_stage.get(key, 0) + int(a.quantity or 0)

    # Resolved / closed residual WIP (already written off or scrapped, so no longer stuck on floor)
    residuals = (
        db.query(ResidualWip)
        .filter(ResidualWip.job_card_id.in_(card_ids), ResidualWip.status == "RESOLVED")
        .all()
    )
    resolved_res_by_card_stage: dict[tuple[uuid.UUID, str], int] = {}
    for r in residuals:
        key = (r.job_card_id, str(r.stage or "").upper())
        resolved_res_by_card_stage[key] = resolved_res_by_card_stage.get(key, 0) + int(r.quantity or 0)

    # Boxed FG pcs (live non-void FgBoxes)
    box_sums = (
        db.query(FgBox.job_card_id, func.coalesce(func.sum(FgBox.qty), 0))
        .filter(FgBox.job_card_id.in_(card_ids), FgBox.status != "VOID")
        .group_by(FgBox.job_card_id)
        .all()
    )
    boxed_by_card = {cid: int(qty or 0) for cid, qty in box_sums}

    now = datetime.utcnow()
    stage_totals = {
        "WINDER_TO_OVEN": {"bamboos": 0.0, "pcs": 0, "weight_kg": 0.0, "est_value_inr": 0.0, "card_count": 0},
        "OVEN_TO_PROCESS": {"bamboos": 0.0, "pcs": 0, "weight_kg": 0.0, "est_value_inr": 0.0, "card_count": 0},
        "PROCESS_UNBOXED": {"bamboos": 0.0, "pcs": 0, "weight_kg": 0.0, "est_value_inr": 0.0, "card_count": 0},
    }
    card_rows: list[dict[str, Any]] = []

    for c in cards:
        w_acc = accepted_by_card_stage.get((c.id, "WINDER"), 0)
        o_acc = accepted_by_card_stage.get((c.id, "OVEN"), 0)
        p_acc = accepted_by_card_stage.get((c.id, "PROCESS"), 0)
        # Strictly exclude unstarted released cards (no production logged yet)
        if w_acc <= 0 and o_acc <= 0 and p_acc <= 0:
            continue

        pcs_per_b = _pcs_per_bamboo(c)
        tube_kg = _tube_weight_kg(c)

        w_alloc = allocated_by_card_source_stage.get((c.id, "WINDER"), 0)
        w_res = resolved_res_by_card_stage.get((c.id, "WINDER"), 0)
        winder_wip_b = max(0, w_acc - w_alloc - w_res)
        winder_wip_pcs = winder_wip_b * pcs_per_b
        winder_wip_kg = round(winder_wip_pcs * tube_kg, 3)

        o_alloc = allocated_by_card_source_stage.get((c.id, "OVEN"), 0)
        o_res = resolved_res_by_card_stage.get((c.id, "OVEN"), 0)
        oven_wip_b = max(0, o_acc - o_alloc - o_res)
        oven_wip_pcs = oven_wip_b * pcs_per_b
        oven_wip_kg = round(oven_wip_pcs * tube_kg, 3)

        boxed_pcs = boxed_by_card.get(c.id, 0)
        process_unboxed_pcs = max(0, p_acc - boxed_pcs)
        process_unboxed_b = round(process_unboxed_pcs / max(pcs_per_b, 1), 2)
        process_unboxed_kg = round(process_unboxed_pcs * tube_kg, 3)

        total_stuck_pcs = winder_wip_pcs + oven_wip_pcs + process_unboxed_pcs
        if total_stuck_pcs <= 0:
            continue

        total_stuck_b = round(winder_wip_b + oven_wip_b + process_unboxed_b, 2)
        total_stuck_kg = round(winder_wip_kg + oven_wip_kg + process_unboxed_kg, 3)
        age_days = max(0, int((now - (c.created_at or now)).total_seconds() // 86400))
        so = orders.get(c.sales_order_id) if c.sales_order_id else None

        if winder_wip_pcs > 0:
            stage_totals["WINDER_TO_OVEN"]["bamboos"] += winder_wip_b
            stage_totals["WINDER_TO_OVEN"]["pcs"] += winder_wip_pcs
            stage_totals["WINDER_TO_OVEN"]["weight_kg"] = round(stage_totals["WINDER_TO_OVEN"]["weight_kg"] + winder_wip_kg, 3)
            stage_totals["WINDER_TO_OVEN"]["card_count"] += 1
        if oven_wip_pcs > 0:
            stage_totals["OVEN_TO_PROCESS"]["bamboos"] += oven_wip_b
            stage_totals["OVEN_TO_PROCESS"]["pcs"] += oven_wip_pcs
            stage_totals["OVEN_TO_PROCESS"]["weight_kg"] = round(stage_totals["OVEN_TO_PROCESS"]["weight_kg"] + oven_wip_kg, 3)
            stage_totals["OVEN_TO_PROCESS"]["card_count"] += 1
        if process_unboxed_pcs > 0:
            stage_totals["PROCESS_UNBOXED"]["bamboos"] = round(stage_totals["PROCESS_UNBOXED"]["bamboos"] + process_unboxed_b, 2)
            stage_totals["PROCESS_UNBOXED"]["pcs"] += process_unboxed_pcs
            stage_totals["PROCESS_UNBOXED"]["weight_kg"] = round(stage_totals["PROCESS_UNBOXED"]["weight_kg"] + process_unboxed_kg, 3)
            stage_totals["PROCESS_UNBOXED"]["card_count"] += 1

        card_rows.append(
            {
                "job_card_id": str(c.id),
                "job_card_no": c.job_card_no or str(c.id)[:8],
                "customer_name": _job_customer_name(c, so),
                "product_code": c.product_code or "—",
                "size_label": _job_size_label(c),
                "colour": c.parchment_color or "",
                "current_stage": c.current_stage,
                "status": c.status,
                "released_qty": int(round(float(c.released_qty or c.planned_qty or 0))),
                "pcs_per_bamboo": pcs_per_b,
                "tube_weight_g": round(tube_kg * 1000.0, 2),
                "produced_winder_bamboos": w_acc,
                "produced_oven_bamboos": o_acc,
                "produced_process_pcs": p_acc,
                "boxed_fg_pcs": boxed_pcs,
                "winder_wip_bamboos": winder_wip_b,
                "winder_wip_pcs": winder_wip_pcs,
                "winder_wip_kg": winder_wip_kg,
                "oven_wip_bamboos": oven_wip_b,
                "oven_wip_pcs": oven_wip_pcs,
                "oven_wip_kg": oven_wip_kg,
                "process_unboxed_pcs": process_unboxed_pcs,
                "process_unboxed_kg": process_unboxed_kg,
                "stuck_bamboos": total_stuck_b,
                "stuck_pcs": total_stuck_pcs,
                "stuck_kg": total_stuck_kg,
                "est_wip_value_inr": 0.0,
                "winder_wip_value_inr": 0.0,
                "oven_wip_value_inr": 0.0,
                "process_unboxed_value_inr": 0.0,
                "cost_basis": "RM_STANDARD_COST",
                "age_days": age_days,
                "bom_materials_per_bamboo": _bom_materials_per_bamboo(c),
            }
        )

    card_rows.sort(key=lambda r: (-r["stuck_kg"], -r["stuck_pcs"], r["job_card_no"]))
    total_pcs = sum(r["stuck_pcs"] for r in card_rows)
    total_bamboos = round(sum(r["stuck_bamboos"] for r in card_rows), 2)
    total_kg = round(sum(r["stuck_kg"] for r in card_rows), 3)

    return {
        "generated_at": now.isoformat(),
        "totals": {
            "cards_with_wip": len(card_rows),
            "total_stuck_pcs": total_pcs,
            "total_stuck_bamboos": total_bamboos,
            "total_stuck_kg": total_kg,
            "total_est_value_inr": 0.0,
        },
        "stages": [
            {"stage_key": "WINDER_TO_OVEN", "label": "After Winder → Waiting for Oven", **stage_totals["WINDER_TO_OVEN"]},
            {"stage_key": "OVEN_TO_PROCESS", "label": "After Oven → Waiting for Process", **stage_totals["OVEN_TO_PROCESS"]},
            {"stage_key": "PROCESS_UNBOXED", "label": "In Process → Unboxed Tubes", **stage_totals["PROCESS_UNBOXED"]},
        ],
        "cards": card_rows,
    }
