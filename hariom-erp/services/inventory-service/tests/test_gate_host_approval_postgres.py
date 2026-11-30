"""Visitors: the host approves before Let in (30 Nov 2026, plan §10, Stream C) on PostgreSQL.

Check-in asks the host at once; Let in is refused until approved (plant head override with a reason); the
department host's first answer wins; reminders at 3 min and the plant head at 6 min, once each; phone approval
logged; Delivery needs no approval; invites work in their window, once; a pass dies at Out; the host never
sees the visitor's mobile; My visitors is closed to a Watchman-only login."""
import json
import os
import uuid
from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException

if "procurement_test" not in os.environ.get("DATABASE_URL", ""):
    pytest.skip("Requires isolated procurement_test PostgreSQL database", allow_module_level=True)

from sqlalchemy import text

from src.database import Base, SessionLocal, engine
from src.main import ensure_runtime_schema
from src.models_gate import GateNoticeLog, GateVisit
from src.routers import gate as api
from src.routers import gate_host as host_api
from src.services import gate as svc
from src.services import gate_visits as gv

PLANT = str(uuid.uuid4())
WATCHMAN = {"sub": "gate1@example.com", "roles": ["Watchman"], "token": ""}
HEAD = {"sub": "plant.head@example.com", "roles": ["PlantManager"], "token": ""}
OWNER = {"sub": "owner@example.com", "roles": ["Owner"], "token": ""}
YASH = {"sub": "yash@example.com", "user_id": str(uuid.uuid4()), "roles": ["Sales"], "token": ""}
RAKESH = {"sub": "rakesh@example.com", "user_id": str(uuid.uuid4()), "roles": ["Store"], "token": ""}
SURESH = {"sub": "suresh@example.com", "user_id": str(uuid.uuid4()), "roles": ["Store"], "token": ""}
PLANNER = {"sub": "planner@example.com", "user_id": str(uuid.uuid4()), "roles": ["Planner"], "token": ""}


def setup_module() -> None:
    Base.metadata.create_all(engine)
    ensure_runtime_schema()


def _gate(db):
    gate = svc.create_gate(db, PLANT, code=f"G{uuid.uuid4().hex[:4].upper()}", name="Main gate", direction="BOTH", actor="owner@example.com")
    db.commit()
    return gate


def _outbox(db, event_type, entity_id=None):
    rows = db.execute(text("SELECT body FROM audit_outbox ORDER BY occurred_at")).fetchall()
    bodies = [json.loads(row[0]) if isinstance(row[0], str) else row[0] for row in rows]
    return [body for body in bodies if body.get("event_type") == event_type and (entity_id is None or body.get("entity_id") == str(entity_id))]


def _mobile():
    return f"9{uuid.uuid4().int % 10**9:09d}"


def _check_in(db, gate, *, host=YASH, department=None, purpose=("VP-MEETING", "Meeting")):
    fields = {"host_department_key": department} if department else {"host_user_id": host["user_id"], "host_name": "Yash Agarwal",
                                                                     "host_email": host["sub"], "host_department_key": "SALES"}
    body = api.PublicVisitIn(request_id=uuid.uuid4(), mobile=_mobile(), name="Anil Mehta", company="Mehta Engineering", purpose_code=purpose[0],
                             purpose_label=purpose[1], people=2, safety_ack=True, **fields)
    made = api.public_check_in(gate.qr_token, body, db=db)
    return made, db.query(GateVisit).filter(GateVisit.pass_token == made["pass_token"]).one()


def _back(db, visit, minutes):
    visit.arrived_at = datetime.utcnow() - timedelta(minutes=minutes)
    db.commit()


def test_safety_tick_is_required_on_the_visitors_phone():
    with SessionLocal() as db:
        gate = _gate(db)
        body = api.PublicVisitIn(request_id=uuid.uuid4(), mobile=_mobile(), name="Anil", purpose_code="VP-MEETING", purpose_label="Meeting",
                                 host_department_key="SALES")
        with pytest.raises(HTTPException) as refused:
            api.public_check_in(gate.qr_token, body, db=db)
        assert refused.value.status_code == 422 and "safety" in refused.value.detail
        db.rollback()
        form = api.public_gate(gate.qr_token, db=db)
        assert form["safety_rules_en"] and form["safety_rules_hi"]


