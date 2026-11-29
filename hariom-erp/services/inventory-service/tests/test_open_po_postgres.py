"""Open PO → dated POs (R2, 29 Nov 2026), on live PostgreSQL.

Numbering, over-release (warn, Owner +10% with a reason, 409 beyond), called off / received / balance maths
including a dated PO short close giving its balance back, the zero-rate approval rule for every PO, dated PO
receipts working like any PO, and "pull next delivery into this PO".
"""
import os
import uuid
from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from fastapi import HTTPException

if "procurement_test" not in os.environ.get("DATABASE_URL", ""):
    pytest.skip("Requires isolated procurement_test PostgreSQL database", allow_module_level=True)

from src.main import ensure_runtime_schema
from src.database import Base, SessionLocal, engine
from src.models import ItemMaster, PurchaseLineSchedule, PurchaseOrder, PurchaseOrderLine, PurchaseOrderRevision
from src.routers import purchase_open as api
from src.routers.procurement import GovernedReceiptCreate, post_governed_receipt
from src.routers.purchase import (
    PurchaseOrderCreate, PurchaseRevisionCreate, RevisionActionPayload, ShortClosePayload, approve_purchase_order,
    create_purchase_order, create_purchase_order_revision, get_purchase_order, short_close_purchase_order, submit_purchase_order,
)
from src.services.books import ist_today

PLANT = str(uuid.uuid4())
OWNER = {"sub": "owner.r2@example.com", "roles": ["Owner"], "actual_roles": ["Owner"], "token": ""}
PLANNER = {"sub": "planner.r2@example.com", "roles": ["Planner"], "actual_roles": ["Planner"], "token": ""}
STORE = {"sub": "store.r2@example.com", "roles": ["Store"], "actual_roles": ["Store"], "token": ""}
PLANT_HEAD = {"sub": "pm.r2@example.com", "roles": ["PlantManager"], "actual_roles": ["PlantManager"], "token": ""}
VENDOR = uuid.uuid4()


def setup_module() -> None:
    Base.metadata.create_all(engine)
    ensure_runtime_schema()


def fake_vendor(token, plant_id, supplier_id):
    """Stand-in for the vendor master read (inventory checks the vendor itself since the 29 Nov review)."""
    if str(supplier_id) != str(VENDOR):
        raise HTTPException(422, "Pick a vendor from this plant's vendor list. This vendor is not in it (unknown, switched off or another plant's).")
    return "Urvashi Paper & Pulp", {"supplier_address": "Ankleshwar", "supplier_gst_no": "24AAACU1234F1Z5"}, "Mr. Sundeepji"


@contextmanager
def session():
    with SessionLocal() as db, patch("src.routers.purchase.emit_audit_event"), patch("src.routers.purchase_open.emit_audit_event"), \
            patch("src.services.vendor_master.checked_vendor", side_effect=fake_vendor):
        yield db


def _item(db, code_prefix="ADH", name="Adhesive R2", nominals=None):
    item = ItemMaster(item_code=f"{code_prefix}-{uuid.uuid4().hex[:6]}", name=name, type="ADHESIVE", tracking_mode="BULK", uom="KG",
                      plant_id=PLANT, active="true", qc_nominals=nominals,
                      quality_profile={"status": "approved", "revision": 1, "parameters": [{"code": "viscosity", "min": 1, "max": 9}]})
    db.add(item)
    db.commit()
    return item


def _open_po(db, maker=OWNER, *, total=1000, lines=None):
    first, second = _item(db, nominals={"gsm": 350, "bf": 18, "ply_bond": 400, "bulk": 1.55}), _item(db)
    payload = api.OpenOrderCreate(
        request_id=uuid.uuid4(), supplier_id=VENDOR, supplier_name="Urvashi Paper & Pulp", contact_person="Mr. Sundeepji",
        vendor_snapshot={"supplier_address": "Ankleshwar", "supplier_gst_no": "24AAACU1234F1Z5"}, total_qty_kg=total,
        lines=lines or [{"item_id": first.id, "rate": "35.35", "qty_kg": 600, "width_mm": 102, "diameter_in": 42, "cobb": "170"},
                        {"item_id": second.id, "rate": None, "qty_kg": None}])
    return api.create_open_order(payload, db, PLANT, maker)


