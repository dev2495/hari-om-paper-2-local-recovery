"""Open PO / dated PO final fix round (review 29 Nov 2026), on live PostgreSQL.

N-D: a dated PO moved by Pull next reads "Moved into <PO>" with no amount wherever its status shows (serialized PO,
registers and their exports). N-G: the dated-PO revision route answers NaN in plain sentences. N-H: an explicit ₹0
rate on an open PO is refused (blank means "rate not agreed"), and a blank or ₹0 rate never ranks as the cheapest
carrier. R2 nits: GRN prefixes are reserved, a dated-PO revision takes a 2-decimal rate and ignores payment terms,
and no delivery is booked from a vendor switched off in the vendor master.
"""
import os
import uuid
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

if "procurement_test" not in os.environ.get("DATABASE_URL", ""):
    pytest.skip("Requires isolated procurement_test PostgreSQL database", allow_module_level=True)

from src.models import PurchaseOpenOrderLine
from src.routers import purchase as po_api
from src.routers import purchase_open as api
from src.routers.procurement import _register_rows
from src.routers.purchase import PurchaseRevisionCreate, create_purchase_order_revision, get_purchase_order
from src.services import open_orders as svc
from src.services.books import ist_today
from src.utils.plain_validation import PlainValidationRoute, plain_detail

from test_open_po_review_postgres import (  # noqa: F401
    OTHER_VENDOR, OWNER, PLANT, STORE, VENDOR, _book, _item, _open_po, _refused, fake_vendor, session, setup_module,
)


def test_a_moved_dated_po_reads_moved_into_with_no_amount_everywhere():
    with session() as db:
        # Another vendor, so the review module's vendor report (same plant) does not count this move.
        open_po, _ = _open_po(db, total=20000, line_qty=None, supplier=OTHER_VENDOR)
        line = open_po["lines"][0]
        first = _book(db, open_po, {line["id"]: 2000}, days=0)["purchase_order"]
        second = _book(db, open_po, {line["id"]: 3000}, days=5)["purchase_order"]
        api.pull_next_delivery(first["id"], api.PullNextPayload(expected_version=first["version"], reason_code="PV-ONE-TRUCK"), db, PLANT, STORE)
        moved = get_purchase_order(second["id"], db, PLANT, OWNER)
        assert moved["status"] == "SHORT_CLOSED"  # the stored code is unchanged (no data migration)
        assert moved["status_words"] == f"Moved into {first['po_no']}" and moved["fully_moved"] is True
        assert moved["lines"][0]["qty_moved"] == 3000
        kept = get_purchase_order(first["id"], db, PLANT, OWNER)
        assert kept["status_words"] is None and kept["fully_moved"] is False
        rows = [row for row in _register_rows("po-lines", db, PLANT, OWNER) if row["po_no"] == second["po_no"]]
        assert rows and all(row["status"] == f"Moved into {first['po_no']}" and row["amount"] == 0 and row["moved_qty"] == 3000 for row in rows)


def test_dated_po_revision_takes_a_two_decimal_rate_ignores_payment_terms_and_answers_nan_in_words():
    route = next(row for row in po_api.router.routes if getattr(row, "path", "") == "/inventory/purchase/orders/{po_id}/revisions")
    assert isinstance(route, PlainValidationRoute)
    with pytest.raises(ValidationError) as caught:
        PurchaseRevisionCreate(request_id=uuid.uuid4(), expected_version=1, supplier_id=VENDOR, supplier_name="x", expected_date=ist_today(),
                               lines=[{"item_id": uuid.uuid4(), "qty_ordered": 10, "unit_cost": float("nan")}])
    assert plain_detail(caught.value.errors()) == "Rate (line 1): must be a plain number."
    with session() as db:
        open_po, _ = _open_po(db)
        po = _book(db, open_po, {open_po["lines"][0]["id"]: 1000})["purchase_order"]

        def revise(unit_cost, **extra):
            current = get_purchase_order(po["id"], db, PLANT, OWNER)
            row = current["lines"][0]
            return create_purchase_order_revision(po["id"], PurchaseRevisionCreate(
                request_id=uuid.uuid4(), expected_version=current["version"], supplier_id=VENDOR, supplier_name="Typed", reason_code="PV-QTY",
                expected_date=current["expected_date"], lines=[{"item_id": row["item_id"], "logical_line_id": row["logical_line_id"],
                                                                "qty_ordered": row["qty_ordered"], "unit_cost": unit_cost}], **extra), db, PLANT, STORE)

        assert "use at most 2 decimal places" in _refused(lambda: revise(35.355), 422, db)
        revised = revise(35.35, payment_terms="90 days credit")
        assert revised["payment_terms"] in (None, "") and "90 days" not in str(revised["metadata_json"].get("payment_terms") or "")


