"""Open POs, dated POs and the purchase planner supply (R2, 29 Nov 2026).

Rules (plan R2 and the approved decisions):
- Called off per open PO line = Σ (qty_ordered − qty_short_closed) of the dated PO lines linked to it, cancelled
  dated POs left out; received = Σ qty_received; balance = line qty − called off (no line qty: no line balance).
  The header balance is the total kg − Σ called off. Nothing is stored, so short-closing a dated PO gives its
  unreceived kg back to the balance by itself.
- Over-release (calling off past a line's qty or the total) warns. The Owner may go up to +10% with an
  OPEN_PO_AMEND reason; past +10%, or anyone else past the open PO, is refused: amend the open PO first.
- A dated PO's number continues the open PO's: ``<open_po_no>/<NN>``.
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_CEILING
from typing import Any, Iterable, Optional

from fastapi import HTTPException
from sqlalchemy import func, text
from sqlalchemy.orm import Session, selectinload

from ..models import (
    DocumentSeries,
    PurchaseLineSchedule,
    PurchaseOpenOrder,
    PurchaseOpenOrderEvent,
    PurchaseOpenOrderLine,
    PurchaseOrder,
    PurchaseOrderLine,
    PurchaseReceipt,
    PurchaseReceiptLine,
)
from ..models_weight import PlantSetting
from ..utils.people import actor_name, person_name
from .books import ist_today
from .po_print import DEFAULT_OPEN_PO_PREFIX, DEFAULT_TAGLINE, DEFAULT_TERMS, description_rows, en_in, item_label, master_spec

EPS = 1e-6
OVER_ALLOWANCE = Decimal("0.10")
PENDING_PO_STATUSES = {"DRAFT", "SUBMITTED", "REJECTED", "REVISION_REQUIRED"}
RECEIVABLE_PO_STATUSES = {"APPROVED", "PARTIALLY_RECEIVED"}
OPEN_PO_ITEM_TYPES = {"RAW_PAPER", "ADHESIVE", "PARCHMENT", "PACKAGING"}
RESERVED_PREFIXES = {"RP-PM", "OT"}
PREFIX_PATTERN = re.compile(r"^[A-Z0-9][A-Z0-9/\-]{0,19}$")
EVENT_LABELS = {
    "CREATED": "Raised", "SUBMITTED": "Sent to the Owner", "APPROVED": "Approved", "REJECTED": "Returned by the Owner",
    "EDITED": "Draft edited", "AMENDED": "Amended", "SHORT_CLOSED": "Short closed", "CANCELLED": "Cancelled",
    "CALLED_OFF": "Dated PO booked", "CALL_OFF_OVER": "Booked past the open PO", "RESCHEDULED": "Delivery moved",
    "PULLED_NEXT": "Next delivery pulled in",
}


def _dec(value: Any) -> Decimal:
    return Decimal(str(value if value not in (None, "") else 0))


def _f(value: Any, places: int = 3) -> float:
    return round(float(value or 0), places)


def _enum(value: Any) -> str:
    return str(getattr(value, "value", value) or "")


def actor_of(current_user: dict) -> str:
    return str(current_user.get("actor_identity") or current_user.get("actual_sub") or current_user.get("sub") or "system")


def role_of(current_user: dict) -> str:
    return str((current_user.get("roles") or ["?"])[0])


def kg_words(value: Any) -> str:
    return f"{en_in(value, 3, keep_places=False)} kg"


# ---------------------------------------------------------------- purchase print settings (System › Plants)


def clean_prefix(value: Any) -> str:
    prefix = re.sub(r"\s+", "", str(value or "")).upper().rstrip("/")
    if not PREFIX_PATTERN.match(prefix or ""):
        raise HTTPException(422, "The open PO prefix is 1–20 letters, digits, - or /, for example U-II or OPO.")
    if prefix in RESERVED_PREFIXES:
        raise HTTPException(422, f"{prefix} is the series of normal POs. Pick another prefix for open POs.")
    return prefix


def settings_payload(plant_id: str, row: Optional[PlantSetting]) -> dict[str, Any]:
    terms = row.po_terms if row is not None and isinstance(row.po_terms, list) and row.po_terms else list(DEFAULT_TERMS)
    head = dict(row.po_letterhead or {}) if row is not None and isinstance(row.po_letterhead, dict) else {}
    return {
        "plant_id": plant_id,
        "open_po_prefix": (row.open_po_prefix if row is not None and row.open_po_prefix else DEFAULT_OPEN_PO_PREFIX),
        "terms": [str(term) for term in terms],
        "letterhead": {"tagline": head.get("tagline") or DEFAULT_TAGLINE, "email": head.get("email") or "", "phone": head.get("phone") or ""},
        "version": int(getattr(row, "purchase_settings_version", 0) or 0) if row is not None else 0,
        "is_default": row is None or not (row.open_po_prefix or row.po_terms or row.po_letterhead),
        "updated_by": row.updated_by if row is not None else None,
    }


def plant_settings(db: Session, plant_id: str) -> dict[str, Any]:
    return settings_payload(plant_id, db.get(PlantSetting, plant_id))


# ---------------------------------------------------------------- numbering


def next_open_po_no(db: Session, plant_id: str, prefix: str) -> str:
    """``<prefix>/<NN>`` from the plant's OPEN_PO series; a number already used in the plant is skipped."""
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": f"open-po-series:{plant_id}"})
    series = db.query(DocumentSeries).filter(
        DocumentSeries.plant_id == plant_id, DocumentSeries.document_type == "OPEN_PO", DocumentSeries.category == "OPEN",
    ).with_for_update().first()
    if series is None:
        series = DocumentSeries(plant_id=plant_id, document_type="OPEN_PO", category="OPEN", prefix=prefix, next_value=1)
        db.add(series)
        db.flush()
    sequence = int(series.next_value or 1)
    while True:
        candidate = f"{prefix}/{sequence:02d}"
        taken = db.query(PurchaseOpenOrder.id).filter(PurchaseOpenOrder.plant_id == plant_id, PurchaseOpenOrder.open_po_no == candidate).first() \
            or db.query(PurchaseOrder.id).filter(PurchaseOrder.plant_id == plant_id, PurchaseOrder.po_no == candidate).first()
        if not taken:
            break
        sequence += 1
    series.prefix = prefix
    series.next_value = sequence + 1
    series.version = int(series.version or 1) + 1
    return candidate


