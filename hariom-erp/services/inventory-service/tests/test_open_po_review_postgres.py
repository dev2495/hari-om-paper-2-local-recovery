"""Open PO / dated PO fixes from the 29 Nov 2026 expert review (R2), on live PostgreSQL (scratch DB only).

M1 the vendor comes from the master (inventory checks it itself) · M7 a dated PO stays on its open PO (no unlinked
line, no vendor change, every rise through the +10% rule) · M8 one delivery date (revision → print, rows, planner)
· M9 pull next marks the moved PO "moved into", not short, and the vendor report does not count it · over-receipt
reduces the balance · idempotent retries · rate precision · automatic revisions · planner counts / carriers · roles ·
input windows · Owner rate reason · vendor report categories · readable history · reserved prefixes · ALL plants.
"""
import os
import threading
import uuid
from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

if "procurement_test" not in os.environ.get("DATABASE_URL", ""):
    pytest.skip("Requires isolated procurement_test PostgreSQL database", allow_module_level=True)

from src.main import ensure_runtime_schema
from src.database import Base, SessionLocal, engine
from src.models import ItemMaster, PurchaseLineSchedule, PurchaseOpenOrder, PurchaseOrder, PurchaseOrderRevision
from src.routers import purchase_open as api
from src.routers.procurement import GovernedReceiptCreate, post_governed_receipt
from src.routers.purchase import (
    PurchaseOrderCreate, PurchaseRevisionCreate, RevisionActionPayload, ShortClosePayload, create_purchase_order,
    create_purchase_order_revision, get_purchase_order, print_purchase_order, reject_purchase_order, short_close_purchase_order,
)
from src.services import open_orders as svc
from src.services.books import ist_today
from src.services.po_print import revision_document
from src.utils.plain_validation import plain_detail

PLANT = str(uuid.uuid4())
OTHER_PLANT = str(uuid.uuid4())
OWNER = {"sub": "owner.rv@example.com", "roles": ["Owner"], "actual_roles": ["Owner"], "token": "", "name": "Owner Rv"}
PLANNER = {"sub": "planner.rv@example.com", "roles": ["Planner"], "actual_roles": ["Planner"], "token": "", "name": "Planner Rv"}
STORE = {"sub": "store.rv@example.com", "roles": ["Store"], "actual_roles": ["Store"], "token": "", "name": "Seema Store"}
PLANT_HEAD = {"sub": "pm.rv@example.com", "roles": ["PlantManager"], "actual_roles": ["PlantManager"], "token": ""}
QC = {"sub": "qc.rv@example.com", "roles": ["QC"], "actual_roles": ["QC"], "token": ""}
TRANSPORT = {"sub": "tr.rv@example.com", "roles": ["Transport"], "actual_roles": ["Transport"], "token": ""}
VENDOR = uuid.uuid4()
OTHER_VENDOR = uuid.uuid4()


def fake_vendor(token, plant_id, supplier_id):
    if str(supplier_id) == str(VENDOR):
        return "Seema Paper Mills Ltd", {"supplier_address": "Vapi", "supplier_gst_no": "24AAACS1234F1Z5"}, "Mr. Master"
    if str(supplier_id) == str(OTHER_VENDOR):
        return "Other Mill", {}, None
    raise HTTPException(422, "Pick a vendor from this plant's vendor list. This vendor is not in it (unknown, switched off or another plant's).")


def setup_module() -> None:
    Base.metadata.create_all(engine)
    ensure_runtime_schema()


@contextmanager
def patched():
    with patch("src.routers.purchase.emit_audit_event"), patch("src.routers.purchase_open.emit_audit_event"), \
            patch("src.services.vendor_master.checked_vendor", side_effect=fake_vendor):
        yield


@contextmanager
def session():
    with SessionLocal() as db, patched():
        yield db


