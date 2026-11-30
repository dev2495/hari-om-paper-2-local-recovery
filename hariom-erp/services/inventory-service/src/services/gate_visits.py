"""Visitors: the host approves first (30 Nov 2026, plan §10, Stream C; decisions 6–10).

Flow of a walk-in (gate QR or the watchman's form):
- check-in → the host is asked at once (bell, sound and phone alert) with Approve, send in / Approve, I'll come
  to the gate / Ask to wait 10·20·30 min / Decline (VISIT_DECLINE reason). A department host: everyone in it is
  asked; the first answer wins and a later one is refused with "Already approved by …".
- no answer: after the plant's remind minutes (3) the host is reminded and the department told; after the
  escalate minutes (6) the plant head is told (``sweep_timers``, once each per visit through gate_notice_log).
  The gate desk shows Call <host>; the watchman may record "Approved on phone by <host>" (logged "by phone").
- Let in is refused until the visit is approved. The plant head (or Owner / Admin) may override with a
  VISIT_OVERRIDE reason (logged). The watchman picks the escort: Guard takes to office (default), Host collects
  at gate (default when the host said "I'll come to the gate"), Goes alone (regular visitors only).
- the host may tap "Visitor with me" and "Meeting over"; Out (tap or pass scan) ends the visit and its pass.

A purpose switched off in the settings (Delivery by default) needs no approval: Stores is told and Let in is
open at once. A visit made before this release (flow 1) keeps the 7 Nov behaviour.

Invites: any signed-in user (not a Watchman-only login) invites a visitor for a day and time window; the visit
is EXPECTED and pre-approved by them. The pass QR works on that day inside the window, once: scanning it at the
gate makes it ARRIVED ("Pre-approved by Yash · today 11:00–13:00"); Let in tells the host "Your visitor has
arrived". A dead pass (out, denied, no-show, cancelled) is refused at the gate.

Nothing here commits; the router or the worker commits.
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any, Iterable, Optional

from fastapi import HTTPException
from sqlalchemy import or_
from sqlalchemy.orm import Session

from ..models_gate import Gate, GatePlantSetting, GateVisit, GateVisitor
from . import gate as svc

log = logging.getLogger(__name__)

HEAD_ROLES = frozenset({"PlantManager", "Owner", "Admin"})
OVERRIDE_ROLES = ["PlantManager"]  # Owner and Admin pass require_role too
WAIT_CHOICES = (10, 20, 30)
MAX_INVITE_DAYS_AHEAD = 60
HOST_ROW_LIMIT = 300


# ── Small helpers ──────────────────────────────────────────────────────────────────────────────
def _log(visit: GateVisit, by: str, action: str, **detail: Any) -> None:
    events = list(visit.events or [])
    events.append({"at": svc.iso(datetime.utcnow()), "by": by, "action": action, **{k: v for k, v in detail.items() if v not in (None, "")}})
    visit.events = events[-60:]


def _bump(visit: GateVisit) -> None:
    visit.version = int(visit.version or 1) + 1


def _check_version(visit: GateVisit, expected_version: Optional[int]) -> None:
    if expected_version is not None and int(visit.version or 1) != int(expected_version):
        raise HTTPException(status_code=409, detail=f"{visit.visit_no} changed since you opened it. Reload and try again.")


def host_first_name(visit: GateVisit) -> str:
    if visit.host_name:
        return visit.host_name.split(" ")[0]
    return visit.host_department or "your host"


def department_key_by_label(label: Optional[str]) -> Optional[str]:
    for key, (name, _roles) in svc.DEPARTMENTS.items():
        if name == label:
            return key
    return None


def host_department_roles(visit: GateVisit) -> list[str]:
    """The roles of the visit's department: the department host itself, or the named host's own department."""
    key = svc.department_key_of(visit) or department_key_by_label(visit.host_department)
    return list(svc.DEPARTMENTS[key][1]) if key else []


def waited_minutes(visit: GateVisit, now: Optional[datetime] = None) -> int:
    if not visit.arrived_at:
        return 0
    return max(0, int(((now or datetime.utcnow()) - visit.arrived_at).total_seconds() // 60))


def _visit_words(visit: GateVisit) -> str:
    bits = [visit.company, visit.purpose_label + (f" ({visit.purpose_note})" if visit.purpose_note else "")]
    if int(visit.people or 1) > 1:
        bits.append(f"{visit.people} people")
    return " · ".join(bit for bit in bits if bit)


def _clock(value: Optional[datetime]) -> str:
    return svc.local_now(value).strftime("%H:%M") if value else ""


# ── Notifications to the host ──────────────────────────────────────────────────────────────────
def answer_buttons(visit: GateVisit) -> list[dict[str, Any]]:
    base = f"/api/gate/visits/{visit.id}"
    return [
        {"key": "approve", "label": "Approve, send in", "method": "POST", "path": f"{base}/approve", "body": {"how": "SEND_IN"}, "tone": "primary"},
        {"key": "approve_gate", "label": "Approve, I'll come to the gate", "method": "POST", "path": f"{base}/approve", "body": {"how": "AT_GATE"}, "tone": "secondary"},
        {"key": "wait_10", "label": "Wait 10 min", "method": "POST", "path": f"{base}/wait", "body": {"minutes": 10}, "tone": "secondary"},
        {"key": "wait_20", "label": "Wait 20 min", "method": "POST", "path": f"{base}/wait", "body": {"minutes": 20}, "tone": "secondary"},
        {"key": "wait_30", "label": "Wait 30 min", "method": "POST", "path": f"{base}/wait", "body": {"minutes": 30}, "tone": "secondary"},
        {"key": "decline", "label": "Decline…", "method": "POST", "path": f"{base}/decline", "body": {}, "reason_category": "VISIT_DECLINE", "tone": "danger"},
        {"key": "open", "label": "My visitors", "href": f"/my-visitors?visit={visit.id}"},
    ]


def _host_href(visit: GateVisit) -> str:
    return f"/my-visitors?visit={visit.id}"


def _notify_host(db: Session, visit: GateVisit, *, event_type: str, title: str, message: str, roles: Iterable[str] = (),
                 emails: Iterable[str] = (), buttons: Optional[list[dict[str, Any]]] = None, priority: str = "action") -> None:
    svc.notify(db, plant_id=visit.plant_id, event_type=event_type, title=title, message=message, href=_host_href(visit),
               roles=roles, emails=emails, entity_id=visit.id, priority=priority,
               action={"kind": "GATE_VISIT", "id": str(visit.id), "buttons": buttons} if buttons else None,
               payload={"visit_no": visit.visit_no, "visit_id": str(visit.id), "push_tag": f"visit-{visit.id}"})


def _ask_host(db: Session, visit: GateVisit, gate: Optional[Gate]) -> None:
    roles, emails = svc._host_recipients(visit)
    people = f" ({visit.people} people)" if int(visit.people or 1) > 1 else ""
    _notify_host(db, visit, event_type="GATE_VISIT_ASK", title=f"Visitor at {gate.name if gate else 'the gate'}: {visit.visitor_name}{people}",
                 message=f"{_visit_words(visit)} · waiting since {_clock(visit.arrived_at)}. Approve before the watchman lets them in.",
                 roles=roles, emails=emails, buttons=answer_buttons(visit), priority="critical")


# ── Check-in ───────────────────────────────────────────────────────────────────────────────────
def start_approval(db: Session, visit: GateVisit, *, actor: str, settings: Optional[svc.GateSettings] = None) -> GateVisit:
    """Right after a new walk-in is saved: ask the host (or, for a purpose that needs no approval, tell Stores)."""
    if int(visit.flow or 1) < 2 or visit.status != "ARRIVED" or visit.approval_status:
        return visit
    settings = settings or svc.settings_for(db, visit.plant_id)
    gate = db.get(Gate, visit.gate_id)
    if settings.needs_approval(visit.purpose_code):
        visit.needs_approval = True
        visit.approval_status = "PENDING"
        _log(visit, actor, "asked", host=svc._host_words(visit))
        _ask_host(db, visit, gate)
    else:
        visit.needs_approval = False
        _log(visit, actor, "no_approval_needed", purpose=visit.purpose_label)
        stores = list(svc.DEPARTMENTS["STORES"][1])
        _, emails = svc._host_recipients(visit)
        _notify_host(db, visit, event_type="GATE_VISIT_DELIVERY", title=f"{visit.purpose_label} at {gate.name if gate else 'the gate'}: {visit.visitor_name}",
                     message=f"{_visit_words(visit)}{(' · ' + visit.vehicle_no) if visit.vehicle_no else ''}. No approval needed; the watchman lets them in.",
                     roles=stores, emails=emails, priority="action")
    db.flush()
    return visit


# ── The host's answer ──────────────────────────────────────────────────────────────────────────
def may_answer(visit: GateVisit, current_user: dict, settings: Optional[svc.GateSettings] = None, now: Optional[datetime] = None) -> bool:
    """The host (person or department), the plant head, Owner and Admin; and, once the department was told
    (remind minutes passed), the named host's department colleagues."""
    if svc.may_reply(visit, current_user):
        return True
    if visit.host_user_id or visit.host_email:
        roles = svc.roles_of(current_user)
        dept = set(host_department_roles(visit))
        if dept and roles & dept:
            remind = (settings.remind_minutes if settings else svc.DEFAULT_REMIND_MINUTES)
            return waited_minutes(visit, now) >= remind
    return False