def test_check_in_asks_the_host_at_once_and_let_in_waits_for_approval():
    with SessionLocal() as db:
        gate = _gate(db)
        made, visit = _check_in(db, gate)
        assert made["pass"]["stage"] == "WAITING_APPROVAL" and visit.flow == 2 and visit.needs_approval and visit.approval_status == "PENDING"
        assert visit.safety_ack_at is not None
        [ask] = _outbox(db, "GATE_VISIT_ASK", visit.id)
        assert ask["notify"]["recipient_user_emails"] == [YASH["sub"]] and ask["notify"]["href"] == f"/my-visitors?visit={visit.id}"
        keys = [button["key"] for button in ask["payload"]["action"]["buttons"]]
        assert keys == ["approve", "approve_gate", "wait_10", "wait_20", "wait_30", "decline", "open"]
        decline = next(b for b in ask["payload"]["action"]["buttons"] if b["key"] == "decline")
        assert decline["reason_category"] == "VISIT_DECLINE"
        # Let in is refused before approval.
        with pytest.raises(HTTPException) as early:
            api.let_in(str(visit.id), api.LetInIn(), db=db, plant_id=PLANT, current_user=WATCHMAN)
        assert early.value.status_code == 409 and "approve" in early.value.detail
        db.rollback()
        desk = api.get_desk(str(gate.id), db=db, plant_id=PLANT, current_user=WATCHMAN)
        row = next(r for r in desk["waiting"] if r["id"] == str(visit.id))
        assert row["can_let_in"] is False and row["approval_status"] == "PENDING" and desk["counts"]["awaiting_approval"] >= 1
        # A stranger cannot answer; the host can.
        with pytest.raises(HTTPException) as stranger:
            host_api.approve_visit(str(visit.id), host_api.ApproveIn(how="SEND_IN"), db=db, plant_id=PLANT, current_user=PLANNER)
        assert stranger.value.status_code == 403
        db.rollback()
        answer = host_api.approve_visit(str(visit.id), host_api.ApproveIn(how="SEND_IN"), db=db, plant_id=PLANT, current_user=YASH)
        assert answer["ok"] and answer["visit"]["approval_status"] == "APPROVED" and "mobile" not in answer["visit"]
        assert api.public_pass(visit.pass_token, db=db)["stage"] == "APPROVED"
        inside = api.let_in(str(visit.id), api.LetInIn(), db=db, plant_id=PLANT, current_user=WATCHMAN)
        assert inside["status"] == "IN" and inside["escort"] == "GUARD"
        [coming] = _outbox(db, "GATE_VISIT_LET_IN", visit.id)
        assert coming["notify"]["recipient_user_emails"] == [YASH["sub"]]
        assert not _outbox(db, "GATE_VISITOR_ARRIVED", visit.id)  # the 7 Nov notice is not sent for a flow-2 visit
        # Visitor with me, meeting over, then out: the pass dies.
        host_api.visitor_with_me(str(visit.id), db=db, plant_id=PLANT, current_user=YASH)
        over = host_api.meeting_over(str(visit.id), db=db, plant_id=PLANT, current_user=YASH)
        assert over["visit"]["meeting_over_at"] and api.public_pass(visit.pass_token, db=db)["stage"] == "MEETING_OVER"
        out = host_api.scan_pass(host_api.ScanIn(code=f"HARIOM|VISIT|{visit.pass_token}"), db=db, plant_id=PLANT, current_user=WATCHMAN)
        assert out["action"] == "OUT"
        public = api.public_pass(visit.pass_token, db=db)
        assert public["status"] == "OUT" and public["pass_code"] is None
        with pytest.raises(HTTPException) as dead:
            host_api.scan_pass(host_api.ScanIn(code=f"HARIOM|VISIT|{visit.pass_token}"), db=db, plant_id=PLANT, current_user=WATCHMAN)
        assert dead.value.status_code == 410
        db.rollback()
        with pytest.raises(HTTPException) as old_scan:
            api.scan_out(api.ScanOut(code=f"HARIOM|VISIT|{visit.pass_token}"), db=db, plant_id=PLANT, current_user=WATCHMAN)
        assert old_scan.value.status_code == 410
        db.rollback()


