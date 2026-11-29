"""Incoming QC: a saved decision locks (client 29 Nov 2026), on live PostgreSQL.

Once a lot is accepted, held or rejected the bill shows it read-only with who and when. A second decision
without ``change`` is refused (409), so a stale tab cannot override it. Change decision is for QC, the plant
head and the owner, needs a QC_DECISION_CHANGE reason and only moves a lot to Hold or Reject: Accepted → Hold /
Reject, Held → Reject, Rejected → Hold (QC and the owner only). It never accepts. A held lot is accepted only by
a re-test on the sheet with fresh readings (the pre-29 Nov path): in band releases it, out of band keeps it held.
Returned, conceded and issued lots never change.
"""
import os
import uuid
from unittest.mock import patch

import pytest
from fastapi import HTTPException

if "procurement_test" not in os.environ.get("DATABASE_URL", ""):
    pytest.skip("Requires isolated procurement_test PostgreSQL database", allow_module_level=True)

from pydantic import ValidationError

from src.database import SessionLocal
from src.models import InventoryQualityConcession, InventoryQualityHold, InventoryQualityInspection, PaperReel
from src.routers.incoming_bills import DecisionChange, change_incoming_decision
from src.routers.quality import SupplierReturnCreate, return_rejected_lot_to_supplier
from src.routers.reel_issues import ReelIssueCreate, create_reel_issue

from test_incoming_bill_weight_postgres import HEAD, PLANT, QC, _grn, _item, _key, _lots, _po, _row, _save, setup_module  # noqa: F401

INWARD = {"sub": "inward.qc@example.com", "roles": ["InwardQC"], "actual_roles": ["InwardQC"], "token": ""}
STORE = {"sub": "store@example.com", "roles": ["Store"], "actual_roles": ["Store"], "token": ""}
OWNER = {"sub": "owner@example.com", "roles": ["Owner"], "actual_roles": ["Owner"], "token": ""}


def _change(db, receipt, lot, decision, user, **extra):
    body = {"entity_type": lot["entity_type"], "entity_id": lot["entity_id"], "decision": decision,
            "change_reason_code": extra.pop("why", "QD-WRONG-ENTRY"), "base_inspection_id": (lot.get("last_inspection") or {}).get("id") or "",
            "idempotency_key": f"chg-{uuid.uuid4().hex}", **extra}
    return change_incoming_decision(_key(receipt), DecisionChange(**body), db, PLANT, user)


def _refused(call, status, text=None):
    with pytest.raises(HTTPException) as error:
        call()
    assert error.value.status_code == status, error.value.detail
    if text:
        assert text in str(error.value.detail), error.value.detail
    return error.value.detail


