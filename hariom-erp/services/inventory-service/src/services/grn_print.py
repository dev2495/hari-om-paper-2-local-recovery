"""The GRN print (30 Nov 2026, plan section 4): one A4 Goods Receipt Note with a reel table under each material.

    [letterhead from System › Plants]                      GOODS RECEIPT NOTE (GRN)
    GRN no. · Date · Gate entry · Vehicle
    Vendor · GSTIN | Challan · date | Invoice · date
    Against PO (open PO) | Received by · commercial state
    # · Material · Ordered · Invoice qty · Received · Rate · Amount
        Reel / AIT no. · Mill roll no. · GSM · Width / size · Weight kg · QC · Location   (n reels | kg)
    Total
    Received by (Store) | Checked by (QC) | Accounts | QR
    Printed <date time> by <name> · GRN … · Page n of N

``grn_document`` turns plain receipt facts into the printed texts (tested without a database);
``render_grn_pdf`` draws one or more GRNs (each from a new page) and, for "GRN + reel labels", the reel labels
after each GRN on A4 sheets of 8 in the plant's own label layout.
"""
from __future__ import annotations

from datetime import date, datetime
from html import escape
from io import BytesIO
from typing import Any, Iterable, Optional

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas as canvas_module
from reportlab.platypus import Flowable, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .po_print import en_in, plain_number

BLACK = colors.black
GREY = colors.HexColor("#555555")
RULE = colors.HexColor("#9A9A9A")
PALE = colors.HexColor("#EFEFEF")
DASH = "–"
UNIT_WORDS = {"KG": "kg", "PCS": "pcs", "L": "litre", "MT": "t", "NOS": "nos"}

COMMERCIAL_WORDS = {
    "CLEAR": "Rates match the PO",
    "INVOICE_PENDING": "Invoice to follow",
    "RATE_REVIEW": "Commercial review required",
    "REVIEW_REQUIRED": "Commercial review required",
    "MANUAL_REVIEW": "Manual GRN · Accounts to approve",
}
QC_WORDS = {
    "QC_HOLD": "Pending", "PENDING": "Pending", "UNRESTRICTED": "Passed", "PASS": "Passed", "PASSED": "Passed",
    "BLOCKED": "Held", "HOLD": "Held", "REJECTED": "Rejected", "FAIL": "Failed", "NOT_REQUIRED": "Not needed",
    "CONSUMED": "Issued", "ISSUED": "Issued",
}


def unit(uom: Any) -> str:
    raw = str(getattr(uom, "value", uom) or "").strip()
    return UNIT_WORDS.get(raw.upper(), raw.lower() or "kg")


def qty_text(value: Any, uom: Any) -> str:
    """"2,031 kg", "1,250.5 kg", "80 pcs"; a missing quantity is "–"."""
    if value is None or value == "":
        return DASH
    places = 0 if str(getattr(uom, "value", uom) or "").upper() == "PCS" else 3
    return f"{en_in(value, places, keep_places=False)} {unit(uom)}"


def money_text(value: Any) -> str:
    """"99,519.00" (rupees, en-IN), plain like the PO print: the PDF fonts have no rupee sign."""
    return DASH if value is None else en_in(value, 2)


def rate_text(value: Any) -> str:
    """"49.00"; up to 4 places when the rate has them ("46.125")."""
    if value is None:
        return DASH
    text = plain_number(value)
    places = len(text.split(".")[1]) if "." in text else 0
    return en_in(value, max(2, min(4, places)))


def day_text(value: Any) -> str:
    """"29-11-2026" as on the sample GRN."""
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, date):
        return value.strftime("%d-%m-%Y")
    raw = str(value or "").strip()
    try:
        return date.fromisoformat(raw[:10]).strftime("%d-%m-%Y")
    except ValueError:
        return raw


