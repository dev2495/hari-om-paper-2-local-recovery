"""Back-dated issue end to end (client 29 Nov 2026), live PostgreSQL.

One "Issued on" date + shift for a batch: the reel / coil / lot / parchment issue counts on that business
day (issue row, stock book, issue history), keeps the real entry time and who typed it, and is refused for a
future shift, more than 3 days back by Store, a closed month, or a date before the lot passed incoming QC.

Review M2: ``created_at`` stays the real entry time (the business moment is ``issue_date`` / ``shift`` and the
ledger's ``effective_at``), so a back-dated issue typed in after an approved month-end count is flagged as a
change after the count, while the book still counts it on the chosen day.
"""
import os
import uuid
from datetime import date, datetime
from unittest.mock import patch

import pytest

if "procurement_test" not in os.environ.get("DATABASE_URL", ""):
    pytest.skip("Requires isolated procurement_test PostgreSQL database", allow_module_level=True)

from sqlalchemy import text

from src.database import SessionLocal, engine
from src.main import ensure_runtime_schema, ensure_stock_count_and_schedule_schema
from src.models import InventoryQualityInspection, PaperReel, ReelIssue, InventoryCertification, ReelIssueStatus, StockTransaction, TransactionType
from src.routers.stock_count import CountCreate, NotePayload, ScanPayload, approve_count, finish_rack, scan_in_count, start_count, submit_count
from src.routers.books import BooksLockPayload, lock_books_month
from src.routers.issue import IssueCreate, create_issue
from src.routers.issue_history import issue_history
from src.routers.reel_issues import ReelIssueCreate, WeightIssueCreate, create_reel_issue, issue_parchment_by_weight
from src.routers.stock_control import month_figures
from src.services.issue_backdate import IssuedFor

from test_stock_count_flow_postgres import OWNER, PLANT_HEAD, STORE, _item, _lot, _rack, _reel, _refused, _row, setup_module  # noqa: F401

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
        # created_at is the real entry time (review M2); the business moment is the chosen shift (07:59 IST next day).
        assert (row.backdated, row.entered_at, row.created_at) == (True, NOW, NOW)
        assert first.issued_at == datetime(2026, 11, 28, 2, 29) and row.closed_at == NOW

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
        # Real entry time in created_at, the shift's moment (19:59 IST on 27 Nov) in effective_at (review M2).
        assert (txn.created_at, txn.effective_at) == (NOW, datetime(2026, 11, 27, 14, 29))
        assert "Only 5 kg" in short.detail and "after Shift A · 27 Nov" in short.detail
        assert "came in on 28 Nov; it can't be issued on 27 Nov" in picked.detail
        assert (parchment["issue_date"], parchment["backdated"], parchment["issued_kg"]) == ("2026-11-27", True, 15)
        assert "on Shift A · 27 Nov" in too_much.detail
        rows = _history(db, plant, date(2026, 11, 27))["rows"]
        assert len(rows) == 2 and all(row["backdated"] for row in rows)


def _approve_month_end(db, plant, month, rack, counted, approved_at):
    count = start_count(CountCreate(kind="MONTH_END", month=month), db, plant, STORE)
    cid = uuid.UUID(count["id"])
    for index, (code, qty) in enumerate(counted):
        scan_in_count(ScanPayload(rack=str(rack.id), code=code, counted_qty=qty, client_ref=f"m2-{cid}-{index}"), cid, db, plant, STORE)
    finish_rack(cid, str(rack.id), db, plant, STORE)
    finish_rack(cid, "unassigned", db, plant, STORE)
    submit_count(NotePayload(), cid, db, plant, STORE)
    approve_count(NotePayload(), cid, db, plant, OWNER)
    row = db.get(InventoryCertification, cid)
    row.approved_at = approved_at  # the Nov count approved on 1 Dec 10:00 IST
    db.commit()
    return cid


