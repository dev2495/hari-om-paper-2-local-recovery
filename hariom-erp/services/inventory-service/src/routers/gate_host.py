"""Visitors, host side (30 Nov 2026, plan §10, Stream C). BFF: /api/gate/* → here (/inventory/gate/*).

Host (any signed-in user; the service checks who may answer)
    GET  /my-visitors                         waiting for me · expected today · coming up · inside · earlier
    POST /visits/{id}/approve  {how}          SEND_IN (send in) | AT_GATE (I'll come to the gate)
    POST /visits/{id}/wait     {minutes}      10 | 20 | 30
    POST /visits/{id}/decline  {reason_code, reason_note}   VISIT_DECLINE reason list
    POST /visits/{id}/with-host · POST /visits/{id}/meeting-over
    POST /invites (BFF fills the host's name and department) · POST /invites/{id}/cancel
Gate desk (Watchman, plant head)
    POST /visits/{id}/phone-approval {host_name?, how?}     "Approved on phone by <host>", logged "by phone"
    POST /visits/{id}/close-declined                          the host declined: tell the visitor and close
    POST /visits/scan {code}                                  in or out (invite → at the gate; inside → out)
Settings (Owner)
    PUT  /settings/visitors   remind / plant-head minutes, purposes with no approval, safety rules (EN + HI)

Every answer returns ``message`` (the notification button shows it) and the host's view of the visit.
"""
from __future__ import annotations

import uuid
from datetime import date
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from ..database import get_db
from ..models_gate import Gate
from ..reasons import resolve_reason, token_of
from ..services import gate as svc
from ..services import gate_visits as gv
from ..utils.auth import get_current_plant, get_current_user, require_owner, require_role

router = APIRouter(prefix="/inventory/gate", tags=["gate-host"])
desk_user = require_role(svc.DESK_ROLES)


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def _host_out(db: Session, visit, current_user: dict) -> dict[str, Any]:
    settings = svc.settings_for(db, visit.plant_id)
    return gv.host_view(visit, settings=settings, gate=db.get(Gate, visit.gate_id), current_user=current_user)


def _desk_out(db: Session, visit, current_user: dict) -> dict[str, Any]:
    return svc.visits_payload(db, [visit], private=svc.sees_private(current_user), settings=svc.settings_for(db, visit.plant_id))[0]


# ── Host ───────────────────────────────────────────────────────────────────────────────────────
@router.get("/my-visitors")
def get_my_visitors(db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant), current_user: dict = Depends(get_current_user)):
    if str(plant_id).upper() == "ALL":
        raise HTTPException(status_code=400, detail="Pick one plant at the top first.")
    return gv.my_visitors(db, plant_id, current_user)


class ApproveIn(Strict):
    how: str = Field(default="SEND_IN", pattern="^(SEND_IN|AT_GATE)$")


@router.post("/visits/{visit_id}/approve")
def approve_visit(visit_id: str, payload: ApproveIn, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                  current_user: dict = Depends(get_current_user)):
    visit = svc.get_visit(db, plant_id, visit_id, for_update=True)
    gv.approve(db, visit, how=payload.how, current_user=current_user)
    db.commit()
    words = "the guard brings them to you" if payload.how == "SEND_IN" else "go to the gate to collect them"
    return {"ok": True, "message": f"Approved: {visit.visitor_name} · {words}.", "visit": _host_out(db, visit, current_user)}


class WaitIn(Strict):
    minutes: int = Field(ge=10, le=30)


@router.post("/visits/{visit_id}/wait")
def wait_visit(visit_id: str, payload: WaitIn, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
               current_user: dict = Depends(get_current_user)):
    visit = svc.get_visit(db, plant_id, visit_id, for_update=True)
    gv.ask_to_wait(db, visit, minutes=payload.minutes, current_user=current_user)
    db.commit()
    return {"ok": True, "message": f"Told the gate: {visit.visitor_name} waits {payload.minutes} min.", "visit": _host_out(db, visit, current_user)}