def _item(db, plant=PLANT, name="Kraft review"):
    item = ItemMaster(item_code=f"KR-{uuid.uuid4().hex[:6]}", name=name, type="ADHESIVE", tracking_mode="BULK", uom="KG",
                      plant_id=plant, active="true", qc_nominals={"gsm": 350},
                      quality_profile={"status": "approved", "revision": 1, "parameters": [{"code": "viscosity", "min": 1, "max": 9}]})
    db.add(item)
    db.commit()
    return item


def _open_po(db, maker=OWNER, *, total=10000, plant=PLANT, line_qty=7200, rate="35.35", supplier=VENDOR, **extra):
    first, second = _item(db, plant), _item(db, plant)
    payload = api.OpenOrderCreate(request_id=extra.pop("request_id", uuid.uuid4()), supplier_id=supplier, total_qty_kg=total,
                                  lines=[{"item_id": first.id, "rate": rate, "qty_kg": line_qty}, {"item_id": second.id, "rate": "30", "qty_kg": None}], **extra)
    return api.create_open_order(payload, db, plant, maker), (first, second)


def _book(db, open_po, qty_by_line, user=OWNER, *, days=3, **extra):
    lines = extra.pop("lines", None) or [{"open_order_line_id": line_id, "qty_kg": qty} for line_id, qty in qty_by_line.items()]
    return api.create_dated_order(open_po["id"], api.DatedOrderIn(request_id=extra.pop("request_id", uuid.uuid4()),
                                                                  delivery_date=ist_today() + timedelta(days=days), lines=lines, **extra), db, PLANT, user)


def _receive(db, po, qty, line_index=0, rate=35.35, **extra):
    return post_governed_receipt(GovernedReceiptCreate(
        request_id=uuid.uuid4(), purchase_order_id=po["id"], received_date=ist_today(), supplier_challan_no=f"CH-{uuid.uuid4().hex[:6]}",
        invoice_no=f"INV-{uuid.uuid4().hex[:6]}", invoice_date=ist_today(), **extra,
        lines=[{"po_line_id": uuid.UUID(po["lines"][line_index]["id"]), "invoice_rate": rate, "quantity": qty}]), db, PLANT, STORE)


def _refused(call, status, db=None):
    with pytest.raises(HTTPException) as caught:
        call()
    if db is not None:
        db.rollback()  # a real request ends its session on an error; the test reuses one
    assert caught.value.status_code == status, caught.value.detail
    return caught.value.detail


def _revise(db, po, user, *, lines=None, supplier=VENDOR, expected=None, reason="PV-QTY"):
    current = get_purchase_order(po["id"], db, PLANT, OWNER)
    return create_purchase_order_revision(po["id"], PurchaseRevisionCreate(
        request_id=uuid.uuid4(), expected_version=current["version"], supplier_id=supplier, supplier_name="Typed name",
        reason_code=reason, expected_date=expected or current["expected_date"],
        lines=lines or [{"item_id": row["item_id"], "logical_line_id": row["logical_line_id"], "qty_ordered": row["qty_ordered"],
                         "unit_cost": row["unit_cost"]} for row in current["lines"]]), db, PLANT, user)


# ------------------------------------------------------------------ M1: the vendor comes from the master


def test_open_po_vendor_and_snapshot_come_from_the_master_not_the_caller():
    with session() as db:
        made, _ = _open_po(db, supplier_name="Made Up Mills", vendor_snapshot={"supplier_gst_no": "99FAKE0000F1Z9"})
        assert made["supplier_name"] == "Seema Paper Mills Ltd"
        assert made["vendor_snapshot"]["supplier_gst_no"] == "24AAACS1234F1Z5" and made["contact_person"] == "Mr. Master"
        assert "vendor list" in _refused(lambda: _open_po(db, supplier=uuid.uuid4()), 422)
        # A draft edit re-reads the master too.
        draft, items = _open_po(db, PLANNER)
        edited = api.edit_open_order(draft["id"], api.OpenOrderEdit(expected_version=draft["version"], supplier_id=OTHER_VENDOR, supplier_name="Typed",
                                                                    total_qty_kg=5000, lines=[{"item_id": items[0].id, "rate": "35"}]), db, PLANT, PLANNER)
        assert edited["supplier_name"] == "Other Mill"