def next_dated_po_no(db: Session, open_order: PurchaseOpenOrder) -> str:
    """``<open_po_no>/<NN>`` (OPO/17/03); unique per plant, a taken number is skipped."""
    sequence = int(open_order.next_call_off_no or 1)
    while True:
        candidate = f"{open_order.open_po_no}/{sequence:02d}"
        if not db.query(PurchaseOrder.id).filter(PurchaseOrder.plant_id == open_order.plant_id, PurchaseOrder.po_no == candidate).first():
            break
        sequence += 1
    open_order.next_call_off_no = sequence + 1
    return candidate


# ---------------------------------------------------------------- balances


def linked_lines(db: Session, open_order_ids: Iterable[Any]) -> list[tuple[PurchaseOrderLine, PurchaseOrder]]:
    ids = list(open_order_ids)
    if not ids:
        return []
    return db.query(PurchaseOrderLine, PurchaseOrder).join(PurchaseOrder, PurchaseOrderLine.purchase_order_id == PurchaseOrder.id).filter(
        PurchaseOrder.open_order_id.in_(ids), PurchaseOrder.status != "CANCELLED",
    ).all()


def balances_from(rows: Iterable[tuple[Any, Any]], *, exclude_po_id: Any = None) -> dict[str, dict[str, Decimal]]:
    """Per open PO line id: called_off, received, pending (on dated POs not approved yet), short_closed."""
    out: dict[str, dict[str, Decimal]] = defaultdict(lambda: {"called_off": Decimal(0), "received": Decimal(0), "pending": Decimal(0), "short_closed": Decimal(0)})
    for line, order in rows:
        if not line.open_order_line_id or order.status == "CANCELLED":
            continue
        if exclude_po_id is not None and str(order.id) == str(exclude_po_id):
            continue
        entry = out[str(line.open_order_line_id)]
        called = max(Decimal(0), _dec(line.qty_ordered) - _dec(line.qty_short_closed))
        entry["called_off"] += called
        entry["received"] += _dec(line.qty_received)
        entry["short_closed"] += _dec(line.qty_short_closed)
        if order.status in PENDING_PO_STATUSES:
            entry["pending"] += called
    return out