def _already(visit: GateVisit) -> str:
    if visit.approval_status == "APPROVED":
        who = visit.approved_by_name or visit.approved_by or "someone"
        how = " on phone" if visit.approval_channel == "PHONE" else ""
        return f"Already approved by {who}{how} at {_clock(visit.approved_at)}."
    who = visit.declined_by_name or visit.declined_by or "someone"
    return f"Already declined by {who} at {_clock(visit.declined_at)} ({visit.decline_label or 'no reason'})."


def _answerable(visit: GateVisit) -> None:
    if int(visit.flow or 1) < 2 or not visit.needs_approval:
        raise HTTPException(status_code=409, detail=f"{visit.visitor_name} does not need an approval; the watchman lets them in.")
    if visit.status != "ARRIVED":
        words = "inside" if visit.status == "IN" else svc.VISIT_STATUS_WORDS.get(visit.status, visit.status).lower()
        raise HTTPException(status_code=409, detail=f"{visit.visitor_name} is no longer waiting at the gate ({words}).")


def _name_of(visit: GateVisit, actor: str) -> Optional[str]:
    return visit.host_name if visit.host_email and actor.lower() == visit.host_email.lower() else None


def _tell_department_answered(db: Session, visit: GateVisit, words: str) -> None:
    """A department host (several people asked): the others see who answered."""
    key = svc.department_key_of(visit)
    if not key:
        return
    _notify_host(db, visit, event_type="GATE_VISIT_ANSWERED", title=f"{visit.visitor_name}: {words}",
                 message=f"{visit.visitor_name} ({_visit_words(visit)}) at the gate for {visit.host_department}: {words}.",
                 roles=svc.DEPARTMENTS[key][1], priority="info")