# ------------------------------------------------------------------ M7: a dated PO stays on its open PO


def test_dated_po_revision_refuses_other_vendor_unlinked_material_and_over_cap_lines():
    with session() as db:
        open_po, (first, second) = _open_po(db)
        line = open_po["lines"][0]
        po = _book(db, open_po, {line["id"]: 7200})["purchase_order"]  # the 7,200 kg line is fully called off
        current = get_purchase_order(po["id"], db, PLANT, OWNER)
        row = current["lines"][0]
        keep = {"item_id": row["item_id"], "logical_line_id": row["logical_line_id"], "qty_ordered": row["qty_ordered"], "unit_cost": row["unit_cost"]}
        stranger = _item(db)
        assert "not on open PO" in _refused(lambda: _revise(db, po, OWNER, lines=[keep, {"item_id": stranger.id, "qty_ordered": 50000, "unit_cost": 1}]), 422, db)
        assert "keeps the vendor" in _refused(lambda: _revise(db, po, OWNER, supplier=OTHER_VENDOR), 409, db)
        # A new line of the same open PO grade is linked and counted: 7,200 + 50,000 is far past +10% → 409.
        same_grade = {"item_id": first.id, "qty_ordered": 50000, "unit_cost": 35.35}
        assert "Amend the open PO first" in _refused(lambda: _revise(db, po, OWNER, lines=[keep, same_grade]), 409, db)
        # A new line of the other grade: linked to its open PO line and booked at the open PO rate.
        other = {"item_id": second.id, "qty_ordered": 100, "unit_cost": 30}
        revised = _revise(db, po, STORE, lines=[keep, other])
        assert all(item["open_order_line_id"] for item in revised["lines"])
        detail = api.get_open_order(open_po["id"], db, PLANT, OWNER)
        assert detail["lines"][1]["called_off_kg"] == 100
        # The desk may not take the line over the open PO; the Owner only to +10% with his revision reason.
        other_logical = next(item["logical_line_id"] for item in revised["lines"] if item["item_id"] == str(second.id))
        _refused(lambda: _revise(db, po, STORE, lines=[{**keep, "qty_ordered": 7300}, {**other, "logical_line_id": other_logical}]), 409, db)


# ------------------------------------------------------------------ M8: one delivery date


def test_a_revised_delivery_date_reaches_the_print_rows_and_serialized_po():
    with session() as db:
        open_po, _ = _open_po(db)
        po = _book(db, open_po, {open_po["lines"][0]["id"]: 1000}, days=4)["purchase_order"]
        new_day = ist_today() + timedelta(days=20)
        revised = _revise(db, po, STORE, expected=new_day)
        assert revised["delivery_date"] == new_day.isoformat() and revised["metadata_json"]["delivery_date"] == new_day.isoformat()
        rows = db.query(PurchaseLineSchedule).filter(PurchaseLineSchedule.purchase_order_line_id == uuid.UUID(revised["lines"][0]["id"]),
                                                     PurchaseLineSchedule.confirmation_status != "CANCELLED").all()
        assert rows and all(row.current_date == new_day for row in rows)
        order = db.get(PurchaseOrder, uuid.UUID(str(po["id"])))
        revision = db.query(PurchaseOrderRevision).filter(PurchaseOrderRevision.purchase_order_id == order.id,
                                                          PurchaseOrderRevision.revision_no == order.current_revision_no).one()
        document = revision_document(order, revision)
        assert document["delivery_date"] == new_day.isoformat() and document["delivery_text"] == new_day.strftime("%a %d-%b-%y")
        # A date more than a year out is refused in words.
        assert "within a year" in _refused(lambda: _revise(db, po, STORE, expected=ist_today() + timedelta(days=800)), 422)
        detail = api.get_open_order(open_po["id"], db, PLANT, OWNER)
        assert any("delivery" in change for event in detail["events"] if event["event_type"] == "RESCHEDULED" for change in event["changes"])