def test_back_dated_issue_entered_after_an_approved_count_is_flagged_and_counts_on_its_day():
    """The reviewer's scenario: Nov count approved 1 Dec 10:00; on 2 Dec Store back-dates an issue to 30 Nov Shift A."""
    ensure_stock_count_and_schedule_schema()
    plant = str(uuid.uuid4())
    with SessionLocal() as db:
        paper = _item(db, plant)
        glue = _item(db, plant, "ADHESIVE", tracking="BULK")
        rack = _rack(db, plant, f"RM-M2-{uuid.uuid4().hex[:4]}")
        coil = _reel(db, plant, paper, 450, at=rack, inward=date(2026, 11, 10))
        coil.physical_form = "COIL"
        lot = _lot(db, plant, glue, 40, at=rack, day=date(2026, 11, 12))
        db.commit()
        approved = datetime(2026, 12, 1, 4, 30)  # 10:00 IST on 1 Dec
        _approve_month_end(db, plant, "2026-11", rack, [(coil.reel_code, 450.0), (lot.batch_no, 40.0)], approved)
        before = month_figures("2026-11", db, plant, OWNER)
        assert before["month_end_count"]["changed_after_count"] is False

        typed = datetime(2026, 12, 2, 5, 30)  # 11:00 IST on 2 Dec
        chosen = IssuedFor(date=date(2026, 11, 30), shift="A")
        with _at(typed), patch("src.routers.reel_issues.emit_audit_event"), patch("src.routers.issue.emit_audit_event"):
            issued = create_reel_issue(ReelIssueCreate(reel_id=coil.id, issued_for=chosen), db, plant, STORE)
            glue_issue = create_issue(IssueCreate(item_id=glue.id, qty=15, issued_for=chosen), db, plant, STORE)
        assert issued.backdated and issued.issue_date == date(2026, 11, 30) and glue_issue.backdated
        row = db.get(ReelIssue, issued.id)
        assert row.created_at == typed and row.created_at > approved

        after = month_figures("2026-11", db, plant, OWNER)
        # Flagged: posted after the approval, dated back into what the count saw.
        assert after["month_end_count"]["changed_after_count"] is True
        changed = {item["item_code"]: item["qty"] for item in after["month_end_count"]["changed_items"]}
        assert changed == {paper.item_code: -450.0, glue.item_code: -15.0}, changed
        assert _row(after, paper)["changed_after_count"] == -450.0
        # The book still counts it on 30 Nov (Shift A), not on the day it was typed in.
        assert _row(after, paper)["issued"] == 450.0 and _row(after, glue)["issued"] == 15.0
        from src.services.stock_control import book_item_sources

        sources = book_item_sources(db, plant, str(paper.id), date(2026, 11, 1), date(2026, 11, 30))["rows"]
        issue_row = next(item for item in sources if item["kind"] == "ISSUED")
        assert issue_row["day"] == "2026-11-30" and issue_row["shift"] == "A" and issue_row["at"].startswith("2026-12-02T05:30")
        history = _history(db, plant, date(2026, 11, 30))["rows"]
        assert {item["shift"] for item in history} == {"A"} and all(item["backdated"] for item in history)
        assert all(item["entered_at"].startswith("2026-12-02T05:30") for item in history)


