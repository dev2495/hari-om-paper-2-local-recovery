"""The purchase order document in the client's format (R2, 29 Nov 2026; their sample PO U-III/17).

One builder for every PO kind, used by the PDF (``procurement_documents.render_po_document_pdf``) and by the
plain print JSON the web page renders, so both say the same thing:

    [letterhead from the plant master]  GST NO. · DATE · VENDOR  |  P.O. No. · contact
    Sr · Item · Description (2 rows) · Rate · Qty · Amount, totals (en-IN)
    TERMS AND CONDITIONS (numbered) · SPECIAL INSTRUCTION · FOR <plant> · computer generated

Description row 1: ``102 MM · 351 · 350 GSM · 18 BF · 400 PB · 1.55 BULK``; row 2: ``42" DIA · SLITTED
102.0 mm · 170 COBB``. An open PO prints "–" for a blank rate, quantity or amount.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Iterable, Optional

DASH = "–"
COMPUTER_GENERATED = "This is a computer generated document. Signature not required."
DEFAULT_TAGLINE = "MFG. PAPER TUBES & CORES"
DEFAULT_OPEN_PO_PREFIX = "OPO"
# The 7 terms of their sample PO (plan R2 step 1); every plant starts with these (System › Plants).
DEFAULT_TERMS = (
    "Freight excluded.",
    "GST extra as applicable.",
    "We are not responsible for any loss or damage in transit.",
    "Quote our P.O. No. on your invoice and challan.",
    "Payment 60 days from the date of receipt of material.",
    "Send the test report (PB, GSM, RCT, COBB) with the challan.",
    "Stick to the delivery schedule in this P.O. unless we notify you otherwise.",
)
UNIT_WORDS = {"KG": "kg", "PCS": "pcs", "L": "litre", "MT": "t", "NOS": "nos"}


def _dec(value: Any) -> Optional[Decimal]:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value).strip())
    except Exception:
        return None


def _group(whole: str) -> str:
    """"1234567" -> "12,34,567" (Indian grouping)."""
    if len(whole) <= 3:
        return whole
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return ",".join([head, *groups, tail] if head else [*groups, tail])


def en_in(value: Any, places: int = 0, *, keep_places: bool = True) -> str:
    """en-IN figure: 424200 -> "4,24,200", (424200, 2) -> "4,24,200.00". ``keep_places=False`` drops trailing zeros."""
    number = _dec(value)
    if number is None:
        return DASH
    quantum = Decimal(1).scaleb(-places) if places else Decimal(1)
    number = number.quantize(quantum, rounding=ROUND_HALF_UP)
    text = f"{abs(number):.{places}f}"
    whole, _, fraction = text.partition(".")
    if not keep_places:
        fraction = fraction.rstrip("0")
    return ("-" if number < 0 else "") + _group(whole) + (f".{fraction}" if fraction else "")


def plain_number(value: Any) -> str:
    """102.0 -> "102", 1.55 -> "1.55", "400+" stays "400+"."""
    number = _dec(value)
    if number is None:
        return str(value or "").strip()
    text = format(number.normalize(), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def short_date(value: Any) -> str:
    """"01-Dec-26" as on their sample."""
    day = as_date(value)
    return day.strftime("%d-%b-%y") if day else ""


def day_date(value: Any) -> str:
    """"Thu 04-Dec-26"."""
    day = as_date(value)
    return day.strftime("%a %d-%b-%y") if day else ""


def as_date(value: Any) -> Optional[date]:
    if isinstance(value, datetime):
        from zoneinfo import ZoneInfo
        stamp = value if value.tzinfo else value.replace(tzinfo=ZoneInfo("UTC"))
        return stamp.astimezone(ZoneInfo("Asia/Kolkata")).date()
    if isinstance(value, date):
        return value
    raw = str(value or "").strip()
    if "T" in raw:
        try:  # a UTC stamp saved as text ("…T18:40:00Z"): its IST day
            return as_date(datetime.fromisoformat(raw.replace("Z", "+00:00")))
        except ValueError:
            pass
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def _enum(value: Any) -> str:
    return str(getattr(value, "value", value) or "")


def _spec_value(spec: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        value = spec.get(key)
        if value not in (None, ""):
            return value
    return None


def description_rows(item_code: Any, spec: dict[str, Any] | None, *, description: Any = None) -> tuple[str, str]:
    """The two description rows of a line. Row 1 is the grade; row 2 the reel (diameter, slitted width, COBB).
    A line with no paper spec prints its code and description on row 1 and leaves row 2 blank."""
    spec = dict(spec or {})
    code = str(item_code or "").strip()
    width = _spec_value(spec, "width_mm")
    gsm = _spec_value(spec, "gsm")
    bf = _spec_value(spec, "bf")
    plybond = _spec_value(spec, "plybond", "ply_bond")
    bulk = _spec_value(spec, "bulk")
    first = [f"{plain_number(width)} MM" if width is not None else None, code or None,
             f"{plain_number(gsm)} GSM" if gsm is not None else None, f"{plain_number(bf)} BF" if bf is not None else None,
             f"{plain_number(plybond)} PB" if plybond is not None else None, f"{plain_number(bulk)} BULK" if bulk is not None else None]
    has_grade = any(value is not None for value in (width, gsm, bf, plybond, bulk))
    if not has_grade:
        name = str(description or "").strip()
        row1 = f"{code} · {name}" if code and name and name != code else (name or code)
    else:
        row1 = " · ".join(part for part in first if part)
    diameter = _spec_value(spec, "diameter_in")
    slitted = _spec_value(spec, "slitted_width_mm")
    cobb = _spec_value(spec, "cobb")
    second = []
    if diameter is not None:
        second.append(f'{plain_number(diameter)}" DIA')
    if slitted is not None:
        number = _dec(slitted)
        second.append(f"SLITTED {number.quantize(Decimal('0.1')) if number is not None else slitted} mm")
    if cobb is not None:
        second.append(str(cobb).strip().upper() if "COBB" in str(cobb).upper() else f"{plain_number(cobb)} COBB")
    return row1, " · ".join(second)


def item_label(item: Any, spec: dict[str, Any] | None = None) -> str:
    """The Item column ("KRAFT BOARD" on their sample): the line's own label, else the paper master group,
    else the material name."""
    spec = dict(spec or {})
    label = str(spec.get("item_label") or "").strip()
    if label:
        return label.upper()
    group = str(getattr(item, "material_group", None) or "").strip()
    if group and _enum(getattr(item, "type", "")) == "RAW_PAPER":
        return group.upper()
    name = str(getattr(item, "name", None) or "").strip()
    return name.upper() if name else str(getattr(item, "item_code", None) or "MATERIAL").upper()


def master_spec(item: Any) -> dict[str, Any]:
    """gsm, bf, plybond, bulk and cobb from the paper master's nominal values (``qc_nominals``)."""
    nominals = getattr(item, "qc_nominals", None)
    nominals = nominals if isinstance(nominals, dict) else {}
    out = {
        "gsm": nominals.get("gsm"),
        "bf": nominals.get("bf"),
        "plybond": nominals.get("ply_bond", nominals.get("plybond")),
        "bulk": nominals.get("bulk"),
        "cobb": nominals.get("cobb"),
    }
    return {key: value for key, value in out.items() if value not in (None, "")}


