"""Incoming QC by bill (6 Nov 2026): one card per bill or challan, every reel and lot inside it.

The desk lists bills (a GRN, or one supplier invoice that spans several GRNs), shows each lot's bill qty
(reel ``inward_weight_kg``, batch ``billed_qty``) beside the actual qty QC weighs, and saves the rows of a
bill in one request: each row is the existing inspection path plus the actual qty, in its own savepoint.
Stock stays on the bill weight; the actual qty only feeds the weight check (``services.weight_variance``).
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Iterable, Optional

from fastapi import HTTPException
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from ..models import (
    InventoryQualityInspection,
    PaperReel,
    PurchaseOrder,
    PurchaseReceipt,
    ReceiptStockAllocation,
    ReelStatus,
    StockBatch,
    StockTransaction,
    SupplierInvoice,
)
from ..models_weight import IncomingQcEntryKey, PurchaseWeightVariance
from .. import qc_change_hold
from ..quality_pin import is_missing_profile_pin, pin_quality_profile_metadata
from ..quality_templates import RETIRED_WEIGHT_PARAMETERS
from ..reasons import resolve_reason, token_of
from ..utils.people import actor_name, people_names, person_name
from ..schema_incoming_bill import relax_profile
from .books import IST
from .procurement import canonical_hash
from . import adhesive_barrels as barrels_svc
from . import weight_variance as wv

ENTRY_STATES = {"QC_HOLD", "BLOCKED", "UNRESTRICTED"}
# A saved decision is locked (client 29 Nov 2026): Accept / Hold / Reject show read-only, and only these roles
# may change one, with a QC_DECISION_CHANGE reason. There is no "QC lead" role: QC (all of QC) is the lead,
# InwardQC enters only.
DECIDED_STATES = {"DONE", "FAILED", "REJECTED"}
CHANGE_ROLES = {"QC", "PlantManager", "Owner", "Admin"}
# Change decision only moves a lot to Hold or Reject (approved plan, 29 Nov 2026). Accepted → Hold / Reject and
# Held → Reject for every change role; Rejected → Hold (a second look) only for QC and the owner. A held lot is
# accepted only by a real re-test on the sheet, where the readings decide.
REJECT_TO_HOLD_ROLES = {"QC", "Owner", "Admin"}
DECISION_WORDS = {"ACCEPT": "Accept", "HOLD": "Hold", "REJECT": "Reject"}
TYPO_GUARD = Decimal("0.15")
MAX_QTY = Decimal("10000000")
RETIRED_CODES = {code for _, code in RETIRED_WEIGHT_PARAMETERS}
TABS = ("TO_WEIGH", "PART_DONE", "OWNER_DECISION", "DONE_TODAY", "HELD")


def actor_of(current_user: dict) -> str:
    return str(current_user.get("actor_identity") or current_user.get("actual_sub") or current_user.get("sub") or "system")


def ctx_of(current_user: dict) -> wv.Context:
    return wv.Context(actor=actor_of(current_user), token=token_of(current_user))


def _iso(value) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _f(value) -> Optional[float]:
    return float(value) if value is not None else None


def _today_start_utc() -> datetime:
    now = datetime.now(IST)
    start = datetime(now.year, now.month, now.day, tzinfo=IST)
    return start.astimezone(timezone.utc).replace(tzinfo=None)


def _norm(value: Any) -> str:
    return "".join(ch for ch in str(value or "").upper() if ch.isalnum())


def material_type(item) -> str:
    from ..routers.quality import _material_type_for_item

    return _material_type_for_item(item) if item is not None else "OTHER"


def effective_profile(lot: wv.LotFact) -> Optional[dict[str, Any]]:
    """The lot's standard as the desk shows it: every check optional, retired weight checks hidden."""
    from ..routers.quality import _effective_profile

    profile = _effective_profile(lot.item, lot.entity)
    relaxed, _ = relax_profile(profile)
    return relaxed


def relax_entity_profile(lot: wv.LotFact) -> None:
    """Pin the approved standard on the lot (as the inspection would) with every check optional."""
    meta = pin_quality_profile_metadata(lot.entity.inward_metadata, getattr(lot.item, "quality_profile", None))
    pinned = meta.get("quality_profile")
    if isinstance(pinned, dict) and not is_missing_profile_pin(pinned):
        relaxed, changed = relax_profile(pinned)
        if changed:
            meta = {**meta, "quality_profile": relaxed}
    lot.entity.inward_metadata = meta
    flag_modified(lot.entity, "inward_metadata")


def _lot_balance(db: Session, lot: wv.LotFact) -> Decimal:
    if lot.entity_type == "REEL":
        return Decimal(str(lot.entity.current_weight_kg or 0))
    total = db.query(func.coalesce(func.sum(StockTransaction.qty_change), 0)).filter(StockTransaction.batch_id == lot.entity_id).scalar()
    return Decimal(str(total or 0))


def issued_reason(db: Session, lot: wv.LotFact) -> Optional[str]:
    """Why a lot's weight can no longer be corrected: it already went to the floor."""
    if lot.entity_type == "REEL":
        reel = lot.entity
        status = getattr(reel.status, "value", reel.status)
        if status != ReelStatus.IN_STOCK.value or Decimal(str(reel.current_weight_kg or 0)) + Decimal("0.001") < Decimal(str(reel.inward_weight_kg or 0)):
            return f"{reel.reel_code} is already issued; its weight can no longer be corrected."
        return None
    billed = lot.bill_qty or Decimal("0")
    if _lot_balance(db, lot) + Decimal("0.001") < billed:
        return f"{lot.code} is already partly issued; its weight can no longer be corrected."
    return None


def lot_state(lot: wv.LotFact) -> tuple[str, str]:
    """(queue state, plain words) of one lot."""
    status = str(lot.entity.stock_status or "").upper()
    inspection = lot.inspection
    disposition = str(getattr(inspection, "disposition", "") or "").upper()
    verdict = str(getattr(inspection, "status", "") or "").upper()
    if status == "RETURNED":
        return "RETURNED", "Returned to supplier"
    if lot.rejected:
        return "REJECTED", "Rejected"
    if status == "UNRESTRICTED":
        return "DONE", "Issuable"
    if status == "CONCESSION":
        return "DONE", "Concession"
    if status in {"WIP", "SCRAP", "DISPATCH_STAGING"}:
        return "DONE", status.replace("_", " ").title()
    if inspection is None:
        return "AWAITING_INSPECTION", "Waiting"
    if verdict in {"FAIL", "INVALID", "INCOMPLETE"} or disposition == "HOLD" or lot.holds:
        return "FAILED", "Held"
    return "AWAITING_INSPECTION", "Waiting"


def decision_of(lot: wv.LotFact) -> Optional[dict[str, Any]]:
    """The saved decision of a lot (None while it waits): kind, words, who and when."""
    queue_state, word = lot_state(lot)
    if queue_state not in DECIDED_STATES:
        return None
    status = str(lot.entity.stock_status or "").upper()
    if queue_state == "REJECTED":
        kind, words = "REJECT", "Rejected"
    elif queue_state == "FAILED":
        kind, words = "HOLD", "Held"
    elif status == "UNRESTRICTED":
        kind, words = "ACCEPT", "Accepted · usable"
    elif status == "CONCESSION":
        kind, words = "ACCEPT", "Accepted on concession"
    else:
        kind, words = "OTHER", word
    inspection = lot.inspection
    change = ((getattr(inspection, "evaluation", None) or {}).get("decision_change") or {}) if inspection is not None else {}
    return {
        "kind": kind, "words": words,
        "by": getattr(inspection, "created_by", None), "at": _iso(getattr(inspection, "created_at", None)),
        # The name stored when the decision was changed (older rows: the screen resolves the login).
        "by_name": change.get("by_name") if change.get("by") == getattr(inspection, "created_by", None) else None,
        "reason_label": getattr(inspection, "reason_label", None),
        "changed": bool(((getattr(inspection, "evaluation", None) or {}).get("decision_change"))) if inspection is not None else False,
    }