def _book(db, open_po, qty_by_line, user=OWNER, *, days=3, reason=None, **extra):
    return api.create_dated_order(open_po["id"], api.DatedOrderIn(
        request_id=uuid.uuid4(), delivery_date=ist_today() + timedelta(days=days),
        lines=[{"open_order_line_id": line_id, "qty_kg": qty, **extra.get("line", {})} for line_id, qty in qty_by_line.items()],
        **({"over_release_reason_code": reason} if reason else {}),
        **{key: value for key, value in extra.items() if key != "line"}), db, PLANT, user)


def _refused(call, status):
    with pytest.raises(HTTPException) as caught:
        call()
    assert caught.value.status_code == status, caught.value.detail
    return caught.value.detail


def test_owner_open_po_is_active_and_numbers_continue_per_plant():
    with session() as db:
        first = _open_po(db)
        assert first["status"] == "ACTIVE" and first["approval_state"] == "APPROVED"
        assert first["open_po_no"].startswith("OPO/")
        second = _open_po(db)
        n1, n2 = (int(row["open_po_no"].split("/")[1]) for row in (first, second))
        assert n2 == n1 + 1
        line = first["lines"][0]
        assert line["spec"] == {"gsm": 350, "bf": 18, "plybond": 400, "bulk": 1.55}
        assert line["description_rows"][0].startswith("102 MM · ") and "350 GSM · 18 BF · 400 PB · 1.55 BULK" in line["description_rows"][0]
        assert line["description_rows"][1] == '42" DIA · 170 COBB'
        one = _book(db, first, {line["id"]: 100})["purchase_order"]
        two = _book(db, first, {line["id"]: 100})["purchase_order"]
        assert one["po_no"] == f"{first['open_po_no']}/01" and two["po_no"] == f"{first['open_po_no']}/02"
        assert one["open_order_no"] == first["open_po_no"] and one["status"] == "APPROVED"
        # The plant's own prefix (System › Plants) is used for the next open PO; normal POs keep RP-PM.
        api.update_purchase_settings(api.PurchaseSettingsIn(expected_version=0, open_po_prefix="u-ii", terms=["Freight excluded."]), db, PLANT, OWNER)
        third = _open_po(db)
        assert third["open_po_no"].startswith("U-II/") and third["terms"] == ["Freight excluded."]
        assert int(third["open_po_no"].split("/")[1]) == n2 + 1
        _refused(lambda: api.update_purchase_settings(api.PurchaseSettingsIn(expected_version=1, open_po_prefix="RP-PM"), db, PLANT, OWNER), 422)


def test_manual_po_numbers_are_still_refused_for_normal_pos():
    with pytest.raises(ValueError):
        PurchaseOrderCreate(po_no="OPO/17/03", request_id=uuid.uuid4(), supplier_id=VENDOR, supplier_name="X",
                            lines=[{"item_id": uuid.uuid4(), "qty_ordered": 1, "unit_cost": 1}])


def test_desk_open_po_waits_for_the_owner_and_desk_bookings_are_submitted():
    with session() as db:
        draft = _open_po(db, PLANNER)
        assert draft["status"] == "DRAFT" and draft["approval_state"] == "PENDING" and draft["status_label"] == "Waiting for the Owner"
        _refused(lambda: _book(db, draft, {draft["lines"][0]["id"]: 10}, PLANNER), 409)
        _refused(lambda: api.approve_open_order(draft["id"], api.VersionPayload(expected_version=draft["version"]), db, PLANT, PLANNER), 403)
        active = api.approve_open_order(draft["id"], api.VersionPayload(expected_version=draft["version"]), db, PLANT, OWNER)
        assert active["status"] == "ACTIVE"
        booked = _book(db, active, {active["lines"][0]["id"]: 50}, PLANNER)
        assert booked["purchase_order"]["status"] == "SUBMITTED" and not booked["approved"]
        # The desk may not change the rate that comes from the open PO.
        _refused(lambda: _book(db, active, {active["lines"][0]["id"]: 10}, PLANNER, line={"rate": 30}), 403)