class DeclineIn(Strict):
    reason_code: str = Field(min_length=1, max_length=60)
    reason_note: Optional[str] = Field(default=None, max_length=300)


@router.post("/visits/{visit_id}/decline")
def decline_visit(visit_id: str, payload: DeclineIn, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                  current_user: dict = Depends(get_current_user)):
    reason = resolve_reason(category="VISIT_DECLINE", code=payload.reason_code, note=payload.reason_note, plant_id=plant_id,
                            token=token_of(current_user), what="declining the visit")
    visit = svc.get_visit(db, plant_id, visit_id, for_update=True)
    gv.decline(db, visit, reason_code=reason.code, reason_label=reason.label, reason_note=reason.note, current_user=current_user)
    db.commit()
    return {"ok": True, "message": f"Declined: {visit.visitor_name} ({reason.label}). The gate tells them.", "visit": _host_out(db, visit, current_user)}


@router.post("/visits/{visit_id}/with-host")
def visitor_with_me(visit_id: str, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                    current_user: dict = Depends(get_current_user)):
    visit = svc.get_visit(db, plant_id, visit_id, for_update=True)
    gv.with_host(db, visit, current_user=current_user)
    db.commit()
    return {"ok": True, "message": f"{visit.visitor_name} is with you. The gate sees it.", "visit": _host_out(db, visit, current_user)}


@router.post("/visits/{visit_id}/meeting-over")
def meeting_over(visit_id: str, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                 current_user: dict = Depends(get_current_user)):
    visit = svc.get_visit(db, plant_id, visit_id, for_update=True)
    gv.meeting_over(db, visit, current_user=current_user)
    db.commit()
    return {"ok": True, "message": f"Meeting over: the gate expects {visit.visitor_name} on the way out.", "visit": _host_out(db, visit, current_user)}


class InviteBody(Strict):
    request_id: uuid.UUID
    name: str = Field(min_length=2, max_length=120)
    mobile: str = Field(min_length=10, max_length=16)
    company: Optional[str] = Field(default=None, max_length=160)
    expected_date: date
    window_start: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    window_end: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    purpose_code: str = Field(min_length=1, max_length=60)
    purpose_note: Optional[str] = Field(default=None, max_length=300)
    people: int = Field(default=1, ge=1, le=50)
    vehicle_no: Optional[str] = Field(default=None, max_length=30)
    gate_id: Optional[uuid.UUID] = None
    # Filled by the BFF from the auth user list (never trusted from the browser).
    host_name: Optional[str] = Field(default=None, max_length=160)
    host_department_key: Optional[str] = Field(default=None, max_length=20)


def _hm(value: str):
    from datetime import time as _time
    hours, minutes = value.split(":")
    return _time(int(hours), int(minutes))


@router.post("/invites")
def create_invite(payload: InviteBody, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                  current_user: dict = Depends(get_current_user)):
    if str(plant_id).upper() == "ALL":
        raise HTTPException(status_code=400, detail="Pick one plant at the top first.")
    purpose = resolve_reason(category="VISIT_PURPOSE", code=payload.purpose_code, note=payload.purpose_note, plant_id=plant_id,
                             token=token_of(current_user), what="the purpose of the visit")
    data = gv.InviteIn(name=payload.name, mobile=payload.mobile, company=payload.company, expected_date=payload.expected_date,
                       window_start=_hm(payload.window_start), window_end=_hm(payload.window_end), purpose_code=purpose.code,
                       purpose_label=purpose.label, purpose_note=purpose.note, people=payload.people, vehicle_no=payload.vehicle_no,
                       gate_id=str(payload.gate_id) if payload.gate_id else None)
    visit, created = gv.create_invite(db, plant_id=plant_id, data=data, current_user=current_user, host_name=payload.host_name,
                                      host_department_key=payload.host_department_key, request_id=payload.request_id)
    db.commit()
    return {"created": created, "visit": _host_out(db, visit, current_user), "pass_path": f"/visit/pass/{visit.pass_token}",
            "message": f"Invite made: {visit.visitor_name}, {svc.window_words(visit)}. Share the pass on WhatsApp."}