def test_issue_history_runs_in_business_order():
    plant = str(uuid.uuid4())
    with SessionLocal() as db:
        paper = _item(db, plant)
        coils = [_reel(db, plant, paper, kg, inward=date(2026, 11, 20)) for kg in (100, 110, 120)]
        for coil in coils:
            coil.physical_form = "COIL"
        db.commit()
        with _at(NOW), patch("src.routers.reel_issues.emit_audit_event"):
            # Typed in this order: today's Shift A first, then two back-dated (27 Nov B, then 27 Nov A).
            today = create_reel_issue(ReelIssueCreate(reel_id=coils[0].id), db, plant, STORE)
        with _at(datetime(2026, 11, 29, 4, 40)), patch("src.routers.reel_issues.emit_audit_event"):
            late_b = create_reel_issue(ReelIssueCreate(reel_id=coils[1].id, issued_for=IssuedFor(date=date(2026, 11, 27), shift="B")), db, plant, STORE)
        with _at(datetime(2026, 11, 29, 4, 50)), patch("src.routers.reel_issues.emit_audit_event"):
            late_a = create_reel_issue(ReelIssueCreate(reel_id=coils[2].id, issued_for=IssuedFor(date=date(2026, 11, 27), shift="A")), db, plant, STORE)
        base = {"shift": None, "item_id": None, "item": None, "card": None, "person": None, "kind": "ALL"}
        rows = issue_history(**base, date_from=date(2026, 11, 27), date_to=date(2026, 11, 29), db=db, plant_scope=_scope(plant), current_user=STORE)["rows"]
        assert [row["id"] for row in rows] == [f"reel:{today.id}", f"reel:{late_b.id}", f"reel:{late_a.id}"]


def test_backfill_puts_the_real_entry_time_back_and_is_idempotent():
    plant = str(uuid.uuid4())
    entered = datetime(2026, 11, 29, 4, 30)
    slot = datetime(2026, 11, 27, 14, 29)
    with SessionLocal() as db:
        paper = _item(db, plant)
        glue = _item(db, plant, "ADHESIVE", tracking="BULK")
        lot = _lot(db, plant, glue, 30, day=date(2026, 11, 20))
        reel = _reel(db, plant, paper, 200, inward=date(2026, 11, 20))
        # Rows written by the first R1 build: created_at was the chosen shift's moment.
        issue = ReelIssue(plant_id=uuid.UUID(plant), reel_id=reel.id, issue_section="WINDER_SECTION", shift="A", issue_date=date(2026, 11, 27),
                          issued_weight_kg=200, consumed_weight_kg=200, remaining_weight_kg=0, status=ReelIssueStatus.CLOSED, issue_mode="FLOOR",
                          created_at=slot, entered_at=entered, backdated=True, backdated_by=STORE["sub"])
        txn = StockTransaction(item_id=glue.id, batch_id=lot.id, transaction_type="ISSUE_PRODUCTION", qty_change=-5, reference_type="INTERNAL",
                               reference_id=uuid.uuid4(), plant_id=plant, stock_status="UNRESTRICTED", effective_date=date(2026, 11, 27), created_at=slot,
                               movement_metadata={"backdated": True, "entered_at": entered.isoformat(), "shift": "A"})
        odd = StockTransaction(item_id=glue.id, batch_id=lot.id, transaction_type="ISSUE_PRODUCTION", qty_change=-1, reference_type="INTERNAL",
                               reference_id=uuid.uuid4(), plant_id=plant, stock_status="UNRESTRICTED", effective_date=date(2026, 11, 27), created_at=slot,
                               movement_metadata={"backdated": True, "entered_at": "not a time"})
        db.add_all([issue, txn, odd])
        db.commit()
        ids = (issue.id, txn.id, odd.id)
    # The repair runs once, on the first boot after the upgrade (a marker keeps later boots from re-scanning).
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM inventory_runtime_markers WHERE marker = 'm2_backdated_entry_time_2026_11_29'"))
    for _ in range(2):  # idempotent
        ensure_runtime_schema()
        with SessionLocal() as db:
            issue, txn, odd = db.get(ReelIssue, ids[0]), db.get(StockTransaction, ids[1]), db.get(StockTransaction, ids[2])
            assert issue.created_at == entered
            assert (txn.created_at, txn.effective_at, txn.effective_date) == (entered, slot, date(2026, 11, 27))
            assert odd.created_at == slot  # a bad stored entry time is left alone
    with engine.begin() as connection:
        assert connection.execute(text("SELECT count(*) FROM reel_issues WHERE backdated AND created_at < entered_at")).scalar() == 0