def _roles_of(current_user: Optional[dict]) -> set[str]:
    if current_user is None:
        return set()
    return set(current_user.get("roles") or []) | set(current_user.get("actual_roles") or [])


def target_roles(lot: wv.LotFact) -> dict[str, list[str]]:
    """Every move a saved decision may make, with the roles allowed to make it. Never to Accept: a held lot is
    accepted only by a re-test with readings. Concession and returned lots stay as they are."""
    decided = decision_of(lot)
    status = str(lot.entity.stock_status or "").upper()
    if decided is None:
        return {}
    if decided["kind"] == "ACCEPT" and status == "UNRESTRICTED":
        return {"HOLD": sorted(CHANGE_ROLES), "REJECT": sorted(CHANGE_ROLES)}
    if decided["kind"] == "HOLD" and status in {"QC_HOLD", "BLOCKED"}:
        return {"REJECT": sorted(CHANGE_ROLES)}
    if decided["kind"] == "REJECT" and status == "BLOCKED":
        return {"HOLD": sorted(REJECT_TO_HOLD_ROLES)}
    return {}


def change_targets(lot: wv.LotFact, current_user: Optional[dict] = None) -> list[str]:
    """Where a saved decision may move (for ``current_user`` when given): Hold or Reject, never Accept."""
    allowed = target_roles(lot)
    if current_user is None:
        return list(allowed)
    roles = _roles_of(current_user)
    return [target for target, who in allowed.items() if roles & set(who)]


def can_retest(lot: wv.LotFact) -> bool:
    """A held lot (not rejected, not on concession, not returned) takes fresh readings on the sheet."""
    decided = decision_of(lot)
    status = str(lot.entity.stock_status or "").upper()
    return decided is not None and decided["kind"] == "HOLD" and status in {"QC_HOLD", "BLOCKED"} and not lot.rejected


CHANGE_HOLD_RELEASE_ROLES = qc_change_hold.RELEASE_ROLES


def _holding_inspections(db: Session, lot: wv.LotFact) -> list:
    """The inspections still holding the lot (their open holds), then its last inspection."""
    from ..models import InventoryQualityInspection

    ids = {hold.source_inspection_id for hold in lot.holds if getattr(hold, "source_inspection_id", None)}
    inspections = list(db.query(InventoryQualityInspection).filter(InventoryQualityInspection.id.in_(list(ids))).all()) if ids else []
    if lot.inspection is not None and all(row.id != lot.inspection.id for row in inspections):
        inspections.append(lot.inspection)
    return inspections


def change_hold_of(db: Session, lot: wv.LotFact) -> Optional[dict[str, Any]]:
    """The Change decision that put this held lot on hold (who, why), or None when readings or a first decision
    held it. Such a lot is released only by QC or the owner, after a re-test of every measured check."""
    if not can_retest(lot):
        return None
    return qc_change_hold.active_change_hold(db, lot.entity_type, lot.entity_id)


def measured_checks(lot: wv.LotFact) -> list[str]:
    return qc_change_hold.measured_check_codes(effective_profile(lot))


def retest_checks(db: Session, lot: wv.LotFact) -> list[str]:
    """The checks a re-test must read again. Held by an out-of-band reading: every check that failed on the
    inspections still holding the lot (and on its last inspection). Held by choice (a Hold with nothing out of
    band, or a Change decision): every measured check of the lot's profile, so one reading never releases it."""
    inspections = _holding_inspections(db, lot)
    profile_codes = {str(rule.get("code")) for rule in ((effective_profile(lot) or {}).get("parameters") or []) if isinstance(rule, dict)}
    codes: list[str] = []
    for inspection in inspections:
        for failure in inspection.failures or []:
            code = str((failure or {}).get("code") or "") if isinstance(failure, dict) else ""
            if code and code not in RETIRED_CODES and (not profile_codes or code in profile_codes) and code not in codes:
                codes.append(code)
    if not codes or change_hold_of(db, lot) is not None:
        codes += [code for code in measured_checks(lot) if code not in codes]
    return codes


def change_hold_words(db: Session, lot: wv.LotFact, change: Optional[dict[str, Any]] = None) -> Optional[str]:
    """Plain sentence for Inward QC on a lot QC held through Change decision."""
    change = change if change is not None else change_hold_of(db, lot)
    return qc_change_hold.held_sentence(change) if change else None


def concession_of(db: Session, lot: wv.LotFact) -> bool:
    """Whether a concession was ever granted on this lot: its decision then stays as it is."""
    from ..models import InventoryQualityConcession

    return db.query(InventoryQualityConcession.id).filter(or_(
        and_(InventoryQualityConcession.entity_type == lot.entity_type, InventoryQualityConcession.entity_id == lot.entity_id),
        InventoryQualityConcession.released_entity_id == lot.entity_id,
    )).first() is not None


def change_blocked(db: Session, lot: wv.LotFact) -> Optional[str]:
    """Why a saved decision can no longer change: the reel or lot already went to the floor."""
    from ..models import ReelIssue

    if concession_of(db, lot):
        return f"{lot.code} was released on concession; its QC decision can no longer change."
    if lot.entity_type == "REEL":
        reel = lot.entity
        status = getattr(reel.status, "value", reel.status)
        used = status != ReelStatus.IN_STOCK.value or Decimal(str(reel.current_weight_kg or 0)) + Decimal("0.001") < Decimal(str(reel.inward_weight_kg or 0))
        if used or db.query(ReelIssue.id).filter(ReelIssue.reel_id == reel.id).first() is not None:
            return f"{reel.reel_code} is already issued to the floor; its QC decision can no longer change."
        return None
    billed = lot.bill_qty if lot.bill_qty is not None else Decimal(str(getattr(lot.entity, "received_qty", 0) or 0))
    if _lot_balance(db, lot) + Decimal("0.001") < billed:
        return f"{lot.code} is already partly issued; its QC decision can no longer change."
    return None


def _decided_words(decided: dict[str, Any], names: Optional[dict[str, str]] = None) -> str:
    who = person_name(decided.get("by"), names)
    when = ""
    if decided.get("at"):
        try:
            stamp = datetime.fromisoformat(str(decided["at"])).replace(tzinfo=timezone.utc).astimezone(IST)
            when = f"{stamp.day} {stamp:%b %H:%M}"
        except ValueError:
            when = ""
    tail = ", ".join(part for part in (who, when) if part)
    return f"{decided['words']}{f' · {tail}' if tail else ''}"


