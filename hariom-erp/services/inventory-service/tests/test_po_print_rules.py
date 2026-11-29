"""The client's PO format (R2, sample PO U-III/17): 2-row descriptions, en-IN figures, "–" on an open PO."""
import re
import uuid
from datetime import date
from decimal import Decimal
from types import SimpleNamespace as NS
from unittest.mock import patch

from reportlab.platypus import SimpleDocTemplate

from src.services.po_print import DEFAULT_TERMS, description_rows, en_in, open_order_document, terms_from_metadata
from src.services.procurement_documents import render_open_order_pdf


def test_two_description_rows_as_on_the_sample():
    rows = description_rows("351", {"width_mm": 102, "gsm": 350, "plybond": "400+", "bulk": 1.55, "diameter_in": 42,
                                    "slitted_width_mm": 102, "cobb": "170"})
    assert rows == ("102 MM · 351 · 350 GSM · 400+ PB · 1.55 BULK", '42" DIA · SLITTED 102.0 mm · 170 COBB')
    assert description_rows("ADH-1", {}, description="PVA adhesive") == ("ADH-1 · PVA adhesive", "")
    assert description_rows("351", {"bf": 18, "gsm": 300})[0] == "351 · 300 GSM · 18 BF"


def test_indian_figures():
    assert en_in(424200, 2) == "4,24,200.00" and en_in(150000) == "1,50,000" and en_in(12000.5, 3, keep_places=False) == "12,000.5"
    assert en_in(None) == "–"


def test_old_po_terms_print_as_a_numbered_list_and_new_ones_as_saved():
    assert terms_from_metadata({"freight_terms": "Included", "tax_terms": "GST extra"}) == ["Freight: Included", "GST: GST extra"]
    assert terms_from_metadata({"terms": ["One.", " ", "Two."]}) == ["One.", "Two."]
    assert len(DEFAULT_TERMS) == 7


def _open_order():
    item = NS(item_code="351", name="Kraft 350 GSM 400+ PB", type="RAW_PAPER", material_group="Kraft board")
    lines = [NS(line_no=1, item=item, item_code_snapshot="351", item_name_snapshot=item.name, spec_json={"gsm": 350, "plybond": 400, "bulk": 1.55},
                width_mm=Decimal("102"), diameter_in=Decimal("42"), cobb="170", rate=Decimal("35.35"), qty_kg=Decimal("12000")),
             NS(line_no=2, item=item, item_code_snapshot="351", item_name_snapshot=item.name, spec_json={}, width_mm=None, diameter_in=None,
                cobb=None, rate=None, qty_kg=None)]
    return NS(open_po_no="U-III/17", po_date=date(2026, 12, 1), valid_till=None, supplier_name_snapshot="Urvashi Paper & Pulp Mills Pvt Ltd",
              vendor_snapshot={"supplier_address": "Ankleshwar"}, contact_person="Mr. Sundeepji", lines=lines, total_qty_kg=Decimal("150000"),
              terms=list(DEFAULT_TERMS), special_instruction="Reels to be wrapped", revision_no=1, created_by="owner@x.in", approved_by=None,
              approved_at=None, id=uuid.uuid4())


def test_open_po_document_prints_dash_for_blank_rate_and_qty():
    doc = open_order_document(_open_order(), plant={"legal_name": "Amigo Industries Unit-III", "gstin": "24 abc"})
    assert doc["title"] == "PURCHASE ORDER" and doc["kind"] == "OPEN" and doc["date_text"] == "01-Dec-26"
    first, second = doc["lines"]
    assert first["item"] == "KRAFT BOARD" and first["rate_text"] == "35.35" and first["qty_text"] == "12,000" and first["amount_text"] == "4,24,200.00"
    assert (second["rate_text"], second["qty_text"], second["amount_text"]) == ("–", "–", "–") and not second["rate_needed"]
    assert doc["total_qty_text"] == "1,50,000" and doc["total_amount_text"] == "4,24,200.00"
    assert doc["footer"] == "FOR AMIGO INDUSTRIES UNIT-III" and doc["letterhead"]["gstin"] == "24ABC"


def test_open_po_pdf_smoke():
    with patch("src.services.procurement_documents.SimpleDocTemplate", side_effect=lambda *a, **k: SimpleDocTemplate(*a, **k, pageCompression=0)):
        pdf = render_open_order_pdf(_open_order(), buyer={"legal_name": "Amigo Industries Unit-III"})
    text = b" ".join(re.findall(rb"\(([^()]*)\)\s*Tj", pdf))
    assert pdf.startswith(b"%PDF-") and b"U-III/17" in text and b"4,24,200.00" in text and b"SLITTED" not in text
    assert b"TERMS AND CONDITIONS" in text and b"7. Stick to the delivery schedule" in text and b"Signature not required" in text