def _line_payload(line: PurchaseOpenOrderLine, balance: dict[str, Decimal]) -> dict[str, Any]:
    item = line.item
    spec = dict(line.spec_json or {})
    print_spec = {**spec, "width_mm": line.width_mm, "diameter_in": line.diameter_in, **({"cobb": line.cobb} if line.cobb else {})}
    print_spec = {key: value for key, value in print_spec.items() if value not in (None, "")}
    code = item.item_code if item else line.item_code_snapshot
    called = balance["called_off"]
    qty = _dec(line.qty_kg) if line.qty_kg is not None else None
    return {
        "id": str(line.id), "line_no": line.line_no, "item_id": str(line.item_id),
        "item_code": code, "item_name": item.name if item else line.item_name_snapshot,
        "item_label": item_label(item, spec), "uom": line.uom or "KG",
        "rate": float(line.rate) if line.rate is not None else None,
        "qty_kg": float(line.qty_kg) if line.qty_kg is not None else None,
        "width_mm": float(line.width_mm) if line.width_mm is not None else None,
        "diameter_in": float(line.diameter_in) if line.diameter_in is not None else None,
        "cobb": line.cobb, "spec": spec, "notes": line.notes,
        "master_spec": master_spec(item) if item else {},
        "called_off_kg": _f(called), "received_kg": _f(balance["received"]), "pending_kg": _f(balance["pending"]),
        "short_closed_kg": _f(balance["short_closed"]),
        "balance_kg": _f(qty - called) if qty is not None else None,
        "over_kg": _f(max(Decimal(0), called - qty)) if qty is not None else 0.0,
        "description_rows": list(description_rows(code, print_spec, description=item.name if item else line.item_name_snapshot)),
    }


def status_label(order: PurchaseOpenOrder, balance_kg: Decimal, today: date) -> str:
    if order.status == "DRAFT":
        return {"PENDING": "Waiting for the Owner", "REJECTED": "Returned"}.get(order.approval_state or "", "Draft")
    if order.status == "ACTIVE":
        if order.valid_till and order.valid_till < today:
            return "Expired"
        if balance_kg <= Decimal("0.0005"):
            return "Fully called off"
        return "Active"
    return {"CLOSED": "Closed", "CANCELLED": "Cancelled"}.get(order.status, order.status.title())


def summary(order: PurchaseOpenOrder, balances: dict[str, dict[str, Decimal]], *, dated: Optional[list[dict[str, Any]]] = None,
            with_lines: bool = False, today: Optional[date] = None) -> dict[str, Any]:
    today = today or ist_today()
    zero = {"called_off": Decimal(0), "received": Decimal(0), "pending": Decimal(0), "short_closed": Decimal(0)}
    lines = [_line_payload(line, balances.get(str(line.id), zero)) for line in order.lines or []]
    called = sum((balances.get(str(line.id), zero)["called_off"] for line in order.lines or []), Decimal(0))
    received = sum((balances.get(str(line.id), zero)["received"] for line in order.lines or []), Decimal(0))
    pending = sum((balances.get(str(line.id), zero)["pending"] for line in order.lines or []), Decimal(0))
    balance = _dec(order.total_qty_kg) - called
    expired = bool(order.valid_till and order.valid_till < today)
    upcoming = sorted(row["delivery_date"] for row in dated or [] if row.get("delivery_date") and row["delivery_date"] >= today.isoformat()
                      and row["status"] not in {"RECEIVED", "SHORT_CLOSED", "CANCELLED"})
    out = {
        "id": str(order.id), "open_po_no": order.open_po_no, "status": order.status,
        "status_label": status_label(order, balance, today), "approval_state": order.approval_state,
        "supplier_id": str(order.supplier_id), "supplier_name": order.supplier_name_snapshot,
        "po_date": order.po_date.isoformat() if order.po_date else None,
        "valid_till": order.valid_till.isoformat() if order.valid_till else None, "expired": expired,
        "contact_person": order.contact_person, "total_qty_kg": _f(order.total_qty_kg),
        "called_off_kg": _f(called), "received_kg": _f(received), "pending_kg": _f(pending), "balance_kg": _f(balance),
        "line_count": len(lines), "grades": [row["item_code"] for row in lines],
        "dated_po_count": len(dated or []), "next_delivery_date": upcoming[0] if upcoming else None,
        "revision_no": int(order.revision_no or 1), "version": int(order.version or 1),
        "created_by": order.created_by, "created_at": order.created_at.isoformat() if order.created_at else None,
        "can_call_off": order.status == "ACTIVE" and not expired,
    }
    if with_lines:
        out["lines"] = lines
    return out