# ------------------------------------------------------------------ M9: pull next = "moved into", never short


def test_pull_next_marks_the_moved_po_moved_and_the_vendor_report_does_not_count_it_short():
    with session() as db:
        open_po, _ = _open_po(db, total=20000, line_qty=None)
        line = open_po["lines"][0]
        first = _book(db, open_po, {line["id"]: 2000}, days=0)["purchase_order"]
        second = _book(db, open_po, {line["id"]: 3000}, days=5)["purchase_order"]
        api.pull_next_delivery(first["id"], api.PullNextPayload(expected_version=first["version"], reason_code="PV-ONE-TRUCK"), db, PLANT, STORE)
        moved = get_purchase_order(second["id"], db, PLANT, OWNER)
        assert moved["moved_into"] == [first["po_no"]] and not moved["metadata_json"].get("short_close_reason")
        detail = api.get_open_order(open_po["id"], db, PLANT, OWNER)
        row = next(item for item in detail["dated_pos"] if item["id"] == str(second["id"]))
        assert row["status_key"] == "moved" and row["status_word"] == f"Moved into {first['po_no']}" and row["short_closed_kg"] == 0
        assert detail["lines"][0]["short_closed_kg"] == 0 and detail["lines"][0]["moved_kg"] == 3000
        # The automatic revision says who moved it and does not claim a fresh approval.
        order = db.get(PurchaseOrder, uuid.UUID(str(second["id"])))
        revision = db.query(PurchaseOrderRevision).filter(PurchaseOrderRevision.purchase_order_id == order.id,
                                                          PurchaseOrderRevision.revision_no == order.current_revision_no).one()
        text = revision_document(order, revision)["approval_text"]
        assert text.startswith("Automatic revision: quantity moved (one truck) by Seema Store") and "approved as part of the open PO" in text
        _receive(db, get_purchase_order(first["id"], db, PLANT, OWNER), 5000)
        month = ist_today().strftime("%Y-%m")
        later = (ist_today() + timedelta(days=40)).strftime("%Y-%m")
        report = api.vendor_on_time_report(month, later, VENDOR, db, PLANT, OWNER)
        assert report["totals"]["short"] == 0 and report["totals"]["moved"] == 1 and report["totals"]["on_time_in_full"] >= 1
        assert any("moved into another delivery" in note for note in report["notes"])
        assert any("moved from" in change for event in detail["events"] if event["event_type"] == "PULLED_NEXT" for change in event["changes"])