def test_accepted_lot_locks_and_only_a_lead_changes_it_with_a_reason():
    with SessionLocal() as db:
        po = _po(db, _item(db))
        receipt = _grn(db, po, [1000, 800])
        first, second = _lots(db, receipt)
        saved = _save(db, receipt, [_row(first, 1000), _row(second, 800)])
        assert all(row["ok"] for row in saved["rows"]), saved["rows"]
        lot = next(row for row in _lots(db, receipt) if row["entity_id"] == first["entity_id"])
        assert lot["decided"] is True and lot["decision"]["kind"] == "ACCEPT"
        assert lot["decision"]["words"] == "Accepted · usable" and lot["decision"]["by"] == QC["sub"] and lot["decision"]["at"]
        assert lot["can_change_to"] == ["HOLD", "REJECT"] and lot["change_blocked"] is None

        # A stale tab (or "Accept all") sending a decision again: refused, nothing changes.
        again = _save(db, receipt, [_row(lot, None, "HOLD", reason_code="IQ-OTHER", reason_note="stale tab",
                                         base_inspection_id=lot["last_inspection"]["id"])])
        assert again["rows"][0]["ok"] is False and again["rows"][0]["status_code"] == 409
        assert "already decided: Accepted · usable" in again["rows"][0]["message"]
        # change=true without a lead's role, or without a reason, is refused too.
        sneaky = _save(db, receipt, [_row(lot, None, "HOLD", change=True, change_reason_code="QD-OTHER", change_reason_note="reject it",
                                          reason_code="IQ-OTHER", reason_note="by inward", base_inspection_id=lot["last_inspection"]["id"])], user=INWARD)
        assert sneaky["rows"][0]["status_code"] == 403
        _refused(lambda: _change(db, receipt, lot, "HOLD", INWARD, reason_code="IQ-OTHER", reason_note="hold it"), 403)
        _refused(lambda: _change(db, receipt, lot, "HOLD", QC, why="BAD-CODE", reason_code="IQ-OTHER", reason_note="hold it"), 422)
        with pytest.raises(ValidationError):
            _change(db, receipt, lot, "ACCEPT", QC)
        assert db.get(PaperReel, uuid.UUID(lot["entity_id"])).stock_status == "UNRESTRICTED"

        # The plant head holds it with a reason; the decision shows who changed it.
        held = _change(db, receipt, lot, "HOLD", HEAD, reason_code="IQ-OTHER", reason_note="floor found a wet core")
        assert held["rows"][0]["ok"] and held["rows"][0]["message"] == "Decision changed: Accepted · usable → Held"
        db.expire_all()
        assert db.get(PaperReel, uuid.UUID(lot["entity_id"])).stock_status == "QC_HOLD"
        now = next(row for row in _lots(db, receipt) if row["entity_id"] == lot["entity_id"])
        assert now["decision"]["kind"] == "HOLD" and now["decision"]["by"] == HEAD["sub"] and now["decision"]["changed"] is True
        assert now["can_change_to"] == ["REJECT"] and now["can_retest"] is True

        # Hold → Accept is never a change (the reviewer's case: no readings, PASS, released).
        sneaky = _save(db, receipt, [_row(now, None, "ACCEPT", change=True, change_reason_code="QD-RETEST", close_holds=True,
                                          base_inspection_id=now["last_inspection"]["id"])], user=OWNER)
        assert sneaky["rows"][0]["status_code"] == 409 and "only to Hold or Reject" in sneaky["rows"][0]["message"]
        # A re-test with no readings is no re-test.
        empty = _save(db, receipt, [_row(now, None, "ACCEPT", base_inspection_id=now["last_inspection"]["id"])])
        assert empty["rows"][0]["status_code"] == 422 and "needs fresh readings" in empty["rows"][0]["message"]
        db.expire_all()
        assert db.get(PaperReel, uuid.UUID(lot["entity_id"])).stock_status == "QC_HOLD"

        # The re-test on the sheet: fresh in-band readings release it.
        back = _save(db, receipt, [_row(now, None, "ACCEPT", readings={"gsm": "230"}, base_inspection_id=now["last_inspection"]["id"])])
        assert back["rows"][0]["ok"] and back["rows"][0]["released"] is True and back["rows"][0]["retest"] is True, back["rows"]
        db.expire_all()
        assert db.get(PaperReel, uuid.UUID(lot["entity_id"])).stock_status == "UNRESTRICTED"