def status_word(order: PurchaseOrder, *, open_kg: float, received_kg: float, date_value: Optional[date], today: date,
                confirmed: bool = False) -> tuple[str, str]:
    status = order.status
    if status in {"DRAFT", "REJECTED", "REVISION_REQUIRED"}:
        return "draft", "Returned" if status in {"REJECTED", "REVISION_REQUIRED"} else "Draft"
    if status == "SUBMITTED":
        return "waiting", "Waiting for the Owner"
    if status in {"RECEIVED"} or (open_kg <= EPS and received_kg > 0):
        return "received", "Received"
    if status in {"SHORT_CLOSED", "CANCELLED"}:
        return "received" if received_kg > 0 else "closed", "Short closed" if status == "SHORT_CLOSED" else "Cancelled"
    if date_value and date_value < today and open_kg > EPS:
        return "overdue", "Overdue"
    if received_kg > 0:
        return "partly_received", "Partly received"
    if confirmed:
        return "confirmed", "Confirmed"
    if order.sent_at:
        return "sent", "Sent"
    return "approved", "Approved"


def dated_orders(db: Session, open_order: PurchaseOpenOrder, today: Optional[date] = None) -> list[dict[str, Any]]:
    today = today or ist_today()
    orders = db.query(PurchaseOrder).options(selectinload(PurchaseOrder.lines)).filter(
        PurchaseOrder.open_order_id == open_order.id).order_by(PurchaseOrder.created_at.asc()).all()
    out = []
    for order in orders:
        lines = list(order.lines or [])
        qty = sum((_dec(line.qty_ordered) for line in lines), Decimal(0))
        received = sum((_dec(line.qty_received) for line in lines), Decimal(0))
        short = sum((_dec(line.qty_short_closed) for line in lines), Decimal(0))
        open_kg = max(Decimal(0), qty - received - short)
        metadata = dict(order.metadata_json or {})
        delivery = order.expected_date
        word, label = status_word(order, open_kg=float(open_kg), received_kg=float(received), date_value=delivery, today=today,
                                  confirmed=bool(order.vendor_confirmed_at))
        out.append({
            "id": str(order.id), "po_no": order.po_no, "status": order.status, "status_word": label, "status_key": word,
            "delivery_date": delivery.isoformat() if delivery else None,
            "qty_kg": _f(qty), "received_kg": _f(received), "short_closed_kg": _f(short), "open_kg": _f(open_kg),
            "amount": round(sum(float(line.qty_ordered or 0) * float(line.unit_cost or 0) for line in lines), 2),
            "unscheduled": bool(metadata.get("unscheduled")), "version": int(order.version or 1),
        })
    return out


def event_payload(event: PurchaseOpenOrderEvent, names: Optional[dict[str, str]] = None) -> dict[str, Any]:
    return {
        "id": str(event.id), "event_type": event.event_type, "label": EVENT_LABELS.get(event.event_type, event.event_type.title()),
        "actor": event.actor, "actor_name": getattr(event, "actor_name", None) or person_name(event.actor, names, "Someone"),
        "actor_role": event.actor_role, "at": event.created_at.isoformat() if event.created_at else None,
        "reason_code": event.reason_code, "reason_label": event.reason_label, "reason_note": event.reason_note,
        "before": event.before_json, "after": event.after_json, "revision_no": int(event.revision_no or 1),
        "purchase_order_id": str(event.purchase_order_id) if event.purchase_order_id else None,
    }