def lot_payload(db: Session, lot: wv.LotFact, frozen: Optional[str]) -> dict[str, Any]:
    entity = lot.entity
    item = lot.item
    queue_state, word = lot_state(lot)
    decided = decision_of(lot)
    inspection = lot.inspection
    issued = issued_reason(db, lot) if lot.weighed else None
    meta = entity.inward_metadata or {}
    nominal = {}
    if lot.entity_type == "REEL":
        nominal = {key: value for key, value in (("gsm", entity.gsm), ("bf", entity.bf), ("width_mm", entity.width_mm)) if value is not None}
    diff = (lot.actual_qty - lot.bill_qty) if lot.weighed and lot.bill_qty is not None else None
    change_hold = change_hold_of(db, lot)
    # A whole-lot concession release leaves the stock UNRESTRICTED, so name it from the concession record and
    # offer no moves: the server refuses every change on a conceded lot (change_blocked).
    conceded = decided is not None and decided["kind"] == "ACCEPT" and concession_of(db, lot)
    if conceded:
        decided = {**decided, "words": "Accepted on concession"}
    barrel_info = None
    if lot.entity_type == "BATCH" and barrels_svc.is_adhesive_item(item):
        receipt_day = lot.receipt.received_date if lot.receipt is not None else None
        plant_key = str(lot.receipt.plant_id) if lot.receipt is not None else str(entity.plant_id)
        supplier_id = (lot.receipt.supplier_id if lot.receipt is not None and lot.receipt.supplier_id else getattr(entity, "supplier_id", None))
        picked_type = meta.get("barrel_type_id") or (getattr(lot.line, "barrel_type_id", None) if lot.line is not None else None)
        # No barrel size picked at inward = a tank / bulk lot: weighed as plain net kg (owner, 3 Dec 2026),
        # so the vendor's only barrel size is not assumed for it.
        lookup = barrels_svc.lookup_empty_barrel_weight(
            db,
            plant_key,
            barrel_type_id=picked_type,
            supplier_id=supplier_id if picked_type else None,
            on_date=receipt_day,
        )
        barrel_info = {
            "is_barrel": True,
            "supplier_id": str(supplier_id) if supplier_id else None,
            "supplier_name": (lot.receipt.supplier_name_snapshot if lot.receipt is not None else None) or getattr(entity, "supplier_name_snapshot", None),
            "barrel_index": meta.get("barrel_index"),
            "barrel_count": meta.get("barrel_count"),
            "gross_weight_kg": meta.get("qc_gross_weight_kg"),
            "recorded_empty_weight_kg": meta.get("qc_empty_barrel_weight_kg"),
            "recorded_empty_weight_month": meta.get("qc_empty_weight_month"),
            **lookup,
        }
    return {
        "key": lot.key, "entity_type": lot.entity_type, "entity_id": str(lot.entity_id), "code": lot.code,
        "unit_label": lot.code, "label": f"{lot.code} · {getattr(item, 'name', None) or 'material'}",
        "unit_ref": lot.vendor_ref, "vendor_ref": lot.vendor_ref,
        "item_id": str(item.id) if item is not None else None, "item_code": getattr(item, "item_code", None),
        "item_name": getattr(item, "name", None), "material_type": material_type(item), "nominal": nominal,
        "barrel": barrel_info,
        "uom": lot.uom, "is_kg": lot.kg,
        "bill_qty": _f(lot.bill_qty), "actual_qty": _f(lot.actual_qty), "diff_qty": _f(diff),
        "weighed_by": entity.weighed_by, "weighed_at": _iso(entity.weighed_at), "weigh_note": entity.weigh_note,
        "weigh_history": meta.get("weigh_history") or [],
        "qty": float(_lot_balance(db, lot)), "stock_status": entity.stock_status, "queue_state": queue_state, "status_word": word,
        "rejected": lot.rejected, "returned": str(entity.stock_status or "").upper() == "RETURNED",
        "last_inspection": None if inspection is None else {
            "id": str(inspection.id), "status": inspection.status, "disposition": inspection.disposition,
            "created_at": _iso(inspection.created_at), "created_by": inspection.created_by,
            "reason_code": inspection.reason_code, "reason_label": inspection.reason_label, "reason_note": inspection.reason_note,
            "readings": {key: value for key, value in (inspection.readings or {}).items() if key not in RETIRED_CODES},
            "failures": [str(row.get("label") or row.get("parameter") or row.get("code") or "") for row in (inspection.failures or []) if isinstance(row, dict)][:8],
        },
        "inspection_holds": [{"id": str(hold.id), "reason": hold.reason, "inspection_id": str(hold.source_inspection_id) if hold.source_inspection_id else None}
                             for hold in lot.holds if hold.hold_kind == "INSPECTION" and hold.source_inspection_id],
        "quality_profile": effective_profile(lot),
        "plant_id": str(lot.receipt.plant_id) if lot.receipt is not None else str(entity.plant_id),
        "receipt_line_id": str(lot.line.id) if lot.line is not None else None,
        "receipt_id": str(lot.receipt.id) if lot.receipt is not None else None,
        "grn_no": lot.receipt.grn_no if lot.receipt is not None else None,
        "weight_required_for_accept": lot.bill_qty is not None,
        "can_enter": str(entity.stock_status or "").upper() in ENTRY_STATES and not lot.rejected,
        "can_weigh": not lot.weighed and not frozen and str(entity.stock_status or "").upper() != "RETURNED",
        "reweigh_blocked": None if not lot.weighed else (frozen or issued),
        "origin": "OPENING_LOAD" if str(meta.get("source") or "") == "OPENING_LOAD" else None,
        "hold_reason": meta.get("hold_reason"),
        # Locked decision (29 Nov 2026): the row shows it read-only; Change decision moves it to these.
        "decided": decided is not None,
        "decision": decided,
        # Every move with the roles allowed to make it (Rejected → Hold is QC / owner only); never to Accept.
        "can_change_to": change_targets(lot) if decided is not None and not conceded else [],
        "change_roles": target_roles(lot) if decided is not None and not conceded else {},
        "change_blocked": change_blocked(db, lot) if decided is not None else None,
        # A held lot is re-tested on the sheet: fresh readings decide (in band releases it, out of band keeps it
        # held for the concession route). ``retest_checks`` must be read again.
        "can_retest": can_retest(lot),
        "retest_checks": retest_checks(db, lot) if can_retest(lot) else [],
        # Held through Change decision (N-A): only these roles may re-test it; others see the sentence.
        "retest_roles": sorted(CHANGE_HOLD_RELEASE_ROLES) if change_hold is not None else None,
        "retest_locked_note": change_hold_words(db, lot, change_hold) if change_hold is not None else None,
        "retest_all": bool(change_hold is not None or (can_retest(lot) and not any(
            (inspection.failures or []) for inspection in _holding_inspections(db, lot)))),
    }


# ── Bill summary ───────────────────────────────────────────────────────────────────────────────

def _invoice_of(db: Session, receipts: list[PurchaseReceipt]) -> Optional[SupplierInvoice]:
    for receipt in receipts:
        if receipt.supplier_invoice_id and not receipt.invoice_pending:
            invoice = db.get(SupplierInvoice, receipt.supplier_invoice_id)
            if invoice is not None and invoice.status != wv.PENDING_INVOICE_STATUS:
                return invoice
    return None


def _last_activity(lots: list[wv.LotFact]) -> Optional[datetime]:
    stamps = [lot.entity.weighed_at for lot in lots if lot.entity.weighed_at]
    stamps += [lot.inspection.created_at for lot in lots if lot.inspection is not None and lot.inspection.created_at]
    return max(stamps) if stamps else None