def test_rejected_can_go_back_to_hold_and_an_issued_reel_never_changes():
    with SessionLocal() as db:
        po = _po(db, _item(db))
        receipt = _grn(db, po, [900, 700])
        first, second = _lots(db, receipt)
        _save(db, receipt, [_row(first, None, "REJECT", reason_code="IQ-OTHER", reason_note="torn edges"), _row(second, 700)])
        rejected = next(row for row in _lots(db, receipt) if row["entity_id"] == first["entity_id"])
        assert rejected["decision"]["words"] == "Rejected" and rejected["can_change_to"] == ["HOLD"]
        assert rejected["change_roles"] == {"HOLD": ["Admin", "Owner", "QC"]} and rejected["can_retest"] is False
        # The plant head may hold or reject, not take a rejected lot back to Hold; Accept is no target at all.
        _refused(lambda: _change(db, receipt, rejected, "HOLD", HEAD, reason_code="IQ-OTHER", reason_note="plant head"), 403, "Only QC or the owner")
        refused = _save(db, receipt, [_row(rejected, None, "ACCEPT", change=True, change_reason_code="QD-RETEST",
                                           base_inspection_id=rejected["last_inspection"]["id"])], user=OWNER)
        assert refused["rows"][0]["status_code"] == 409
        moved = _change(db, receipt, rejected, "HOLD", QC, reason_code="IQ-OTHER", reason_note="supplier asked for a re-check")
        assert moved["rows"][0]["ok"]
        db.expire_all()
        assert db.get(PaperReel, uuid.UUID(first["entity_id"])).stock_status == "QC_HOLD"

        accepted = next(row for row in _lots(db, receipt) if row["entity_id"] == second["entity_id"])
        with patch("src.routers.reel_issues.emit_audit_event"):
            create_reel_issue(ReelIssueCreate(reel_id=uuid.UUID(accepted["entity_id"])), db, PLANT, STORE)
        issued = next(row for row in _lots(db, receipt) if row["entity_id"] == second["entity_id"])
        assert "already issued to the floor" in issued["change_blocked"]
        _refused(lambda: _change(db, receipt, issued, "HOLD", HEAD, reason_code="IQ-OTHER", reason_note="too late"), 409, "already issued")


def _hold_out_of_band(db, receipt, lot, gsm="300"):
    saved = _save(db, receipt, [_row(lot, lot.get("bill_qty"), "ACCEPT", readings={"gsm": gsm}, reason_code="IQ-OTHER", reason_note="gsm high")])
    assert saved["rows"][0]["ok"] and saved["rows"][0]["released"] is False, saved["rows"]
    return next(row for row in _lots(db, receipt) if row["entity_id"] == lot["entity_id"])


