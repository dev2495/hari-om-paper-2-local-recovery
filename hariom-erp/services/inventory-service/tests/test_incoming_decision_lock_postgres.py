"""Incoming QC: a saved decision locks (client 29 Nov 2026), on live PostgreSQL.

Once a lot is accepted, held or rejected the bill shows it read-only with who and when. A second decision
without ``change`` is refused (409), so a stale tab cannot override it. Change decision is for QC, the plant
head and the owner, needs a QC_DECISION_CHANGE reason, moves Accept → Hold / Reject, Hold → Accept and
Reject → Hold, and is refused once the reel is issued.
"""
import os
import uuid
from unittest.mock import patch

import pytest
from fastapi import HTTPException

if "procurement_test" not in os.environ.get("DATABASE_URL", ""):
    pytest.skip("Requires isolated procurement_test PostgreSQL database", allow_module_level=True)

from src.database import SessionLocal
from src.models import PaperReel
from src.routers.incoming_bills import DecisionChange, change_incoming_decision
from src.routers.reel_issues import ReelIssueCreate, create_reel_issue

from test_incoming_bill_weight_postgres import HEAD, PLANT, QC, _grn, _item, _key, _lots, _po, _row, _save, setup_module  # noqa: F401

INWARD = {"sub": "inward.qc@example.com", "roles": ["InwardQC"], "actual_roles": ["InwardQC"], "token": ""}
STORE = {"sub": "store@example.com", "roles": ["Store"], "actual_roles": ["Store"], "token": ""}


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
        sneaky = _save(db, receipt, [_row(lot, None, "HOLD", change=True, change_reason_code="QD-OTHER", change_reason_note="x",
                                          reason_code="IQ-OTHER", reason_note="by inward", base_inspection_id=lot["last_inspection"]["id"])], user=INWARD)
        assert sneaky["rows"][0]["status_code"] == 403
        _refused(lambda: _change(db, receipt, lot, "HOLD", INWARD, reason_code="IQ-OTHER", reason_note="hold it"), 403)
        _refused(lambda: _change(db, receipt, lot, "HOLD", QC, why="BAD-CODE", reason_code="IQ-OTHER", reason_note="hold it"), 422)
        _refused(lambda: _change(db, receipt, lot, "ACCEPT", QC), 409, "can move to Hold or Reject")
        assert db.get(PaperReel, uuid.UUID(lot["entity_id"])).stock_status == "UNRESTRICTED"

        # The plant head holds it with a reason; the decision shows who changed it.
        held = _change(db, receipt, lot, "HOLD", HEAD, reason_code="IQ-OTHER", reason_note="floor found a wet core")
        assert held["rows"][0]["ok"] and held["rows"][0]["message"] == "Decision changed: Accepted · usable → Held"
        db.expire_all()
        assert db.get(PaperReel, uuid.UUID(lot["entity_id"])).stock_status == "QC_HOLD"
        now = next(row for row in _lots(db, receipt) if row["entity_id"] == lot["entity_id"])
        assert now["decision"]["kind"] == "HOLD" and now["decision"]["by"] == HEAD["sub"] and now["decision"]["changed"] is True
        assert now["can_change_to"] == ["ACCEPT", "REJECT"]

        # Hold → Accept by QC: usable again.
        back = _change(db, receipt, now, "ACCEPT", QC)
        assert back["rows"][0]["ok"] and back["rows"][0]["released"] is True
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