def ist(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    from zoneinfo import ZoneInfo

    stamp = value if value.tzinfo else value.replace(tzinfo=ZoneInfo("UTC"))
    return stamp.astimezone(ZoneInfo("Asia/Kolkata"))


def stamp_text(value: Optional[datetime]) -> str:
    """"29-11-2026 17:05" (IST) for a naive UTC server time."""
    local = ist(value)
    return local.strftime("%d-%m-%Y %H:%M") if local else ""


def width_text(width_mm: Any) -> str:
    if width_mm in (None, "") or not _positive(width_mm):
        return DASH
    return f"{en_in(width_mm, 1, keep_places=False)} mm"


def _positive(value: Any) -> bool:
    try:
        return float(value) > 0
    except (TypeError, ValueError):
        return False


def grn_document(facts: dict[str, Any]) -> dict[str, Any]:
    """Printed texts of one GRN from plain facts (see the router for the keys). Missing parts print "–"."""
    lines_out: list[dict[str, Any]] = []
    total_amount = 0.0
    amount_known = False
    received_by_uom: dict[str, float] = {}
    reel_total = 0
    for index, line in enumerate(facts.get("lines") or [], start=1):
        uom = line.get("uom") or "KG"
        received = float(line.get("received") or 0)
        rate = line.get("rate")
        amount = round(received * float(rate), 2) if rate is not None else None
        if amount is not None:
            total_amount += amount
            amount_known = True
        received_by_uom[unit(uom)] = received_by_uom.get(unit(uom), 0.0) + received
        reels = []
        for reel in line.get("reels") or []:
            reels.append({
                "ait": str(reel.get("ait") or DASH), "roll": str(reel.get("roll") or DASH), "gsm": str(reel.get("gsm") or DASH),
                "width": width_text(reel.get("width_mm")), "weight": en_in(reel.get("weight_kg"), 3, keep_places=False) if reel.get("weight_kg") is not None else DASH,
                "qc": QC_WORDS.get(str(reel.get("qc") or "").upper(), str(reel.get("qc") or "").replace("_", " ").title() or DASH),
                "location": str(reel.get("location") or DASH),
            })
        reel_total += len(reels)
        reel_kg = sum(float(reel.get("weight_kg") or 0) for reel in line.get("reels") or [])
        lots = [{"lot": str(lot.get("lot") or DASH), "qty": qty_text(lot.get("qty"), uom),
                 "qc": QC_WORDS.get(str(lot.get("qc") or "").upper(), str(lot.get("qc") or "").replace("_", " ").title() or DASH),
                 "location": str(lot.get("location") or DASH)} for lot in line.get("lots") or []]
        material = str(line.get("item_code") or "").strip()
        name = str(line.get("item_name") or "").strip()
        gsm = str(line.get("gsm") or "").strip()
        label = material or name or DASH
        if gsm:
            label = f"{label} · {gsm} GSM"
        elif name and name != material:
            label = f"{label} · {name}"
        lines_out.append({
            "sr": index, "material": label, "ordered": qty_text(line.get("ordered"), uom) if line.get("ordered") is not None else DASH,
            "invoice_qty": qty_text(line.get("invoice_qty"), uom) if line.get("invoice_qty") is not None else DASH,
            "received": qty_text(received, uom), "rate": rate_text(rate), "amount": money_text(amount),
            "reels": reels, "reel_count": len(reels), "reel_kg": en_in(reel_kg, 3, keep_places=False) if reels else "",
            "lots": lots,
        })
    challan = str(facts.get("challan_no") or "").strip()
    invoice = str(facts.get("invoice_no") or "").strip()
    against = str(facts.get("po_no") or "").strip()
    if against and facts.get("open_po_no"):
        against = f"{against} (open PO {facts['open_po_no']})"
    gstin = str(facts.get("vendor_gstin") or "").strip()
    return {
        "heading": "GOODS RECEIPT NOTE (GRN)",
        "grn_no": str(facts.get("grn_no") or DASH),
        "date_text": " ".join(part for part in (day_text(facts.get("received_date")), facts.get("received_time") or "") if part) or DASH,
        "gate_entry": str(facts.get("gate_entry_no") or DASH),
        "vehicle": str(facts.get("vehicle_no") or DASH),
        "vendor": str(facts.get("vendor_name") or DASH) + (f" · GSTIN {gstin}" if gstin else ""),
        "challan": " · ".join(part for part in (challan, day_text(facts.get("challan_date")) if facts.get("challan_date") else "") if part) or DASH,
        "invoice": " · ".join(part for part in (invoice, day_text(facts.get("invoice_date")) if facts.get("invoice_date") else "") if part) or ("Invoice to follow" if facts.get("invoice_pending") else DASH),
        "against": against or "Manual GRN · no PO",
        "received_by": " · ".join(part for part in (str(facts.get("received_by") or "").strip(),
                                                    COMMERCIAL_WORDS.get(str(facts.get("commercial_status") or "").upper(), "")) if part) or DASH,
        "manual_reason": str(facts.get("manual_reason") or "").strip(),
        "lines": lines_out,
        "total_received": " + ".join(f"{en_in(value, 3, keep_places=False)} {word}" for word, value in received_by_uom.items()) or DASH,
        "total_amount": money_text(round(total_amount, 2)) if amount_known else DASH,
        "reel_total": reel_total,
        "qr_value": str(facts.get("qr_value") or facts.get("grn_no") or ""),
        "printed_text": str(facts.get("printed_text") or ""),
    }


# ----------------------------------------------------------------------------------------------- PDF


def _styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()

    def style(name: str, **kw: Any) -> ParagraphStyle:
        return ParagraphStyle(name, parent=base["BodyText"], fontName=kw.pop("font", "Helvetica"), textColor=kw.pop("color", BLACK), **kw)

    return {
        "company": style("GrnCompany", font="Helvetica-Bold", fontSize=15, leading=18, alignment=TA_CENTER),
        "tagline": style("GrnTagline", font="Helvetica-Bold", fontSize=7.8, leading=9.5, alignment=TA_CENTER),
        "address": style("GrnAddress", fontSize=7.4, leading=9, alignment=TA_CENTER, color=GREY),
        "title": style("GrnTitle", font="Helvetica-Bold", fontSize=12, leading=15, alignment=TA_CENTER),
        "key": style("GrnKey", fontSize=6.8, leading=8.2, color=GREY),
        "value": style("GrnValue", font="Helvetica-Bold", fontSize=8.4, leading=10.4),
        "head": style("GrnHead", font="Helvetica-Bold", fontSize=7.4, leading=9),
        "head_right": style("GrnHeadRight", font="Helvetica-Bold", fontSize=7.4, leading=9, alignment=TA_RIGHT),
        "cell": style("GrnCell", fontSize=7.8, leading=9.6),
        "cell_bold": style("GrnCellBold", font="Helvetica-Bold", fontSize=7.8, leading=9.6),
        "cell_right": style("GrnCellRight", fontSize=7.8, leading=9.6, alignment=TA_RIGHT),
        "cell_bold_right": style("GrnCellBoldRight", font="Helvetica-Bold", fontSize=7.8, leading=9.6, alignment=TA_RIGHT),
        "reel_head": style("GrnReelHead", font="Helvetica-Bold", fontSize=6.8, leading=8.2),
        "reel_head_right": style("GrnReelHeadRight", font="Helvetica-Bold", fontSize=6.8, leading=8.2, alignment=TA_RIGHT),
        "reel": style("GrnReel", fontSize=7.2, leading=8.8),
        "reel_right": style("GrnReelRight", fontSize=7.2, leading=8.8, alignment=TA_RIGHT),
        "sign": style("GrnSign", font="Helvetica-Bold", fontSize=7.4, leading=9, alignment=TA_LEFT),
        "small": style("GrnSmall", fontSize=7, leading=9, color=GREY),
    }


def _p(text: Any, style: ParagraphStyle) -> Paragraph:
    return Paragraph(escape(str(text if text not in (None, "") else DASH)), style)


class _GrnMark(Flowable):
    """Zero-size marker: the pages that follow belong to this GRN (for "Page n of N" per GRN in the footer)."""

    def __init__(self, key: str, printed_text: str) -> None:
        super().__init__()
        self.key, self.printed_text = key, printed_text
        self.width = self.height = 0

    def wrap(self, *_args: Any) -> tuple[float, float]:
        return 0, 0

    def draw(self) -> None:
        self.canv._grn_key = self.key
        self.canv._grn_printed = self.printed_text


class _LabelSheet(Flowable):
    """Up to 8 reel labels (2 × 4) in the plant's label layout on one A4 page."""

    COLS, ROWS = 2, 4
    LABEL_W, LABEL_H, GAP = 89 * mm, 62 * mm, 3 * mm

    def __init__(self, labels: list[dict[str, Any]], heading: str) -> None:
        super().__init__()
        self.labels, self.heading = labels, heading

    def wrap(self, avail_width: float, avail_height: float) -> tuple[float, float]:
        return self.COLS * self.LABEL_W + (self.COLS - 1) * self.GAP, self.ROWS * self.LABEL_H + (self.ROWS - 1) * self.GAP

    def draw(self) -> None:
        from .labels import scan_url
        from .procurement_documents import _draw_plant_reel_label

        total_h = self.ROWS * self.LABEL_H + (self.ROWS - 1) * self.GAP
        for slot, label in enumerate(self.labels[: self.COLS * self.ROWS]):
            col, row = slot % self.COLS, slot // self.COLS
            x = col * (self.LABEL_W + self.GAP)
            y = total_h - (row + 1) * self.LABEL_H - row * self.GAP
            self.canv.saveState()
            self.canv.translate(x, y)
            qr = str(label.get("qr_value") or label.get("code") or "")
            _draw_plant_reel_label(self.canv, label, self.LABEL_W, self.LABEL_H, self.heading, scan_url(qr) or qr)
            self.canv.restoreState()


class _NumberedCanvas(canvas_module.Canvas):
    """Footer "Printed … by … · GRN P/26/020 · Page 1 of 2", counted per GRN, drawn once every page is known."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._pages: list[dict[str, Any]] = []
        self._grn_key = ""
        self._grn_printed = ""

    def showPage(self) -> None:  # noqa: N802 (reportlab name)
        self._pages.append(dict(self.__dict__))
        self._startPage()

    def save(self) -> None:
        counts: dict[str, int] = {}
        for page in self._pages:
            counts[page.get("_grn_key", "")] = counts.get(page.get("_grn_key", ""), 0) + 1
        seen: dict[str, int] = {}
        for page in self._pages:
            self.__dict__.update(page)
            key = page.get("_grn_key", "")
            seen[key] = seen.get(key, 0) + 1
            self._footer(key, seen[key], counts[key], page.get("_grn_printed", ""))
            super().showPage()
        super().save()

    def _footer(self, key: str, number: int, total: int, printed: str) -> None:
        width, _ = A4
        self.saveState()
        self.setStrokeColor(RULE)
        self.setLineWidth(0.4)
        self.line(14 * mm, 12 * mm, width - 14 * mm, 12 * mm)
        self.setFillColor(GREY)
        self.setFont("Helvetica", 7)
        self.drawString(14 * mm, 8 * mm, printed)
        self.drawRightString(width - 14 * mm, 8 * mm, " · ".join(part for part in (f"GRN {key}" if key else "", f"Page {number} of {total}") if part))
        self.restoreState()


def _qr(value: str, size: float) -> Any:
    from reportlab.graphics.barcode.qr import QrCodeWidget
    from reportlab.graphics.shapes import Drawing

    widget = QrCodeWidget(value or "-")
    bounds = widget.getBounds()
    drawing = Drawing(size, size, transform=[size / (bounds[2] - bounds[0]), 0, 0, size / (bounds[3] - bounds[1]), 0, 0])
    drawing.add(widget)
    return drawing


def _grn_story(document: dict[str, Any], head: dict[str, Any], styles: dict[str, ParagraphStyle]) -> list[Any]:
    story: list[Any] = [_GrnMark(document["grn_no"], document.get("printed_text") or "")]
    story.append(Paragraph(escape(str(head.get("name") or "").upper() or DASH), styles["company"]))
    if head.get("tagline"):
        story.append(Paragraph(escape(str(head["tagline"])), styles["tagline"]))
    contact = " · ".join(escape(str(part)) for part in (head.get("address"), f"GSTIN {head['gstin']}" if head.get("gstin") else "", head.get("phone")) if str(part or "").strip())
    if contact:
        story.append(Paragraph(contact, styles["address"]))
    story.extend([Spacer(1, 1.5 * mm), Paragraph(document["heading"], styles["title"]), Spacer(1, 2 * mm)])

    def cell(key: str, value: Any) -> list[Any]:
        return [Paragraph(escape(key), styles["key"]), _p(value, styles["value"])]

    width = 182 * mm
    rows = [
        [cell("GRN no.", document["grn_no"]), cell("Date", document["date_text"]), cell("Gate entry", document["gate_entry"]), cell("Vehicle", document["vehicle"])],
        [cell("Vendor", document["vendor"]), "", cell("Challan", document["challan"]), cell("Invoice", document["invoice"])],
        [cell("Against PO", document["against"]), "", cell("Received by", document["received_by"]), ""],
    ]
    block = Table(rows, colWidths=[width * 0.25, width * 0.25, width * 0.25, width * 0.25])
    block.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.8, BLACK), ("INNERGRID", (0, 0), (-1, -1), 0.3, RULE),
        ("SPAN", (0, 1), (1, 1)), ("SPAN", (0, 2), (1, 2)), ("SPAN", (2, 2), (3, 2)),
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 2 * mm), ("RIGHTPADDING", (0, 0), (-1, -1), 2 * mm),
        ("TOPPADDING", (0, 0), (-1, -1), 1.4 * mm), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.6 * mm),
    ]))
    story.extend([block, Spacer(1, 3 * mm)])
    if document.get("manual_reason"):
        story.extend([Paragraph(f"<b>Received without a PO:</b> {escape(document['manual_reason'])}", styles["small"]), Spacer(1, 2 * mm)])

    columns = [8 * mm, 56 * mm, 24 * mm, 24 * mm, 24 * mm, 20 * mm, 26 * mm]
    header = [_p("#", styles["head"]), _p("Material", styles["head"]), _p("Ordered", styles["head_right"]), _p("Invoice qty", styles["head_right"]),
              _p("Received", styles["head_right"]), _p("Rate (Rs.)", styles["head_right"]), _p("Amount (Rs.)", styles["head_right"])]
    material_table = Table([header], colWidths=columns)
    material_table.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.8, BLACK), ("BACKGROUND", (0, 0), (-1, 0), PALE),
                                        ("LEFTPADDING", (0, 0), (-1, -1), 1.6 * mm), ("RIGHTPADDING", (0, 0), (-1, -1), 1.6 * mm)]))
    story.append(material_table)
    for line in document["lines"]:
        row = Table([[_p(line["sr"], styles["cell_bold"]), _p(line["material"], styles["cell_bold"]), _p(line["ordered"], styles["cell_right"]),
                      _p(line["invoice_qty"], styles["cell_right"]), _p(line["received"], styles["cell_right"]), _p(line["rate"], styles["cell_right"]),
                      _p(line["amount"], styles["cell_right"])]], colWidths=columns)
        row.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.6, BLACK), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                 ("LEFTPADDING", (0, 0), (-1, -1), 1.6 * mm), ("RIGHTPADDING", (0, 0), (-1, -1), 1.6 * mm)]))
        parts: list[Any] = [row]
        if line["reels"]:
            reel_cols = [30 * mm, 28 * mm, 14 * mm, 26 * mm, 24 * mm, 20 * mm, 40 * mm]
            data = [[_p("Reel / AIT no.", styles["reel_head"]), _p("Mill roll no.", styles["reel_head"]), _p("GSM", styles["reel_head_right"]),
                     _p("Width / size", styles["reel_head_right"]), _p("Weight kg", styles["reel_head_right"]), _p("QC", styles["reel_head"]),
                     _p("Location", styles["reel_head"])]]
            for reel in line["reels"]:
                data.append([_p(reel["ait"], styles["reel"]), _p(reel["roll"], styles["reel"]), _p(reel["gsm"], styles["reel_right"]),
                             _p(reel["width"], styles["reel_right"]), _p(reel["weight"], styles["reel_right"]), _p(reel["qc"], styles["reel"]),
                             _p(reel["location"], styles["reel"])])
            count = line["reel_count"]
            data.append([_p(f"{count} {'reel' if count == 1 else 'reels'}", styles["cell_bold"]), "", "", "", _p(line["reel_kg"], styles["cell_bold_right"]), "", ""])
            reels = Table(data, colWidths=reel_cols, repeatRows=1)
            reels.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.4, RULE), ("LINEBELOW", (0, 0), (-1, 0), 0.4, RULE),
                                       ("LINEABOVE", (0, -1), (-1, -1), 0.4, RULE), ("SPAN", (0, -1), (3, -1)),
                                       ("LEFTPADDING", (0, 0), (-1, -1), 1.4 * mm), ("RIGHTPADDING", (0, 0), (-1, -1), 1.4 * mm),
                                       ("TOPPADDING", (0, 0), (-1, -1), 0.7 * mm), ("BOTTOMPADDING", (0, 0), (-1, -1), 0.9 * mm)]))
            parts.append(reels)
        elif line["lots"]:
            data = [[_p("Lot no.", styles["reel_head"]), _p("Quantity", styles["reel_head_right"]), _p("QC", styles["reel_head"]), _p("Location", styles["reel_head"])]]
            for lot in line["lots"]:
                data.append([_p(lot["lot"], styles["reel"]), _p(lot["qty"], styles["reel_right"]), _p(lot["qc"], styles["reel"]), _p(lot["location"], styles["reel"])])
            lots = Table(data, colWidths=[50 * mm, 40 * mm, 32 * mm, 60 * mm])
            lots.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.4, RULE), ("LINEBELOW", (0, 0), (-1, 0), 0.4, RULE),
                                      ("LEFTPADDING", (0, 0), (-1, -1), 1.4 * mm), ("TOPPADDING", (0, 0), (-1, -1), 0.7 * mm),
                                      ("BOTTOMPADDING", (0, 0), (-1, -1), 0.9 * mm)]))
            parts.append(lots)
        parts.append(Spacer(1, 1.2 * mm))
        story.append(KeepTogether(parts) if len(line["reels"]) <= 18 else parts[0])
        if len(line["reels"]) > 18:
            story.extend(parts[1:])

    totals = Table([["", _p(f"Total · {document['reel_total']} reels" if document["reel_total"] else "Total", styles["cell_bold"]),
                     "", "", _p(document["total_received"], styles["cell_bold_right"]), "", _p(document["total_amount"], styles["cell_bold_right"])]],
                   colWidths=[8 * mm, 56 * mm, 24 * mm, 24 * mm, 24 * mm, 20 * mm, 26 * mm])
    totals.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.8, BLACK), ("BACKGROUND", (0, 0), (-1, -1), PALE),
                                ("ALIGN", (4, 0), (-1, 0), "RIGHT"),
                                ("LEFTPADDING", (0, 0), (-1, -1), 1.6 * mm), ("RIGHTPADDING", (0, 0), (-1, -1), 1.6 * mm)]))
    story.extend([totals, Spacer(1, 6 * mm)])

    qr_size = 24 * mm
    signs = Table([[_p("Received by (Store)", styles["sign"]), _p("Checked by (QC)", styles["sign"]), _p("Accounts", styles["sign"]), _qr(document["qr_value"], qr_size)]],
                  colWidths=[50 * mm, 50 * mm, 50 * mm, 32 * mm], rowHeights=[30 * mm])
    signs.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.8, BLACK), ("INNERGRID", (0, 0), (-1, -1), 0.4, RULE),
                               ("VALIGN", (0, 0), (2, 0), "TOP"), ("VALIGN", (3, 0), (3, 0), "MIDDLE"), ("ALIGN", (3, 0), (3, 0), "CENTER"),
                               ("TOPPADDING", (0, 0), (-1, -1), 1.6 * mm), ("LEFTPADDING", (0, 0), (-1, -1), 2 * mm)]))
    story.append(KeepTogether([signs]))
    return story


def render_grn_pdf(documents: list[dict[str, Any]], *, letterhead: dict[str, Any], labels: Optional[list[list[dict[str, Any]]]] = None,
                   label_heading: str = "", title: str = "Goods receipt note") -> bytes:
    """One PDF: each GRN from a new page; with ``labels`` (one list per GRN), that GRN's reel labels follow it on
    A4 sheets of 8 in the plant's label layout."""
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=12 * mm, bottomMargin=17 * mm,
                            title=title, author=str(letterhead.get("name") or "Hari Om ERP"))
    styles = _styles()
    story: list[Any] = []
    for index, document in enumerate(documents):
        if index:
            story.append(PageBreak())
        story.extend(_grn_story(document, letterhead, styles))
        own_labels = (labels or [])[index] if labels and index < len(labels) else []
        for start in range(0, len(own_labels), 8):
            story.append(PageBreak())
            story.append(_LabelSheet(own_labels[start:start + 8], label_heading))
    doc.build(story, canvasmaker=_NumberedCanvas)
    return buffer.getvalue()


def documents_text(documents: Iterable[dict[str, Any]]) -> str:
    """Plain text of the GRN documents (tests and the e2e check read the reel numbers without a PDF parser)."""
    out: list[str] = []
    for document in documents:
        out.append(document["grn_no"])
        for line in document["lines"]:
            out.append(line["material"])
            out.extend(reel["ait"] for reel in line["reels"])
    return "\n".join(out)