def detail(db: Session, order: PurchaseOpenOrder, *, owner_may_decide: bool = False,
           names: Optional[dict[str, str]] = None) -> dict[str, Any]:
    balances = balances_from(linked_lines(db, [order.id]))
    dated = dated_orders(db, order)
    out = summary(order, balances, dated=dated, with_lines=True)
    out.update({
        "vendor_snapshot": dict(order.vendor_snapshot or {}), "terms": [str(row) for row in order.terms or []],
        "special_instruction": order.special_instruction, "notes": order.notes, "dated_pos": dated,
        "events": [event_payload(event, names) for event in sorted(order.events or [], key=lambda row: row.created_at or datetime.min, reverse=True)],
        "submitted_by": order.submitted_by, "approved_by": order.approved_by,
        "approved_at": order.approved_at.isoformat() if order.approved_at else None,
        "rejection_reason": order.rejection_reason,
        "close_reason": " · ".join(filter(None, [order.close_reason_label, order.close_reason_note])) or None,
        "closed_by": order.closed_by, "closed_at": order.closed_at.isoformat() if order.closed_at else None,
        "permissions_hint": {"owner_may_decide": owner_may_decide},
        # Names beside the logins (the logins stay for "you made this" checks).
        **{f"{field}_name": person_name(getattr(order, field, None), names) or None
           for field in ("created_by", "submitted_by", "approved_by", "closed_by")},
    })
    return out


def record_event(db: Session, order: PurchaseOpenOrder, event_type: str, current_user: dict, *, reason: Any = None,
                 before: Any = None, after: Any = None, purchase_order_id: Any = None) -> PurchaseOpenOrderEvent:
    event = PurchaseOpenOrderEvent(
        open_order_id=order.id, plant_id=order.plant_id, event_type=event_type, revision_no=int(order.revision_no or 1),
        actor=actor_of(current_user), actor_name=actor_name(current_user), actor_role=role_of(current_user),
        reason_code=getattr(reason, "code", None), reason_label=getattr(reason, "label", None), reason_note=getattr(reason, "note", None),
        before_json=before, after_json=after, purchase_order_id=purchase_order_id, created_at=datetime.utcnow(),
    )
    order.events.append(event)
    db.add(event)
    return event


# ---------------------------------------------------------------- over-release


def release_check(order: PurchaseOpenOrder, balances: dict[str, dict[str, Decimal]], requested: dict[str, Decimal], *,
                  is_owner: bool) -> dict[str, Any]:
    """What calling off ``requested`` kg per open PO line would do to the open PO (no save)."""
    lines_by_id = {str(line.id): line for line in order.lines or []}
    zero = {"called_off": Decimal(0)}
    warnings: list[str] = []
    rows = []
    any_over = beyond = False
    for line_id, qty in requested.items():
        line = lines_by_id.get(str(line_id))
        if line is None:
            raise HTTPException(422, "A delivery line is not a material of this open PO.")
        called = balances.get(str(line_id), zero)["called_off"]
        name = " · ".join(filter(None, [line.item.item_code if line.item else line.item_code_snapshot, line.item.name if line.item else line.item_name_snapshot]))
        over = Decimal(0)
        allowed = None
        if line.qty_kg is not None:
            limit = _dec(line.qty_kg)
            over = max(Decimal(0), called + qty - limit)
            allowed = (limit * OVER_ALLOWANCE).quantize(Decimal("0.001"))
            if over > Decimal("0.0005"):
                any_over = True
                if over > allowed + Decimal("0.0005"):
                    beyond = True
                warnings.append(f"{name}: {kg_words(over)} over the open PO line ({kg_words(limit)}, {kg_words(called)} already called off); +10% allows {kg_words(allowed)}.")
        rows.append({"open_order_line_id": str(line_id), "item_code": line.item.item_code if line.item else line.item_code_snapshot,
                     "requested_kg": _f(qty), "line_qty_kg": _f(line.qty_kg) if line.qty_kg is not None else None,
                     "called_off_kg": _f(called), "over_kg": _f(over), "allowed_extra_kg": _f(allowed) if allowed is not None else None})
    total = _dec(order.total_qty_kg)
    called_total = sum((value["called_off"] for key, value in balances.items() if key in lines_by_id), Decimal(0))
    requested_total = sum(requested.values(), Decimal(0))
    header_over = max(Decimal(0), called_total + requested_total - total)
    header_allowed = (total * OVER_ALLOWANCE).quantize(Decimal("0.001"))
    if header_over > Decimal("0.0005"):
        any_over = True
        if header_over > header_allowed + Decimal("0.0005"):
            beyond = True
        warnings.append(f"{kg_words(header_over)} over the open PO total ({kg_words(total)}, {kg_words(called_total)} already called off); +10% allows {kg_words(header_allowed)}.")
    if beyond:
        warnings.append("Amend the open PO first: this is more than 10% over.")
    elif any_over and not is_owner:
        warnings.append("Only the Owner can call off more than the open PO (up to 10%, with a reason).")
    elif any_over:
        warnings.append("Pick a reason to call off more than the open PO.")
    return {
        "ok": not any_over, "needs_owner_reason": any_over and not beyond, "blocked": beyond or (any_over and not is_owner),
        "warnings": warnings, "lines": rows,
        "header": {"total_qty_kg": _f(total), "called_off_kg": _f(called_total), "requested_kg": _f(requested_total),
                   "over_kg": _f(header_over), "allowed_extra_kg": _f(header_allowed)},
    }


