"""Saved-record PDF documents for the governed procurement workflow."""
from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from html import escape
from io import BytesIO
from typing import Any, Iterable

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from .labels import scan_url


INK = colors.HexColor("#10212B")
MUTED = colors.HexColor("#607381")
TEAL = colors.HexColor("#0E6A77")
PALE = colors.HexColor("#EFF8F8")
LINE = colors.HexColor("#D8E2E7")
AMBER = colors.HexColor("#B75C10")


def _money(value: Any) -> str:
    amount = Decimal(str(value or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"INR {amount:,.2f}"


def _qty(value: Any, places: str = "0.001") -> str:
    quantity = Decimal(str(value or 0)).quantize(Decimal(places), rounding=ROUND_HALF_UP)
    return f"{quantity:,.3f}"


def _text(value: Any, fallback: str = "-") -> str:
    cleaned = str(value or "").strip()
    return escape(cleaned or fallback)


UNIT_WORDS = {"KG": "kg", "PCS": "pcs", "L": "litre", "MT": "t", "NOS": "nos"}


def _unit(uom: Any) -> str:
    raw = str(uom or "").strip()
    return UNIT_WORDS.get(raw.upper(), raw.lower())


def _qty_unit(value: Any, uom: Any) -> str:
    """Quantity in the line's own unit, en-IN grouping: "1,250.5 kg", "80 pcs" (pieces never get decimals)."""
    quantity = Decimal(str(value or 0))
    if str(uom or "").upper() == "PCS":
        text_value = f"{quantity.quantize(Decimal('1'), rounding=ROUND_HALF_UP):,}"
    else:
        text_value = f"{quantity.quantize(Decimal('0.001'), rounding=ROUND_HALF_UP):,.3f}".rstrip("0").rstrip(".")
    unit = _unit(uom)
    return escape(f"{text_value} {unit}".strip())


def _indian_date(value: Any) -> str:
    """"8 Nov 2026" for a date, a datetime (naive UTC from the server, shown as its IST day) or an
    ISO string; anything else as it is."""
    if isinstance(value, datetime):
        from zoneinfo import ZoneInfo
        stamp = value if value.tzinfo else value.replace(tzinfo=ZoneInfo("UTC"))
        value = stamp.astimezone(ZoneInfo("Asia/Kolkata")).date()
    if not isinstance(value, date):
        try:
            value = date.fromisoformat(str(value or "").strip()[:10])
        except ValueError:
            return str(value or "").strip()
    return f"{value.day} {value.strftime('%b %Y')}"


def _label_date(value: Any) -> str:
    """Indian date on a printed label (27 Oct 2026); saved label snapshots hold ISO dates."""
    if isinstance(value, (date, datetime)):
        return value.strftime("%d %b %Y")
    raw = str(value or "").strip()
    try:
        return date.fromisoformat(raw[:10]).strftime("%d %b %Y")
    except ValueError:
        return raw


def _styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle("ProcTitle", parent=base["Title"], fontName="Helvetica-Bold", fontSize=21,
            leading=24, textColor=INK, spaceAfter=2 * mm, alignment=TA_LEFT),
        "eyebrow": ParagraphStyle("ProcEyebrow", parent=base["Normal"], fontName="Helvetica-Bold", fontSize=7.5,
            leading=9, textColor=TEAL, spaceAfter=1.5 * mm),
        "body": ParagraphStyle("ProcBody", parent=base["BodyText"], fontName="Helvetica", fontSize=8.2,
            leading=11, textColor=INK),
        "small": ParagraphStyle("ProcSmall", parent=base["BodyText"], fontName="Helvetica", fontSize=7,
            leading=9, textColor=MUTED),
        "small_right": ParagraphStyle("ProcSmallRight", parent=base["BodyText"], fontName="Helvetica", fontSize=7.2,
            leading=9, textColor=INK, alignment=TA_RIGHT),
        "table_head": ParagraphStyle("ProcTableHead", parent=base["BodyText"], fontName="Helvetica-Bold", fontSize=6.8,
            leading=8, textColor=colors.white),
        "table_head_right": ParagraphStyle("ProcTableHeadRight", parent=base["BodyText"], fontName="Helvetica-Bold", fontSize=6.8,
            leading=8, textColor=colors.white, alignment=TA_RIGHT),
        "section": ParagraphStyle("ProcSection", parent=base["Heading2"], fontName="Helvetica-Bold", fontSize=9,
            leading=11, textColor=INK, spaceBefore=3 * mm, spaceAfter=2 * mm),
    }


def _page_footer(canvas, doc, reference: str) -> None:
    canvas.saveState()
    width, _ = A4
    canvas.setStrokeColor(LINE)
    canvas.line(14 * mm, 12 * mm, width - 14 * mm, 12 * mm)
    canvas.setFillColor(MUTED)
    canvas.setFont("Helvetica", 6.8)
    canvas.drawString(14 * mm, 8 * mm, f"Saved procurement record - {reference}")
    canvas.drawRightString(width - 14 * mm, 8 * mm, f"Page {doc.page}")
    canvas.restoreState()


def _document(reference: str, title: str) -> tuple[BytesIO, SimpleDocTemplate, dict[str, ParagraphStyle]]:
    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=14 * mm,
        leftMargin=14 * mm,
        topMargin=14 * mm,
        bottomMargin=18 * mm,
        title=title,
        author="Hari Om Paper / Amigo Industries",
        subject=reference,
    )
    return buffer, document, _styles()