def test_held_out_of_band_retest_decides_and_change_cannot_release():
    with SessionLocal() as db:
        po = _po(db, _item(db))
        receipt = _grn(db, po, [1000, 900])
        first, second = _lots(db, receipt)
        held = _hold_out_of_band(db, receipt, first)
        reel_id = uuid.UUID(held["entity_id"])
        assert held["decision"]["kind"] == "HOLD" and held["can_retest"] is True and held["retest_checks"] == ["gsm"]
        assert held["can_change_to"] == ["REJECT"] and len(held["inspection_holds"]) == 1
        base = held["last_inspection"]["id"]

        # The reviewer's case: Change → Accept with QD-RETEST and no readings. Refused at the door and in the service.
        with pytest.raises(ValidationError):
            _change(db, receipt, held, "ACCEPT", HEAD, why="QD-RETEST")
        for user in (HEAD, QC, OWNER):
            row = _save(db, receipt, [_row(held, None, "ACCEPT", change=True, change_reason_code="QD-RETEST", close_holds=True,
                                           reason_code="IQ-OTHER", reason_note="retest", base_inspection_id=base)], user=user)["rows"][0]
            assert row["ok"] is False and row["status_code"] == 409, row
        db.expire_all()
        assert db.get(PaperReel, reel_id).stock_status == "QC_HOLD"
        assert not db.query(InventoryQualityInspection).filter_by(entity_id=reel_id, status="PASS").count()

        # A re-test must read the failed check again; other checks alone are not a re-test.
        partial = _save(db, receipt, [_row(held, None, "ACCEPT", readings={"caliper": "0.5"}, base_inspection_id=base)])["rows"][0]
        assert partial["status_code"] == 422 and "GSM" in partial["message"]
        # Reject is a change with a reason, not a re-test.
        assert _save(db, receipt, [_row(held, None, "REJECT", readings={"gsm": "300"}, reason_code="IQ-OTHER", reason_note="reject it",
                                        base_inspection_id=base)])["rows"][0]["status_code"] == 409

        # Still out of band: a reason is needed, and it stays held (even with "close the earlier hold" ticked).
        no_reason = _save(db, receipt, [_row(held, None, "ACCEPT", readings={"gsm": "290"}, base_inspection_id=base)])["rows"][0]
        assert no_reason["status_code"] == 422 and "out of band" in no_reason["message"]
        still = _save(db, receipt, [_row(held, None, "ACCEPT", readings={"gsm": "290"}, close_holds=True, reason_code="IQ-OTHER",
                                         reason_note="still high", base_inspection_id=base)])["rows"][0]
        assert still["ok"] and still["released"] is False and still["message"] == "Re-test out of band · still held", still
        db.expire_all()
        assert db.get(PaperReel, reel_id).stock_status == "QC_HOLD"
        held = next(row for row in _lots(db, receipt) if row["entity_id"] == held["entity_id"])
        assert held["can_retest"] is True and held["last_inspection"]["status"] == "FAIL"

        # In band with "close the earlier hold": released, every inspection hold closed.
        ok = _save(db, receipt, [_row(held, None, "ACCEPT", readings={"gsm": "240"}, close_holds=True, reason_code="IQ-OTHER",
                                      reason_note="re-test in band", base_inspection_id=held["last_inspection"]["id"])])["rows"][0]
        assert ok["ok"] and ok["released"] is True and ok["message"] == "Re-test in band · released for issue", ok
        db.expire_all()
        assert db.get(PaperReel, reel_id).stock_status == "UNRESTRICTED"
        assert not db.query(InventoryQualityHold).filter_by(entity_id=reel_id, status="HOLD").count()
        accepted = next(row for row in _lots(db, receipt) if row["entity_id"] == held["entity_id"])
        # Accepted again, so locked again: no second re-test, only Hold / Reject by change.
        assert accepted["decision"]["kind"] == "ACCEPT" and accepted["can_retest"] is False and accepted["can_change_to"] == ["HOLD", "REJECT"]
        again = _save(db, receipt, [_row(accepted, None, "ACCEPT", readings={"gsm": "240"}, base_inspection_id=accepted["last_inspection"]["id"])])["rows"][0]
        assert again["status_code"] == 409 and "already decided" in again["message"]

        # Held → Reject by the plant head, with a reason.
        other = _hold_out_of_band(db, receipt, second)
        _refused(lambda: _change(db, receipt, other, "REJECT", INWARD, reason_code="IQ-OTHER", reason_note="not mine"), 403)
        moved = _change(db, receipt, other, "REJECT", HEAD, reason_code="IQ-OTHER", reason_note="supplier agrees")
        assert moved["rows"][0]["ok"] and moved["rows"][0]["message"] == "Decision changed: Held → Rejected"