def test_over_release_warns_owner_may_go_ten_percent_with_reason_beyond_is_409():
    with session() as db:
        open_po = _open_po(db, total=1000)
        line = open_po["lines"][0]  # 600 kg line
        check = api.open_order_release_check(open_po["id"], api.ReleaseCheckIn(lines=[{"open_order_line_id": line["id"], "qty_kg": 640}]), db, PLANT, OWNER)
        assert not check["ok"] and check["needs_owner_reason"] and not check["blocked"] and check["warnings"]
        assert check["lines"][0]["over_kg"] == 40 and check["lines"][0]["allowed_extra_kg"] == 60
        # Planner over the line: refused, only the Owner may.
        assert "Only the Owner" in _refused(lambda: _book(db, open_po, {line["id"]: 640}, PLANNER), 409)
        # Owner without a reason: asked for one; with a reason: booked and recorded.
        _refused(lambda: _book(db, open_po, {line["id"]: 640}), 422)
        booked = _book(db, open_po, {line["id"]: 640}, reason="OA-EXTRA-NEED")
        assert booked["approved"] and booked["release"]["needs_owner_reason"]
        detail = api.get_open_order(open_po["id"], db, PLANT, OWNER)
        assert detail["lines"][0]["over_kg"] == 40 and detail["lines"][0]["balance_kg"] == -40
        assert any(event["event_type"] == "CALL_OFF_OVER" and event["reason_code"] == "OA-EXTRA-NEED" for event in detail["events"])
        # Past +10% of the line (600 + 60): amend the open PO first.
        assert "Amend the open PO first" in _refused(lambda: _book(db, open_po, {line["id"]: 30}, reason="OA-EXTRA-NEED"), 409)
        # The header total counts too: 1,000 kg + 10% = 1,100 kg across lines.
        other = open_po["lines"][1]  # no line qty
        assert _book(db, open_po, {other["id"]: 360})["purchase_order"]["po_no"]  # no agreed rate: a draft
        assert "Amend the open PO first" in _refused(lambda: _book(db, open_po, {other["id"]: 101}, reason="OA-EXTRA-NEED"), 409)


def test_called_off_received_balance_and_short_close_returns_the_balance():
    with session() as db:
        open_po = _open_po(db, total=1000)
        line = open_po["lines"][0]
        po = _book(db, open_po, {line["id"]: 400}, days=0)["purchase_order"]
        draft = _book(db, open_po, {line["id"]: 100}, PLANNER)["purchase_order"]
        detail = api.get_open_order(open_po["id"], db, PLANT, OWNER)
        row = detail["lines"][0]
        assert (row["called_off_kg"], row["pending_kg"], row["balance_kg"]) == (500, 100, 100)
        assert detail["called_off_kg"] == 500 and detail["balance_kg"] == 500
        # Receive 250 kg on the approved dated PO, exactly like any PO.
        grn = post_governed_receipt(GovernedReceiptCreate(
            request_id=uuid.uuid4(), purchase_order_id=po["id"], received_date=ist_today(), supplier_challan_no=f"CH-{uuid.uuid4().hex[:6]}",
            invoice_no=f"INV-{uuid.uuid4().hex[:6]}", invoice_date=ist_today(),
            lines=[{"po_line_id": uuid.UUID(po["lines"][0]["id"]), "invoice_rate": 35.35, "quantity": 250}]), db, PLANT, STORE)
        assert grn["grn_no"]
        partial = get_purchase_order(po["id"], db, PLANT, OWNER)
        assert partial["status"] == "PARTIALLY_RECEIVED" and partial["lines"][0]["qty_received"] == 250
        detail = api.get_open_order(open_po["id"], db, PLANT, OWNER)
        assert detail["received_kg"] == 250 and detail["lines"][0]["received_kg"] == 250
        # Short close the rest of the dated PO: its 150 kg go back to the open PO balance.
        closed = short_close_purchase_order(po["id"], ShortClosePayload(expected_version=partial["version"], reason_code="PC-NOT-NEEDED"), db, PLANT, PLANT_HEAD)
        assert closed["status"] == "SHORT_CLOSED"
        detail = api.get_open_order(open_po["id"], db, PLANT, OWNER)
        assert detail["lines"][0]["called_off_kg"] == 350 and detail["lines"][0]["balance_kg"] == 250 and detail["balance_kg"] == 650
        # Cancelling the waiting dated PO takes it out of called off; the open PO cannot be cancelled once something is called off.
        _refused(lambda: api.cancel_open_order(open_po["id"], api.VersionPayload(expected_version=detail["version"], reason_code="PC-NOT-NEEDED"), db, PLANT, OWNER), 409)
        # Short close of the open PO stops new call-offs and leaves dated POs alone.
        shut = api.short_close_open_order(open_po["id"], api.VersionPayload(expected_version=detail["version"], reason_code="PC-NOT-NEEDED"), db, PLANT, OWNER)
        assert shut["status"] == "CLOSED"
        assert get_purchase_order(draft["id"], db, PLANT, OWNER)["status"] == "SUBMITTED"
        _refused(lambda: _book(db, shut, {line["id"]: 10}), 409)