def test_decline_with_reason_then_the_gate_closes_it_and_override_needs_the_plant_head():
    with SessionLocal() as db:
        gate = _gate(db)
        _, visit = _check_in(db, gate)
        answer = host_api.decline_visit(str(visit.id), host_api.DeclineIn(reason_code="VD-NOT-TODAY"), db=db, plant_id=PLANT, current_user=YASH)
        assert answer["visit"]["approval_status"] == "DECLINED" and answer["visit"]["decline_code"] == "VD-NOT-TODAY"
        assert api.public_pass(visit.pass_token, db=db)["stage"] == "DECLINED"
        with pytest.raises(HTTPException) as refused:
            api.let_in(str(visit.id), api.LetInIn(), db=db, plant_id=PLANT, current_user=WATCHMAN)
        assert refused.value.status_code == 409 and "declined" in refused.value.detail
        db.rollback()
        closed = host_api.close_declined(str(visit.id), host_api.VersionIn(), db=db, plant_id=PLANT, current_user=WATCHMAN)
        assert closed["status"] == "DENIED" and closed["deny_label"].startswith("Declined by host")
        # Override: a watchman cannot, the plant head can with a VISIT_OVERRIDE reason (logged).
        _, other = _check_in(db, gate)
        with pytest.raises(HTTPException) as no_right:
            api.let_in(str(other.id), api.LetInIn(override_code="VO-HOST-UNREACHABLE"), db=db, plant_id=PLANT, current_user=WATCHMAN)
        assert no_right.value.status_code == 403
        db.rollback()
        done = api.let_in(str(other.id), api.LetInIn(override_code="VO-HOST-UNREACHABLE"), db=db, plant_id=PLANT, current_user=HEAD)
        assert done["status"] == "IN" and done["approval_channel"] == "OVERRIDE" and done["override_reason"]
        assert any(event["action"] == "override" for event in done["events"])


def test_department_host_first_answer_wins():
    with SessionLocal() as db:
        gate = _gate(db)
        _, visit = _check_in(db, gate, department="STORES")
        [ask] = _outbox(db, "GATE_VISIT_ASK", visit.id)
        assert set(ask["notify"]["recipient_roles"]) == {"Store", "GRN", "RMIssue"}
        first = host_api.approve_visit(str(visit.id), host_api.ApproveIn(how="AT_GATE"), db=db, plant_id=PLANT, current_user=RAKESH)
        assert first["visit"]["approved_by"] == RAKESH["sub"]
        with pytest.raises(HTTPException) as late:
            host_api.decline_visit(str(visit.id), host_api.DeclineIn(reason_code="VD-IN-MEETING"), db=db, plant_id=PLANT, current_user=SURESH)
        assert late.value.status_code == 409 and "Already approved by rakesh@example.com" in late.value.detail
        db.rollback()
        [told] = _outbox(db, "GATE_VISIT_ANSWERED", visit.id)
        assert "approved by rakesh@example.com" in told["notify"]["title"]
        # "I'll come to the gate" makes the default escort the host.
        inside = api.let_in(str(visit.id), api.LetInIn(), db=db, plant_id=PLANT, current_user=WATCHMAN)
        assert inside["escort"] == "HOST"
        # Goes alone is for regular visitors only.
        _, newcomer = _check_in(db, gate, department="STORES")
        host_api.approve_visit(str(newcomer.id), host_api.ApproveIn(), db=db, plant_id=PLANT, current_user=SURESH)
        with pytest.raises(HTTPException) as alone:
            api.let_in(str(newcomer.id), api.LetInIn(escort="ALONE"), db=db, plant_id=PLANT, current_user=WATCHMAN)
        assert alone.value.status_code == 422
        db.rollback()