def bill_summary(db: Session, key: str, receipts: list[PurchaseReceipt], lots: list[wv.LotFact],
                 variance: Optional[PurchaseWeightVariance]) -> dict[str, Any]:
    figures = wv.bill_figures(lots)
    states = [lot_state(lot)[0] for lot in lots]
    open_lots = [lot for lot in lots if not lot.rejected and lot.bill_qty is not None and not lot.weighed]
    undecided = [lot for lot, state in zip(lots, states) if state == "AWAITING_INSPECTION"]
    touched = any(lot.weighed or lot.inspection is not None for lot in lots)
    held = any(state in {"FAILED", "REJECTED"} for state in states)
    last = _last_activity(lots)
    today = last is not None and last >= _today_start_utc()
    tabs: list[str] = []
    if open_lots or undecided:
        tabs.append("PART_DONE" if touched else "TO_WEIGH")
    if variance is not None and variance.status == "AWAITING_OWNER":
        tabs.append("OWNER_DECISION")
    if held:
        tabs.append("HELD")
    if not open_lots and not undecided and today:
        tabs.append("DONE_TODAY")
    invoice = _invoice_of(db, receipts) if receipts else None
    first = receipts[0] if receipts else None
    created = min((r.created_at for r in receipts if r.created_at), default=None) if receipts else None
    due = created + timedelta(hours=24) if created else None
    overdue = bool(due and (open_lots or undecided) and datetime.utcnow() > due)
    orders = [r.order for r in receipts if r.order is not None]
    title = wv.bill_label(db, receipts) if receipts else (f"Opening stock · {lots[0].code}" if lots else key)
    ready = sum(1 for state in states if state == "DONE")
    return {
        "key": key, "title": title, "plant_id": str(first.plant_id) if first else (str(lots[0].entity.plant_id) if lots else None),
        "receipt_ids": [str(r.id) for r in receipts], "grn_nos": [r.grn_no for r in receipts],
        "challan_nos": [r.supplier_challan_no for r in receipts if r.supplier_challan_no],
        "invoice_no": invoice.invoice_no if invoice is not None else None, "invoice_id": str(invoice.id) if invoice is not None else None,
        "invoice_date": _iso(invoice.invoice_date) if invoice is not None else None,
        "invoice_pending": invoice is None and bool(receipts),
        "supplier_name": (first.supplier_name_snapshot if first else None) or (lots[0].entity.supplier_name_snapshot if lots else None),
        "received_date": _iso(first.received_date) if first else None,
        "po_nos": list(dict.fromkeys(order.po_no for order in orders)), "po_ids": list(dict.fromkeys(str(order.id) for order in orders)),
        "po_raiser": wv._po_raiser(receipts) if receipts else None,
        "receipt_kind": first.receipt_kind if first else "OPENING",
        "material_types": sorted({material_type(lot.item) for lot in lots}),
        "lots_total": figures.lots_total, "lots_weighed": figures.lots_weighed, "lots_excluded": figures.lots_excluded,
        "lots_open": len(open_lots), "lots_undecided": len(undecided), "lots_ready": ready,
        "lots_held": sum(1 for state in states if state == "FAILED"),
        "bill_total": float(figures.bill_total), "bill_weighed": float(figures.bill_weighed), "actual_total": float(figures.actual_total),
        "diff_so_far": float(-(figures.kg_short if figures.has_kg else figures.short_so_far)),
        "uom": figures.uom, "is_final": figures.final and bool(receipts),
        "variance": None if variance is None else {
            "id": str(variance.id), "status": variance.status, "band": variance.band, "short_qty": float(variance.short_qty),
            "excess_qty": float(variance.excess_qty), "claim_amount": float(variance.claim_amount),
            "debit_note_id": str(variance.debit_note_id) if variance.debit_note_id else None,
            "decision": variance.decision, "reminder_due": wv.reminder_due(variance),
        },
        "tabs": tabs, "overdue": overdue, "due_at": _iso(due), "last_activity_at": _iso(last),
        "search_text": " ".join(filter(None, [
            title, *(r.grn_no for r in receipts), *(r.supplier_challan_no or "" for r in receipts),
            invoice.invoice_no if invoice is not None else "", first.supplier_name_snapshot if first else "",
            *(order.po_no for order in orders), *(lot.code for lot in lots), *(lot.vendor_ref or "" for lot in lots),
        ])),
        "lot_codes": [{"key": lot.key, "code": lot.code, "vendor_ref": lot.vendor_ref} for lot in lots],
    }


def _variance_for(db: Session, plant_id: str, key: str) -> Optional[PurchaseWeightVariance]:
    variance = db.query(PurchaseWeightVariance).filter(PurchaseWeightVariance.plant_id == str(plant_id), PurchaseWeightVariance.bill_key == key).first()
    if variance is not None and wv.sync_closed(db, variance):
        db.flush()
    return variance


def _lot_receipt_ids(db: Session, entity_ids: list) -> dict[Any, Any]:
    if not entity_ids:
        return {}
    rows = db.query(ReceiptStockAllocation).filter(or_(ReceiptStockAllocation.reel_id.in_(entity_ids), ReceiptStockAllocation.batch_id.in_(entity_ids))).all()
    line_ids = {row.receipt_line_id for row in rows}
    from ..models import PurchaseReceiptLine

    lines = {line.id: line.receipt_id for line in db.query(PurchaseReceiptLine).filter(PurchaseReceiptLine.id.in_(list(line_ids))).all()} if line_ids else {}
    return {(row.reel_id or row.batch_id): lines.get(row.receipt_line_id) for row in rows}


def _plant_uuids(plants: list[str]) -> list[uuid.UUID]:
    out = []
    for plant in plants:
        try:
            out.append(uuid.UUID(str(plant)))
        except ValueError:
            continue
    return out


def find_lot(db: Session, plants: list[str], entity_type: str, entity_id) -> Any:
    entity_type = str(entity_type or "").upper()
    if entity_type == "REEL":
        return db.query(PaperReel).filter(PaperReel.id == entity_id, PaperReel.plant_id.in_(_plant_uuids(plants))).first()
    if entity_type == "BATCH":
        return db.query(StockBatch).filter(StockBatch.id == entity_id, StockBatch.plant_id.in_(plants)).first()
    return None


def bill_key_of_lot(db: Session, plants: list[str], entity_type: str, entity_id) -> Optional[str]:
    entity = find_lot(db, plants, entity_type, entity_id)
    if entity is None:
        return None
    receipt_id = _lot_receipt_ids(db, [entity.id]).get(entity.id)
    if receipt_id is None:
        return f"L:{entity_type.upper()}:{entity.id}"
    receipt = db.get(PurchaseReceipt, receipt_id)
    return wv.receipt_bill_key(db, receipt) if receipt is not None else None


def load_bill(db: Session, plants: list[str], key: str) -> tuple[list[PurchaseReceipt], list[wv.LotFact]]:
    kind, value = wv.parse_bill_key(key)
    if kind == "L":
        entity_type, entity_id = value.split(":", 1)
        entity = find_lot(db, plants, entity_type, uuid.UUID(entity_id))
        if entity is None:
            raise HTTPException(status_code=404, detail="Lot not found in this plant")
        return [], [wv.lone_lot_fact(db, entity_type, entity)]
    receipts = wv.bill_receipts(db, plants, key)
    if not receipts:
        raise HTTPException(status_code=404, detail="Bill not found in this plant")
    return receipts, wv.load_lots(db, receipts)