@router.post("/invites/{visit_id}/cancel")
def cancel_invite(visit_id: str, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                  current_user: dict = Depends(get_current_user)):
    visit = svc.get_visit(db, plant_id, visit_id, for_update=True)
    gv.cancel_invite(db, visit, current_user=current_user)
    db.commit()
    return {"ok": True, "message": f"Invite cancelled: {visit.visitor_name}. The pass no longer works.", "visit": _host_out(db, visit, current_user)}


# ── Gate desk ──────────────────────────────────────────────────────────────────────────────────
class PhoneApprovalIn(Strict):
    host_name: Optional[str] = Field(default=None, max_length=160)
    how: str = Field(default="SEND_IN", pattern="^(SEND_IN|AT_GATE)$")
    expected_version: Optional[int] = Field(default=None, ge=1)


@router.post("/visits/{visit_id}/phone-approval")
def phone_approval(visit_id: str, payload: PhoneApprovalIn, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                   current_user: dict = Depends(desk_user)):
    visit = svc.get_visit(db, plant_id, visit_id, for_update=True)
    gv.phone_approval(db, visit, actor=svc.actor_of(current_user), host_name=payload.host_name, how=payload.how,
                      expected_version=payload.expected_version)
    db.commit()
    return _desk_out(db, visit, current_user)


class VersionIn(Strict):
    expected_version: Optional[int] = Field(default=None, ge=1)


@router.post("/visits/{visit_id}/close-declined")
def close_declined(visit_id: str, payload: VersionIn, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                   current_user: dict = Depends(desk_user)):
    visit = svc.get_visit(db, plant_id, visit_id, for_update=True)
    gv.close_declined(db, visit, actor=svc.actor_of(current_user), expected_version=payload.expected_version)
    db.commit()
    return _desk_out(db, visit, current_user)


class ScanIn(Strict):
    code: str = Field(min_length=8, max_length=400)


@router.post("/visits/scan")
def scan_pass(payload: ScanIn, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant), current_user: dict = Depends(desk_user)):
    action, visit = gv.scan(db, plant_id, payload.code, current_user=current_user)
    db.commit()
    row = _desk_out(db, visit, current_user)
    if action == "ARRIVED":
        who = visit.host_name or visit.host_department or "the host"
        message = f"Pre-approved by {who} · {svc.window_words(visit)}. Check ID, then Let in."
    elif action == "OUT":
        message = f"{visit.visitor_name} marked out. The pass no longer works."
    else:
        message = f"{visit.visitor_name} is waiting at the gate ({visit.visit_no})."
    return {"action": action, "visit": row, "message": message}


# ── Settings ───────────────────────────────────────────────────────────────────────────────────
class VisitorRulesIn(Strict):
    remind_minutes: int = Field(ge=1, le=120)
    escalate_minutes: int = Field(ge=1, le=240)
    # null = the default (every purpose needs approval except Delivery); else the codes that need no approval.
    approval_off_purposes: Optional[list[str]] = Field(default=None, max_length=60)
    safety_rules_en: Optional[str] = Field(default=None, max_length=1500)
    safety_rules_hi: Optional[str] = Field(default=None, max_length=1500)
    expected_version: int = Field(ge=0)


@router.put("/settings/visitors")
def put_visitor_rules(payload: VisitorRulesIn, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                      current_user: dict = Depends(require_owner)):
    settings = gv.update_visitor_rules(db, plant_id, remind_minutes=payload.remind_minutes, escalate_minutes=payload.escalate_minutes,
                                       approval_off_purposes=payload.approval_off_purposes, safety_rules_en=payload.safety_rules_en,
                                       safety_rules_hi=payload.safety_rules_hi, expected_version=payload.expected_version,
                                       actor=svc.actor_of(current_user))
    db.commit()
    return svc.settings_payload(settings)