def test_reminder_at_3_and_plant_head_at_6_minutes_once_each_and_phone_approval():
    with SessionLocal() as db:
        gate = _gate(db)
        _, visit = _check_in(db, gate)
        gv.sweep_timers(db)
        db.commit()
        assert not _outbox(db, "GATE_VISIT_REMIND", visit.id)  # not yet: under 3 minutes
        _back(db, visit, 4)
        gv.sweep_timers(db)
        db.commit()
        assert len(_outbox(db, "GATE_VISIT_REMIND", visit.id)) == 1
        [dept] = _outbox(db, "GATE_VISIT_REMIND_DEPT", visit.id)
        assert dept["notify"]["recipient_roles"] == ["Sales"]
        assert not _outbox(db, "GATE_VISIT_ESCALATE", visit.id)
        # A colleague of the host's department may now answer (after the reminder).
        assert gv.may_answer(visit, {"sub": "other.sales@example.com", "roles": ["Sales"]}, svc.settings_for(db, PLANT))
        _back(db, visit, 7)
        gv.sweep_timers(db)
        gv.sweep_timers(db)
        db.commit()
        assert len(_outbox(db, "GATE_VISIT_REMIND", visit.id)) == 1
        [head] = _outbox(db, "GATE_VISIT_ESCALATE", visit.id)
        assert head["notify"]["recipient_roles"] == ["PlantManager"]
        assert db.query(GateNoticeLog).filter(GateNoticeLog.key == str(visit.id)).count() == 2
        # The plant head now sees it in My visitors.
        mine = host_api.get_my_visitors(db=db, plant_id=PLANT, current_user=HEAD)
        assert str(visit.id) in {row["id"] for row in mine["waiting"]}
        # The watchman records the host's yes on the phone: logged "by phone".
        row = host_api.phone_approval(str(visit.id), host_api.PhoneApprovalIn(host_name="Yash Agarwal"), db=db, plant_id=PLANT, current_user=WATCHMAN)
        assert row["approval_channel"] == "PHONE" and row["approved_by_name"] == "Yash Agarwal" and row["can_let_in"]
        assert any(event["action"] == "approved_by_phone" for event in row["events"])
        gv.sweep_timers(db)
        db.commit()
        assert len(_outbox(db, "GATE_VISIT_REMIND", visit.id)) == 1


def test_delivery_needs_no_approval_and_stores_is_told():
    with SessionLocal() as db:
        gate = _gate(db)
        made, visit = _check_in(db, gate, department="STORES", purpose=("VP-DELIVERY", "Delivery"))
        assert not visit.needs_approval and visit.approval_status is None and made["pass"]["stage"] == "AT_GATE"
        assert not _outbox(db, "GATE_VISIT_ASK", visit.id)
        [told] = _outbox(db, "GATE_VISIT_DELIVERY", visit.id)
        assert "Store" in told["notify"]["recipient_roles"]
        inside = api.let_in(str(visit.id), api.LetInIn(), db=db, plant_id=PLANT, current_user=WATCHMAN)
        assert inside["status"] == "IN"