def list_bills(db: Session, plants: list[str], *, tab: Optional[str] = None, q: Optional[str] = None,
               lot: Optional[str] = None, limit: int = 200) -> dict[str, Any]:
    plant_uuids = _plant_uuids(plants)
    receipt_ids: set = set()
    search_ids: set = set()
    lone: list[tuple[str, Any]] = []
    # 1. Lots still held for QC.
    held_reels = db.query(PaperReel.id).filter(PaperReel.plant_id.in_(plant_uuids), PaperReel.stock_status.in_(["QC_HOLD", "BLOCKED"])).limit(600).all() if plant_uuids else []
    held_batches = db.query(StockBatch.id).filter(StockBatch.plant_id.in_(plants), StockBatch.stock_status.in_(["QC_HOLD", "BLOCKED"])).limit(600).all()
    entity_ids = [row[0] for row in held_reels] + [row[0] for row in held_batches]
    # 2. Lots weighed or inspected today.
    start = _today_start_utc()
    today_reels = db.query(PaperReel.id).filter(PaperReel.plant_id.in_(plant_uuids), PaperReel.weighed_at >= start).limit(400).all() if plant_uuids else []
    today_batches = db.query(StockBatch.id).filter(StockBatch.plant_id.in_(plants), StockBatch.weighed_at >= start).limit(400).all()
    today_inspected = db.query(InventoryQualityInspection.entity_id).filter(
        InventoryQualityInspection.plant_id.in_(plants), InventoryQualityInspection.entity_type.in_(["REEL", "BATCH"]),
        InventoryQualityInspection.source == "INWARD", InventoryQualityInspection.created_at >= start).limit(400).all()
    entity_ids += [row[0] for row in today_reels] + [row[0] for row in today_batches] + [row[0] for row in today_inspected]
    held_set = {row[0] for row in held_reels} | {row[0] for row in held_batches}
    lot_receipts = _lot_receipt_ids(db, list(set(entity_ids)))
    for entity_id in set(entity_ids):
        receipt_id = lot_receipts.get(entity_id)
        if receipt_id is not None:
            receipt_ids.add(receipt_id)
        elif entity_id in held_set:
            lone.append(("REEL" if any(entity_id == row[0] for row in held_reels) else "BATCH", entity_id))
    # 3. Owner decisions waiting.
    for variance in db.query(PurchaseWeightVariance).filter(PurchaseWeightVariance.plant_id.in_(plants), PurchaseWeightVariance.status == "AWAITING_OWNER").all():
        for value in variance.receipt_ids or []:
            receipt_ids.add(uuid.UUID(value))
    # 4. Search: a bill, challan, GRN, PO, vendor, AIT or vendor reel number from the last 120 days.
    text_q = str(q or "").strip()
    if text_q:
        like = f"%{text_q}%"
        since = datetime.utcnow() - timedelta(days=120)
        receipt_hits = db.query(PurchaseReceipt.id).outerjoin(PurchaseOrder, PurchaseOrder.id == PurchaseReceipt.purchase_order_id).outerjoin(
            SupplierInvoice, SupplierInvoice.id == PurchaseReceipt.supplier_invoice_id).filter(
            PurchaseReceipt.plant_id.in_(plants), PurchaseReceipt.created_at >= since,
            or_(PurchaseReceipt.grn_no.ilike(like), PurchaseReceipt.supplier_challan_no.ilike(like), PurchaseReceipt.supplier_name_snapshot.ilike(like),
                PurchaseOrder.po_no.ilike(like), SupplierInvoice.invoice_no.ilike(like))).limit(60).all()
        receipt_ids.update(row[0] for row in receipt_hits)
        search_ids.update(row[0] for row in receipt_hits)
        norm = _norm(text_q)
        serial = norm[3:] if norm.startswith("AIT") else norm
        reel_filters = [PaperReel.reel_code.ilike(like), PaperReel.source_reel_no.ilike(like)]
        if serial and serial.isdigit():
            reel_filters.append(PaperReel.reel_code.ilike(f"%{serial}%"))
        reel_hits = db.query(PaperReel.id).filter(PaperReel.plant_id.in_(plant_uuids), PaperReel.created_at >= since, or_(*reel_filters)).limit(60).all() if plant_uuids else []
        batch_hits = db.query(StockBatch.id).filter(StockBatch.plant_id.in_(plants), StockBatch.created_at >= since, StockBatch.batch_no.ilike(like)).limit(60).all()
        hits = [row[0] for row in reel_hits] + [row[0] for row in batch_hits]
        for entity_id, receipt_id in _lot_receipt_ids(db, hits).items():
            if receipt_id is not None:
                receipt_ids.add(receipt_id)
                search_ids.add(receipt_id)
    # 5. A linked lot (?lot=REEL:<id>): its own bill, wherever it is.
    lot_key = None
    if lot:
        entity_type, _, entity_id = str(lot).partition(":")
        try:
            lot_key = bill_key_of_lot(db, plants, entity_type, uuid.UUID(entity_id))
        except ValueError:
            lot_key = None
    receipts = db.query(PurchaseReceipt).filter(PurchaseReceipt.id.in_(list(receipt_ids)), PurchaseReceipt.plant_id.in_(plants)).all() if receipt_ids else []
    # At most ``limit`` bills are built: what was searched for comes first, then the newest (never an arbitrary cut).
    receipts.sort(key=lambda receipt: (receipt.id not in search_ids, -(receipt.created_at.timestamp() if receipt.created_at else 0)))
    keys: dict[str, str] = {}
    for receipt in receipts:
        keys.setdefault(wv.receipt_bill_key(db, receipt), str(receipt.plant_id))
    for entity_type, entity_id in lone:
        keys.setdefault(f"L:{entity_type}:{entity_id}", "")
    if lot_key:
        keys.setdefault(lot_key, "")
    items: list[dict[str, Any]] = []
    for key in list(keys)[:limit]:
        try:
            bill_receipt_rows, lots = load_bill(db, plants, key)
        except HTTPException:
            continue
        if not lots:
            continue
        variance = _variance_for(db, bill_receipt_rows[0].plant_id, key) if bill_receipt_rows else None
        summary = bill_summary(db, key, bill_receipt_rows, lots, variance)
        summary["matched_lot"] = key == lot_key
        items.append(summary)
    counts = {name: sum(1 for item in items if name in item["tabs"]) for name in TABS}
    if text_q:
        needle, norm = text_q.lower(), _norm(text_q)
        serial = norm[3:] if norm.startswith("AIT") else norm
        items = [item for item in items if needle in item["search_text"].lower() or (serial and serial in _norm(item["search_text"]))]
    if tab and tab.upper() in TABS and not text_q and not lot:
        items = [item for item in items if tab.upper() in item["tabs"]]
    items.sort(key=lambda item: (not item.get("matched_lot"), "OWNER_DECISION" not in item["tabs"], not item["overdue"],
                                 item.get("due_at") or "9999", item["title"]))
    for item in items:
        item.pop("search_text", None)
    return {"items": items, "counts": counts}


def bill_detail(db: Session, plants: list[str], key: str) -> dict[str, Any]:
    receipts, lots = load_bill(db, plants, key)
    variance = _variance_for(db, receipts[0].plant_id, key) if receipts else None
    frozen = wv.weights_frozen(db, variance)
    summary = bill_summary(db, key, receipts, lots, variance)
    summary.pop("search_text", None)
    return {
        **summary,
        "lots": [lot_payload(db, lot, frozen) for lot in lots],
        "weight_check": wv.variance_payload(db, variance) if variance is not None else None,
        "weights_frozen": frozen,
        "limits": dict(zip(("notify_kg", "auto_kg"), (float(v) for v in (
            (variance.notify_kg, variance.auto_kg) if variance is not None else wv.plant_limits(db, receipts[0].plant_id) if receipts else (wv.DEFAULT_NOTIFY_KG, wv.DEFAULT_AUTO_KG))))),
    }