def terms_from_metadata(metadata: dict[str, Any]) -> list[str]:
    """A dated / new-style PO keeps its numbered terms in ``metadata.terms``; an older PO prints its saved
    term fields as numbered sentences."""
    saved = metadata.get("terms")
    if isinstance(saved, list) and any(str(row or "").strip() for row in saved):
        return [str(row).strip() for row in saved if str(row or "").strip()]
    delivery = metadata.get("delivery_terms")
    if isinstance(delivery, str) and "dated schedule below" in delivery:
        delivery = "Delivery on the dates in the delivery schedule above."
    labelled = [("Freight", metadata.get("freight_terms")), ("GST", metadata.get("tax_terms")),
                ("Payment", metadata.get("payment_terms")), ("Delivery", delivery),
                ("Test report", metadata.get("test_report_terms"))]
    return [f"{label}: {str(value).strip()}" for label, value in labelled if str(value or "").strip()]


def letterhead(plant: dict[str, Any] | None, settings: dict[str, Any] | None = None, metadata: dict[str, Any] | None = None) -> dict[str, str]:
    plant = dict(plant or {})
    head = dict((settings or {}).get("letterhead") or {})
    metadata = dict(metadata or {})
    name = str(metadata.get("legal_entity_name") or plant.get("legal_name") or plant.get("name") or "Amigo Industries Unit-2").strip()
    return {
        "name": name,
        "tagline": str(head.get("tagline") or DEFAULT_TAGLINE).strip(),
        "address": str(plant.get("address") or "").strip(),
        "gstin": re.sub(r"\s+", "", str(plant.get("gstin") or "")).upper(),
        "email": str(head.get("email") or "").strip(),
        "phone": str(head.get("phone") or "").strip(),
        "unit_name": str(plant.get("label_heading_effective") or plant.get("label_heading") or name).strip(),
    }