def _header(styles: dict[str, ParagraphStyle], *, company: str, title: str, reference: str, subtitle: str,
            buyer_lines: Iterable[str] = ()) -> list[Any]:
    left = [Paragraph(_text(company).upper(), styles["eyebrow"])]
    left.extend(Paragraph(line, styles["small"]) for line in buyer_lines if line)
    left.extend([Paragraph(_text(title), styles["title"]), Paragraph(_text(subtitle), styles["small"])])
    right = Paragraph(f"<b>{_text(reference)}</b>", styles["small_right"])
    table = Table([[left, right]], colWidths=[128 * mm, 50 * mm])
    table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ALIGN", (1, 0), (1, 0), "RIGHT"),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5 * mm),
        ("LINEBELOW", (0, 0), (-1, -1), 0.8, TEAL),
    ]))
    return [table, Spacer(1, 4 * mm)]


def supplier_block_lines(snapshot: dict[str, Any], metadata: dict[str, Any], order: Any) -> dict[str, str]:
    """Supplier block text from what the revision saved (vendor master details snapshotted with the
    GSTIN, client 2026-10-27). Missing parts are left out; nothing is looked up live."""
    name = _text(snapshot.get("supplier_name") or getattr(order, "supplier_name_snapshot", None))
    legal = (metadata.get("supplier_legal_name") or "").strip()
    state = (metadata.get("supplier_state") or "").strip()
    code = (metadata.get("supplier_state_code") or "").strip()
    state_text = f"{state} ({code})" if state and code else state or (f"State code {code}" if code else "")
    tax = " | ".join(filter(None, [
        f"GSTIN {metadata['supplier_gst_no']}" if metadata.get("supplier_gst_no") else "GSTIN -",
        f"PAN {metadata['supplier_pan_no']}" if metadata.get("supplier_pan_no") else None,
        f"MSME {metadata['supplier_msme_no']}" if metadata.get("supplier_msme_no") else None,
    ]))
    address = ", ".join(filter(None, [(metadata.get("supplier_address") or "").strip(), state_text if state and state not in (metadata.get("supplier_address") or "") else ""]))
    if not address and state_text:
        address = state_text
    contact = " | ".join(filter(None, [metadata.get("supplier_contact"), metadata.get("supplier_phone") if metadata.get("supplier_phone") and str(metadata.get("supplier_phone")).split(" / ")[0] not in str(metadata.get("supplier_contact") or "") else None, metadata.get("supplier_email")]))
    return {
        "name": f"{name}<br/>{escape(legal)}" if legal and escape(legal) != name else name,
        "tax": escape(tax),
        "address": escape(address or "-"),
        "contact": escape(contact or "-"),
    }


def supplier_block_rows(snapshot: dict[str, Any], metadata: dict[str, Any], order: Any, styles: dict[str, ParagraphStyle], po_date: Any, revision_no: Any = None) -> list[list[Any]]:
    lines = supplier_block_lines(snapshot, metadata, order)
    return [
        [Paragraph("<b>Supplier</b>", styles["small"]), Paragraph(lines["name"], styles["body"]),
         Paragraph("<b>PO date</b>", styles["small"]), Paragraph(_text(_indian_date(po_date)), styles["body"])],
        [Paragraph("<b>GSTIN / PAN</b>", styles["small"]), Paragraph(lines["tax"], styles["body"]),
         Paragraph("<b>Expected</b>", styles["small"]), Paragraph(_text(_indian_date(snapshot.get("expected_date")) if snapshot.get("expected_date") else "As agreed"), styles["body"])],
        [Paragraph("<b>Address</b>", styles["small"]), Paragraph(lines["address"], styles["body"]),
         Paragraph("<b>Category</b>", styles["small"]), Paragraph(_text(snapshot.get("category", order.category)).replace("_", "/"), styles["body"])],
        [Paragraph("<b>Contact</b>", styles["small"]), Paragraph(lines["contact"], styles["body"]),
         Paragraph("<b>Revision</b>", styles["small"]), Paragraph(_text(revision_no or getattr(order, "current_revision_no", None)), styles["body"])],
    ]


def _delivery_terms(value: Any) -> Any:
    """Scheduled drafts made before 28 Oct 2026 say "the dated schedule below", but the delivery
    dates print above the terms; say where they really are."""
    if isinstance(value, str) and "dated schedule below" in value:
        return "Delivery on the dates in the delivery schedule above."
    return value


def person_name(actor: Any, names: dict[str, str] | None = None) -> str:
    """A signatory by name, never by login (checker r4: "owner2.e2e@hariom.com" printed on the PO).

    ``names`` is the people directory (login -> display name). An unknown login prints its part
    before the @, title-cased ("store.maker" -> "Store Maker"); a value that is already a name stays."""
    text = str(actor or "").strip()
    if not text:
        return ""
    lookup = {str(key).strip().lower(): value for key, value in (names or {}).items() if value}
    key = text.lower()
    known = lookup.get(key) or (lookup.get(key.split("@")[0]) if "@" in key else None)
    if not known and "@" not in key:
        locals_ = {login.split("@")[0]: value for login, value in lookup.items()}
        known = locals_.get(key)
    if known:
        return str(known).strip()
    if "@" not in text and text != text.lower():
        return text
    local = text.split("@")[0]
    return " ".join(part[:1].upper() + part[1:] for part in local.replace("_", ".").replace("-", ".").split(".") if part) or text