# ── Saving rows ────────────────────────────────────────────────────────────────────────────────

def _qty_text(value: Decimal, uom: str) -> str:
    unit = "kg" if wv.is_kg(uom) else str(uom or "").lower()
    return f"{value:,.3f}".rstrip("0").rstrip(".") + f" {unit}"


def typo_guard(actual: Decimal, bill: Optional[Decimal], uom: str) -> Optional[str]:
    if bill is None or bill <= 0:
        return None
    if abs(actual - bill) / bill > TYPO_GUARD:
        return f"Check: {_qty_text(actual, uom)} vs bill {_qty_text(bill, uom)}. Confirm the weight to save it."
    return None


def _row_fingerprint(row: dict[str, Any]) -> str:
    return canonical_hash({key: value for key, value in row.items() if key not in {"idempotency_key", "base_inspection_id", "confirm_far"}})


def _saved_key(db: Session, plant_id: str, key: str) -> Optional[IncomingQcEntryKey]:
    return db.query(IncomingQcEntryKey).filter(IncomingQcEntryKey.plant_id == plant_id, IncomingQcEntryKey.idempotency_key == key).first()


def save_entries(db: Session, plant_id: str, key: str, rows: list[dict[str, Any]], current_user: dict) -> dict[str, Any]:
    from ..routers.quality import QualityInspectionCreate, record_quality_inspection
    from .receipt_quality import refresh_receipt_stock

    receipts, _ = load_bill(db, [plant_id], key)
    actor = actor_of(current_user)
    results: list[dict[str, Any]] = []
    for row in rows:
        entity_type = str(row["entity_type"]).upper()
        entity_id = uuid.UUID(str(row["entity_id"]))
        result: dict[str, Any] = {"entity_type": entity_type, "entity_id": str(entity_id), "idempotency_key": row["idempotency_key"]}
        fingerprint = _row_fingerprint(row)
        saved = _saved_key(db, plant_id, row["idempotency_key"])
        if saved is not None:
            if saved.fingerprint != fingerprint or saved.entity_id != entity_id:
                results.append({**result, "ok": False, "status_code": 409, "message": "This row was already saved with other values. Refresh the bill."})
            else:
                results.append({**(saved.result or {}), "idempotent": True})
            continue
        try:
            with db.begin_nested():
                outcome = _save_row(db, plant_id, key, receipts, row, entity_type, entity_id, current_user, actor,
                                    QualityInspectionCreate, record_quality_inspection, refresh_receipt_stock)
                stored = {**result, "ok": True, **outcome}
                db.add(IncomingQcEntryKey(plant_id=plant_id, idempotency_key=row["idempotency_key"], kind="ENTRY", entity_type=entity_type,
                                          entity_id=entity_id, fingerprint=fingerprint, result=stored, created_by=actor))
                db.flush()
            results.append(stored)
        except HTTPException as exc:
            detail = exc.detail if isinstance(exc.detail, str) else (exc.detail or {}).get("message") if isinstance(exc.detail, dict) else str(exc.detail)
            results.append({**result, "ok": False, "status_code": exc.status_code, "message": detail or "Not saved"})
    variance_error = None
    if any(item.get("ok") and not item.get("idempotent") for item in results) and receipts:
        try:
            with db.begin_nested():
                wv.recompute(db, plant_id, key, ctx_of(current_user))
        except HTTPException as exc:
            variance_error = str(exc.detail)
    db.commit()
    detail = bill_detail(db, [plant_id], key)
    return {"rows": results, "saved": sum(1 for item in results if item.get("ok")), "failed": sum(1 for item in results if not item.get("ok")),
            "variance_error": variance_error, "bill": detail}


def _resolve_barrel_gross_to_net(
    db: Session,
    plant_id: str,
    lot: wv.LotFact,
    row: dict[str, Any],
) -> tuple[Optional[Decimal], Optional[dict[str, Any]]]:
    """For adhesive barrels weighed by gross scale weight, subtract the vendor+barrel-size monthly avg empty weight."""
    gross_raw = row.get("gross_weight_kg")
    if gross_raw is None:
        return None, None
    gross = wv.dec(gross_raw)
    if gross is None or gross <= 0 or gross > MAX_QTY:
        raise HTTPException(status_code=422, detail="Enter the barrel gross scale weight as a number above zero.")
    gross = wv.q3(gross)
    meta = dict(lot.entity.inward_metadata or {})
    chosen_bt_id = row.get("barrel_type_id") or meta.get("barrel_type_id") or (getattr(lot.line, "barrel_type_id", None) if lot.line is not None else None)
    supplier_id = (lot.receipt.supplier_id if lot.receipt is not None and lot.receipt.supplier_id else getattr(lot.entity, "supplier_id", None))
    receipt_day = lot.receipt.received_date if lot.receipt is not None else None
    lookup = barrels_svc.lookup_empty_barrel_weight(
        db,
        plant_id,
        barrel_type_id=chosen_bt_id,
        supplier_id=supplier_id,
        on_date=receipt_day,
    )
    if lookup["empty_weight_source"] == "NO_BARREL_TYPE":
        raise HTTPException(
            status_code=422,
            detail=f"{lot.code}: Choose the vendor barrel size and record this month's avg empty barrel weight before weighing.",
        )
    if lookup["empty_weight_kg"] is None:
        label = lookup.get("container_label") or "this barrel size"
        raise HTTPException(
            status_code=422,
            detail=f"{lot.code}: Monthly avg empty barrel weight for {label} ({lookup['month']}) is not entered yet. Enter it first so net weight can be checked.",
        )
    empty_wt = wv.q3(wv.dec(lookup["empty_weight_kg"]))
    net = wv.q3(gross - empty_wt)
    if net <= 0:
        raise HTTPException(
            status_code=422,
            detail=f"{lot.code}: Gross scale weight ({float(gross):g} kg) must be greater than the empty barrel weight ({float(empty_wt):g} kg).",
        )
    return net, {
        "barrel_type_id": lookup["barrel_type_id"],
        "container_code": lookup.get("container_code"),
        "container_label": lookup.get("container_label"),
        "qc_gross_weight_kg": float(gross),
        "qc_empty_barrel_weight_kg": float(empty_wt),
        "qc_empty_weight_month": lookup["month"],
        "actual_net_kg": float(net),
    }