def approve(db: Session, visit: GateVisit, *, how: str, current_user: dict, now: Optional[datetime] = None) -> GateVisit:
    how_value = str(how or "SEND_IN").upper()
    if how_value not in ("SEND_IN", "AT_GATE"):
        raise HTTPException(status_code=422, detail="Approve: send in, or I'll come to the gate.")
    settings = svc.settings_for(db, visit.plant_id)
    if not may_answer(visit, current_user, settings, now):
        raise HTTPException(status_code=403, detail="Only the person or department the visitor came to meet (or the plant head) can answer.")
    _answerable(visit)
    actor = svc.actor_of(current_user)
    if visit.approval_status == "APPROVED":
        if (visit.approved_by or "").lower() == actor.lower():
            return visit
        raise HTTPException(status_code=409, detail=_already(visit))
    if visit.approval_status == "DECLINED":
        raise HTTPException(status_code=409, detail=_already(visit))
    stamp = now or datetime.utcnow()
    visit.approval_status, visit.approval_how, visit.approval_channel = "APPROVED", how_value, "APP"
    visit.approved_by, visit.approved_by_name, visit.approved_at = actor, _name_of(visit, actor), stamp
    visit.escort = "HOST" if how_value == "AT_GATE" else (visit.escort or "GUARD")
    _log(visit, actor, "approved", how="send in" if how_value == "SEND_IN" else "I'll come to the gate")
    _bump(visit)
    db.flush()
    _tell_department_answered(db, visit, f"approved by {actor}")
    return visit


def ask_to_wait(db: Session, visit: GateVisit, *, minutes: int, current_user: dict, now: Optional[datetime] = None) -> GateVisit:
    if int(minutes) not in WAIT_CHOICES:
        raise HTTPException(status_code=422, detail="Ask to wait 10, 20 or 30 minutes.")
    settings = svc.settings_for(db, visit.plant_id)
    if not may_answer(visit, current_user, settings, now):
        raise HTTPException(status_code=403, detail="Only the person or department the visitor came to meet (or the plant head) can answer.")
    _answerable(visit)
    if visit.approval_status in ("APPROVED", "DECLINED"):
        raise HTTPException(status_code=409, detail=_already(visit))
    actor = svc.actor_of(current_user)
    stamp = now or datetime.utcnow()
    visit.approval_status, visit.wait_minutes, visit.wait_until = "WAITING", int(minutes), stamp + timedelta(minutes=int(minutes))
    _log(visit, actor, "wait", minutes=int(minutes))
    _bump(visit)
    db.flush()
    return visit


def decline(db: Session, visit: GateVisit, *, reason_code: str, reason_label: str, reason_note: Optional[str], current_user: dict,
            now: Optional[datetime] = None) -> GateVisit:
    settings = svc.settings_for(db, visit.plant_id)
    if not may_answer(visit, current_user, settings, now):
        raise HTTPException(status_code=403, detail="Only the person or department the visitor came to meet (or the plant head) can answer.")
    _answerable(visit)
    actor = svc.actor_of(current_user)
    if visit.approval_status == "DECLINED":
        if (visit.declined_by or "").lower() == actor.lower():
            return visit
        raise HTTPException(status_code=409, detail=_already(visit))
    if visit.approval_status == "APPROVED":
        raise HTTPException(status_code=409, detail=_already(visit))
    visit.approval_status = "DECLINED"
    visit.decline_code, visit.decline_label, visit.decline_note = reason_code, reason_label, reason_note
    visit.declined_by, visit.declined_by_name, visit.declined_at = actor, _name_of(visit, actor), now or datetime.utcnow()
    _log(visit, actor, "declined", reason=reason_label, note=reason_note)
    _bump(visit)
    db.flush()
    _tell_department_answered(db, visit, f"declined by {actor} ({reason_label})")
    return visit


def phone_approval(db: Session, visit: GateVisit, *, actor: str, host_name: Optional[str], how: str = "SEND_IN",
                   expected_version: Optional[int] = None) -> GateVisit:
    """The watchman called the host, who said yes (decision 9): logged with the time and "by phone"."""
    _check_version(visit, expected_version)
    _answerable(visit)
    if visit.approval_status in ("APPROVED", "DECLINED"):
        if visit.approval_status == "APPROVED" and visit.approval_channel == "PHONE":
            return visit
        raise HTTPException(status_code=409, detail=_already(visit))
    name = svc.clean_text(host_name, 160) or visit.host_name or visit.host_department or "the host"
    how_value = "AT_GATE" if str(how or "").upper() == "AT_GATE" else "SEND_IN"
    visit.approval_status, visit.approval_how, visit.approval_channel = "APPROVED", how_value, "PHONE"
    visit.approved_by, visit.approved_by_name, visit.approved_at = actor, name, datetime.utcnow()
    visit.escort = "HOST" if how_value == "AT_GATE" else (visit.escort or "GUARD")
    _log(visit, actor, "approved_by_phone", host=name)
    _bump(visit)
    db.flush()
    _tell_department_answered(db, visit, f"approved on phone by {name} (recorded at the gate)")
    return visit