def _total_amount_text(total: Decimal, priced_lines: int, missing_lines: int) -> str:
    """The Total cell never reads INR 0.00 on a PO whose rates are still to fill (checker r1):
    no priced line prints "Rate needed"; some print their sum plus how many lines still need one."""
    if not missing_lines:
        return f"<b>{_money(total)}</b>"
    if not priced_lines:
        return "<b>Rate needed</b>"
    word = "line" if missing_lines == 1 else "lines"
    return f"<b>{_money(total)}</b><br/>plus {missing_lines} {word} with rate needed"


def _schedule_material(row: dict[str, Any]) -> str:
    """"230 - Kraft 230 GSM" in the delivery table, as in the materials table (never a bare code)."""
    code, name = row.get("item_code"), row.get("item_name")
    if name and str(name).strip() and str(name).strip() != str(code or "").strip():
        return f"<b>{_text(code)}</b> - {_text(name)}" if code else _text(name)
    return _text(code)


def buyer_block_lines(plant: dict[str, Any] | None) -> list[str]:
    """Bill-to / ship-to lines under the buyer's name, from the plant master (address, GSTIN), so the
    vendor has what to invoice against (checker 2026-10-30). Missing parts are left out."""
    plant = dict(plant or {})
    address = str(plant.get("address") or "").strip()
    gstin = re.sub(r"\s+", "", str(plant.get("gstin") or "")).upper()
    lines: list[str] = []
    if address:
        lines.append(f"<b>Bill to and ship to:</b> {_text(address)}")
    if gstin:
        lines.append(f"<b>GSTIN</b> {_text(gstin)}")
    return lines


def render_purchase_order_pdf(order: Any, revision: Any, delivery_schedules: Iterable[dict[str, Any]] = (),
                              names: dict[str, str] | None = None, buyer: dict[str, Any] | None = None,
                              settings: dict[str, Any] | None = None) -> bytes:
    """Render one immutable PO revision (normal or dated) as an A4 PDF in the client's format (R2).

    A line with no rate yet (a scheduled draft, "rate needed") prints "Rate needed", never 0.00."""
    from .po_print import revision_document

    document = revision_document(order, revision, delivery_schedules, plant=buyer, settings=settings, names=names)
    return render_po_document_pdf(document, reference=f"{order.po_no} | Revision {revision.revision_no}")


def render_open_order_pdf(open_order: Any, names: dict[str, str] | None = None, buyer: dict[str, Any] | None = None,
                          settings: dict[str, Any] | None = None) -> bytes:
    from .po_print import open_order_document

    document = open_order_document(open_order, plant=buyer, settings=settings, names=names)
    return render_po_document_pdf(document, reference=f"{open_order.open_po_no} | Open P.O. revision {open_order.revision_no}")


def _po_styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    plain = lambda name, **kw: ParagraphStyle(name, parent=base["BodyText"], fontName=kw.pop("font", "Helvetica"),  # noqa: E731
                                               textColor=kw.pop("color", INK), **kw)
    return {
        "company": plain("PoCompany", font="Helvetica-Bold", fontSize=16, leading=19, alignment=TA_CENTER),
        "tagline": plain("PoTagline", font="Helvetica-Bold", fontSize=8, leading=10, alignment=TA_CENTER),
        "address": plain("PoAddress", fontSize=7.6, leading=9.5, alignment=TA_CENTER, color=MUTED),
        "body": plain("PoBody", fontSize=8.2, leading=10.5),
        "bold": plain("PoBold", font="Helvetica-Bold", fontSize=8.4, leading=10.5),
        "title": plain("PoTitle", font="Helvetica-Bold", fontSize=12, leading=15, alignment=TA_RIGHT),
        "right": plain("PoRight", fontSize=8.2, leading=10.5, alignment=TA_RIGHT),
        "head": plain("PoHead", font="Helvetica-Bold", fontSize=7.6, leading=9),
        "head_right": plain("PoHeadRight", font="Helvetica-Bold", fontSize=7.6, leading=9, alignment=TA_RIGHT),
        "cell": plain("PoCell", fontSize=7.8, leading=9.6),
        "cell_right": plain("PoCellRight", fontSize=7.8, leading=9.6, alignment=TA_RIGHT),
        "small": plain("PoSmall", fontSize=7, leading=9, color=MUTED),
        "small_center": plain("PoSmallCenter", fontSize=7, leading=9, color=MUTED, alignment=TA_CENTER),
        "section": plain("PoSection", font="Helvetica-Bold", fontSize=8.4, leading=11, spaceBefore=2.5 * mm, spaceAfter=1 * mm),
    }


