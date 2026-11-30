"""GRN print (30 Nov 2026, plan section 4) and the vendor material facts (section 3): rules without a database."""
import uuid
from datetime import date, datetime
from types import SimpleNamespace

from src.routers.vendor_material_facts import last_facts, line_rate
from src.services.grn_print import documents_text, grn_document, render_grn_pdf, stamp_text
from src.services.labels import reel_label_facts


def _facts(**overrides):
    facts = {
        "grn_no": "P/26/020", "received_date": date(2026, 11, 29), "received_time": "17:05",
        "gate_entry_no": "GE-2611-031", "vehicle_no": "GJ 01 AB 1234",
        "vendor_name": "AKSHAT PAPERS LTD.", "vendor_gstin": "24AABCA9747L1ZC",
        "challan_no": "2334", "invoice_no": "1234", "invoice_date": date(2026, 11, 29),
        "po_no": "RP-PM/29", "open_po_no": "OP-PM/26/04", "received_by": "Store Unit2", "commercial_status": "REVIEW_REQUIRED",
        "lines": [{
            "item_code": "KRAFT-301-400PB", "item_name": "Kraft 301", "uom": "KG", "gsm": "301", "ordered": 2000, "invoice_qty": 2040,
            "received": 2031, "rate": 49.0,
            "reels": [{"ait": "AIT 06401", "roll": "104561", "gsm": "301", "width_mm": 1100, "weight_kg": 681, "qc": "QC_HOLD", "location": "RM store"},
                      {"ait": "AIT 06402", "roll": "104562", "gsm": "301", "width_mm": 1100, "weight_kg": 672, "qc": "QC_HOLD", "location": "RM store"},
                      {"ait": "AIT 06403", "roll": "104563", "gsm": "301", "width_mm": 1100, "weight_kg": 678, "qc": "UNRESTRICTED", "location": "RM store"}],
        }],
        "qr_value": "HARIOM|GRN|p|x|P/26/020", "printed_text": "Printed 29-11-2026 18:10 by Store Unit2",
    }
    facts.update(overrides)
    return facts


def test_grn_document_reads_as_the_sample():
    document = grn_document(_facts())
    assert (document["grn_no"], document["date_text"], document["gate_entry"], document["vehicle"]) == ("P/26/020", "29-11-2026 17:05", "GE-2611-031", "GJ 01 AB 1234")
    assert document["vendor"] == "AKSHAT PAPERS LTD. · GSTIN 24AABCA9747L1ZC"
    assert document["invoice"] == "1234 · 29-11-2026" and document["challan"] == "2334"
    assert document["against"] == "RP-PM/29 (open PO OP-PM/26/04)"
    assert document["received_by"] == "Store Unit2 · Commercial review required"
    line = document["lines"][0]
    assert (line["material"], line["ordered"], line["invoice_qty"], line["received"], line["rate"], line["amount"]) == (
        "KRAFT-301-400PB · 301 GSM", "2,000 kg", "2,040 kg", "2,031 kg", "49.00", "99,519.00")
    assert [reel["qc"] for reel in line["reels"]] == ["Pending", "Pending", "Passed"]
    assert line["reels"][0]["width"] == "1,100 mm" and line["reel_count"] == 3 and line["reel_kg"] == "2,031"
    assert document["total_amount"] == "99,519.00" and document["reel_total"] == 3


def test_a_manual_grn_without_rate_or_invoice_prints_dashes_never_zero():
    document = grn_document(_facts(po_no=None, open_po_no=None, invoice_no=None, invoice_date=None, invoice_pending=True,
                                   commercial_status="MANUAL_REVIEW", manual_reason="Urgent local purchase",
                                   lines=[{"item_code": "ADH-TL4", "item_name": "TL4 adhesive", "uom": "KG", "received": 500, "rate": None,
                                           "ordered": None, "invoice_qty": None, "reels": [], "lots": [{"lot": "A/26/001-1", "qty": 500, "qc": "UNRESTRICTED"}]}]))
    assert document["against"] == "Manual GRN · no PO" and document["invoice"] == "Invoice to follow"
    line = document["lines"][0]
    assert (line["ordered"], line["invoice_qty"], line["rate"], line["amount"]) == ("–", "–", "–", "–")
    assert document["total_amount"] == "–" and line["lots"][0]["qty"] == "500 kg"