def test_cancel_with_nothing_called_off_and_rate_amendment_counts_for_later_bookings():
    with session() as db:
        open_po = _open_po(db)
        cancelled = api.cancel_open_order(open_po["id"], api.VersionPayload(expected_version=open_po["version"], reason_code="PC-DUPLICATE"), db, PLANT, OWNER)
        assert cancelled["status"] == "CANCELLED"
        open_po = _open_po(db)
        line = open_po["lines"][0]
        before = _book(db, open_po, {line["id"]: 100})["purchase_order"]
        current = api.get_open_order(open_po["id"], db, PLANT, OWNER)
        _refused(lambda: api.amend_open_order(open_po["id"], api.AmendPayload(expected_version=current["version"], lines=[{"line_id": line["id"], "rate": 36}]), db, PLANT, OWNER), 422)
        amended = api.amend_open_order(open_po["id"], api.AmendPayload(expected_version=current["version"], reason_code="OA-RATE-AGREED",
                                                                      lines=[{"line_id": line["id"], "rate": 36}]), db, PLANT, OWNER)
        assert amended["revision_no"] == 2 and amended["lines"][0]["rate"] == 36
        after = _book(db, amended, {line["id"]: 100})["purchase_order"]
        assert before["lines"][0]["unit_cost"] == 35.35 and after["lines"][0]["unit_cost"] == 36
        assert get_purchase_order(before["id"], db, PLANT, OWNER)["lines"][0]["unit_cost"] == 35.35


def test_no_po_of_any_source_is_approved_with_a_zero_rate():
    with session() as db:
        item = _item(db)
        created = create_purchase_order(PurchaseOrderCreate(request_id=uuid.uuid4(), supplier_id=VENDOR, supplier_name="Zero mill",
                                                            expected_date=ist_today(), lines=[{"item_id": item.id, "qty_ordered": 10, "unit_cost": 0}]), db, PLANT, STORE)
        submitted = submit_purchase_order(created["id"], RevisionActionPayload(expected_version=created["version"]), db, PLANT, STORE)
        assert "Fill the rate" in _refused(lambda: approve_purchase_order(submitted["id"], RevisionActionPayload(expected_version=submitted["version"]), db, PLANT, OWNER), 422)
        # A dated PO from a line with no agreed rate: the Owner's booking stays a draft until the rate is filled.
        open_po = _open_po(db)
        booked = _book(db, open_po, {open_po["lines"][1]["id"]: 50})
        assert not booked["approved"] and booked["purchase_order"]["status"] == "DRAFT" and "fill the rate" in booked["message"]