def test_rejected_to_hold_roles_then_retest_and_returned_or_conceded_lots_stay():
    with SessionLocal() as db:
        po = _po(db, _item(db))
        receipt = _grn(db, po, [800, 700, 600])
        first, second, third = _lots(db, receipt)
        saved = _save(db, receipt, [_row(first, None, "REJECT", reason_code="IQ-OTHER", reason_note="torn edges"),
                                    _row(second, None, "REJECT", reason_code="IQ-OTHER", reason_note="wet core")])
        assert all(row["ok"] for row in saved["rows"]), saved["rows"]
        lots = {row["entity_id"]: row for row in _lots(db, receipt)}
        # Owner: Rejected → Hold; then the re-test (no failed check on record: every measured check, here GSM) decides.
        held = _change(db, receipt, lots[first["entity_id"]], "HOLD", OWNER, reason_code="IQ-OTHER", reason_note="second look")
        assert held["rows"][0]["ok"]
        now = next(row for row in _lots(db, receipt) if row["entity_id"] == first["entity_id"])
        assert now["can_retest"] is True and now["retest_checks"] == ["gsm"] and now["can_change_to"] == ["REJECT"]
        assert now["retest_roles"] == ["Admin", "Owner", "QC"] and now["retest_all"] is True
        weighed = _save(db, receipt, [_row(now, 800, "ACCEPT", readings={"gsm": "235"}, base_inspection_id=now["last_inspection"]["id"])])["rows"][0]
        assert weighed["ok"] and weighed["released"] is True, weighed

        # Returned to the supplier: nothing changes any more.
        with patch("src.routers.quality.emit_audit_event", create=True):
            return_rejected_lot_to_supplier(SupplierReturnCreate(entity_type="REEL", entity_id=uuid.UUID(second["entity_id"]), reason_code="RM-RETURN"),
                                            db, PLANT, OWNER)
        returned = next(row for row in _lots(db, receipt) if row["entity_id"] == second["entity_id"])
        assert returned["can_change_to"] == [] and returned["can_retest"] is False
        _refused(lambda: _change(db, receipt, returned, "HOLD", OWNER, reason_code="IQ-OTHER", reason_note="look again"), 409, "returned to the supplier")

        # Conceded: the decision stays as it is.
        conceded = _hold_out_of_band(db, receipt, third)
        reel = db.get(PaperReel, uuid.UUID(conceded["entity_id"]))
        db.add(InventoryQualityConcession(plant_id=PLANT, inspection_id=uuid.UUID(conceded["last_inspection"]["id"]), entity_type="REEL",
                                          entity_id=reel.id, reason="Owner concession", approved_by=OWNER["sub"]))
        reel.stock_status = "CONCESSION"
        db.commit()
        after = next(row for row in _lots(db, receipt) if row["entity_id"] == conceded["entity_id"])
        assert after["can_change_to"] == [] and after["can_retest"] is False and "concession" in after["change_blocked"]
        _refused(lambda: _change(db, receipt, after, "HOLD", OWNER, reason_code="IQ-OTHER", reason_note="look again"), 409, "concession")


FULL_PROFILE = {"status": "approved", "revision": 1, "parameters": [
    {"code": "gsm", "label": "GSM", "input_type": "number", "min": 200, "max": 260},
    {"code": "moisture_pct", "label": "Moisture", "input_type": "number", "min": 6, "max": 9},
    {"code": "width_mm", "label": "Paper width", "input_type": "number", "record_only": True},
    {"code": "remark", "label": "Remark", "input_type": "text"},
    {"code": "reel_weight_kg", "label": "Reel weight", "required": True},
]}