def _save_row(db, plant_id, key, receipts, row, entity_type, entity_id, current_user, actor, QualityInspectionCreate,
              record_quality_inspection, refresh_receipt_stock) -> dict[str, Any]:
    _, lots = load_bill(db, [plant_id], key)
    lot = next((item for item in lots if item.entity_type == entity_type and item.entity_id == entity_id), None)
    if lot is None:
        other = bill_key_of_lot(db, [plant_id], entity_type, entity_id)
        raise HTTPException(status_code=404, detail="This lot is on another bill; open that bill to enter it." if other else "Lot not found in this plant")
    decision = str(row.get("decision") or "ACCEPT").upper()
    if row.get("change") and decision == "ACCEPT":
        # Change decision never accepts (approved plan, 29 Nov 2026): a held lot is released only by a re-test.
        raise HTTPException(status_code=409, detail=(
            f"{lot.code}: Change decision moves a lot only to Hold or Reject. "
            + ("To release a held lot, re-test it on the sheet; the readings decide." if can_retest(lot) else "")).strip())
    barrel_net, barrel_weight_meta = _resolve_barrel_gross_to_net(db, plant_id, lot, row)
    actual = barrel_net if barrel_net is not None else row.get("actual_qty")
    actual = wv.dec(actual) if actual is not None else None
    if actual is not None and (actual <= 0 or actual > MAX_QTY):
        raise HTTPException(status_code=422, detail="Enter the actual weight as a number above zero.")
    if actual is not None:
        actual = wv.q3(actual)
    variance = db.query(PurchaseWeightVariance).filter(PurchaseWeightVariance.plant_id == plant_id, PurchaseWeightVariance.bill_key == key).first()
    if actual is not None and lot.actual_qty is not None and actual != lot.actual_qty:
        when = lot.entity.weighed_at.replace(tzinfo=timezone.utc).astimezone(IST).strftime("%d %b %H:%M") if lot.entity.weighed_at else ""
        weigher = person_name(lot.entity.weighed_by, people_names(token_of(current_user)), "someone")
        raise HTTPException(status_code=409, detail=f"Already weighed by {weigher} {when}: {_qty_text(lot.actual_qty, lot.uom)}. Use Re-weigh with a reason to change it.")
    new_weight = actual is not None and lot.actual_qty is None
    if new_weight:
        frozen = wv.weights_frozen(db, variance)
        if frozen:
            raise HTTPException(status_code=409, detail=frozen)
        if not row.get("confirm_far"):
            warning = typo_guard(actual, lot.bill_qty, lot.uom)
            if warning:
                raise HTTPException(status_code=422, detail=warning)
    if decision == "ACCEPT" and lot.bill_qty is not None and actual is None and lot.actual_qty is None:
        raise HTTPException(status_code=422, detail="Weigh it first: Accept needs the actual weight. Hold or Reject do not.")
    if decision == "NONE" and not new_weight:
        raise HTTPException(status_code=422, detail="Nothing to save on this row.")
    base = row.get("base_inspection_id")
    current_inspection = str(lot.inspection.id) if lot.inspection is not None else ""
    if decision != "NONE" and base is not None and str(base) != current_inspection:
        who = person_name(lot.inspection.created_by if lot.inspection is not None else None, people_names(token_of(current_user)), "someone")
        raise HTTPException(status_code=409, detail=f"Already checked by {who} since you opened the bill. Refresh the bill.")
    # A saved decision is locked (29 Nov 2026): only an explicit change by QC, the plant head or the owner, with a
    # reason, moves it; a stale tab or a second Accept never silently overrides it.
    decided = decision_of(lot)
    change = bool(row.get("change"))
    change_choice = None
    # A held lot takes a re-test on the sheet (as before 29 Nov): fresh readings, and the evaluation decides.
    retest = decision != "NONE" and not change and decided is not None and can_retest(lot)
    if decision != "NONE" and decided is not None and not change and not retest:
        raise HTTPException(status_code=409, detail=f"{lot.code} is already decided: {_decided_words(decided, people_names(token_of(current_user)))}. Refresh the bill; QC, the plant head or the owner can change the decision.")
    readings_in = {code: value for code, value in (row.get("readings") or {}).items() if code not in RETIRED_CODES and value not in (None, "")}
    if retest:
        if decision == "REJECT":
            raise HTTPException(status_code=409, detail=f"{lot.code} is held. To reject it use Change decision with a reason; a re-test only takes fresh readings.")
        held_by_change = change_hold_of(db, lot)
        if held_by_change is not None and not qc_change_hold.may_release(current_user):
            raise HTTPException(status_code=403, detail=f"{lot.code}: {change_hold_words(db, lot, held_by_change)}")
        needed = retest_checks(db, lot)
        missing = [code for code in needed if code not in readings_in]
        if not readings_in or missing:
            labels = {str(rule.get("code")): str(rule.get("label") or rule.get("code")) for rule in ((effective_profile(lot) or {}).get("parameters") or []) if isinstance(rule, dict)}
            names = ", ".join(labels.get(code, code) for code in (missing or needed)) or "the checks"
            raise HTTPException(status_code=422, detail=f"{lot.code} is held: a re-test needs fresh readings ({names}). The readings decide whether it is released.")
    if change:
        if decision == "NONE":
            raise HTTPException(status_code=422, detail="Choose the new decision.")
        if decided is None:
            if lot_state(lot)[0] == "RETURNED":
                raise HTTPException(status_code=409, detail=f"{lot.code} was returned to the supplier; its QC decision can no longer change.")
            raise HTTPException(status_code=409, detail=f"{lot.code} has no saved decision yet. Inspect it on the sheet.")
        roles = _roles_of(current_user)
        if not roles & CHANGE_ROLES:
            raise HTTPException(status_code=403, detail="Only QC, the plant head or the owner can change a saved QC decision.")
        blocked = change_blocked(db, lot)
        if blocked:
            raise HTTPException(status_code=409, detail=blocked)
        allowed_for = target_roles(lot)
        if decision in allowed_for and not roles & set(allowed_for[decision]):
            raise HTTPException(status_code=403, detail=f"Only QC or the owner can move a rejected lot back to Hold ({lot.code}).")
        targets = change_targets(lot, current_user)
        if decision not in targets:
            allowed = " or ".join(DECISION_WORDS[target] for target in targets) or "nothing else"
            raise HTTPException(status_code=409, detail=f"{lot.code} is {decided['words'].lower()}: it can move to {allowed}, not {DECISION_WORDS.get(decision, decision).title()}.")
        change_choice = resolve_reason(category="QC_DECISION_CHANGE", code=row.get("change_reason_code"), note=row.get("change_reason_note"),
                                       plant_id=plant_id, token=token_of(current_user), required=True, what="changing the QC decision")
    elif decision != "NONE" and (str(lot.entity.stock_status or "").upper() not in ENTRY_STATES or lot.rejected):
        raise HTTPException(status_code=409, detail=f"{lot.code} is {lot_state(lot)[1].lower()}; it cannot be inspected here.")
    if new_weight:
        lot.entity.actual_qty = actual
        lot.entity.weighed_at = datetime.utcnow()
        lot.entity.weighed_by = actor
        lot.entity.weigh_note = (str(row.get("note") or "").strip() or None) if decision == "NONE" else lot.entity.weigh_note
        if barrel_weight_meta:
            lot.entity.inward_metadata = {**(lot.entity.inward_metadata or {}), **barrel_weight_meta}
            flag_modified(lot.entity, "inward_metadata")
    outcome: dict[str, Any] = {"actual_qty": float(actual if actual is not None else lot.actual_qty) if (actual is not None or lot.actual_qty is not None) else None,
                               "weighed": new_weight}
    if decision != "NONE":
        relax_entity_profile(lot)
    # The inspection path re-reads the lot with populate_existing: flush the weight and the relaxed
    # standard first so they are not overwritten.
    db.flush()
    if decision != "NONE":
        readings = readings_in
        reason_code = str(row.get("reason_code") or "").strip().upper() or None
        holds = [hold for hold in lot.holds if hold.hold_kind == "INSPECTION" and hold.source_inspection_id]
        close = bool(row.get("close_holds")) and decision == "ACCEPT" and holds
        payload = QualityInspectionCreate(
            entity_type=entity_type, entity_id=entity_id, source="INWARD", readings=readings,
            reasons={code: "x" for code in readings} if reason_code else {},
            disposition=None if decision == "ACCEPT" else decision,
            notes=(str(row.get("note") or "").strip() or None) if not reason_code else None,
            reason_code=reason_code, reason_note=(str(row.get("reason_note") or "").strip() or None),
            resolve_hold_ids=[hold.id for hold in holds] if close else [],
        )
        # A re-test closes the earlier holds only when its readings pass; out of band it stays held (with the
        # reason), for the concession route.
        response = record_quality_inspection(payload, db, plant_id, current_user, commit=False,
                                             extra_roles=frozenset({"PlantManager"}) if change_choice is not None else frozenset(),
                                             close_holds_on_pass=retest)
        if response.status in {"FAIL", "INVALID"} and not reason_code:
            failing = ", ".join(str(item.get("label") or item.get("code") or "") for item in response.failures if isinstance(item, dict)) or "a check"
            raise HTTPException(status_code=422, detail=f"{failing} is out of band: choose a reason (Incoming QC) to hold it.")
        outcome.update({"inspection_id": str(response.id), "status": response.status, "disposition": response.disposition,
                        "stock_status": response.stock_status})
        if change_choice is not None:
            record = db.get(InventoryQualityInspection, response.id)
            if record is not None:
                record.evaluation = {**(record.evaluation or {}), "decision_change": {
                    "from": decided["kind"], "from_words": decided["words"], "from_by": decided.get("by"), "from_at": decided.get("at"),
                    "from_inspection_id": current_inspection or None, "to": decision, "by": actor, "by_name": actor_name(current_user),
                    "at": datetime.utcnow().isoformat(),
                    "reason_code": change_choice.code, "reason_label": change_choice.label, "reason_note": change_choice.note,
                }}
                flag_modified(record, "evaluation")
            outcome["changed_from"] = decided["kind"]
    if lot.line is not None:
        db.flush()
        refresh_receipt_stock(db, lot.line)
    db.flush()
    db.refresh(lot.entity)
    outcome["stock_status"] = lot.entity.stock_status
    released = str(lot.entity.stock_status).upper() == "UNRESTRICTED"
    outcome["message"] = (("Weighed · " if new_weight else "") + ("released for issue" if released else "held" if decision != "NONE" else "saved"))
    outcome["released"] = released
    if retest:
        outcome["retest"] = True
        outcome["message"] = "Re-test in band · released for issue" if released else (
            "Re-test in band · still held (earlier hold kept open)" if outcome.get("status") == "PASS" else "Re-test out of band · still held")
    if change_choice is not None:
        now_words = "Rejected" if decision == "REJECT" else "Held" if not released else "Accepted · usable"
        outcome["message"] = f"Decision changed: {decided['words']} → {now_words}"
        try:
            from ..utils.audit_client import emit_audit_event

            emit_audit_event(
                token=current_user.get("token", ""), event_type="incoming_qc_decision_changed", entity_type=entity_type.lower(),
                entity_id=str(entity_id), plant_id=str(plant_id), actor_role=str((current_user.get("roles") or ["?"])[0]), actor_email=actor,
                summary=f"{lot.code}: QC decision changed from {decided['words']} to {now_words} ({change_choice.text})",
                payload={"from": decided["kind"], "to": decision, "reason_code": change_choice.code, "reason_note": change_choice.note,
                         "inspection_id": outcome.get("inspection_id")},
            )
        except Exception:  # the audit trail never blocks the QC desk
            pass
    return outcome