def test_pdf_has_every_reel_and_one_grn_per_page(monkeypatch):
    from reportlab import rl_config

    monkeypatch.setattr(rl_config, "pageCompression", 0)  # page text readable in the bytes
    head = {"name": "Amigo Industries Unit-02", "tagline": "MFG. PAPER TUBES & CORES", "address": "Bhiwandi", "gstin": "27AAAAA0000A1Z5"}
    second = grn_document(_facts(grn_no="P/26/021", lines=[{**_facts()["lines"][0], "reels": [{"ait": "AIT 06410", "weight_kg": 600}]}]))
    pdf = render_grn_pdf([grn_document(_facts()), second], letterhead=head)
    assert pdf.startswith(b"%PDF")
    for words in (b"GOODS RECEIPT NOTE", b"AIT 06401", b"AIT 06402", b"AIT 06403", b"AIT 06410", b"P/26/021",
                  b"Received by", b"Checked by", b"Accounts", b"Printed 29-11-2026 18:10 by Store Unit2", b"AMIGO INDUSTRIES UNIT-02"):
        assert words in pdf, words
    assert pdf.count(b"/Type /Page\n") + pdf.count(b"/Type /Page ") >= 2 or pdf.count(b"/Type /Page") >= 3
    assert b"Page 1 of 1" in pdf
    assert "AIT 06403" in documents_text([grn_document(_facts())])


def test_grn_with_labels_adds_the_plant_label_after_the_grn(monkeypatch):
    from reportlab import rl_config

    monkeypatch.setattr(rl_config, "pageCompression", 0)
    reel = SimpleNamespace(id=uuid.uuid4(), reel_code="AIT 06401", parent_reel_id=None, supplier_id=None, supplier_name="Akshat",
                           supplier_name_snapshot="Akshat", inward_weight_kg=681.0, net_weight_kg=681.0, inward_date=date(2026, 11, 29),
                           source_reel_no="104561", physical_form="REEL", gsm=None,
                           inward_metadata={"amigo_no": "AIT 06401", "mill_name": "AKSHAT", "invoice_no": "1234"})
    item = SimpleNamespace(item_code="KRAFT-301-400PB", name="Kraft 301", qc_nominals={"gsm": 301})
    label = {"entity_type": "REEL", "qr_value": "HARIOM|REEL|p|x|AIT 06401", "metadata": {}, **reel_label_facts(None, reel, item)}
    pdf = render_grn_pdf([grn_document(_facts())], letterhead={"name": "Amigo"}, labels=[[label]], label_heading="AMIGO INDUSTRIES")
    for words in (b"PLYBOND", b"VARIETY", b"KRAFT-301-400PB", b"104561", b"AMIGO INDUSTRIES", b"Page 2 of 2"):
        assert words in pdf, words


def test_last_rate_is_the_newest_received_line_with_a_rate():
    item = SimpleNamespace(id=uuid.uuid4(), item_code="KRAFT-230-100BF", name="Kraft 230", type="RAW_PAPER", uom="KG")
    newer = SimpleNamespace(item_id=item.id, invoice_rate=None, po_rate=None, unit_cost=0)  # ₹0: no rate
    older = SimpleNamespace(item_id=item.id, invoice_rate=46.5, po_rate=48, unit_cost=48)
    rows = [(newer, SimpleNamespace(id=uuid.uuid4(), received_date=date(2026, 11, 20), grn_no="P/26/015"), item),
            (older, SimpleNamespace(id=uuid.uuid4(), received_date=date(2026, 11, 12), grn_no="P/26/011"), item)]
    facts = last_facts(rows)[str(item.id)]
    assert (facts["last_received_date"], facts["last_received_grn_no"]) == ("2026-11-20", "P/26/015")
    assert (facts["last_rate"], facts["last_rate_date"], facts["last_rate_grn_no"], facts["uom"]) == (46.5, "2026-11-12", "P/26/011", "KG")
    assert line_rate(SimpleNamespace(invoice_rate=None, po_rate=62, unit_cost=60)) == 62.0
    assert line_rate(SimpleNamespace(invoice_rate=0, po_rate=None, unit_cost=None)) is None


def test_print_stamp_is_india_time():
    assert stamp_text(datetime(2026, 11, 29, 12, 40)) == "29-11-2026 18:10"