def test_vendor_report_categories_early_close_not_delivered_drafts_and_rejected_kg():
    with session() as db:
        open_po, _ = _open_po(db, total=50000, line_qty=None, supplier=OTHER_VENDOR)
        line = open_po["lines"][0]
        early = _book(db, open_po, {line["id"]: 1000}, days=6)["purchase_order"]
        short_close_purchase_order(early["id"], ShortClosePayload(expected_version=get_purchase_order(early["id"], db, PLANT, OWNER)["version"],
                                                                  reason_code="PC-NOT-NEEDED"), db, PLANT, PLANT_HEAD)
        late = _book(db, open_po, {line["id"]: 1000}, days=0)["purchase_order"]
        waiting = _book(db, open_po, {line["id"]: 500}, PLANNER, days=0)["purchase_order"]
        rejected = _book(db, open_po, {line["id"]: 1000}, days=0)["purchase_order"]
        _receive(db, get_purchase_order(rejected["id"], db, PLANT, OWNER), 1000, rate=35.35)
        from src.models import ReceiptStockAllocation, StockBatch, PurchaseReceiptLine
        receipt_line = db.query(PurchaseReceiptLine).filter(PurchaseReceiptLine.purchase_order_line_id == uuid.UUID(rejected["lines"][0]["id"])).one()
        allocations = db.query(ReceiptStockAllocation).filter(ReceiptStockAllocation.receipt_line_id == receipt_line.id).all()
        if allocations:
            for allocation in allocations:
                db.get(StockBatch, allocation.batch_id).stock_status = "BLOCKED"
        else:
            receipt_line.qc_status = "REJECTED"
        past = ist_today() - timedelta(days=3)
        for po in (late, waiting, rejected):
            db.get(PurchaseOrder, uuid.UUID(str(po["id"]))).expected_date = past
        db.commit()
        month = past.strftime("%Y-%m")
        later = (ist_today() + timedelta(days=40)).strftime("%Y-%m")
        report = api.vendor_on_time_report(month, later, OTHER_VENDOR, db, PLANT, OWNER)
        totals = report["totals"]
        # Closed before its date with nothing more wanted: not the vendor's miss.
        assert totals["closed_early"] == 1
        # Nothing came, past the grace day: "not delivered", not "late". The rejected kg do not count as received.
        assert totals["not_delivered"] == 2 and totals["late"] == 0 and totals["short"] == 0
        assert totals["not_approved"] == 1 and any("waiting for the Owner" in note for note in report["notes"])
        assert "rejected kg do not count" in report["rule"]
        _refused(lambda: api.vendor_on_time_report("2026-01", "9999-12", None, db, PLANT, OWNER), 422)
        _refused(lambda: api.vendor_on_time_report("1900-01", "2026-12", None, db, PLANT, OWNER), 422)


# ------------------------------------------------------------------ balances, retries, rates


def test_an_over_receipt_reduces_the_balance_and_a_rejected_dated_po_releases_it():
    with session() as db:
        open_po, _ = _open_po(db, total=10000, line_qty=7200)
        line = open_po["lines"][0]
        po = _book(db, open_po, {line["id"]: 7200}, days=0)["purchase_order"]
        _receive(db, get_purchase_order(po["id"], db, PLANT, OWNER), 7900, over_receipt_reason_code="OR-MILL-EXTRA")
        detail = api.get_open_order(open_po["id"], db, PLANT, OWNER)
        assert detail["lines"][0]["called_off_kg"] == 7900 and detail["lines"][0]["balance_kg"] == -700 and detail["balance_kg"] == 2100
        desk = _book(db, open_po, {open_po["lines"][1]["id"]: 1000}, PLANNER)["purchase_order"]
        assert api.get_open_order(open_po["id"], db, PLANT, OWNER)["called_off_kg"] == 8900
        current = get_purchase_order(desk["id"], db, PLANT, OWNER)
        reject_purchase_order(desk["id"], RevisionActionPayload(expected_version=current["version"], reason_code="PR-RATE"), db, PLANT, OWNER)
        assert api.get_open_order(open_po["id"], db, PLANT, OWNER)["called_off_kg"] == 7900