def reweigh(db: Session, plant_id: str, entity_type: str, entity_id: uuid.UUID, body: dict[str, Any], current_user: dict) -> dict[str, Any]:
    actor = actor_of(current_user)
    request_key = f"reweigh:{body['request_id']}"
    fingerprint = canonical_hash({key: value for key, value in body.items() if key != "request_id"})
    saved = _saved_key(db, plant_id, request_key)
    if saved is not None:
        if saved.fingerprint != fingerprint:
            raise HTTPException(status_code=409, detail="This correction was already saved with other values.")
        return {**(saved.result or {}), "idempotent": True}
    key = bill_key_of_lot(db, [plant_id], entity_type, entity_id)
    if key is None:
        raise HTTPException(status_code=404, detail="Lot not found in this plant")
    receipts, lots = load_bill(db, [plant_id], key)
    lot = next((item for item in lots if item.entity_type == entity_type.upper() and item.entity_id == entity_id), None)
    if lot is None:
        raise HTTPException(status_code=404, detail="Lot not found in this plant")
    if lot.actual_qty is None:
        raise HTTPException(status_code=409, detail="Not weighed yet: enter the weight on the bill sheet.")
    expected = wv.dec(body.get("expected_actual_qty")) if body.get("expected_actual_qty") is not None else None
    if expected is not None and wv.q3(expected) != lot.actual_qty:
        raise HTTPException(status_code=409, detail=f"The weight changed to {_qty_text(lot.actual_qty, lot.uom)} since you opened it. Refresh the bill.")
    barrel_net, barrel_weight_meta = _resolve_barrel_gross_to_net(db, plant_id, lot, body)
    actual = barrel_net if barrel_net is not None else wv.dec(body.get("actual_qty"))
    if actual is None or actual <= 0 or actual > MAX_QTY:
        raise HTTPException(status_code=422, detail="Enter the corrected weight as a number above zero.")
    actual = wv.q3(actual)
    if actual == lot.actual_qty:
        raise HTTPException(status_code=422, detail="That is the weight already saved.")
    variance = db.query(PurchaseWeightVariance).filter(PurchaseWeightVariance.plant_id == plant_id, PurchaseWeightVariance.bill_key == key).with_for_update().first()
    if variance is not None:
        wv.sync_closed(db, variance)
    frozen = wv.weights_frozen(db, variance)
    if frozen:
        raise HTTPException(status_code=409, detail=frozen)
    if variance is not None and variance.status == "CLOSED":
        raise HTTPException(status_code=409, detail="The weight case of this bill is closed; its weights can no longer change.")
    issued = issued_reason(db, lot)
    if issued:
        raise HTTPException(status_code=409, detail=issued)
    if not body.get("confirm_far"):
        warning = typo_guard(actual, lot.bill_qty, lot.uom)
        if warning:
            raise HTTPException(status_code=422, detail=warning)
    choice = resolve_reason(category="WEIGH_CORRECTION", code=body.get("reason_code"), note=body.get("reason_note"),
                            plant_id=plant_id, token=token_of(current_user), what="the weight correction")
    entity = lot.entity
    meta = dict(entity.inward_metadata or {})
    if barrel_weight_meta:
        meta.update(barrel_weight_meta)
    meta["weigh_history"] = [*(meta.get("weigh_history") or []), {
        "from": str(lot.actual_qty), "to": str(actual), "by": actor, "by_name": actor_name(current_user), "at": datetime.utcnow().isoformat(),
        "previous_by": entity.weighed_by, "previous_at": _iso(entity.weighed_at),
        "reason_code": choice.code, "reason_label": choice.label, "reason_note": choice.note,
    }][-20:]
    entity.inward_metadata = meta
    flag_modified(entity, "inward_metadata")
    entity.actual_qty = actual
    entity.weighed_at = datetime.utcnow()
    entity.weighed_by = actor
    entity.weigh_note = choice.text
    db.flush()
    if receipts:
        wv.recompute(db, plant_id, key, ctx_of(current_user))
    result = {"ok": True, "entity_type": lot.entity_type, "entity_id": str(entity_id), "actual_qty": float(actual), "bill_key": key}
    db.add(IncomingQcEntryKey(plant_id=plant_id, idempotency_key=request_key, kind="REWEIGH", entity_type=lot.entity_type,
                              entity_id=entity_id, fingerprint=fingerprint, result=result, created_by=actor))
    db.commit()
    return {**result, "bill": bill_detail(db, [plant_id], key)}