def vendor_block(name: Any, facts: dict[str, Any]) -> dict[str, str]:
    facts = dict(facts or {})
    legal = str(facts.get("supplier_legal_name") or "").strip()
    gst = str(facts.get("supplier_gst_no") or "").strip()
    pan = str(facts.get("supplier_pan_no") or "").strip()
    contact = " | ".join(str(value) for value in (facts.get("supplier_contact"), facts.get("supplier_email")) if str(value or "").strip())
    return {
        "name": str(name or "").strip().upper(),
        "legal_name": legal if legal and legal.upper() != str(name or "").strip().upper() else "",
        "address": str(facts.get("supplier_address") or "").strip(),
        "gstin": gst,
        "tax": " | ".join(filter(None, [f"GSTIN {gst}" if gst else "GSTIN -", f"PAN {pan}" if pan else None])),
        "contact": contact,
    }


def _unit(uom: Any) -> str:
    raw = str(uom or "").strip()
    return UNIT_WORDS.get(raw.upper(), raw.lower())


def rate_places(rate: Optional[Decimal]) -> int:
    """Places a rate prints with: 2 for INR, more only when the saved rate has them (50.125 prints 50.125),
    so rate × qty on paper is the amount printed beside it."""
    if rate is None:
        return 2
    exponent = rate.normalize().as_tuple().exponent
    return min(6, max(2, -exponent if isinstance(exponent, int) and exponent < 0 else 0))