def render_po_document_pdf(document: dict[str, Any], *, reference: str) -> bytes:
    """One PO document (``services/po_print``) on A4: letterhead, vendor and P.O. block, the 2-row line
    table with totals, numbered terms, the special instruction box and the FOR line."""
    buffer, pdf, _ = _document(reference, f"Purchase Order {document.get('po_no') or ''}")
    styles = _po_styles()
    head = document.get("letterhead") or {}
    story: list[Any] = [Paragraph(_text(head.get("name")).upper(), styles["company"])]
    if head.get("tagline"):
        story.append(Paragraph(_text(head.get("tagline")), styles["tagline"]))
    contact_line = " · ".join(escape(str(part)) for part in (head.get("address"), head.get("email"), head.get("phone")) if str(part or "").strip())
    if contact_line:
        story.append(Paragraph(contact_line, styles["address"]))
    story.append(Spacer(1, 2 * mm))

    vendor = document.get("vendor") or {}
    left = [Paragraph(f"<b>GST NO.:</b> {_text(head.get('gstin'))}", styles["body"]),
            Paragraph(f"<b>DATE:</b> {_text(document.get('date_text'))}", styles["body"]),
            Paragraph(f"<b>VENDOR:</b> {_text(vendor.get('name'))}", styles["bold"])]
    if vendor.get("legal_name"):
        left.append(Paragraph(_text(vendor.get("legal_name")), styles["body"]))
    if vendor.get("address"):
        left.append(Paragraph(_text(vendor.get("address")), styles["body"]))
    # The tax line already reads "GSTIN … | PAN …"; a "GSTIN / PAN:" label in front only repeated it.
    left.append(Paragraph(_text(vendor.get("tax")), styles["body"]))
    if vendor.get("contact"):
        left.append(Paragraph(_text(vendor.get("contact")), styles["small"]))
    right = [Paragraph(_text(document.get("title") or "PURCHASE ORDER"), styles["title"]),
             Paragraph(f"<b>P.O. No.:</b> {_text(document.get('po_no'))}", styles["right"])]
    if document.get("against_open_po"):
        right.append(Paragraph(f"Against open P.O. <b>{_text(document.get('against_open_po'))}</b>", styles["right"]))
    if document.get("delivery_text"):
        right.append(Paragraph(f"<b>Delivery:</b> {_text(document.get('delivery_text'))}", styles["right"]))
    if document.get("valid_till_text"):
        right.append(Paragraph(f"<b>Valid till:</b> {_text(document.get('valid_till_text'))}", styles["right"]))
    if document.get("contact_person"):
        right.append(Paragraph(f"<b>Contact:</b> {_text(document.get('contact_person'))}", styles["right"]))
    if document.get("unscheduled"):
        right.append(Paragraph("Unscheduled delivery", styles["right"]))
    block = Table([[left, right]], colWidths=[108 * mm, 74 * mm])
    block.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.6, INK), ("LINEAFTER", (0, 0), (0, 0), 0.4, LINE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 2.5 * mm),
        ("RIGHTPADDING", (0, 0), (-1, -1), 2.5 * mm), ("TOPPADDING", (0, 0), (-1, -1), 2 * mm),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2 * mm),
    ]))
    story.extend([block, Spacer(1, 3 * mm)])

    data: list[list[Any]] = [[Paragraph("Sr.", styles["head"]), Paragraph("Item", styles["head"]), Paragraph("Description", styles["head"]),
                              Paragraph("Rate", styles["head_right"]), Paragraph(_text(document.get("qty_heading") or "Qty (kg)"), styles["head_right"]),
                              Paragraph("Amount", styles["head_right"])]]
    commands: list[tuple] = [
        ("BOX", (0, 0), (-1, -1), 0.6, INK), ("LINEBELOW", (0, 0), (-1, 0), 0.6, INK),
        ("BACKGROUND", (0, 0), (-1, 0), PALE), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 1.6 * mm), ("RIGHTPADDING", (0, 0), (-1, -1), 1.6 * mm),
        ("TOPPADDING", (0, 0), (-1, -1), 1.3 * mm), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.3 * mm),
    ]
    for column in range(1, 6):
        commands.append(("LINEBEFORE", (column, 0), (column, -1), 0.3, LINE))
    for line in document.get("lines") or []:
        top = len(data)
        rows = list(line.get("rows") or ["", ""]) + ["", ""]
        rate_text = f"<b>{_text(line.get('rate_text'))}</b>" if line.get("rate_needed") else _text(line.get("rate_text"))
        data.append([Paragraph(str(line.get("sr")), styles["cell"]), Paragraph(_text(line.get("item")), styles["cell"]),
                     Paragraph(_text(rows[0], ""), styles["cell"]), Paragraph(rate_text, styles["cell_right"]),
                     Paragraph(_text(line.get("qty_text")), styles["cell_right"]), Paragraph(_text(line.get("amount_text")), styles["cell_right"])])
        data.append(["", "", Paragraph(_text(rows[1], ""), styles["cell"]), "", "", ""])
        commands.extend([("SPAN", (0, top), (0, top + 1)), ("SPAN", (1, top), (1, top + 1)),
                         ("SPAN", (3, top), (3, top + 1)), ("SPAN", (4, top), (4, top + 1)), ("SPAN", (5, top), (5, top + 1)),
                         ("LINEBELOW", (0, top + 1), (-1, top + 1), 0.3, LINE), ("TOPPADDING", (2, top + 1), (2, top + 1), 0)])
    total_row = len(data)
    data.append(["", "", Paragraph("<b>Total</b>", styles["cell_right"]), "",
                 Paragraph(f"<b>{_text(document.get('total_qty_text'))}</b>", styles["cell_right"]),
                 Paragraph(f"<b>{_text(document.get('total_amount_text'))}</b>", styles["cell_right"])])
    commands.append(("LINEABOVE", (0, total_row), (-1, total_row), 0.6, INK))
    table = Table(data, repeatRows=1, colWidths=[9 * mm, 27 * mm, 76 * mm, 18 * mm, 22 * mm, 30 * mm])
    table.setStyle(TableStyle(commands))
    story.append(table)

    deliveries = document.get("deliveries") or []
    if deliveries:
        schedule: list[list[Any]] = [[Paragraph(value, styles["head"]) for value in
                                      ("Delivery date", "Material", "Quantity", "Received", "Still to come", "Confirmation")]]
        for row in deliveries:
            schedule.append([Paragraph(_text(row.get("date_text")), styles["cell"]), Paragraph(_text(row.get("item")), styles["cell"]),
                             Paragraph(_text(row.get("qty_text")), styles["cell_right"]), Paragraph(_text(row.get("received_text")), styles["cell_right"]),
                             Paragraph(_text(row.get("open_text")), styles["cell_right"]), Paragraph(_text(row.get("confirmation")), styles["cell"])])
        schedule_table = Table(schedule, repeatRows=1, colWidths=[24 * mm, 60 * mm, 24 * mm, 24 * mm, 24 * mm, 26 * mm])
        schedule_table.setStyle(TableStyle([
            ("GRID", (0, 0), (-1, -1), 0.3, LINE), ("BACKGROUND", (0, 0), (-1, 0), PALE), ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 1.3 * mm), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.3 * mm),
        ]))
        story.extend([Paragraph("Delivery dates", styles["section"]), schedule_table])

    terms = [str(row) for row in document.get("terms") or [] if str(row or "").strip()]
    story.append(Paragraph("TERMS AND CONDITIONS:", styles["section"]))
    if terms:
        story.extend(Paragraph(f"{index}. {escape(term)}", styles["body"]) for index, term in enumerate(terms, start=1))
    else:
        story.append(Paragraph("As agreed.", styles["body"]))
    special = Table([[Paragraph(f"<b>SPECIAL INSTRUCTION:</b> {_text(document.get('special_instruction'), '')}", styles["body"])]], colWidths=[182 * mm])
    special.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.6, INK), ("TOPPADDING", (0, 0), (-1, -1), 2.2 * mm),
                                 ("BOTTOMPADDING", (0, 0), (-1, -1), 4 * mm), ("LEFTPADDING", (0, 0), (-1, -1), 2.5 * mm)]))
    story.extend([Spacer(1, 2.5 * mm), special, Spacer(1, 4 * mm)])
    sign = Table([
        [Paragraph(f"Prepared by {_text(document.get('prepared_by'))}", styles["small"]),
         Paragraph(f"<b>{_text(document.get('footer'))}</b>", styles["right"])],
        [Paragraph(_text(document.get("approval_text"), ""), styles["small"]), ""],
    ], colWidths=[100 * mm, 82 * mm])
    sign.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 0.8 * mm)]))
    story.append(KeepTogether([sign, Spacer(1, 3 * mm), Paragraph(_text(document.get("computer_generated")), styles["small_center"])]))
    pdf.build(story, onFirstPage=lambda canvas, doc: _page_footer(canvas, doc, reference),
              onLaterPages=lambda canvas, doc: _page_footer(canvas, doc, reference))
    return buffer.getvalue()