def test_zero_rate_is_refused_and_a_blank_rate_never_ranks_cheapest():
    with pytest.raises(ValidationError) as caught:
        api.OpenLineIn(item_id=uuid.uuid4(), rate="0")
    assert "leave the rate blank if it isn't agreed yet" in plain_detail(caught.value.errors())
    with pytest.raises(ValidationError):
        api.AmendLine(line_id=uuid.uuid4(), rate=0)
    assert api.OpenLineIn(item_id=uuid.uuid4(), rate=None).rate is None
    with session() as db:
        grade = _item(db, name="Kraft ranking")

        def open_po(rate):
            return api.create_open_order(api.OpenOrderCreate(request_id=uuid.uuid4(), supplier_id=VENDOR, total_qty_kg=5000,
                                                             lines=[{"item_id": grade.id, "rate": rate, "qty_kg": None}]), db, PLANT, OWNER)

        blank, priced, legacy = open_po(None), open_po("41.50"), open_po(None)
        # An older row saved with ₹0 before this fix: it reads as blank.
        db.query(PurchaseOpenOrderLine).filter(PurchaseOpenOrderLine.open_order_id == uuid.UUID(legacy["id"])).update({"rate": Decimal("0")})
        db.commit()
        supply = api.open_order_planner_supply(ist_today(), ist_today() + timedelta(days=30), db, PLANT, OWNER)
        carriers = supply["carriers"][str(grade.id)]
        assert carriers[0]["open_order_id"] == priced["id"] and carriers[0]["rate"] == 41.5 and carriers[0]["rate_agreed"] is True
        tail = {row["open_order_id"]: row for row in carriers[1:]}
        assert set(tail) == {blank["id"], legacy["id"]} and all(row["rate"] is None and row["rate_agreed"] is False for row in tail.values())
        shown = api.get_open_order(legacy["id"], db, PLANT, OWNER)
        assert shown["lines"][0]["rate"] is None


def test_grn_prefixes_are_reserved_for_goods_inward():
    for value in ("P/", "p", " P ", "P/26", "A/", "IN/", "in"):
        assert "goods inward" in _refused(lambda value=value: svc.clean_prefix(value), 422)
    assert svc.clean_prefix("PO") == "PO" and svc.clean_prefix("u-ii") == "U-II" and svc.clean_prefix("IN-HOUSE") == "IN-HOUSE"


def test_no_delivery_is_booked_from_a_vendor_switched_off_in_the_master():
    with session() as db:
        open_po, _ = _open_po(db)
        line_id = open_po["lines"][0]["id"]

        def switched_off(token, plant_id, supplier_id):
            raise HTTPException(422, "Pick a vendor from this plant's vendor list. This vendor is not in it (unknown, switched off or another plant's).")

        with patch("src.services.vendor_master.checked_vendor", side_effect=switched_off):
            detail = _refused(lambda: _book(db, open_po, {line_id: 100}), 422, db)
        assert "switched off in the vendor master" in detail and open_po["open_po_no"] in detail

        def unreachable(token, plant_id, supplier_id):
            raise HTTPException(503, "The vendor list could not be checked just now. Try again in a minute.")

        with patch("src.services.vendor_master.checked_vendor", side_effect=unreachable):
            _refused(lambda: _book(db, open_po, {line_id: 100}), 503, db)
        assert _book(db, open_po, {line_id: 100})["purchase_order"]["po_no"]