def test_dated_po_receipt_schedule_and_print_follow_the_normal_po_path():
    with session() as db:
        open_po = _open_po(db)
        line = open_po["lines"][0]
        po = _book(db, open_po, {line["id"]: 200}, days=2, line={"slitted_width_mm": 102})["purchase_order"]
        rows = db.query(PurchaseLineSchedule).filter(PurchaseLineSchedule.purchase_order_line_id == uuid.UUID(po["lines"][0]["id"])).all()
        assert len(rows) == 1 and rows[0].current_date == ist_today() + timedelta(days=2) and float(rows[0].scheduled_qty) == 200
        saved = db.query(PurchaseOrderLine).filter(PurchaseOrderLine.id == uuid.UUID(po["lines"][0]["id"])).one()
        assert str(saved.open_order_line_id) == line["id"]
        assert saved.metadata_json["diameter_in"] == 42 and saved.metadata_json["bf"] == 18 and saved.metadata_json["slitted_width_mm"] == 102
        order = db.query(PurchaseOrder).filter(PurchaseOrder.id == uuid.UUID(str(po["id"]))).one()
        revision = db.query(PurchaseOrderRevision).filter(PurchaseOrderRevision.purchase_order_id == order.id).one()
        from src.services.po_print import revision_document
        document = revision_document(order, revision)
        assert document["kind"] == "DATED" and document["against_open_po"] == open_po["open_po_no"] and document["delivery_text"]
        assert document["lines"][0]["rows"][1] == '42" DIA · SLITTED 102.0 mm · 170 COBB'
        assert document["terms"] and document["contact_person"] == "Mr. Sundeepji"
        # Send to the vendor and record the confirmation, as for any approved PO.
        from src.routers.purchase import SendToVendorPayload, send_purchase_order
        sent = send_purchase_order(po["id"], SendToVendorPayload(expected_version=get_purchase_order(po["id"], db, PLANT, OWNER)["version"], channel="WHATSAPP"), db, PLANT, STORE)
        assert sent["sent_channel"] == "WHATSAPP" and sent["status"] == "APPROVED"
        # Full receipt closes it as for any PO.
        post_governed_receipt(GovernedReceiptCreate(
            request_id=uuid.uuid4(), purchase_order_id=po["id"], received_date=ist_today(), supplier_challan_no=f"CH-{uuid.uuid4().hex[:6]}",
            invoice_no=f"INV-{uuid.uuid4().hex[:6]}", invoice_date=ist_today(),
            lines=[{"po_line_id": uuid.UUID(po["lines"][0]["id"]), "invoice_rate": 35.35, "quantity": 200}]), db, PLANT, STORE)
        assert get_purchase_order(po["id"], db, PLANT, OWNER)["status"] == "RECEIVED"


def test_a_dated_po_revision_cannot_go_past_the_open_po_and_desk_cannot_change_its_rate():
    with session() as db:
        open_po = _open_po(db)
        line = open_po["lines"][0]
        po = _book(db, open_po, {line["id"]: 500})["purchase_order"]
        po_line = po["lines"][0]

        def revise(user, qty, rate=35.35):
            return create_purchase_order_revision(po["id"], PurchaseRevisionCreate(
                request_id=uuid.uuid4(), expected_version=get_purchase_order(po["id"], db, PLANT, OWNER)["version"], supplier_id=VENDOR,
                supplier_name="Urvashi Paper & Pulp", reason_code="PV-QTY", expected_date=ist_today() + timedelta(days=3),
                lines=[{"item_id": po_line["item_id"], "logical_line_id": po_line["logical_line_id"], "qty_ordered": qty, "unit_cost": rate}]), db, PLANT, user)
        assert "Amend the open PO first" in _refused(lambda: revise(OWNER, 700), 409)
        _refused(lambda: revise(STORE, 500, rate=30), 403)
        assert revise(STORE, 450)["status"] == "DRAFT"


def test_pull_next_delivery_into_this_po_moves_the_open_kg_without_changing_called_off():
    with session() as db:
        open_po = _open_po(db)
        line = open_po["lines"][0]
        today_po = _book(db, open_po, {line["id"]: 200}, days=0)["purchase_order"]
        next_po = _book(db, open_po, {line["id"]: 150}, days=5)["purchase_order"]
        before = api.get_open_order(open_po["id"], db, PLANT, OWNER)["lines"][0]["called_off_kg"]
        pulled = api.pull_next_delivery(today_po["id"], api.PullNextPayload(expected_version=today_po["version"], reason_code="PV-ONE-TRUCK"), db, PLANT, STORE)
        assert pulled["moved"][0]["qty_kg"] == 150 and pulled["moved"][0]["from_po_no"] == next_po["po_no"]
        this = get_purchase_order(today_po["id"], db, PLANT, OWNER)
        other = get_purchase_order(next_po["id"], db, PLANT, OWNER)
        assert this["lines"][0]["qty_ordered"] == 350 and this["status"] == "APPROVED" and this["current_revision_no"] == 2
        assert other["lines"][0]["qty_open"] == 0 or other["lines"][0]["qty_short_closed"] == 150
        assert other["status"] == "SHORT_CLOSED" and other["current_revision_no"] == 2
        assert api.get_open_order(open_po["id"], db, PLANT, OWNER)["lines"][0]["called_off_kg"] == before
        # One GRN now takes both dates' kg with no over-receipt.
        post_governed_receipt(GovernedReceiptCreate(
            request_id=uuid.uuid4(), purchase_order_id=today_po["id"], received_date=ist_today(), supplier_challan_no=f"CH-{uuid.uuid4().hex[:6]}",
            invoice_no=f"INV-{uuid.uuid4().hex[:6]}", invoice_date=ist_today(),
            lines=[{"po_line_id": uuid.UUID(this["lines"][0]["id"]), "invoice_rate": 35.35, "quantity": 350}]), db, PLANT, STORE)
        assert get_purchase_order(today_po["id"], db, PLANT, OWNER)["status"] == "RECEIVED"
        _refused(lambda: api.pull_next_delivery(today_po["id"], api.PullNextPayload(expected_version=1, reason_code="PV-ONE-TRUCK"), db, PLANT, STORE), 409)