def render_debit_note_pdf(note: Any, discrepancy_rows: Iterable[dict[str, Any]]) -> bytes:
    """Render a saved commercial claim. Issued/settled records remain immutable."""
    reference = note.debit_note_no
    buffer, document, styles = _document(reference, f"Purchase Debit Note {reference}")
    story: list[Any] = _header(
        styles,
        company="Amigo Industries Unit-2",
        title="Commercial Purchase Debit Note",
        reference=reference,
        subtitle=f"{note.status} purchase invoice difference claim",
    )
    meta = Table([
        [Paragraph("<b>Supplier</b>", styles["small"]), Paragraph(_text(note.supplier_name_snapshot), styles["body"]),
         Paragraph("<b>Date</b>", styles["small"]), Paragraph(_text(note.note_date), styles["body"])],
        [Paragraph("<b>Status</b>", styles["small"]), Paragraph(_text(note.status), styles["body"]),
         Paragraph("<b>Prepared by</b>", styles["small"]), Paragraph(_text(note.created_by), styles["body"])],
        [Paragraph("<b>Reason</b>", styles["small"]), Paragraph(_text(note.reason), styles["body"]),
         Paragraph("<b>Approved by</b>", styles["small"]), Paragraph(_text(note.approved_by), styles["body"])],
    ], colWidths=[22 * mm, 80 * mm, 24 * mm, 52 * mm])
    meta.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.35, LINE), ("BACKGROUND", (0, 0), (0, -1), PALE),
        ("BACKGROUND", (2, 0), (2, -1), PALE), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 2 * mm), ("RIGHTPADDING", (0, 0), (-1, -1), 2 * mm),
        ("TOPPADDING", (0, 0), (-1, -1), 2 * mm), ("BOTTOMPADDING", (0, 0), (-1, -1), 2 * mm),
    ]))
    story.extend([meta, Spacer(1, 4 * mm), Paragraph("Claim lines", styles["section"])])
    rows: list[list[Any]] = [[Paragraph(value, styles["table_head"]) for value in
        ("Invoice / PO", "Material", "Qty kg", "PO rate", "Invoice rate", "Claim")]]
    for row in discrepancy_rows:
        rows.append([
            Paragraph(f"<b>{_text(row.get('invoice_no'))}</b><br/>{_text(row.get('po_no'))} R{_text(row.get('revision_no'))}<br/>{_text(row.get('grn_no'))}", styles["body"]),
            Paragraph(f"<b>{_text(row.get('item_code'))}</b><br/>{_text(row.get('item_name'))}", styles["body"]),
            Paragraph(_qty(row.get("quantity_kg")), styles["small_right"]),
            Paragraph(_money(row.get("po_rate")), styles["small_right"]),
            Paragraph(_money(row.get("invoice_rate")), styles["small_right"]),
            Paragraph(_money(row.get("claimable_amount")), styles["small_right"]),
        ])
    rows.append(["", Paragraph("<b>Total claim</b>", styles["body"]), "", "", "",
                 Paragraph(f"<b>{_money(note.total_amount)}</b>", styles["small_right"])])
    claim_table = Table(rows, repeatRows=1, colWidths=[42 * mm, 50 * mm, 21 * mm, 23 * mm, 23 * mm, 25 * mm])
    claim_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), AMBER), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -2), 0.3, LINE), ("LINEABOVE", (0, -1), (-1, -1), 0.8, AMBER),
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 1.5 * mm),
        ("RIGHTPADDING", (0, 0), (-1, -1), 1.5 * mm), ("TOPPADDING", (0, 0), (-1, -1), 2 * mm),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2 * mm),
    ]))
    story.extend([claim_table, Spacer(1, 6 * mm), Paragraph(
        f"Settled: <b>{_money(note.settled_amount)}</b> &nbsp;&nbsp; Open: <b>{_money(Decimal(note.total_amount) - Decimal(note.settled_amount))}</b>",
        styles["body"],
    ), Spacer(1, 15 * mm)])
    signatures = Table([[Paragraph("Prepared by", styles["small"]), Paragraph("Authorized signatory", styles["small_right"])],
                        [Paragraph(_text(note.created_by), styles["body"]), Paragraph(_text(note.approved_by), styles["small_right"])]],
                       colWidths=[89 * mm, 89 * mm])
    signatures.setStyle(TableStyle([("LINEABOVE", (0, 0), (-1, 0), 0.6, MUTED), ("TOPPADDING", (0, 0), (-1, -1), 2 * mm)]))
    story.append(signatures)
    document.build(story, onFirstPage=lambda canvas, doc: _page_footer(canvas, doc, reference),
                   onLaterPages=lambda canvas, doc: _page_footer(canvas, doc, reference))
    return buffer.getvalue()