def test_same_day_issue_sorts_after_its_inward_and_the_invented_day_end_is_repaired():
    """Review N-C: inward 100 at 04:00, issue 60 at 08:30 the same day. An older boot backfill set the inward's
    empty effective_at to 23:59:59, so the ledger read -60 then 40. Now a current-shift issue writes no
    effective_at, the backfill invents none, and the one-off repair clears the invented value. A back-dated issue
    keeps its shift moment and still counts on its chosen day."""
    from src.services.stock_calc import get_item_ledger

    plant = str(uuid.uuid4())
    with SessionLocal() as db:
        glue = _item(db, plant, "ADHESIVE", tracking="BULK")
        older = _lot(db, plant, glue, 30, day=date(2026, 11, 20))
        today = _lot(db, plant, glue, 100, day=date(2026, 11, 29))
        inwards = db.query(StockTransaction).filter(StockTransaction.item_id == glue.id, StockTransaction.transaction_type == TransactionType.INWARD).all()
        for txn in inwards:
            txn.created_at = datetime(2026, 11, 19, 6, 0) if txn.batch_id == older.id else datetime(2026, 11, 28, 22, 30)  # 04:00 IST on 29 Nov
        db.commit()
        with _at(datetime(2026, 11, 29, 3, 0)), patch("src.routers.issue.emit_audit_event"):  # 08:30 IST, Shift A of 29 Nov
            now_issue = create_issue(IssueCreate(item_id=glue.id, batch_id=today.id, qty=60), db, plant, STORE)
        with _at(NOW), patch("src.routers.issue.emit_audit_event"):
            back = create_issue(IssueCreate(item_id=glue.id, batch_id=older.id, qty=10, issued_for=IssuedFor(date=date(2026, 11, 27), shift="A")), db, plant, STORE)
        assert back.backdated is True and now_issue.backdated is False
        issues = {txn.effective_date: txn for txn in db.query(StockTransaction).filter(
            StockTransaction.item_id == glue.id, StockTransaction.transaction_type == TransactionType.ISSUE_PRODUCTION).all()}
        assert issues[date(2026, 11, 29)].effective_at is None  # current shift: no invented moment
        assert issues[date(2026, 11, 27)].effective_at == datetime(2026, 11, 27, 14, 29)  # back-dated: the shift's moment

        # What an older boot did: every empty effective_at became the business day's 23:59:59.
        for txn in [*inwards, issues[date(2026, 11, 27)]]:  # (a back-dated row of the first R1 build had it too)
            db.refresh(txn)
            txn.effective_at = datetime.combine(txn.effective_date, datetime.min.time()).replace(hour=23, minute=59, second=59)
        db.commit()
        before = [row["running_balance"] for row in reversed(get_item_ledger(str(glue.id), db))]
        assert before == [30.0, 20.0, -40.0, 60.0]  # the reviewer's negative running balance
        ids = [txn.id for txn in inwards]
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM inventory_runtime_markers WHERE marker = 'nc_no_invented_day_end_2026_11_29'"))
    for _ in range(2):  # runs once, and a second boot invents nothing
        ensure_runtime_schema()
        with SessionLocal() as db:
            assert all(db.get(StockTransaction, txn_id).effective_at is None for txn_id in ids)
            ledger = list(reversed(get_item_ledger(str(glue.id), db)))
            assert [(row["date"], row["qty_change"], row["running_balance"]) for row in ledger] == [
                ("2026-11-20", 30.0, 30.0), ("2026-11-27", -10.0, 20.0), ("2026-11-29", 100.0, 120.0), ("2026-11-29", -60.0, 60.0)]
            assert db.query(StockTransaction).filter(StockTransaction.item_id == glue.id, StockTransaction.transaction_type == TransactionType.ISSUE_PRODUCTION,
                                                     StockTransaction.effective_date == date(2026, 11, 27)).one().effective_at == datetime(2026, 11, 27, 14, 29)
    with engine.begin() as connection:
        assert connection.execute(text("SELECT count(*) FROM inventory_runtime_markers WHERE marker LIKE '%2026_11_29'")).scalar() == 2