def _line(sr: int, item: str, rows: tuple[str, str], rate: Optional[Decimal], qty: Optional[Decimal], uom: str, *,
          blank_rate_is_dash: bool) -> dict[str, Any]:
    priced = rate is not None and rate > 0
    rate_needed = not priced and not blank_rate_is_dash
    amount = (qty * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if priced and qty is not None else None
    unit = "" if str(uom or "KG").upper() == "KG" else f" {_unit(uom)}"
    return {
        "sr": sr, "item": item, "rows": list(rows), "uom": str(uom or "KG").upper(),
        "rate": float(rate) if priced else None, "qty": float(qty) if qty is not None else None,
        "amount": float(amount) if amount is not None else None,
        "rate_text": en_in(rate, rate_places(rate)) if priced else ("Rate needed" if rate_needed else DASH),
        "qty_text": (en_in(qty, 3, keep_places=False) + unit) if qty is not None else DASH,
        "amount_text": en_in(amount, 2) if amount is not None else DASH,
        "rate_needed": rate_needed,
    }


def _totals(lines: list[dict[str, Any]]) -> tuple[str, str, int, int]:
    by_unit: dict[str, Decimal] = {}
    total = Decimal("0")
    priced = missing = 0
    for row in lines:
        if row["qty"] is not None:
            by_unit[row["uom"]] = by_unit.get(row["uom"], Decimal("0")) + Decimal(str(row["qty"]))
        if row["amount"] is not None:
            total += Decimal(str(row["amount"]))
            priced += 1
        elif row["rate_needed"]:
            missing += 1
    if not by_unit:
        qty_text = DASH
    elif list(by_unit) == ["KG"]:
        qty_text = en_in(by_unit["KG"], 3, keep_places=False)
    else:
        qty_text = " / ".join(f"{en_in(value, 3, keep_places=False)} {_unit(unit)}" for unit, value in by_unit.items())
    if missing and not priced:
        amount_text = "Rate needed"
    elif missing:
        amount_text = f"{en_in(total, 2)} plus {missing} {'line' if missing == 1 else 'lines'} with rate needed"
    else:
        amount_text = en_in(total, 2) if priced else DASH
    return qty_text, amount_text, priced, missing


def _base(kind: str, head: dict[str, str]) -> dict[str, Any]:
    return {"kind": kind, "title": "PURCHASE ORDER", "letterhead": {key: value for key, value in head.items() if key != "unit_name"},
            "footer": f"FOR {head['unit_name'].upper()}", "computer_generated": COMPUTER_GENERATED}


def revision_document(order: Any, revision: Any, schedule_rows: Iterable[dict[str, Any]] = (), *, plant: dict[str, Any] | None = None,
                      settings: dict[str, Any] | None = None, names: dict[str, str] | None = None) -> dict[str, Any]:
    """The document of one saved PO revision (normal or dated)."""
    from .procurement_documents import person_name

    snapshot = dict(getattr(revision, "snapshot_json", None) or {})
    metadata = dict(snapshot.get("metadata") or {})
    head = letterhead(plant, settings, metadata)
    dated = bool(metadata.get("open_order_no") or getattr(order, "open_order_id", None))
    doc = _base("DATED" if dated else "NORMAL", head)
    po_date = metadata.get("po_date") or getattr(order, "created_at", None)
    # One delivery date: the revision's expected_date (a revision or a move updates it); metadata only as a fallback.
    delivery = (snapshot.get("expected_date") or metadata.get("delivery_date")) if dated else None
    expected = snapshot.get("expected_date")
    snapshot_order = {str(row.get("logical_line_id")): index for index, row in enumerate(snapshot.get("lines") or [])}
    ordered = sorted(getattr(revision, "lines", None) or [], key=lambda row: snapshot_order.get(str(row.logical_line_id), 10**9))
    lines = []
    for index, line in enumerate(ordered, start=1):
        spec = dict(getattr(line, "specification_json", None) or {})
        item = getattr(line, "item", None)
        code = getattr(item, "item_code", None) or str(getattr(line, "item_id", ""))
        rows = description_rows(code, spec, description=spec.get("description") or getattr(item, "name", None))
        lines.append(_line(index, item_label(item, spec), rows, _dec(getattr(line, "unit_rate", None)), _dec(getattr(line, "qty_ordered", None)),
                           str(getattr(line, "uom", None) or "KG"), blank_rate_is_dash=False))
    qty_text, amount_text, _, _ = _totals(lines)
    deliveries = []
    rows = list(schedule_rows)
    if rows and (not dated or len({str(row.get("delivery_date")) for row in rows}) > 1):
        for row in rows:
            unit = row.get("uom")
            deliveries.append({
                "date_text": short_date(row.get("delivery_date")) or str(row.get("delivery_date") or ""),
                "item": " · ".join(str(part) for part in (row.get("item_code"), row.get("item_name")) if part and str(part).strip()) or "-",
                "qty_text": f"{en_in(row.get('planned_qty'), 3, keep_places=False)} {_unit(unit)}".strip(),
                "received_text": f"{en_in(row.get('received_qty'), 3, keep_places=False)} {_unit(unit)}".strip(),
                "open_text": f"{en_in(row.get('open_qty'), 3, keep_places=False)} {_unit(unit)}".strip(),
                "confirmation": str(row.get("confirmation") or row.get("vendor_confirmation") or ""),
            })
    approved_by = getattr(revision, "approved_by", None)
    auto = metadata.get("auto_revision") if isinstance(metadata.get("auto_revision"), dict) else None
    if auto:
        what = "Delivery moved" if auto.get("kind") == "RESCHEDULE" else "Quantity moved (one truck)"
        mover = auto.get("by_name") or person_name(auto.get("by"), names)
        approval_text = (f"Automatic revision: {what.lower()} by {mover} on {_indian(auto.get('at'))}, approved as part of the open PO"
                         + (f" (qty and rates as approved by {person_name(auto.get('approved_by'), names)} on {_indian(auto.get('approved_at'))})"
                            if auto.get("approved_by") else ""))
    elif approved_by:
        approval_text = f"Approved by {person_name(approved_by, names)} on {_indian(getattr(revision, 'approved_at', None))}"
    else:
        approval_text = "Approval pending"
    doc.update({
        "po_no": getattr(order, "po_no", ""), "po_date": str(as_date(po_date) or ""), "date_text": short_date(po_date),
        "against_open_po": metadata.get("open_order_no") if dated else None,
        "delivery_date": str(as_date(delivery)) if delivery and as_date(delivery) else None,
        "delivery_text": day_date(delivery) if delivery else None,
        # A normal PO keeps its "Expected" line: the expected date, or "As agreed" when none was set.
        "expected_text": None if dated else (day_date(expected) if expected and as_date(expected) else "As agreed"),
        "vendor": vendor_block(snapshot.get("supplier_name") or getattr(order, "supplier_name_snapshot", ""), metadata),
        "contact_person": metadata.get("contact_person") or None,
        "lines": lines, "total_qty_text": qty_text, "total_amount_text": amount_text,
        "qty_heading": "Qty (kg)" if all(row["uom"] == "KG" for row in lines) else "Qty",
        "terms": terms_from_metadata(metadata), "special_instruction": (str(metadata.get("special_instruction") or "").strip() or None),
        "deliveries": deliveries, "revision_no": getattr(revision, "revision_no", None),
        "unscheduled": bool(metadata.get("unscheduled")),
        "prepared_by": person_name(getattr(revision, "created_by", None), names),
        "approval_text": approval_text, "automatic_revision": bool(auto),
    })
    return doc


def _indian(value: Any) -> str:
    day = as_date(value)
    return f"{day.day} {day.strftime('%b %Y')}" if day else ""


def open_order_document(open_order: Any, *, plant: dict[str, Any] | None = None, settings: dict[str, Any] | None = None,
                        names: dict[str, str] | None = None) -> dict[str, Any]:
    """The open PO in the same layout: every material, "–" where no rate or quantity was given; the total kg of
    the agreement and the amount of the priced quantities. Its title stays PURCHASE ORDER, as on their sample."""
    from .procurement_documents import person_name

    head = letterhead(plant, settings)
    doc = _base("OPEN", head)
    lines = []
    for index, line in enumerate(sorted(open_order.lines or [], key=lambda row: row.line_no or 0), start=1):
        spec = {**dict(line.spec_json or {}), "width_mm": line.width_mm, "diameter_in": line.diameter_in,
                **({"cobb": line.cobb} if line.cobb not in (None, "") else {})}
        spec = {key: value for key, value in spec.items() if value not in (None, "")}
        item = getattr(line, "item", None)
        code = getattr(item, "item_code", None) or line.item_code_snapshot
        rows = description_rows(code, spec, description=getattr(item, "name", None) or line.item_name_snapshot)
        lines.append(_line(index, item_label(item, spec), rows, _dec(line.rate), _dec(line.qty_kg), "KG", blank_rate_is_dash=True))
    _, amount_text, _, _ = _totals(lines)
    doc.update({
        "po_no": open_order.open_po_no, "po_date": str(open_order.po_date or ""), "date_text": short_date(open_order.po_date),
        "against_open_po": None, "delivery_date": None, "delivery_text": None,
        "valid_till_text": short_date(open_order.valid_till) if open_order.valid_till else None,
        "vendor": vendor_block(open_order.supplier_name_snapshot, dict(open_order.vendor_snapshot or {})),
        "contact_person": open_order.contact_person or None,
        "lines": lines,
        # The agreement's total kg, even where the materials carry no quantity of their own.
        "total_qty_text": en_in(open_order.total_qty_kg, 3, keep_places=False), "total_amount_text": amount_text,
        "qty_heading": "Qty (kg)",
        "terms": [str(row).strip() for row in (open_order.terms or []) if str(row or "").strip()],
        "special_instruction": (str(open_order.special_instruction or "").strip() or None),
        "deliveries": [], "revision_no": open_order.revision_no, "unscheduled": False,
        "prepared_by": person_name(open_order.created_by, names),
        "approval_text": (f"Approved by {person_name(open_order.approved_by, names)} on {_indian(open_order.approved_at)}"
                          if open_order.approved_by else "Approval pending"),
    })
    return doc