# The plant's own reel label (owner decision 6, 1 Nov 2026; their Excel "REEL PRINT."), as row fractions of
# the label height (top to bottom) and column fractions of its width. The QR sits right of the last three
# rows (roll no, serial, weight).
PLANT_LABEL_ROWS = (0.11, 0.13, 0.09, 0.15, 0.12, 0.22, 0.18)
PLANT_LABEL_COLUMNS = (0.23, 0.32, 0.45)


def _draw_plant_reel_label(pdf, label: dict[str, Any], w: float, h: float, heading: str, qr_value: str) -> None:
    """One reel / coil label in the plant's layout: heading · MILL NAME | Inv No. | Date · PLYBOND | VARIETY |
    GSM · values · ROLL NO. | roll no · the AIT serial very large · WEIGHT | kg, crisp black borders and the QR.
    Nothing else (no vendor / received / GRN / PO / QC words)."""
    from reportlab.graphics import renderPDF
    from reportlab.graphics.barcode.qr import QrCodeWidget
    from reportlab.graphics.shapes import Drawing
    from reportlab.pdfbase.pdfmetrics import stringWidth

    facts = label.get("facts") or {}
    x0, y0, width, height = 1.5 * mm, 1.5 * mm, w - 3 * mm, h - 3 * mm
    tops = [y0 + height]
    for share in PLANT_LABEL_ROWS:
        tops.append(tops[-1] - share * height)
    cols = [x0]
    for share in PLANT_LABEL_COLUMNS:
        cols.append(cols[-1] + share * width)
    qr_band = tops[4] - tops[7]
    qr_size = min(qr_band - 2 * mm, width * 0.30)
    qr_left = x0 + width - qr_size - 2 * mm

    def centred(value: Any, left: float, right: float, bottom: float, top: float, size: float) -> None:
        value = str(value if value not in (None, "") else "")
        if not value:
            return
        room_w, room_h = (right - left) - 2.6 * mm, (top - bottom) * 0.80
        font = "Helvetica-Bold"
        length = stringWidth(value, font, size)
        actual = min(size, size * room_w / length if length else size, room_h / 0.72)
        pdf.setFont(font, actual)
        pdf.drawCentredString((left + right) / 2, bottom + (top - bottom - actual * 0.70) / 2, value)

    pdf.setStrokeColor(colors.black)
    pdf.setFillColor(colors.black)
    # Borders: medium outside, thin inside (as in the Excel template).
    pdf.setLineWidth(1.4)
    pdf.rect(x0, y0, width, height)
    pdf.setLineWidth(0.6)
    for row in range(1, 7):
        pdf.line(x0, tops[row], (qr_left - 1 * mm) if row > 4 else x0 + width, tops[row])
    pdf.line(qr_left - 1 * mm, tops[4], qr_left - 1 * mm, y0)          # the QR column
    for row in (1, 2, 3):                                                  # three cells: rows 2–4
        for col in (1, 2):
            pdf.line(cols[col], tops[row], cols[col], tops[row + 1])
    pdf.line(cols[1], tops[4], cols[1], tops[5])                            # ROLL NO. | roll
    pdf.line(cols[1], tops[6], cols[1], tops[7])                            # WEIGHT | kg

    text_right = qr_left - 1 * mm
    centred(heading, x0, x0 + width, tops[1], tops[0], 15)
    centred(facts.get("mill") or facts.get("vendor"), cols[0], cols[1], tops[2], tops[1], 13)
    centred(facts.get("invoice_no"), cols[1], cols[2], tops[2], tops[1], 11)
    centred(facts.get("received_date"), cols[2], cols[3], tops[2], tops[1], 13)
    for index, heading_text in enumerate(("PLYBOND", "VARIETY", "GSM")):
        centred(heading_text, cols[index], cols[index + 1], tops[3], tops[2], 11)
    centred(facts.get("plybond"), cols[0], cols[1], tops[4], tops[3], 20)
    centred(facts.get("variety"), cols[1], cols[2], tops[4], tops[3], 19)
    centred(facts.get("gsm"), cols[2], cols[3], tops[4], tops[3], 17)
    centred("ROLL NO.", cols[0], cols[1], tops[5], tops[4], 11)
    centred(facts.get("roll_no"), cols[1], text_right, tops[5], tops[4], 19)
    centred(facts.get("serial") or label.get("amigo_no") or label.get("code"), x0, text_right, tops[6], tops[5], 40)
    centred("WEIGHT", cols[0], cols[1], tops[7], tops[6], 10)
    centred(facts.get("weight_kg"), cols[1], text_right, tops[7], tops[6], 32)

    qr = QrCodeWidget(qr_value)
    bounds = qr.getBounds()
    drawing = Drawing(qr_size, qr_size, transform=[qr_size / (bounds[2] - bounds[0]), 0, 0, qr_size / (bounds[3] - bounds[1]), 0, 0])
    drawing.add(qr)
    renderPDF.draw(drawing, pdf, qr_left, y0 + (qr_band - qr_size) / 2)