def test_change_hold_is_released_only_by_qc_or_owner_after_every_measured_check():
    """Review 29 Nov 2026 (N-A): QC moved a reel Accept → Hold; Inward QC sent Accept with one record-only reading
    and close_holds and the reel was released. Now Inward QC sees it read-only, and QC's re-test needs every
    measured check (GSM and Moisture; width is record-only, remark is text)."""
    from src.models import ItemMaster
    from src.routers.quality import QualityInspectionCreate, record_quality_inspection

    with SessionLocal() as db:
        item = ItemMaster(item_code=f"FULL-{uuid.uuid4().hex[:8]}", name="Kraft full profile", type="RAW_PAPER", tracking_mode="REEL",
                          uom="KG", plant_id=PLANT, active="true", quality_profile=FULL_PROFILE)
        db.add(item)
        db.commit()
        po = _po(db, item)
        receipt = _grn(db, po, [1000, 900])
        first, second = _lots(db, receipt)
        saved = _save(db, receipt, [_row(first, 1000, readings={"gsm": "230", "moisture_pct": "7"}), _row(second, 900, readings={"gsm": "231"})])
        assert all(row["ok"] and row["released"] for row in saved["rows"]), saved["rows"]
        lots = {row["entity_id"]: row for row in _lots(db, receipt)}
        held = _change(db, receipt, lots[first["entity_id"]], "HOLD", QC, why="QD-FLOOR-COMPLAINT", reason_code="IQ-OTHER", reason_note="floor complaint")
        assert held["rows"][0]["ok"], held["rows"]
        now = next(row for row in _lots(db, receipt) if row["entity_id"] == first["entity_id"])
        reel_id = uuid.UUID(now["entity_id"])
        assert now["can_retest"] is True and now["retest_checks"] == ["gsm", "moisture_pct"] and now["retest_all"] is True
        assert now["retest_roles"] == ["Admin", "Owner", "QC"]
        assert now["retest_locked_note"].startswith("Held by ") and now["retest_locked_note"].endswith("Only QC or the owner can release it after a re-test.")
        base = now["last_inspection"]["id"]

        # The reviewer's case: Inward QC, one record-only reading, close the hold. Refused, with the sentence.
        sneak = _save(db, receipt, [_row(now, None, "ACCEPT", readings={"width_mm": "850"}, close_holds=True, reason_code="IQ-OTHER",
                                         reason_note="retest", base_inspection_id=base)], user=INWARD)["rows"][0]
        assert sneak["ok"] is False and sneak["status_code"] == 403 and "Only QC or the owner can release it" in sneak["message"], sneak
        # Every check typed does not help Inward QC either.
        full = _save(db, receipt, [_row(now, None, "ACCEPT", readings={"gsm": "230", "moisture_pct": "7"}, close_holds=True, reason_code="IQ-OTHER",
                                        reason_note="retest", base_inspection_id=base)], user=INWARD)["rows"][0]
        assert full["status_code"] == 403, full
        # Nor the generic inspection endpoint (any desk).
        with pytest.raises(HTTPException) as direct:
            record_quality_inspection(QualityInspectionCreate(entity_type="REEL", entity_id=reel_id, source="INWARD",
                                                              readings={"gsm": "230", "moisture_pct": "7"}),
                                      db, PLANT, INWARD, commit=False)
        assert direct.value.status_code == 403 and "Only QC or the owner" in str(direct.value.detail)
        with pytest.raises(HTTPException) as one_check:
            record_quality_inspection(QualityInspectionCreate(entity_type="REEL", entity_id=reel_id, source="INWARD", readings={"width_mm": "850"}),
                                      db, PLANT, QC, commit=False)
        assert one_check.value.status_code == 422 and "GSM, Moisture" in str(one_check.value.detail)
        db.rollback()
        db.expire_all()
        assert db.get(PaperReel, reel_id).stock_status == "QC_HOLD"

        # QC with one reading: names the missing check.
        partial = _save(db, receipt, [_row(now, None, "ACCEPT", readings={"gsm": "230"}, close_holds=True, reason_code="IQ-OTHER",
                                           reason_note="retest", base_inspection_id=base)])["rows"][0]
        assert partial["status_code"] == 422 and "Moisture" in partial["message"], partial
        # QC with every measured check in band: the evaluation releases it.
        ok = _save(db, receipt, [_row(now, None, "ACCEPT", readings={"gsm": "232", "moisture_pct": "7.5"}, close_holds=True, reason_code="IQ-OTHER",
                                      reason_note="re-test in band", base_inspection_id=base)])["rows"][0]
        assert ok["ok"] and ok["released"] is True and ok["message"] == "Re-test in band · released for issue", ok
        db.expire_all()
        assert db.get(PaperReel, reel_id).stock_status == "UNRESTRICTED"

        # A hold by an out-of-band reading keeps its rule: the failed check only, and Inward QC may re-test it.
        receipt2 = _grn(db, po, [800])
        (lone,) = _lots(db, receipt2)
        saved = _save(db, receipt2, [_row(lone, 800, "ACCEPT", readings={"gsm": "300"}, reason_code="IQ-OTHER", reason_note="gsm high")], user=INWARD)
        assert saved["rows"][0]["ok"] and saved["rows"][0]["released"] is False, saved["rows"]
        out = next(row for row in _lots(db, receipt2) if row["entity_id"] == lone["entity_id"])
        assert out["retest_checks"] == ["gsm"] and out["retest_roles"] is None and out["retest_locked_note"] is None and out["retest_all"] is False
        again = _save(db, receipt2, [_row(out, None, "ACCEPT", readings={"gsm": "240"}, close_holds=True, reason_code="IQ-OTHER",
                                          reason_note="re-test in band", base_inspection_id=out["last_inspection"]["id"])], user=INWARD)["rows"][0]
        assert again["ok"] and again["released"] is True, again