def assert_release_allowed(check: dict[str, Any], *, is_owner: bool, has_reason: bool) -> None:
    if check["ok"]:
        return
    if not check["needs_owner_reason"]:
        raise HTTPException(409, "Amend the open PO first: this call-off is more than 10% over the open PO. " + " ".join(check["warnings"][:2]))
    if not is_owner:
        raise HTTPException(409, "Only the Owner can call off more than the open PO (up to 10%, with a reason). Ask the Owner, or amend the open PO. "
                                 + " ".join(check["warnings"][:2]))
    if not has_reason:
        raise HTTPException(422, "Pick a reason for calling off more than the open PO.")


# ---------------------------------------------------------------- planner supply


def planner_supply(db: Session, plant_id: str, start: date, end: date) -> dict[str, Any]:
    today = ist_today()
    orders = db.query(PurchaseOpenOrder).options(selectinload(PurchaseOpenOrder.lines).selectinload(PurchaseOpenOrderLine.item)).filter(
        PurchaseOpenOrder.plant_id == plant_id, PurchaseOpenOrder.status.in_(["ACTIVE", "DRAFT"]),
    ).order_by(PurchaseOpenOrder.created_at.asc()).all()
    orders = [order for order in orders if order.status == "ACTIVE" or order.approval_state == "PENDING"]
    rows = linked_lines(db, [order.id for order in orders])
    balances = balances_from(rows)
    dated_by_order: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for line, order in rows:
        dated_by_order[str(order.open_order_id)].append({"delivery_date": order.expected_date.isoformat() if order.expected_date else None,
                                                         "status": order.status})
    seen: dict[str, set[str]] = defaultdict(set)
    dated_unique: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for key, values in dated_by_order.items():
        for value in values:
            marker = f"{value['delivery_date']}:{value['status']}"
            if marker not in seen[key]:
                seen[key].add(marker)
                dated_unique[key].append(value)
    summaries = [summary(order, balances, dated=dated_unique.get(str(order.id)), with_lines=True, today=today) for order in orders]
    carriers: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for order, row in zip(orders, summaries):
        if not row["can_call_off"]:
            continue
        for line in row["lines"]:
            carriers[line["item_id"]].append({
                "open_order_id": row["id"], "open_order_no": row["open_po_no"], "open_order_line_id": line["id"],
                "supplier_id": row["supplier_id"], "supplier_name": row["supplier_name"], "rate": line["rate"],
                "line_balance_kg": line["balance_kg"], "balance_kg": row["balance_kg"],
            })
    for values in carriers.values():
        values.sort(key=lambda value: (value["rate"] is None, value["rate"] or 0, -(value["balance_kg"] or 0)))
    return {"today": today.isoformat(), "open_orders": summaries, "carriers": dict(carriers),
            "deliveries": deliveries(db, plant_id, start, end, today=today)}