def build_lot_label_pdf(labels: list[dict[str, Any]], copies: int = 1, profile: str = "PAPER_LOT_4X2", *, heading: str = "") -> bytes:
    """Saved physical identities on thermal stock or the client's 2 x 4 A4 sheet. Reels and coils print in the
    plant's own layout under ``heading`` (the plant master's label heading)."""
    from reportlab.pdfgen import canvas
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.graphics import renderPDF
    from reportlab.graphics.shapes import Drawing
    from reportlab.graphics.barcode.qr import QrCodeWidget
    output = BytesIO()
    thermal = profile == "PAPER_LOT_4X2"
    page_size = (101.6 * mm, 50.8 * mm) if thermal else A4
    pdf = canvas.Canvas(output, pagesize=page_size)
    pdf.setTitle("Material reel and coil labels")
    all_labels = [label for label in labels for _ in range(copies)]
    per_page = 1 if thermal else 8
    for index, label in enumerate(all_labels):
        slot = index % per_page
        w, h = (101.6 * mm, 50.8 * mm) if thermal else (94 * mm, 65 * mm)
        x = 0 if thermal else (10 + (slot % 2) * 98) * mm
        y = 0 if thermal else page_size[1] - (13 + (slot // 2 + 1) * 65 + (slot // 2) * 3) * mm
        pdf.saveState(); pdf.translate(x, y)
        pdf.setLineWidth(.6); pdf.rect(1 * mm, 1 * mm, w - 2 * mm, h - 2 * mm)
        def text(value, xx, yy, max_width, size=9, bold=False, blank="-"):
            value = str(value if value is not None and value != "" else blank)
            if not value:
                return
            font = "Helvetica-Bold" if bold else "Helvetica"
            length = stringWidth(value, font, size)
            actual = min(size, size * max_width / length) if length else size
            pdf.setFont(font, actual); pdf.drawString(xx, yy, value)
        meta = label.get("metadata") or {}
        is_batch = label.get("entity_type") == "BATCH"
        left, top = 3 * mm, h - 5 * mm
        if not is_batch and isinstance(label.get("facts"), dict):
            # The QR link is worked out at print time (never from a saved snapshot), so reprints get it too.
            _draw_plant_reel_label(pdf, label, w, h, heading or meta.get("legal_entity") or "", scan_url(label["qr_value"]) or label["qr_value"])
            pdf.restoreState()
            if slot == per_page - 1 or index == len(all_labels) - 1:
                pdf.showPage()
            continue
        text(meta.get("legal_entity") or "AMIGO INDUSTRIES", left, top, w - 6 * mm, 10, True)
        text(label.get("supplier_name"), left, top - 5 * mm, w * .56, 8)
        text(_label_date(label.get("inward_date")), w * .64, top - 5 * mm, w * .32, 8)
        grn = label.get("grn_no") or meta.get("grn_no")
        text(f"Bill: {label.get('bill_no') or meta.get('invoice_no') or '-'}" + (f"   GRN: {grn}" if grn else ""), left, top - 9 * mm, w - 6 * mm, 8)
        text((label.get("item_name") or label.get("item_code")) if is_batch else f"PLYBOND {label.get('ply_bond') or '-'}   VARIETY {label.get('variety') or label.get('item_code') or '-'}   GSM {label.get('gsm') or '-'}", left, top - 14 * mm, w - 6 * mm, 8, True)
        text(f"BATCH {label.get('batch_no') or '-'}" if is_batch else f"ROLL NO. {label.get('source_reel_no') or '-'}", left, top - 19 * mm, w - 6 * mm, 9, True)
        text(label.get("amigo_no") or label.get("code"), left, top - 28 * mm, w - 25 * mm, 23, True)
        text(f"{label.get('inward_qty', label.get('qty', 0))} {label.get('uom') or 'KG'}", left, top - 37 * mm, w - 26 * mm, 22, True)
        text("BATCH | " + str(label.get("item_code") or "") if is_batch else f"{label.get('physical_form') or 'REEL'} | {label.get('width_mm') or '-'} mm", left, 3 * mm, w - 6 * mm, 8)
        if not thermal:
            text(f"PO {label.get('po_no') or 'Manual inward'}" + (f"   GRN {label.get('grn_no')}" if label.get("grn_no") else ""), left, 8 * mm, w - 26 * mm, 8)
            # No stock status on paper: the saved one is from receipt and goes stale once QC acts.
            # The QR opens the lot's live state (client 2026-10-27).
            text("QC status: scan the QR", left, 13 * mm, w - 26 * mm, 8)
        # Worked out at print time (never from a saved snapshot), so reprints of old lots get the link too.
        qr = QrCodeWidget(scan_url(label["qr_value"]) or label["qr_value"])
        bounds = qr.getBounds(); size = 22 * mm
        drawing = Drawing(size, size, transform=[size/(bounds[2]-bounds[0]),0,0,size/(bounds[3]-bounds[1]),0,0]); drawing.add(qr)
        renderPDF.draw(drawing, pdf, w - size - 2 * mm, 7 * mm)
        pdf.restoreState()
        if slot == per_page - 1 or index == len(all_labels) - 1:
            pdf.showPage()
    pdf.save()
    return output.getvalue()


def build_register_pdf(title: str, rows: list[dict[str, Any]], paper: str = "A3") -> bytes:
    """Print every field in readable column sections, repeating document identity."""
    import json
    from reportlab.lib.pagesizes import A3, landscape
    from reportlab.platypus import PageBreak
    output = BytesIO(); size = landscape(A3 if paper == "A3" else A4)
    document = SimpleDocTemplate(output, pagesize=size, rightMargin=8*mm, leftMargin=8*mm, topMargin=10*mm, bottomMargin=10*mm, title=title)
    columns = list(dict.fromkeys(key for row in rows for key in row))
    identities = [key for key in ("po_no", "grn_no", "at_no", "debit_note_no", "plan", "item_code", "id") if key in columns][:2]
    other = [key for key in columns if key not in identities]
    step = 7 if paper == "A3" else 5
    groups = [identities + other[index:index+step] for index in range(0, len(other), step)] or [identities]
    styles = getSampleStyleSheet(); cell_style = ParagraphStyle("RegisterCell", fontName="Helvetica", fontSize=7, leading=9, wordWrap="CJK")
    story = []
    for index, group in enumerate(groups):
        if index: story.append(PageBreak())
        story.extend([Paragraph(_text(title), styles["Heading1"]), Paragraph(f"{len(rows)} source rows | Columns {index + 1} of {len(groups)} | Document identities repeat across sections", styles["Normal"]), Spacer(1, 5*mm)])
        if not rows:
            story.append(Paragraph("No saved rows in this plant.", styles["Normal"])); continue
        def value(raw):
            text = json.dumps(raw, ensure_ascii=False, default=str) if isinstance(raw, (dict, list)) else str(raw) if raw is not None else "-"
            return Paragraph(escape(text), cell_style)
        data = [[value(column.replace("_", " ").upper()) for column in group]] + [[value(row.get(column)) for column in group] for row in rows]
        table = Table(data, colWidths=[(size[0]-16*mm)/len(group)]*len(group), repeatRows=1, splitByRow=1, splitInRow=1)
        table.setStyle(TableStyle([("BACKGROUND", (0,0), (-1,0), PALE), ("GRID", (0,0), (-1,-1), .3, LINE), ("VALIGN", (0,0), (-1,-1), "TOP"), ("LEFTPADDING", (0,0), (-1,-1), 5), ("RIGHTPADDING", (0,0), (-1,-1), 5), ("TOPPADDING", (0,0), (-1,-1), 5), ("BOTTOMPADDING", (0,0), (-1,-1), 5)]))
        story.append(table)
    def footer(pdf, doc):
        pdf.setFont("Helvetica", 7); pdf.drawRightString(size[0]-8*mm, 5*mm, f"{title} | Page {doc.page}")
    document.build(story, onFirstPage=footer, onLaterPages=footer)
    return output.getvalue()