def test_invite_pass_works_in_its_window_once_and_not_the_next_day():
    with SessionLocal() as db:
        gate = _gate(db)
        today = svc.plant_today()
        now_local = svc.local_now()
        start = max(0, now_local.hour - 1)
        body = host_api.InviteBody(request_id=uuid.uuid4(), name="R. Shah", mobile=_mobile(), company="Akshat Papers", expected_date=today,
                                   window_start=f"{start:02d}:00", window_end="23:59", purpose_code="VP-VENDOR", people=1,
                                   host_name="Yash Agarwal", host_department_key="SALES")
        made = host_api.create_invite(body, db=db, plant_id=PLANT, current_user=YASH)
        visit = db.query(GateVisit).filter(GateVisit.id == uuid.UUID(made["visit"]["id"])).one()
        assert visit.status == "EXPECTED" and visit.approval_status == "APPROVED" and visit.approval_channel == "INVITE"
        assert made["pass_path"] == f"/visit/pass/{visit.pass_token}" and "mobile" not in made["visit"]
        mine = host_api.get_my_visitors(db=db, plant_id=PLANT, current_user=YASH)
        assert str(visit.id) in {row["id"] for row in mine["expected"]}
        # A watchman-only login has no My visitors.
        with pytest.raises(HTTPException) as gate_login:
            host_api.get_my_visitors(db=db, plant_id=PLANT, current_user=WATCHMAN)
        assert gate_login.value.status_code == 403
        # Scan in its window: pre-approved, at the gate; Let in tells the host "Your visitor has arrived".
        scanned = host_api.scan_pass(host_api.ScanIn(code=f"HARIOM|VISIT|{visit.pass_token}"), db=db, plant_id=PLANT, current_user=WATCHMAN)
        assert scanned["action"] == "ARRIVED" and scanned["message"].startswith("Pre-approved by Yash Agarwal · today")
        api.let_in(str(visit.id), api.LetInIn(), db=db, plant_id=PLANT, current_user=WATCHMAN)
        [arrived] = _outbox(db, "GATE_VISIT_ARRIVED", visit.id)
        assert arrived["notify"]["title"].startswith("Your visitor has arrived")
        host_api.scan_pass(host_api.ScanIn(code=f"HARIOM|VISIT|{visit.pass_token}"), db=db, plant_id=PLANT, current_user=WATCHMAN)
        with pytest.raises(HTTPException) as second:
            host_api.scan_pass(host_api.ScanIn(code=f"HARIOM|VISIT|{visit.pass_token}"), db=db, plant_id=PLANT, current_user=WATCHMAN)
        assert second.value.status_code == 410
        db.rollback()
        # An invite for tomorrow is refused today, and refused after its day (no-show sweep).
        tomorrow = host_api.InviteBody(request_id=uuid.uuid4(), name="Late Guest", mobile=_mobile(), expected_date=today + timedelta(days=1),
                                       window_start="00:00", window_end="23:59", purpose_code="VP-MEETING")
        later = host_api.create_invite(tomorrow, db=db, plant_id=PLANT, current_user=YASH)
        token = db.query(GateVisit).filter(GateVisit.id == uuid.UUID(later["visit"]["id"])).one().pass_token
        with pytest.raises(HTTPException) as early:
            host_api.scan_pass(host_api.ScanIn(code=f"HARIOM|VISIT|{token}"), db=db, plant_id=PLANT, current_user=WATCHMAN)
        assert early.value.status_code == 409
        db.rollback()
        row = db.query(GateVisit).filter(GateVisit.pass_token == token).one()
        row.expected_date = today - timedelta(days=1)
        db.commit()
        svc.mark_no_shows(db)
        db.commit()
        with pytest.raises(HTTPException) as next_day:
            host_api.scan_pass(host_api.ScanIn(code=f"HARIOM|VISIT|{token}"), db=db, plant_id=PLANT, current_user=WATCHMAN)
        assert next_day.value.status_code == 410
        db.rollback()


def test_host_view_has_no_mobile_and_settings_switch_approval_per_purpose():
    with SessionLocal() as db:
        gate = _gate(db)
        _, visit = _check_in(db, gate)
        mine = host_api.get_my_visitors(db=db, plant_id=PLANT, current_user=YASH)
        row = next(r for r in mine["waiting"] if r["id"] == str(visit.id))
        assert row["can_answer"] and "mobile" not in row and "photo_url" not in row and row["people"] == 2
        assert visit.visitor_name in json.dumps(row)
        current = svc.settings_for(db, PLANT)
        saved = host_api.put_visitor_rules(host_api.VisitorRulesIn(remind_minutes=2, escalate_minutes=5, approval_off_purposes=["VP-DELIVERY", "VP-SERVICE"],
                                                                   expected_version=current.version), db=db, plant_id=PLANT, current_user=OWNER)
        assert saved["remind_minutes"] == 2 and saved["approval_off_purposes"] == ["VP-DELIVERY", "VP-SERVICE"]
        _, service = _check_in(db, gate, purpose=("VP-SERVICE", "Service / repair"))
        assert not service.needs_approval
        with pytest.raises(HTTPException) as bad:
            host_api.put_visitor_rules(host_api.VisitorRulesIn(remind_minutes=6, escalate_minutes=3, expected_version=saved["version"]),
                                       db=db, plant_id=PLANT, current_user=OWNER)
        assert bad.value.status_code == 422
        db.rollback()


def test_a_visit_from_before_the_release_lets_in_without_approval():
    with SessionLocal() as db:
        gate = _gate(db)
        _, visit = _check_in(db, gate)
        visit.flow, visit.needs_approval, visit.approval_status = 1, False, None
        db.commit()
        inside = api.let_in(str(visit.id), api.LetInIn(), db=db, plant_id=PLANT, current_user=WATCHMAN)
        assert inside["status"] == "IN"
        assert _outbox(db, "GATE_VISITOR_ARRIVED", visit.id)
