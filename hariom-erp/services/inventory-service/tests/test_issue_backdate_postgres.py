"""Back-dated issue end to end (client 29 Nov 2026), live PostgreSQL.

One "Issued on" date + shift for a batch: the reel / coil / lot / parchment issue counts on that business
day (issue row, stock book, issue history), keeps the real entry time and who typed it, and is refused for a
future shift, more than 3 days back by Store, a closed month, or a date before the lot passed incoming QC.
"""
import os
import uuid
from datetime import date, datetime
from unittest.mock import patch

import pytest

if "procurement_test" not in os.environ.get("DATABASE_URL", ""):
    pytest.skip("Requires isolated procurement_test PostgreSQL database", allow_module_level=True)

from src.database import SessionLocal
from src.models import InventoryQualityInspection, PaperReel, ReelIssue, StockTransaction, TransactionType
from src.routers.books import BooksLockPayload, lock_books_month
from src.routers.issue import IssueCreate, create_issue
from src.routers.issue_history import issue_history
from src.routers.reel_issues import ReelIssueCreate, WeightIssueCreate, create_reel_issue, issue_parchment_by_weight
from src.routers.stock_control import month_figures
from src.services.issue_backdate import IssuedFor

from test_stock_count_flow_postgres import OWNER, PLANT_HEAD, STORE, _item, _lot, _reel, _refused, _row, setup_module  # noqa: F401

# 10:00 IST on 29 Nov 2026 = 04:30 UTC: Shift A of 29 Nov.
NOW = datetime(2026, 11, 29, 4, 30)


def _at(moment: datetime):
    return patch("src.services.shift_rule._utc_now", return_value=moment)


def _scope(plant):
    return {"scope_all": False, "selected_plant_id": plant, "allowed_plants": [plant]}


def _history(db, plant, day):
    base = {"shift": None, "item_id": None, "item": None, "card": None, "person": None, "kind": "ALL"}
    return issue_history(**base, date_from=day, date_to=day, db=db, plant_scope=_scope(plant), current_user=STORE)


def _passed(db, plant, reel, at):
    db.add(InventoryQualityInspection(plant_id=plant, entity_type="REEL", entity_id=reel.id, material_type="RAW_PAPER",
                                      source="INWARD", status="PASS", readings={}, created_at=at))


def test_a_batch_of_reels_back_dated_two_days_counts_on_that_shift():
    plant = str(uuid.uuid4())
    with SessionLocal() as db:
        paper = _item(db, plant)
        coil = _reel(db, plant, paper, 400, inward=date(2026, 11, 20))
        coil.physical_form = "COIL"
        reel = _reel(db, plant, paper, 600, inward=date(2026, 11, 20))
        db.commit()
        chosen = IssuedFor(date=date(2026, 11, 27), shift="B")
        with _at(NOW), patch("src.routers.reel_issues.emit_audit_event"):
            first = create_reel_issue(ReelIssueCreate(reel_id=coil.id, issued_for=chosen), db, plant, STORE)
            second = create_reel_issue(ReelIssueCreate(reel_id=reel.id, issued_for=chosen), db, plant, STORE)
        for issued in (first, second):
            assert (issued.shift, issued.issue_date, issued.shift_label) == ("B", date(2026, 11, 27), "Shift B · 27 Nov")
            assert issued.backdated is True and issued.backdated_by == STORE["sub"] and issued.entered_at == NOW
        row = db.get(ReelIssue, first.id)
        assert (row.backdated, row.entered_at, row.created_at) == (True, NOW, datetime(2026, 11, 28, 2, 29))

        history = _history(db, plant, date(2026, 11, 27))
        assert history["count"] == 2
        assert all(item["backdated"] and item["backdated_by"] == STORE["sub"] and item["entered_at"] == NOW.isoformat() for item in history["rows"])
        assert all(item["shift"] == "B" and item["day"] == "2026-11-27" for item in history["rows"])
        assert _history(db, plant, date(2026, 11, 29))["count"] == 0
        assert _row(month_figures("2026-11", db, plant, OWNER), paper)["issued"] == 1000.0


def test_nothing_chosen_keeps_the_clock():
    plant = str(uuid.uuid4())
    with SessionLocal() as db:
        paper = _item(db, plant)
        coil = _reel(db, plant, paper, 100, inward=date(2026, 11, 20))
        coil.physical_form = "COIL"
        db.commit()
        with _at(NOW), patch("src.routers.reel_issues.emit_audit_event"):
            issued = create_reel_issue(ReelIssueCreate(reel_id=coil.id), db, plant, STORE)
        assert (issued.issue_date, issued.shift, issued.backdated, issued.issued_at) == (date(2026, 11, 29), "A", False, NOW)


