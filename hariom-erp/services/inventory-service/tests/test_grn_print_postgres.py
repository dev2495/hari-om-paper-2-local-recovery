"""GRN print and vendor material facts on live PostgreSQL (30 Nov 2026, plan sections 3 and 4).

A received GRN prints as a PDF with its reels and the print is logged; ticked GRNs print in one PDF; GRN + reel
labels follows the label reprint rule; the last rate and the purchase history of a vendor come from the records.
"""
import os
import uuid
from datetime import date
from unittest.mock import patch

import pytest
from fastapi import HTTPException

if "procurement_test" not in os.environ.get("DATABASE_URL", ""):
    pytest.skip("Requires isolated procurement_test PostgreSQL database", allow_module_level=True)

from src.database import Base, SessionLocal, engine  # noqa: E402
from src.main import ensure_runtime_schema  # noqa: E402
from src.models import ItemMaster, LabelPrintJob, PurchaseOrderRevision  # noqa: E402
from src.models_grn_print import GrnPrintLog  # noqa: E402
from src.routers import grn_print  # noqa: E402
from src.routers.procurement import GovernedReceiptCreate, post_governed_receipt  # noqa: E402
from src.routers.purchase import PurchaseOrderCreate, RevisionActionPayload, approve_purchase_order, create_purchase_order, submit_purchase_order  # noqa: E402
from src.routers.vendor_material_facts import vendor_material_facts, vendor_material_history  # noqa: E402

MAKER = {"sub": "store.maker@example.com", "roles": ["Store"], "token": "", "name": "Store Maker"}
OWNER = {"sub": "plant.owner@example.com", "roles": ["Owner"], "token": ""}
QC = {"sub": "qc@example.com", "roles": ["QC"], "token": ""}


def setup_module() -> None:
    Base.metadata.create_all(engine)
    ensure_runtime_schema()


def _receipt(db, plant, supplier, rate=46.5, rolls=("104561", "104562")):
    item = ItemMaster(item_code=f"KRAFT-230-{uuid.uuid4().hex[:4]}", name="Kraft 230 GSM", type="RAW_PAPER", tracking_mode="REEL", uom="KG",
                      plant_id=plant, active="true", qc_nominals={"gsm": 230, "ply_bond": 400})
    db.add(item)
    db.commit()
    with patch("src.routers.purchase.emit_audit_event"):
        created = create_purchase_order(PurchaseOrderCreate(
            request_id=uuid.uuid4(), category="RM_PM", supplier_id=supplier, supplier_name="Akshat Papers Ltd.",
            expected_date=date(2026, 11, 12), lines=[{"item_id": item.id, "qty_ordered": 5000, "unit_cost": 48, "uom": "KG"}],
        ), db, plant, MAKER)
        revision = db.query(PurchaseOrderRevision).filter_by(purchase_order_id=created["id"]).one()
        submitted = submit_purchase_order(created["id"], RevisionActionPayload(expected_version=created["version"], content_hash=revision.content_hash, reason="Ready"), db, plant, MAKER)
        po = approve_purchase_order(created["id"], RevisionActionPayload(expected_version=submitted["version"], content_hash=revision.content_hash, reason="Approved"), db, plant, OWNER)
    receipt = post_governed_receipt(GovernedReceiptCreate(
        request_id=uuid.uuid4(), purchase_order_id=po["id"], received_date=date(2026, 11, 12), supplier_challan_no=f"CH-{uuid.uuid4().hex[:6]}",
        invoice_no="1234", invoice_date=date(2026, 11, 12), mill_name="akshat",
        lines=[{"po_line_id": uuid.UUID(po["lines"][0]["id"]), "invoice_rate": rate,
                "lots": [{"source_reel_no": roll, "net_weight_kg": 680, "width_mm": 1100, "physical_form": "REEL"} for roll in rolls]}],
    ), db, plant, MAKER)
    return item, receipt


def _no_master(monkeypatch):
    monkeypatch.setattr("src.routers.purchase._plant_master", lambda token, plant: {"name": "Amigo Industries Unit-02", "label_heading": "AMIGO"})