# ── Let in, escort, inside ─────────────────────────────────────────────────────────────────────
@dataclass
class Override:
    code: str
    label: str
    note: Optional[str] = None


def let_in(db: Session, visit: GateVisit, *, current_user: dict, escort: Optional[str] = None, override: Optional[Override] = None,
           expected_version: Optional[int] = None) -> GateVisit:
    """Let in (watchman / plant head). Refused until approved, unless the plant head overrides with a reason."""
    _check_version(visit, expected_version)
    actor = svc.actor_of(current_user)
    if int(visit.flow or 1) < 2:
        return svc.let_in(db, visit, actor=actor)
    if visit.status == "IN":
        return visit
    if visit.status != "ARRIVED":
        raise HTTPException(status_code=409, detail=f"{visit.visit_no} is {svc.VISIT_STATUS_WORDS.get(visit.status, visit.status).lower()}; it cannot be let in.")
    escort_value = str(escort or "").upper() or ("HOST" if visit.approval_how == "AT_GATE" else "GUARD")
    if escort_value not in svc.ESCORT_WORDS:
        raise HTTPException(status_code=422, detail="Pick the escort: guard, host at the gate, or goes alone.")
    if escort_value == "ALONE":
        visitor = db.get(GateVisitor, visit.visitor_id)
        if not visitor or int(visitor.visits_count or 0) - 1 < svc.REGULAR_MIN_EARLIER_VISITS:
            raise HTTPException(status_code=422, detail="Goes alone is only for regular visitors (3 or more earlier visits). Pick the guard or the host.")
    if visit.needs_approval and visit.approval_status != "APPROVED":
        if not override:
            if visit.approval_status == "DECLINED":
                raise HTTPException(status_code=409, detail=f"{host_first_name(visit)} declined this visit ({visit.decline_label}). Tell the visitor and close it.")
            raise HTTPException(status_code=409, detail=f"Waiting for {svc._host_words(visit)} to approve. Call them, or record \"Approved on phone\".")
        if not svc.roles_of(current_user) & HEAD_ROLES:
            raise HTTPException(status_code=403, detail="Only the plant head can let a visitor in without the host's approval.")
        visit.approval_status, visit.approval_channel, visit.approval_how = "APPROVED", "OVERRIDE", visit.approval_how or "SEND_IN"
        visit.approved_by, visit.approved_by_name, visit.approved_at = actor, None, datetime.utcnow()
        visit.override_reason = (f"{override.label} · {override.note}" if override.note else override.label)[:300]
        _log(visit, actor, "override", reason=override.label, note=override.note, code=override.code)
    visit.escort = escort_value
    _log(visit, actor, "let_in", escort=svc.ESCORT_WORDS[escort_value])
    svc.let_in(db, visit, actor=actor, notify_host=False)
    _, emails = svc._host_recipients(visit)
    roles = [] if emails else svc._host_recipients(visit)[0]
    with_me = [{"key": "with_me", "label": "Visitor with me", "method": "POST", "path": f"/api/gate/visits/{visit.id}/with-host", "body": {}, "tone": "primary"},
               {"key": "open", "label": "My visitors", "href": _host_href(visit)}]
    if visit.source == "INVITE":
        _notify_host(db, visit, event_type="GATE_VISIT_ARRIVED", title=f"Your visitor has arrived: {visit.visitor_name}",
                     message=f"{_visit_words(visit)} · let in at {_clock(visit.in_at)} · {svc.ESCORT_WORDS[escort_value]}.",
                     roles=roles, emails=emails, buttons=with_me, priority="action")
    elif visit.needs_approval:
        _notify_host(db, visit, event_type="GATE_VISIT_LET_IN", title=f"{visit.visitor_name} is coming in",
                     message=f"Let in at {_clock(visit.in_at)} · {svc.ESCORT_WORDS[escort_value]}. Tap \"Visitor with me\" when they reach you.",
                     roles=roles, emails=emails, buttons=with_me, priority="action")
    return visit


def _host_or_head(visit: GateVisit, current_user: dict) -> None:
    if not (svc.may_reply(visit, current_user) or (visit.invited_by and str(current_user.get("sub") or "").lower() == visit.invited_by.lower())):
        raise HTTPException(status_code=403, detail="Only the person or department the visitor came to meet can do this.")


def with_host(db: Session, visit: GateVisit, *, current_user: dict) -> GateVisit:
    _host_or_head(visit, current_user)
    if visit.status != "IN":
        raise HTTPException(status_code=409, detail=f"{visit.visitor_name} is not inside ({svc.VISIT_STATUS_WORDS.get(visit.status, visit.status).lower()}).")
    if visit.with_host_at:
        return visit
    actor = svc.actor_of(current_user)
    visit.with_host_at, visit.with_host_by = datetime.utcnow(), actor
    _log(visit, actor, "with_host")
    _bump(visit)
    db.flush()
    return visit


def meeting_over(db: Session, visit: GateVisit, *, current_user: dict) -> GateVisit:
    _host_or_head(visit, current_user)
    if visit.status != "IN":
        raise HTTPException(status_code=409, detail=f"{visit.visitor_name} is not inside ({svc.VISIT_STATUS_WORDS.get(visit.status, visit.status).lower()}).")
    if visit.meeting_over_at:
        return visit
    actor = svc.actor_of(current_user)
    stamp = datetime.utcnow()
    visit.with_host_at = visit.with_host_at or stamp
    visit.with_host_by = visit.with_host_by or actor
    visit.meeting_over_at, visit.meeting_over_by = stamp, actor
    _log(visit, actor, "meeting_over")
    _bump(visit)
    db.flush()
    return visit