def test_unscheduled_dated_po_at_the_gate_and_reschedule_and_reports():
    with session() as db:
        open_po = _open_po(db)
        line = open_po["lines"][0]
        grn_user = {"sub": "grn.r2@example.com", "roles": ["GRN"], "actual_roles": ["GRN"], "token": ""}
        _refused(lambda: _book(db, open_po, {line["id"]: 20}, grn_user), 403)
        gate = _book(db, open_po, {line["id"]: 20}, grn_user, unscheduled=True)
        assert gate["purchase_order"]["unscheduled"] and gate["purchase_order"]["delivery_date"] == ist_today().isoformat()
        assert gate["purchase_order"]["status"] == "SUBMITTED"
        booked = _book(db, open_po, {line["id"]: 100}, days=2)["purchase_order"]
        moved = api.reschedule_dated_order(booked["id"], api.ReschedulePayload(expected_version=booked["version"], delivery_date=ist_today() + timedelta(days=6),
                                                                             reason_code="SCH-SUPPLIER-DELAY"), db, PLANT, PLANNER)
        assert moved["expected_date"] == ist_today() + timedelta(days=6) and moved["delivery_date"] == (ist_today() + timedelta(days=6)).isoformat()
        assert moved["current_revision_no"] == 2
        supply = api.open_order_planner_supply(ist_today() - timedelta(days=3), ist_today() + timedelta(days=30), db, PLANT, OWNER)
        chips = [row for row in supply["deliveries"] if row["po_id"] == str(booked["id"])]
        assert chips and chips[0]["date"] == (ist_today() + timedelta(days=6)).isoformat() and chips[0]["status"] == "approved" and chips[0]["movable"]
        assert any(carrier["open_order_id"] == open_po["id"] for carrier in supply["carriers"][line["item_id"]])
        month = ist_today().strftime("%Y-%m")
        later = (ist_today() + timedelta(days=40)).strftime("%Y-%m")
        report = api.vendor_on_time_report(month, later, VENDOR, db, PLANT, OWNER)
        assert report["totals"]["due"] >= 1 and "98%" in report["rule"]


def test_open_po_pdf_renders_with_two_row_descriptions_and_terms():
    import re
    from reportlab.platypus import SimpleDocTemplate

    from src.models import PurchaseOpenOrder
    from src.services.procurement_documents import render_open_order_pdf
    with session() as db:
        open_po = _open_po(db)
        order = db.query(PurchaseOpenOrder).filter(PurchaseOpenOrder.id == uuid.UUID(open_po["id"])).one()
        with patch("src.services.procurement_documents.SimpleDocTemplate", side_effect=lambda *a, **k: SimpleDocTemplate(*a, **k, pageCompression=0)):
            pdf = render_open_order_pdf(order, buyer={"legal_name": "Amigo Industries Unit-II", "address": "GIDC", "gstin": "24abc"})
        text = b" ".join(re.findall(rb"\(([^()]*)\)\s*Tj", pdf))
        assert pdf.startswith(b"%PDF-")
        assert b"102 MM" in text and b"350 GSM" in text and b"170 COBB" in text
        assert b"TERMS AND CONDITIONS" in text and b"Freight" in text and b"computer generated document" in text
        assert b"FOR AMIGO INDUSTRIES UNIT-II" in text and b"35.35" in text and b"21,210.00" in text
        assert Decimal("1000") == order.total_qty_kg and b"1,000" in text