def test_grn_pdf_has_its_reels_and_every_print_is_logged(monkeypatch):
    _no_master(monkeypatch)
    from reportlab import rl_config

    monkeypatch.setattr(rl_config, "pageCompression", 0)
    db = SessionLocal()
    plant, supplier = str(uuid.uuid4()), uuid.uuid4()
    try:
        _item, receipt = _receipt(db, plant, supplier)
        _item2, second = _receipt(db, plant, supplier, rolls=("104570",))
        serials = [lot["at_no"] for lot in receipt["created_lots"]]
        response = grn_print.grn_pdf(uuid.UUID(receipt["id"]), mode="GRN", reprint_reason_code=None, reprint_reason_note=None, db=db, plant_id=plant, current_user=MAKER)
        assert response.media_type == "application/pdf"
        logged = db.query(GrnPrintLog).filter_by(receipt_id=uuid.UUID(receipt["id"])).all()
        assert len(logged) == 1 and logged[0].mode == "GRN" and logged[0].printed_by == MAKER["sub"]
        # The PDF bytes (built the same way) carry the GRN and every reel.
        facts, reels = grn_print.receipt_facts(db, db.get(grn_print.PurchaseReceipt, uuid.UUID(receipt["id"])), names={}, token="")
        assert sorted(reel["ait"] for line in facts["lines"] for reel in line["reels"]) == sorted(serials)
        assert facts["lines"][0]["rate"] == 46.5 and facts["lines"][0]["ordered"] == 5000 and facts["lines"][0]["gsm"] == "230"
        assert all(reel["gsm"] == "230" for reel in facts["lines"][0]["reels"])
        body, logs = grn_print._print(db, [db.get(grn_print.PurchaseReceipt, uuid.UUID(receipt["id"])), db.get(grn_print.PurchaseReceipt, uuid.UUID(second["id"]))],
                                      mode="GRN", plant_id=plant, current_user=MAKER, reprint_reason_code=None, reprint_reason_note=None)
        assert body.startswith(b"%PDF") and all(serial.encode() in body for serial in serials) and second["created_lots"][0]["at_no"].encode() in body
        assert len({log.print_ref for log in logs}) == 1 and all(log.grn_count == 2 for log in logs)
        history = grn_print.grn_print_history(uuid.UUID(receipt["id"]), db=db, plant_id=plant, current_user=MAKER)
        assert history["count"] == 2 and history["items"][0]["with_other_grns"] == 1
    finally:
        db.close()


def test_grn_with_labels_follows_the_label_rule(monkeypatch):
    _no_master(monkeypatch)
    db = SessionLocal()
    plant, supplier = str(uuid.uuid4()), uuid.uuid4()
    try:
        _item, receipt = _receipt(db, plant, supplier)
        with pytest.raises(HTTPException) as refused:
            grn_print.grn_pdf(uuid.UUID(receipt["id"]), mode="GRN_LABELS", reprint_reason_code=None, reprint_reason_note=None, db=db, plant_id=plant, current_user=QC)
        assert refused.value.status_code == 403
        grn_print.grn_pdf(uuid.UUID(receipt["id"]), mode="GRN_LABELS", reprint_reason_code=None, reprint_reason_note=None, db=db, plant_id=plant, current_user=MAKER)
        job = db.query(LabelPrintJob).filter_by(plant_id=plant).one()
        assert sorted(job.lot_ids) == sorted(lot["id"] for lot in receipt["created_lots"]) and job.reprint_reason_code is None
        # Printed before: a second GRN + labels needs the reprint reason, like any label reprint.
        with pytest.raises(HTTPException) as needs_reason:
            grn_print.grn_pdf(uuid.UUID(receipt["id"]), mode="GRN_LABELS", reprint_reason_code=None, reprint_reason_note=None, db=db, plant_id=plant, current_user=MAKER)
        assert needs_reason.value.status_code == 422
        db.rollback()
        grn_print.grn_pdf(uuid.UUID(receipt["id"]), mode="GRN_LABELS", reprint_reason_code="LR-LABEL-TORN", reprint_reason_note=None, db=db, plant_id=plant, current_user=MAKER)
        assert db.query(LabelPrintJob).filter_by(plant_id=plant).count() == 2
    finally:
        db.close()


def test_last_rate_and_history_of_a_vendor():
    db = SessionLocal()
    plant, supplier = str(uuid.uuid4()), uuid.uuid4()
    try:
        item, receipt = _receipt(db, plant, supplier, rate=46.5)
        facts = vendor_material_facts(supplier_id=supplier, item_id=None, db=db, plant_id=plant, current_user=MAKER)
        row = facts["items"][0]
        assert (row["item_code"], row["last_rate"], row["last_rate_grn_no"], row["last_received_date"]) == (item.item_code, 46.5, receipt["grn_no"], "2026-11-12")
        assert vendor_material_facts(supplier_id=uuid.uuid4(), item_id=None, db=db, plant_id=plant, current_user=MAKER)["count"] == 0
        history = vendor_material_history(db=db, plant_id=plant, current_user=OWNER)
        pair = next(row for row in history["rows"] if row["supplier_id"] == str(supplier))
        assert pair["item_code"] == item.item_code and set(pair["sources"]) == {"PO", "GRN"}
    finally:
        db.close()