def deliveries(db: Session, plant_id: str, start: date, end: date, *, today: Optional[date] = None) -> list[dict[str, Any]]:
    """One chip per PO per delivery date in the window: dated POs and every other PO with dated rows."""
    today = today or ist_today()
    rows = db.query(PurchaseLineSchedule, PurchaseOrderLine, PurchaseOrder).join(
        PurchaseOrderLine, PurchaseLineSchedule.purchase_order_line_id == PurchaseOrderLine.id).join(
        PurchaseOrder, PurchaseOrderLine.purchase_order_id == PurchaseOrder.id).filter(
        PurchaseOrder.plant_id == plant_id, PurchaseLineSchedule.confirmation_status != "CANCELLED",
        PurchaseOrder.status.notin_(["CANCELLED"]),
        PurchaseLineSchedule.current_date >= start, PurchaseLineSchedule.current_date <= end,
    ).all()
    open_numbers = {}
    open_ids = {order.open_order_id for _, _, order in rows if order.open_order_id}
    if open_ids:
        open_numbers = {str(row.id): row.open_po_no for row in db.query(PurchaseOpenOrder.id, PurchaseOpenOrder.open_po_no).filter(PurchaseOpenOrder.id.in_(open_ids))}
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    for schedule, line, order in rows:
        day = schedule.current_date.isoformat()
        key = (str(order.id), day)
        scheduled = _dec(schedule.scheduled_qty) - _dec(schedule.cancelled_qty)
        received = _dec(schedule.received_qty)
        open_kg = max(Decimal(0), scheduled - received)
        chip = grouped.setdefault(key, {
            "key": f"{order.id}:{day}", "po_id": str(order.id), "po_no": order.po_no,
            "open_order_id": str(order.open_order_id) if order.open_order_id else None,
            "open_order_no": open_numbers.get(str(order.open_order_id)) if order.open_order_id else None,
            "date": day, "supplier_id": str(order.supplier_id), "supplier_name": order.supplier_name_snapshot,
            "qty_kg": Decimal(0), "open_kg": Decimal(0), "received_kg": Decimal(0), "po_version": int(order.version or 1),
            "lines": [], "unscheduled": bool((order.metadata_json or {}).get("unscheduled")), "_confirmed": True, "_order": order,
        })
        chip["qty_kg"] += scheduled
        chip["open_kg"] += open_kg
        chip["received_kg"] += received
        chip["_confirmed"] = chip["_confirmed"] and schedule.confirmation_status == "CONFIRMED"
        chip["lines"].append({"item_id": str(line.item_id), "item_code": line.item.item_code if line.item else None,
                              "item_name": line.item.name if line.item else None, "qty_kg": _f(scheduled), "open_kg": _f(open_kg),
                              "schedule_id": str(schedule.id), "uom": line.uom})
    out = []
    for chip in grouped.values():
        order = chip.pop("_order")
        confirmed = chip.pop("_confirmed")
        word, label = status_word(order, open_kg=float(chip["open_kg"]), received_kg=float(chip["received_kg"]),
                                  date_value=date.fromisoformat(chip["date"]), today=today, confirmed=confirmed)
        chip.update({"qty_kg": _f(chip["qty_kg"]), "open_kg": _f(chip["open_kg"]), "received_kg": _f(chip["received_kg"]),
                     "status": word, "status_label": label,
                     "movable": chip["open_kg"] > EPS and order.status not in {"RECEIVED", "SHORT_CLOSED", "CANCELLED"}})
        out.append(chip)
    out.sort(key=lambda row: (row["date"], row["po_no"]))
    return out


# ---------------------------------------------------------------- vendor on-time report


IN_FULL_SHARE = Decimal("0.98")
GRACE_DAYS = 1
REPORT_RULE = ("Due = dated POs (booked from an open PO, approved) whose delivery date is in the month. On time = fully received by the "
               "delivery date + 1 day. In full = at least 98% of the ordered kg. Short = closed or past due with less than 98% received. "
               "Late = in full, but after the grace day, or still open past it. Unscheduled dated POs (made at the gate) are counted apart and not in OTIF.")