def close_declined(db: Session, visit: GateVisit, *, actor: str, expected_version: Optional[int] = None) -> GateVisit:
    """The host declined: the watchman tells the visitor and closes the visit (status DENIED, the host's reason)."""
    _check_version(visit, expected_version)
    if visit.status == "DENIED":
        return visit
    if visit.approval_status != "DECLINED":
        raise HTTPException(status_code=409, detail="Only a visit the host declined can be closed this way. Use Deny with a reason.")
    label = f"Declined by host: {visit.decline_label or 'no reason'}"
    svc.deny(db, visit, reason_code=visit.decline_code or "VISIT_DECLINE", reason_label=label[:200], reason_note=visit.decline_note, actor=actor)
    _log(visit, actor, "closed_declined")
    db.flush()
    return visit


# ── Scanning a pass at the gate ────────────────────────────────────────────────────────────────
def pass_dead_words(visit: GateVisit) -> str:
    if visit.status == "OUT":
        return f"This pass was used: {visit.visitor_name} left at {_clock(visit.out_at)}. A new visit needs a new check-in."
    if visit.status == "CANCELLED":
        return f"This invite was cancelled by the host. Check {visit.visitor_name} in as a walk-in if they should come in."
    if visit.status == "NO_SHOW":
        return "This pass has expired. Check the visitor in as a walk-in; the host will be asked."
    return f"This pass is closed ({svc.VISIT_STATUS_WORDS.get(visit.status, visit.status).lower()}). Check the visitor in again."


def in_window(visit: GateVisit, now: Optional[datetime] = None) -> bool:
    local = svc.local_now(now)
    if not visit.expected_date or local.date() != visit.expected_date:
        return False
    current = local.time().replace(second=0, microsecond=0)
    return bool(visit.window_start and visit.window_end and visit.window_start <= current <= visit.window_end)


def scan(db: Session, plant_id: str, code: str, *, current_user: dict, now: Optional[datetime] = None) -> tuple[str, GateVisit]:
    """The watchman scans a pass QR. EXPECTED (invite, in its window) → ARRIVED; ARRIVED → shown (waiting);
    IN → OUT. A dead pass, an invite outside its day / window, or another plant's pass is refused."""
    visit = svc.visit_by_pass(db, svc.pass_token_from_scan(code), for_update=True)
    if visit.plant_id != str(plant_id):
        raise HTTPException(status_code=404, detail="This pass is for another plant.")
    actor = svc.actor_of(current_user)
    if visit.status in svc.DEAD_PASS:
        raise HTTPException(status_code=410, detail=pass_dead_words(visit))
    if visit.status == "EXPECTED":
        if not in_window(visit, now):
            raise HTTPException(status_code=409, detail=f"This invite is for {svc.window_words(visit, now)}, not now. "
                                                        "Check the visitor in as a walk-in; the host will be asked.")
        stamp = now or datetime.utcnow()
        visit.status, visit.arrived_at = "ARRIVED", stamp
        visitor = db.get(GateVisitor, visit.visitor_id)
        if visitor:
            visitor.visits_count = int(visitor.visits_count or 0) + 1
            visitor.last_visit_at = stamp
        _log(visit, actor, "arrived_invite")
        _bump(visit)
        db.flush()
        return "ARRIVED", visit
    if visit.status == "ARRIVED":
        return "WAITING", visit
    svc.mark_out(db, visit, actor=actor)
    _log(visit, actor, "out_scan")
    db.flush()
    return "OUT", visit


# ── Invites ────────────────────────────────────────────────────────────────────────────────────
@dataclass
class InviteIn:
    name: str
    mobile: str
    company: Optional[str]
    expected_date: date
    window_start: time
    window_end: time
    purpose_code: str
    purpose_label: str
    purpose_note: Optional[str]
    people: int
    vehicle_no: Optional[str]
    gate_id: Optional[str] = None


def default_gate(db: Session, plant_id: str, gate_id: Optional[str] = None) -> Gate:
    if gate_id:
        return svc.get_gate(db, plant_id, gate_id, active_only=True)
    gate = (db.query(Gate).filter(Gate.plant_id == str(plant_id), Gate.active.is_(True), Gate.direction.in_(["IN", "BOTH"]))
            .order_by(Gate.code.asc()).first())
    if not gate:
        raise HTTPException(status_code=409, detail="This plant has no entry gate set up yet. The Owner or Admin adds one in System › Gates.")
    return gate