def test_refusals_future_too_far_closed_month_and_before_qc_pass():
    plant = str(uuid.uuid4())
    with SessionLocal() as db:
        paper = _item(db, plant)
        reel = _reel(db, plant, paper, 500, inward=date(2026, 10, 20))
        late = _reel(db, plant, paper, 300, inward=date(2026, 11, 25))
        _passed(db, plant, late, datetime(2026, 11, 27, 12, 30))  # 18:00 IST, Shift A of 27 Nov
        db.commit()
        with _at(NOW), patch("src.routers.reel_issues.emit_audit_event"):
            future = _refused(lambda: create_reel_issue(ReelIssueCreate(reel_id=reel.id, issued_for=IssuedFor(date=date(2026, 11, 29), shift="B")), db, plant, STORE), 422)
            db.rollback()
            far = _refused(lambda: create_reel_issue(ReelIssueCreate(reel_id=reel.id, issued_for=IssuedFor(date=date(2026, 11, 24), shift="A")), db, plant, STORE), 409)
            db.rollback()
            before = _refused(lambda: create_reel_issue(ReelIssueCreate(reel_id=late.id, issued_for=IssuedFor(date=date(2026, 11, 26), shift="B")), db, plant, STORE), 409)
            db.rollback()
            assert "has not started yet" in future.detail
            assert "5 days back" in far.detail and "plant manager" in far.detail
            assert before.detail == f"{late.reel_code} passed QC on 27 Nov; it can't be issued on 26 Nov."
            # The plant manager may go further back, the same shift as the QC pass is fine.
            ok = create_reel_issue(ReelIssueCreate(reel_id=reel.id, issued_for=IssuedFor(date=date(2026, 11, 24), shift="A")), db, plant, PLANT_HEAD)
            same = create_reel_issue(ReelIssueCreate(reel_id=late.id, issued_for=IssuedFor(date=date(2026, 11, 27), shift="A")), db, plant, STORE)
        assert ok.issue_date == date(2026, 11, 24) and ok.backdated and same.issue_date == date(2026, 11, 27)

        other = _reel(db, plant, paper, 200, inward=date(2026, 10, 2))
        db.commit()
        lock_books_month(BooksLockPayload(month="2026-10"), db, plant, OWNER)
        with _at(datetime(2026, 11, 1, 4, 30)), patch("src.routers.reel_issues.emit_audit_event"):  # 10:00 IST on 1 Nov
            closed = _refused(lambda: create_reel_issue(ReelIssueCreate(reel_id=other.id, issued_for=IssuedFor(date=date(2026, 10, 31), shift="B")), db, plant, STORE), 409)
        assert closed.detail["message"] == "October 2026 is closed. Ask the owner to re-open it."
        db.rollback()
        assert float(db.get(PaperReel, other.id).current_weight_kg) == 200


def test_lot_and_parchment_issues_back_dated_skip_lots_that_came_later():
    plant = str(uuid.uuid4())
    with SessionLocal() as db:
        glue = _item(db, plant, "ADHESIVE", tracking="BULK")
        old = _lot(db, plant, glue, 30, day=date(2026, 11, 20))
        new = _lot(db, plant, glue, 50, day=date(2026, 11, 28))
        red = _item(db, plant, "PARCHMENT")
        _reel(db, plant, red, 20, inward=date(2026, 11, 20))
        _reel(db, plant, red, 40, inward=date(2026, 11, 28))
        db.commit()
        chosen = IssuedFor(date=date(2026, 11, 27), shift="A")
        with _at(NOW), patch("src.routers.issue.emit_audit_event"), patch("src.routers.reel_issues.emit_audit_event"):
            glue_issue = create_issue(IssueCreate(item_id=glue.id, qty=25, issued_for=chosen), db, plant, STORE)
            short = _refused(lambda: create_issue(IssueCreate(item_id=glue.id, qty=10, issued_for=chosen), db, plant, STORE), 400)
            db.rollback()
            picked = _refused(lambda: create_issue(IssueCreate(item_id=glue.id, batch_id=new.id, qty=5, issued_for=chosen), db, plant, STORE), 409)
            db.rollback()
            parchment = issue_parchment_by_weight(WeightIssueCreate(item_id=red.id, qty_kg=15, issued_for=chosen), db, plant, STORE)
            too_much = _refused(lambda: issue_parchment_by_weight(WeightIssueCreate(item_id=red.id, qty_kg=10, issued_for=chosen), db, plant, STORE), 400)
            db.rollback()
        assert (glue_issue.effective_date, glue_issue.shift, glue_issue.backdated) == (date(2026, 11, 27), "A", True)
        txn = db.query(StockTransaction).filter(StockTransaction.item_id == glue.id, StockTransaction.transaction_type == TransactionType.ISSUE_PRODUCTION).one()
        assert (txn.batch_id, txn.effective_date, txn.movement_metadata["backdated"], txn.movement_metadata["entered_at"]) == (old.id, date(2026, 11, 27), True, NOW.isoformat())
        assert "Only 5 kg" in short.detail and "after Shift A · 27 Nov" in short.detail
        assert "came in on 28 Nov; it can't be issued on 27 Nov" in picked.detail
        assert (parchment["issue_date"], parchment["backdated"], parchment["issued_kg"]) == ("2026-11-27", True, 15)
        assert "on Shift A · 27 Nov" in too_much.detail
        rows = _history(db, plant, date(2026, 11, 27))["rows"]
        assert len(rows) == 2 and all(row["backdated"] for row in rows)