def test_retries_with_one_request_key_return_the_saved_record():
    key = uuid.uuid4()
    with session() as db:
        item_id = _item(db).id
    results, errors = [], []

    def make():
        try:
            with SessionLocal() as db:
                payload = api.OpenOrderCreate(request_id=key, supplier_id=VENDOR, total_qty_kg=1000, lines=[{"item_id": item_id, "rate": "35"}])
                results.append(api.create_open_order(payload, db, PLANT, OWNER)["id"])
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    with patched():
        threads = [threading.Thread(target=make) for _ in range(3)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    assert not errors and len(set(results)) == 1 and len(results) == 3
    with session() as db:
        open_po = api.get_open_order(results[0], db, PLANT, OWNER)
    booking, booked, booking_errors = uuid.uuid4(), [], []

    def book():
        try:
            with SessionLocal() as db:
                booked.append(str(_book(db, open_po, {open_po["lines"][0]["id"]: 10}, request_id=booking)["purchase_order"]["id"]))
        except Exception as exc:  # noqa: BLE001
            booking_errors.append(exc)

    with patched():
        threads = [threading.Thread(target=book) for _ in range(3)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    assert not booking_errors and len(set(booked)) == 1 and len(booked) == 3


def test_rates_take_two_decimals_kg_three_and_the_print_shows_the_rate_it_works_with():
    with pytest.raises(ValidationError) as caught:
        api.OpenLineIn(item_id=uuid.uuid4(), rate="50.125")
    assert "use at most 2 decimal places" in plain_detail(caught.value.errors())
    with pytest.raises(ValidationError) as caught:
        api.DatedLineIn(open_order_line_id=uuid.uuid4(), qty_kg="0.0001")
    assert "Quantity (kg)" in plain_detail(caught.value.errors())
    with pytest.raises(ValidationError) as caught:
        api.DatedLineIn(open_order_line_id=uuid.uuid4(), qty_kg=float("nan"))
    assert plain_detail(caught.value.errors()) == "Quantity (kg) (line 1): must be a plain number." or "plain number" in plain_detail(caught.value.errors())
    with session() as db:
        item = _item(db)
        po = create_purchase_order(PurchaseOrderCreate(request_id=uuid.uuid4(), supplier_id=VENDOR, supplier_name="Seema", expected_date=None,
                                                       lines=[{"item_id": item.id, "qty_ordered": 7200, "unit_cost": 50.125}]), db, PLANT, STORE)
        document = print_purchase_order(po["id"], db, PLANT, STORE)["document"]
        assert document["lines"][0]["rate_text"] == "50.125" and document["lines"][0]["amount_text"] == "3,60,900.00"
        # A normal PO keeps its Expected line ("As agreed" with no date).
        assert document["expected_text"] == "As agreed" and document["delivery_text"] is None


def test_owner_rate_other_than_the_open_po_needs_an_amend_reason_and_is_recorded():
    with session() as db:
        open_po, _ = _open_po(db)
        line = open_po["lines"][0]
        lines = [{"open_order_line_id": line["id"], "qty_kg": 100, "rate": "34.00"}]
        assert "rate other than the open PO" in _refused(lambda: _book(db, open_po, {}, lines=lines), 422)
        booked = _book(db, open_po, {}, lines=lines, rate_reason_code="OA-RATE-AGREED")["purchase_order"]
        assert booked["lines"][0]["unit_cost"] == 34 and booked["metadata_json"]["rate_change"]["reason_code"] == "OA-RATE-AGREED"
        detail = api.get_open_order(open_po["id"], db, PLANT, OWNER)
        assert any("34.00" in change for event in detail["events"] for change in event["changes"])


# ------------------------------------------------------------------ planner, roles, windows, prefix, history, ALL


def test_planner_counts_pos_and_offers_only_open_pos_with_balance():
    with session() as db:
        open_po, (first, second) = _open_po(db, total=10000, line_qty=1000)
        line = open_po["lines"][0]
        _book(db, open_po, {line["id"]: 600, open_po["lines"][1]["id"]: 10}, days=2)
        _book(db, open_po, {line["id"]: 400, open_po["lines"][1]["id"]: 10}, days=2)
        supply = api.open_order_planner_supply(ist_today(), ist_today() + timedelta(days=30), db, PLANT, OWNER)
        mine = next(row for row in supply["open_orders"] if row["id"] == open_po["id"])
        assert mine["dated_po_count"] == 2
        assert not any(row["open_order_id"] == open_po["id"] for row in supply["carriers"].get(str(first.id), []))
        carrier = next(row for row in supply["carriers"][str(second.id)] if row["open_order_id"] == open_po["id"])
        assert carrier["available_kg"] == mine["balance_kg"]


def test_settings_and_release_check_are_for_purchase_roles_only():
    checker = api.require_role(api.PURCHASE_ROLES)
    for user in (QC, TRANSPORT):
        _refused(lambda: checker(user), 403)
    assert checker(STORE) is STORE and checker({"sub": "grn", "roles": ["GRN"]})


def test_dates_stay_in_a_sane_window_and_after_valid_till_warns():
    with session() as db:
        _refused(lambda: _open_po(db, po_date=ist_today().replace(year=1900)), 422)
        _refused(lambda: _open_po(db, valid_till=ist_today().replace(year=2999)), 422)
        open_po, _ = _open_po(db, valid_till=ist_today() + timedelta(days=10))
        _refused(lambda: _book(db, open_po, {open_po["lines"][0]["id"]: 10}, days=900), 422)
        result = _book(db, open_po, {open_po["lines"][0]["id"]: 10}, days=20)
        assert result["warnings"] and "valid-till" in result["warnings"][0] and result["purchase_order"]["metadata_json"]["after_valid_till"]
        po = result["purchase_order"]
        moved = api.reschedule_dated_order(po["id"], api.ReschedulePayload(expected_version=po["version"], delivery_date=ist_today() + timedelta(days=5),
                                                                           reason_code="SCH-SUPPLIER-DELAY"), db, PLANT, PLANNER)
        assert not moved["warnings"] and not moved["metadata_json"]["after_valid_till"]
        _refused(lambda: api.open_order_planner_supply(ist_today().replace(year=9999, month=12, day=1), None, db, PLANT, OWNER), 422)


def test_reserved_prefixes_are_caught_however_written():
    for value in ("rp-pm", " RP - PM ", "Rp-Pm/", "RPPM", "ot", "OT/2", "RP-PM/26"):
        _refused(lambda value=value: svc.clean_prefix(value), 422)
    assert svc.clean_prefix("u-ii") == "U-II" and svc.clean_prefix("OTX") == "OTX"


def test_history_reads_as_sentences_with_names():
    with session() as db:
        open_po, (first, _) = _open_po(db)
        line = open_po["lines"][0]
        amended = api.amend_open_order(open_po["id"], api.AmendPayload(expected_version=open_po["version"], reason_code="OA-RATE-AGREED",
                                                                      total_qty_kg=12000, lines=[{"line_id": line["id"], "rate": "36.50"}]), db, PLANT, OWNER)
        event = next(row for row in amended["events"] if row["event_type"] == "AMENDED")
        assert "Total: 10,000 kg → 12,000 kg." in event["changes"]
        assert f"{first.item_code} · {first.name}: rate ₹35.35 / kg → ₹36.50 / kg." in event["changes"]
        booked = _book(db, amended, {line["id"]: 50})["purchase_order"]
        detail = api.get_open_order(open_po["id"], db, PLANT, OWNER)
        called = next(row for row in detail["events"] if row["event_type"] == "CALLED_OFF")
        assert called["changes"][0].startswith(f"{booked['po_no']} booked for ") and f"50 kg {first.item_code} · {first.name}" in called["changes"][0]


def test_all_plants_lists_across_the_plants_of_the_login():
    with session() as db:
        _open_po(db)
        _open_po(db, plant=OTHER_PLANT)
        scope = {"scope_all": True, "allowed_plants": [PLANT, OTHER_PLANT], "selected_plant_id": "ALL"}
        listed = api.list_open_orders(None, None, None, None, 500, 0, db, scope, OWNER)
        assert {row["plant_id"] for row in listed["items"]} == {PLANT, OTHER_PLANT}
        one = api.list_open_orders(None, None, None, None, 500, 0, db, {"scope_all": False, "selected_plant_id": OTHER_PLANT}, OWNER)
        assert {row["plant_id"] for row in one["items"]} == {OTHER_PLANT}