def create_invite(db: Session, *, plant_id: str, data: InviteIn, current_user: dict, host_name: Optional[str], host_department_key: Optional[str],
                  request_id: Optional[uuid.UUID], now: Optional[datetime] = None) -> tuple[GateVisit, bool]:
    if svc.is_watchman_only(current_user):
        raise HTTPException(status_code=403, detail="The gate desk login cannot invite visitors.")
    if request_id:
        existing = db.query(GateVisit).filter(GateVisit.plant_id == str(plant_id), GateVisit.request_id == request_id).first()
        if existing:
            return existing, False
    actor = svc.actor_of(current_user)
    email = str(current_user.get("sub") or "").strip().lower() or None
    mobile_value = svc.clean_mobile(data.mobile)
    name_value = svc.clean_text(data.name, 120)
    if not name_value or len(name_value) < 2:
        raise HTTPException(status_code=422, detail="Write the visitor's name.")
    today = svc.plant_today(now)
    if data.expected_date < today:
        raise HTTPException(status_code=422, detail="Pick today or a later day.")
    if data.expected_date > today + timedelta(days=MAX_INVITE_DAYS_AHEAD):
        raise HTTPException(status_code=422, detail=f"Invite up to {MAX_INVITE_DAYS_AHEAD} days ahead.")
    if data.window_end <= data.window_start:
        raise HTTPException(status_code=422, detail="The time window must end after it starts.")
    if data.expected_date == today and data.window_end <= svc.local_now(now).time():
        raise HTTPException(status_code=422, detail="That time window is already over today.")
    people_value = int(data.people or 1)
    if not 1 <= people_value <= 50:
        raise HTTPException(status_code=422, detail="People coming: 1 to 50.")
    gate = default_gate(db, plant_id, data.gate_id)
    from sqlalchemy import text as _text
    db.execute(_text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": f"gate-visitor:{plant_id}:{mobile_value}"})
    visitor = svc.known_visitor(db, plant_id, mobile_value)
    if visitor and visitor.blocked:
        raise HTTPException(status_code=403, detail="This person cannot be invited here. Speak to the plant head.")
    if not visitor:
        visitor = GateVisitor(plant_id=str(plant_id), mobile=mobile_value, name=name_value, company=svc.clean_text(data.company, 160), visits_count=0)
        db.add(visitor)
        db.flush()
    stamp = now or datetime.utcnow()
    department_label = svc.DEPARTMENTS.get(str(host_department_key or "").upper(), (None, ()))[0]
    visit = GateVisit(
        plant_id=str(plant_id), visit_no=svc.next_series_no(db, plant_id, "GATE_VISIT", "V", GateVisit, GateVisit.visit_no, now),
        request_id=request_id, pass_token=svc.new_token(), gate_id=gate.id, visitor_id=visitor.id, visitor_name=name_value,
        company=svc.clean_text(data.company, 160), purpose_code=str(data.purpose_code).upper(), purpose_label=data.purpose_label,
        purpose_note=svc.clean_text(data.purpose_note, 300), host_user_id=svc.clean_text(current_user.get("user_id"), 64),
        host_name=svc.clean_text(host_name, 160), host_email=email, host_department=department_label,
        people=people_value, vehicle_no=svc.clean_vehicle(data.vehicle_no), source="INVITE", status="EXPECTED", arrived_at=None,
        created_by=actor, version=1, flow=2, needs_approval=True, approval_status="APPROVED", approval_how="SEND_IN",
        approval_channel="INVITE", approved_by=actor, approved_by_name=svc.clean_text(host_name, 160), approved_at=stamp,
        expected_date=data.expected_date, window_start=data.window_start, window_end=data.window_end,
        invited_by=email or actor, invited_by_name=svc.clean_text(host_name, 160), events=[],
    )
    _log(visit, actor, "invited", window=f"{data.expected_date.isoformat()} {data.window_start:%H:%M}-{data.window_end:%H:%M}")
    db.add(visit)
    db.flush()
    return visit, True


def cancel_invite(db: Session, visit: GateVisit, *, current_user: dict) -> GateVisit:
    actor = svc.actor_of(current_user)
    mine = visit.invited_by and str(current_user.get("sub") or "").lower() == visit.invited_by.lower()
    if not (mine or svc.roles_of(current_user) & HEAD_ROLES):
        raise HTTPException(status_code=403, detail="Only the person who invited (or the plant head) can cancel this invite.")
    if visit.status == "CANCELLED":
        return visit
    if visit.status != "EXPECTED":
        raise HTTPException(status_code=409, detail=f"{visit.visitor_name} has already come to the gate; the invite cannot be cancelled now.")
    visit.status = "CANCELLED"
    _log(visit, actor, "invite_cancelled")
    _bump(visit)
    db.flush()
    return visit


def whatsapp_text(visit: GateVisit, gate: Optional[Gate], pass_url: str) -> str:
    """The message the host sends from their own phone (no paid API)."""
    when = f"{visit.expected_date.day} {visit.expected_date:%b %Y}, {svc.time_words(visit.window_start)}–{svc.time_words(visit.window_end)}" if visit.expected_date else ""
    host = visit.host_name or "us"
    return (f"Hello {visit.visitor_name}, your visit to Hari Om is confirmed for {when}. "
            f"Show this pass at {gate.name if gate else 'the gate'}: {pass_url}\n"
            f"It works once, on that day and time. – {host}")


# ── My visitors (any signed-in user) ───────────────────────────────────────────────────────────
def concerns(visit: GateVisit, current_user: dict, settings: svc.GateSettings, now: Optional[datetime] = None) -> bool:
    """Is this visit for this user: the named host, the department host's members, the inviter; the named host's
    department after the reminder; the plant head / Owner / Admin once a visit is past the escalate minutes."""
    email = str(current_user.get("sub") or "").lower()
    user_id = str(current_user.get("user_id") or "")
    roles = svc.roles_of(current_user)
    if (visit.host_user_id and user_id and visit.host_user_id == user_id) or (visit.host_email and visit.host_email.lower() == email):
        return True
    if visit.invited_by and visit.invited_by.lower() == email:
        return True
    key = svc.department_key_of(visit)
    if key and roles & set(svc.DEPARTMENTS[key][1]):
        return True
    if visit.status == "ARRIVED" and visit.approval_status in ("PENDING", "WAITING"):
        waited = waited_minutes(visit, now)
        if roles & set(host_department_roles(visit)) and waited >= settings.remind_minutes:
            return True
        if roles & HEAD_ROLES and waited >= settings.escalate_minutes:
            return True
    return False


def host_view(visit: GateVisit, *, settings: svc.GateSettings, gate: Optional[Gate], current_user: dict, now: Optional[datetime] = None) -> dict[str, Any]:
    """What a host sees: name, company, purpose, people. Never the visitor's mobile or photo (plan §10 privacy)."""
    email = str(current_user.get("sub") or "").lower()
    mine_invite = bool(visit.invited_by and visit.invited_by.lower() == email)
    answerable = (visit.status == "ARRIVED" and int(visit.flow or 1) >= 2 and visit.needs_approval
                  and visit.approval_status in ("PENDING", "WAITING") and may_answer(visit, current_user, settings, now))
    row = {
        "id": str(visit.id), "visit_no": visit.visit_no, "status": visit.status, "status_label": svc.VISIT_STATUS_WORDS.get(visit.status, visit.status),
        "gate_name": gate.name if gate else None, "visitor_name": visit.visitor_name, "company": visit.company,
        "purpose_label": visit.purpose_label, "purpose_note": visit.purpose_note, "people": int(visit.people or 1),
        "host_words": svc._host_words(visit), "host_name": visit.host_name, "host_department": visit.host_department,
        "source": visit.source, "arrived_at": svc.iso(visit.arrived_at), "in_at": svc.iso(visit.in_at), "out_at": svc.iso(visit.out_at),
        "version": int(visit.version or 1), "can_answer": bool(answerable),
        "can_mark_with_me": visit.status == "IN" and not visit.with_host_at,
        "can_mark_meeting_over": visit.status == "IN" and not visit.meeting_over_at,
        "can_cancel": visit.status == "EXPECTED" and (mine_invite or bool(svc.roles_of(current_user) & HEAD_ROLES)),
        "invited_by_me": mine_invite,
        **{key: value for key, value in svc.approval_fields(visit, settings, now).items() if key not in ("events",)},
    }
    if mine_invite and visit.status in ("EXPECTED", "ARRIVED", "IN"):
        row["pass_path"] = f"/visit/pass/{visit.pass_token}"
    return row


def my_visitors(db: Session, plant_id: str, current_user: dict, now: Optional[datetime] = None) -> dict[str, Any]:
    if svc.is_watchman_only(current_user):
        raise HTTPException(status_code=403, detail="My visitors is for hosts. The gate desk login uses the gate desk.")
    settings = svc.settings_for(db, plant_id)
    today = svc.plant_today(now)
    today_start = svc.day_start_utc(today)
    rows = (db.query(GateVisit).filter(GateVisit.plant_id == str(plant_id), or_(
        GateVisit.status.in_(["ARRIVED", "IN"]),
        (GateVisit.status == "EXPECTED") & (GateVisit.expected_date >= today),
        GateVisit.out_at >= today_start,
        (GateVisit.status == "CANCELLED") & (GateVisit.updated_at >= today_start),
    )).order_by(GateVisit.created_at.desc()).limit(HOST_ROW_LIMIT * 2).all())
    mine = [visit for visit in rows if concerns(visit, current_user, settings, now)]
    gates = {gate.id: gate for gate in db.query(Gate).filter(Gate.plant_id == str(plant_id)).all()}
    view = lambda visit: host_view(visit, settings=settings, gate=gates.get(visit.gate_id), current_user=current_user, now=now)  # noqa: E731
    waiting = sorted([v for v in mine if v.status == "ARRIVED"], key=lambda v: v.arrived_at or datetime.min)
    expected = sorted([v for v in mine if v.status == "EXPECTED" and v.expected_date == today], key=lambda v: v.window_start or time.min)
    upcoming = sorted([v for v in mine if v.status == "EXPECTED" and v.expected_date and v.expected_date > today],
                      key=lambda v: (v.expected_date, v.window_start or time.min))
    inside = sorted([v for v in mine if v.status == "IN"], key=lambda v: v.in_at or datetime.min)
    earlier = [v for v in mine if v.status in ("OUT", "DENIED", "NO_SHOW", "CANCELLED")][:30]
    active_gates = [gate for gate in gates.values() if gate.active and gate.direction in ("IN", "BOTH")]
    return {
        "waiting": [view(v) for v in waiting][:HOST_ROW_LIMIT], "expected": [view(v) for v in expected],
        "upcoming": [view(v) for v in upcoming][:60], "inside": [view(v) for v in inside], "earlier": [view(v) for v in earlier],
        "counts": {"waiting": len(waiting), "needs_answer": sum(1 for v in waiting if view(v)["can_answer"]), "expected": len(expected), "inside": len(inside)},
        "gates": [{"id": str(gate.id), "name": gate.name} for gate in sorted(active_gates, key=lambda g: g.code)],
        "settings": {"remind_minutes": settings.remind_minutes, "escalate_minutes": settings.escalate_minutes},
        "server_time": svc.iso(datetime.utcnow()),
    }


# ── Settings (Owner) ───────────────────────────────────────────────────────────────────────────
def update_visitor_rules(db: Session, plant_id: str, *, remind_minutes: int, escalate_minutes: int, approval_off_purposes: Optional[list[str]],
                         safety_rules_en: Optional[str], safety_rules_hi: Optional[str], expected_version: int, actor: str) -> svc.GateSettings:
    if not 1 <= int(remind_minutes) <= 120 or not 1 <= int(escalate_minutes) <= 240:
        raise HTTPException(status_code=422, detail="Remind after 1 to 120 minutes; tell the plant head after 1 to 240 minutes.")
    if int(escalate_minutes) <= int(remind_minutes):
        raise HTTPException(status_code=422, detail="Tell the plant head after the reminder (a later minute).")
    row = db.query(GatePlantSetting).filter(GatePlantSetting.plant_id == str(plant_id)).with_for_update().first()
    current = int(row.version or 1) if row else 0
    if current != int(expected_version):
        raise HTTPException(status_code=409, detail="The gate settings changed since you opened them. Reload and save again.")
    if not row:
        row = GatePlantSetting(plant_id=str(plant_id), version=0, gate_close_time=svc.DEFAULT_CLOSE, visitor_retention_days=svc.DEFAULT_RETENTION_DAYS)
        db.add(row)
    row.approval_remind_minutes = int(remind_minutes)
    row.approval_escalate_minutes = int(escalate_minutes)
    row.approval_off_purposes = None if approval_off_purposes is None else sorted({str(code).strip().upper() for code in approval_off_purposes if str(code).strip()})
    row.safety_rules_en = svc.clean_text(safety_rules_en, 1500) if safety_rules_en and safety_rules_en.strip() != svc.DEFAULT_SAFETY_EN else None
    row.safety_rules_hi = svc.clean_text(safety_rules_hi, 1500) if safety_rules_hi and safety_rules_hi.strip() != svc.DEFAULT_SAFETY_HI else None
    row.updated_by = actor
    row.updated_at = datetime.utcnow()
    row.version = current + 1
    db.flush()
    return svc.settings_for(db, plant_id)


# ── Timers (gate worker, every ~30 s) ──────────────────────────────────────────────────────────
def _once_for_visit(db: Session, visit: GateVisit, kind: str, key_suffix: str = "") -> bool:
    day = (visit.arrived_at.date() if visit.arrived_at else svc.plant_today())
    return svc._once(db, visit.plant_id, kind, day, f"{visit.id}{key_suffix}")


def sweep_timers(db: Session, now: Optional[datetime] = None) -> dict[str, int]:
    """No answer: remind the host and tell the department after the remind minutes; tell the plant head after
    the escalate minutes; a wait that ran out reminds the host once. Each once per visit (gate_notice_log)."""
    current = now or datetime.utcnow()
    counts = {"reminded": 0, "escalated": 0, "wait_over": 0}
    pending = (db.query(GateVisit).filter(GateVisit.status == "ARRIVED", GateVisit.flow >= 2, GateVisit.needs_approval.is_(True),
                                          GateVisit.approval_status.in_(["PENDING", "WAITING"]))
               .order_by(GateVisit.arrived_at.asc()).limit(500).all())
    settings_cache: dict[str, svc.GateSettings] = {}
    for visit in pending:
        settings = settings_cache.setdefault(visit.plant_id, svc.settings_for(db, visit.plant_id))
        waited = waited_minutes(visit, current)
        if visit.approval_status == "WAITING":
            if visit.wait_until and current >= visit.wait_until and _once_for_visit(db, visit, "VISIT_WAIT_OVER", f":{svc.iso(visit.wait_until)}"):
                roles, emails = svc._host_recipients(visit)
                _notify_host(db, visit, event_type="GATE_VISIT_WAIT_OVER", title=f"Wait time over: {visit.visitor_name}",
                             message=f"{visit.visitor_name} has waited {waited} min at the gate. Approve or decline now.",
                             roles=roles, emails=emails, buttons=answer_buttons(visit), priority="critical")
                counts["wait_over"] += 1
            continue
        if waited >= settings.remind_minutes and _once_for_visit(db, visit, "VISIT_REMIND"):
            roles, emails = svc._host_recipients(visit)
            dept_roles = host_department_roles(visit)
            _notify_host(db, visit, event_type="GATE_VISIT_REMIND", title=f"Still waiting: {visit.visitor_name}",
                         message=f"{_visit_words(visit)} · at the gate since {_clock(visit.arrived_at)} ({waited} min). "
                                 f"{'Your department has also been told.' if emails and dept_roles else ''}".strip(),
                         roles=roles, emails=emails, buttons=answer_buttons(visit), priority="critical")
            if emails and dept_roles:
                _notify_host(db, visit, event_type="GATE_VISIT_REMIND_DEPT", title=f"Visitor waiting for {visit.host_name or 'your colleague'}: {visit.visitor_name}",
                             message=f"{_visit_words(visit)} · no answer for {waited} min. You may answer for your department.",
                             roles=dept_roles, buttons=answer_buttons(visit), priority="action")
            _log(visit, "system", "reminded", minutes=waited)
            counts["reminded"] += 1
        if waited >= settings.escalate_minutes and _once_for_visit(db, visit, "VISIT_ESCALATE"):
            _notify_host(db, visit, event_type="GATE_VISIT_ESCALATE", title=f"No answer for {waited} min: {visit.visitor_name}",
                         message=f"{visit.visitor_name} ({_visit_words(visit)}) is waiting at the gate for {svc._host_words(visit)} since "
                                 f"{_clock(visit.arrived_at)}. Approve, decline, or call the host.",
                         roles=["PlantManager"], buttons=answer_buttons(visit), priority="critical")
            _log(visit, "system", "escalated", minutes=waited)
            counts["escalated"] += 1
    db.flush()
    return counts