def _month_bounds(value: str) -> date:
    try:
        year, month = (int(part) for part in str(value).split("-")[:2])
        return date(year, month, 1)
    except (TypeError, ValueError):
        raise HTTPException(422, "Months are written YYYY-MM, for example 2026-12.")


def vendor_on_time(db: Session, plant_id: str, month_from: str, month_to: str, supplier_id: Optional[str] = None) -> dict[str, Any]:
    first = _month_bounds(month_from)
    last_month = _month_bounds(month_to)
    if last_month < first:
        raise HTTPException(422, "The end month is before the start month.")
    last = (last_month.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    today = ist_today()
    query = db.query(PurchaseOrder).options(selectinload(PurchaseOrder.lines)).filter(
        PurchaseOrder.plant_id == plant_id, PurchaseOrder.open_order_id.isnot(None),
        PurchaseOrder.status.in_(["APPROVED", "PARTIALLY_RECEIVED", "RECEIVED", "SHORT_CLOSED"]),
        PurchaseOrder.expected_date >= first, PurchaseOrder.expected_date <= last,
    )
    if supplier_id:
        query = query.filter(PurchaseOrder.supplier_id == supplier_id)
    orders = query.all()
    receipts: dict[str, list[tuple[date, Decimal]]] = defaultdict(list)
    if orders:
        for receipt_line, receipt in db.query(PurchaseReceiptLine, PurchaseReceipt).join(PurchaseReceipt, PurchaseReceiptLine.receipt_id == PurchaseReceipt.id).filter(
                PurchaseReceipt.purchase_order_id.in_([order.id for order in orders]), PurchaseReceipt.status != "VOID").all():
            receipts[str(receipt.purchase_order_id)].append((receipt.received_date, _dec(receipt_line.qty_received)))
    buckets: dict[tuple[str, str], dict[str, Any]] = {}
    for order in orders:
        ordered = sum((_dec(line.qty_ordered) for line in order.lines or []), Decimal(0))
        received = sum((_dec(line.qty_received) for line in order.lines or []), Decimal(0))
        month = order.expected_date.strftime("%Y-%m")
        row = buckets.setdefault((str(order.supplier_id), month), {
            "supplier_id": str(order.supplier_id), "supplier_name": order.supplier_name_snapshot, "month": month,
            "month_label": order.expected_date.strftime("%b %Y"), "due": 0, "on_time_in_full": 0, "late": 0, "short": 0,
            "open": 0, "unscheduled": 0})
        if (order.metadata_json or {}).get("unscheduled"):
            row["unscheduled"] += 1
            continue
        row["due"] += 1
        deadline = order.expected_date + timedelta(days=GRACE_DAYS)
        need = ordered * IN_FULL_SHARE
        reached_on = None
        running = Decimal(0)
        for day, qty in sorted(receipts.get(str(order.id), []), key=lambda value: value[0]):
            running += qty
            if running + Decimal("0.0005") >= need:
                reached_on = day
                break
        if reached_on is None and received + Decimal("0.0005") >= need and ordered > 0:
            reached_on = order.expected_date  # received through a path with no GRN date (kept as on its day)
        if reached_on is not None:
            row["on_time_in_full" if reached_on <= deadline else "late"] += 1
        elif order.status == "SHORT_CLOSED":
            row["short"] += 1
        elif today > deadline:
            row["short" if received > 0 else "late"] += 1
        else:
            row["open"] += 1
    rows = sorted(buckets.values(), key=lambda row: (row["supplier_name"] or "", row["month"]))
    totals = {key: sum(row[key] for row in rows) for key in ("due", "on_time_in_full", "late", "short", "open", "unscheduled")}
    for row in [*rows, totals]:
        decided = row["due"] - row["open"]
        row["otif_pct"] = round(100.0 * row["on_time_in_full"] / decided, 1) if decided > 0 else None
    return {"rows": rows, "totals": totals, "rule": REPORT_RULE, "from": first.isoformat(), "to": last.isoformat()}


def round_up_kg(value: Any) -> int:
    return int(_dec(value).to_integral_value(rounding=ROUND_CEILING))
