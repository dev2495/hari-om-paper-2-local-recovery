#!/usr/bin/env python3
# ───────────────────────────────────────────────────────────────────────────────────────────────────────────────
# NEVER POINT THIS AT LIVE. It writes test data through the BFF AND edits the local Postgres databases directly
# (it moves visit arrival times back to trigger the 3 / 6 minute timers). It refuses to run unless
# ERP_ISOLATED_VERIFY=1 is set, the BFF and Postgres are on loopback, and every database it opens carries the
# isolated prefix (hariom_nverify_). See orchestration/RUNBOOK.md.
# ───────────────────────────────────────────────────────────────────────────────────────────────────────────────
"""End-to-end API check for Stream C of the 30 Nov 2026 build (visitors: the host approves first), via the BFF.

Covers: check-in asks the host at once; Let in refused before approval; approve → Let in (escort) → Visitor with
me → Meeting over → Out, and the pass is dead after Out; decline with a VISIT_DECLINE reason and the gate closes
it; a department host's first answer wins; reminder at 3 min and plant head at 6 min (once each); phone approval
logged "by phone"; an invite pass works in its window once and fails the next day / second use; Delivery needs no
approval; the host never sees the visitor's mobile; My visitors is closed to the Watchman-only login; the safety
tick on the public check-in; user mobile validation and the gate's host contacts; push subscribe / unsubscribe
endpoints (no real push is delivered: the fake device is removed before any visitor alert is sent).

    . orchestration/local_env.sh        # sets ERP_ISOLATED_VERIFY=1 and ERP_DB_PREFIX=hariom_nverify_
    hariom-erp/venv-verify/bin/python hari-om-erp/scripts/e2e/flows_2026_11_30_C.py [--only core,timers,invite,push] [--fast]

--fast skips the timer checks (they wait up to ~3 minutes for the gate worker, which runs every
GATE_VISIT_TIMER_SECONDS, default 30 s). Data: Plant A, gate MAIN, the nverify.* users of RUNBOOK.md (a second
Store user nverify.store2.a@example.com is made on first run). Prints one PASS / FAIL line per check; exit 1 on
any FAIL.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import random
import string
import sys
import time
import traceback
import uuid
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import psycopg2
import requests

# ── Isolation guard: the local verify stack only, never live ──────────────────────────────────────────────────
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
ISOLATED_PREFIX = "hariom_nverify_"
BFF = os.getenv("BFF", "http://127.0.0.1:24000")
DB_PREFIX = os.getenv("ERP_DB_PREFIX", ISOLATED_PREFIX)
PG = dict(host=os.getenv("PGHOST_E2E", "127.0.0.1"), port=int(os.getenv("PGPORT_E2E", "5432")))


def isolation_problems(env=os.environ, bff=BFF, db_prefix=DB_PREFIX, pg_host=PG["host"]) -> list[str]:
    problems = []
    if env.get("ERP_ISOLATED_VERIFY") != "1":
        problems.append("ERP_ISOLATED_VERIFY=1 is not set (source orchestration/local_env.sh)")
    if (urlparse(bff).hostname or "") not in LOOPBACK:
        problems.append(f"the BFF {bff!r} is not on loopback")
    if not db_prefix.startswith(ISOLATED_PREFIX):
        problems.append(f"the database prefix {db_prefix!r} is not the isolated {ISOLATED_PREFIX!r}")
    if pg_host not in LOOPBACK:
        problems.append(f"Postgres host {pg_host!r} is not on loopback")
    return problems


if __name__ == "__main__" and isolation_problems():
    sys.exit("Refusing to run (this script must never point at live): " + "; ".join(isolation_problems()))
ADMIN_EMAIL = os.getenv("E2E_ADMIN_EMAIL", "admin@hariom.com")
ADMIN_PW = os.getenv("E2E_ADMIN_PASSWORD", "admin123")
PW = os.getenv("E2E_USER_PASSWORD", "Nverify_User1!")
PA = "00000000-0000-0000-0000-0000000000a1"
IST = ZoneInfo("Asia/Kolkata")
NOW_IST = dt.datetime.now(IST)
TODAY = NOW_IST.date()
RUN = "".join(random.choice(string.digits) for _ in range(4))
TAG = f"E2E-C{TODAY:%d%m}-{RUN}"
RELAY_WAIT = int(os.getenv("E2E_RELAY_WAIT", "45"))  # the audit relay posts notifications every 5 s
TIMER_WAIT = int(os.getenv("E2E_TIMER_WAIT", "150"))  # the gate worker's visitor timer runs every 30 s

RESULTS: list[tuple[str, str, str, str]] = []
CTX: dict = {}


class Api:
    def __init__(self, email: str, pw: str = PW, plant: str = PA):
        self.email, self.pw, self.plant = email, pw, plant
        self.login()

    def login(self):
        # The BFF session cookie lives 15 min (SESSION_IDLE_SECONDS) and only the browser renews it; a login made
        # at the start and used again after a long wait (the 3 / 6 min timers) comes back 401 "Not authenticated".
        self.s = requests.Session()
        r = self.s.post(f"{BFF}/api/auth/login", json={"email": self.email, "password": self.pw}, timeout=30)
        if r.status_code != 200:
            raise RuntimeError(f"login {self.email}: {r.status_code} {r.text[:200]}")
        self.me = r.json().get("user") or {}

    def req(self, method, path, body=None, params=None, plant=None):
        for attempt in range(6):
            try:
                r = self.s.request(method, BFF + path, headers={"X-Plant-ID": plant or self.plant}, json=body, params=params, timeout=90)
                if r.status_code == 401 and attempt == 0 and "Not authenticated" in r.text:
                    self.login()
                    continue
                if r.status_code in (502, 503, 504) and attempt < 5:
                    raise requests.ConnectionError(f"{r.status_code}")
                return r
            except requests.ConnectionError:
                time.sleep(6)
        raise RuntimeError(f"{method} {path}: no answer")

    def ok(self, method, path, body=None, params=None, plant=None, want=(200, 201)):
        r = self.req(method, path, body, params, plant)
        if r.status_code not in want:
            raise AssertionError(f"{method} {path} -> {r.status_code} {r.text[:400]}")
        try:
            return r.json()
        except Exception:
            return {}

    get = lambda self, p, **k: self.ok("GET", p, **k)  # noqa: E731
    post = lambda self, p, b=None, **k: self.ok("POST", p, b, **k)  # noqa: E731
    put = lambda self, p, b=None, **k: self.ok("PUT", p, b, **k)  # noqa: E731


def rows(x):
    if isinstance(x, list):
        return x
    if isinstance(x, dict):
        for k in ("items", "rows", "results", "data"):
            if isinstance(x.get(k), list):
                return x[k]
    return []


def check(flow: str, name: str, cond: bool, detail: str = ""):
    RESULTS.append((flow, name, "PASS" if cond else "FAIL", str(detail)[:300]))
    return cond


def step(flow: str, name: str):
    def run(fn):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            RESULTS.append((flow, name, "FAIL", f"{type(exc).__name__}: {str(exc)[:280]}"))
            if os.getenv("E2E_TRACE"):
                traceback.print_exc()
    return run


def db(name: str):
    if isolation_problems():
        raise RuntimeError("not the isolated stack: " + "; ".join(isolation_problems()))
    dbname = f"{DB_PREFIX}{name}"
    assert dbname.startswith(ISOLATED_PREFIX), dbname
    return psycopg2.connect(dbname=dbname, **PG)


def sql(name: str, query: str, args=()):
    with db(name) as conn, conn.cursor() as cur:
        cur.execute(query, args)
        try:
            return cur.fetchall()
        except psycopg2.ProgrammingError:
            return cur.rowcount


def mobile() -> str:
    return "9" + "".join(random.choice(string.digits) for _ in range(9))


def token_of(pass_code: str) -> str:
    return str(pass_code).split("|", 2)[2]


def notes_for(api: Api, visit_id: str, event_type: str, wait: int = RELAY_WAIT) -> list[dict]:
    """The user's notifications of this event for this visit, waiting for the relay (every 5 s)."""
    deadline = time.time() + wait
    while True:
        items = rows(api.get("/api/auth/notifications", params={"event_prefix": "GATE_VISIT", "limit": 100}))
        found = [n for n in items if n.get("event_type") == event_type and str((n.get("payload") or {}).get("visit_id")) == str(visit_id)]
        if found or time.time() >= deadline:
            return found
        time.sleep(3)


# ───────────────────────────────────────────────────────────── setup
def users():
    U = {"admin": Api(ADMIN_EMAIL, ADMIN_PW)}
    for key, email in (("owner", "nverify.owner@example.com"), ("pm", "nverify.pm.a@example.com"), ("store", "nverify.store.a@example.com"),
                       ("planner", "nverify.planner.a@example.com"), ("watchman", "nverify.watchman.a@example.com"),
                       ("sales", "nverify.sales.a@example.com")):
        U[key] = Api(email)
    existing = {u["email"].lower(): u for u in rows(U["admin"].get("/api/auth/users"))}
    email = "nverify.store2.a@example.com"
    if email not in existing:
        U["admin"].post("/api/auth/users", {"name": "Nverify Store Two A", "email": email, "password": PW, "plant_id": PA,
                                            "role_names": ["Store"], "allowed_plant_ids": [PA], "is_owner_all_plants": False})
    U["store2"] = Api(email)
    CTX["users"] = {u["email"].lower(): u for u in rows(U["admin"].get("/api/auth/users"))}
    gates = rows(U["owner"].get("/api/gate/gates"))
    CTX["gate"] = next(g for g in gates if g["code"] == "MAIN")
    hosts = U["watchman"].get("/api/gate/hosts")
    CTX["sales_host"] = next(h for h in rows(hosts) if h["id"] == str(U["sales"].me.get("id") or CTX["users"]["nverify.sales.a@example.com"]["id"]))
    return U


def walk_in(U, *, host_user=None, department=None, purpose="VP-MEETING", name=None):
    body = {"request_id": str(uuid.uuid4()), "gate_id": CTX["gate"]["id"], "mobile": mobile(), "name": name or f"{TAG} Visitor",
            "company": "Mehta Engineering", "purpose_code": purpose, "people": 2, "safety_ack": True, "let_in": False}
    if department:
        body["host_department_key"] = department
    else:
        body["host_user_id"] = host_user or CTX["sales_host"]["id"]
    made = U["watchman"].post("/api/gate/visits", body)
    return made["visit"], made["pass_code"]


# ───────────────────────────────────────────────────────────── core: ask, refuse, approve, inside, out, dead pass
def core(U):
    F = "C1 Approval first"
    w, sales = U["watchman"], U["sales"]

    @step(F, "check-in asks the host at once; Let in refused; approve; escort; with me; meeting over; out; pass dead")
    def _():
        visit, code = walk_in(U)
        vid = visit["id"]
        check(F, "walk-in needs approval (PENDING), Let in closed", visit.get("approval_status") == "PENDING" and visit.get("can_let_in") is False, visit)
        asks = notes_for(sales, vid, "GATE_VISIT_ASK")
        check(F, "host is told at check-in (GATE_VISIT_ASK, opens My visitors)", bool(asks) and asks[0]["href"].startswith("/my-visitors"), asks[:1])
        if asks:
            keys = [b.get("key") for b in (asks[0].get("action") or {}).get("buttons", [])]
            check(F, "alert has Approve / come to gate / wait 10-20-30 / Decline", keys[:6] == ["approve", "approve_gate", "wait_10", "wait_20", "wait_30", "decline"], keys)
        r = w.req("POST", f"/api/gate/visits/{vid}/in", {})
        check(F, "Let in refused before approval (409)", r.status_code == 409, r.text[:200])
        r = U["planner"].req("POST", f"/api/gate/visits/{vid}/approve", {"how": "SEND_IN"})
        check(F, "someone else cannot approve (403)", r.status_code == 403, r.text[:200])
        pub = requests.get(f"{BFF}/api/public/visit/pass/{token_of(code)}", timeout=30).json()
        check(F, "pass shows amber 'waiting for approval'", pub.get("stage") == "WAITING_APPROVAL", pub.get("stage"))
        ans = sales.post(f"/api/gate/visits/{vid}/approve", {"how": "SEND_IN"})
        check(F, "host approves (message for the bell)", ans.get("ok") and ans["visit"]["approval_status"] == "APPROVED", ans.get("message"))
        pub = requests.get(f"{BFF}/api/public/visit/pass/{token_of(code)}", timeout=30).json()
        check(F, "pass turns green 'approved'", pub.get("stage") == "APPROVED", pub.get("stage"))
        inside = w.post(f"/api/gate/visits/{vid}/in", {"escort": "GUARD"})
        check(F, "Let in works after approval, escort Guard", inside["status"] == "IN" and inside.get("escort") == "GUARD", inside.get("escort"))
        check(F, "host told the visitor is coming in", bool(notes_for(sales, vid, "GATE_VISIT_LET_IN")))
        sales.post(f"/api/gate/visits/{vid}/with-host")
        over = sales.post(f"/api/gate/visits/{vid}/meeting-over")
        check(F, "Visitor with me + Meeting over recorded", bool(over["visit"].get("with_host_at")) and bool(over["visit"].get("meeting_over_at")))
        desk = w.get("/api/gate/desk", params={"gate_id": CTX["gate"]["id"]})
        row = next((r for r in desk["inside"] if r["id"] == vid), {})
        check(F, "gate desk sees 'meeting over' (on the way out)", bool(row.get("meeting_over_at")), row.get("meeting_over_at"))
        out = w.post("/api/gate/visits/scan", {"code": code})
        check(F, "scan at the gate marks Out", out.get("action") == "OUT", out.get("action"))
        pub = requests.get(f"{BFF}/api/public/visit/pass/{token_of(code)}", timeout=30).json()
        check(F, "pass after Out: 'Visit over', no QR", pub.get("status") == "OUT" and pub.get("pass_code") is None, pub.get("pass_code"))
        r = w.req("POST", "/api/gate/visits/scan", {"code": code})
        check(F, "the used pass is refused at the gate (410)", r.status_code == 410, r.text[:200])
        r = w.req("POST", "/api/gate/visits/scan-out", {"code": code})
        check(F, "old scan-out refuses it too (410)", r.status_code == 410, r.text[:200])

    F2 = "C2 Decline"

    @step(F2, "decline with a VISIT_DECLINE reason; Let in refused; the gate closes it")
    def _():
        visit, code = walk_in(U)
        vid = visit["id"]
        r = sales.req("POST", f"/api/gate/visits/{vid}/decline", {})
        check(F2, "decline needs a reason (422)", r.status_code == 422, r.text[:200])
        ans = sales.post(f"/api/gate/visits/{vid}/decline", {"reason_code": "VD-NOT-TODAY"})
        check(F2, "host declines: Not available today", ans["visit"]["approval_status"] == "DECLINED" and ans["visit"]["decline_code"] == "VD-NOT-TODAY", ans["visit"].get("decline_label"))
        pub = requests.get(f"{BFF}/api/public/visit/pass/{token_of(code)}", timeout=30).json()
        check(F2, "pass says the host cannot meet today", pub.get("stage") == "DECLINED", pub.get("stage"))
        r = w.req("POST", f"/api/gate/visits/{vid}/in", {})
        check(F2, "Let in refused after decline (409)", r.status_code == 409, r.text[:200])
        closed = w.post(f"/api/gate/visits/{vid}/close-declined", {})
        check(F2, "Tell visitor · close → DENIED with the host's reason", closed["status"] == "DENIED" and "Declined by host" in (closed.get("deny_label") or ""), closed.get("deny_label"))

    F3 = "C3 Department host"

    @step(F3, "department host: everyone in it is told; first answer wins")
    def _():
        visit, _code = walk_in(U, department="STORES")
        vid = visit["id"]
        check(F3, "both Store users are told", bool(notes_for(U["store"], vid, "GATE_VISIT_ASK")) and bool(notes_for(U["store2"], vid, "GATE_VISIT_ASK")))
        first = U["store"].post(f"/api/gate/visits/{vid}/approve", {"how": "AT_GATE"})
        check(F3, "first answer (approve, coming to the gate) wins", first["visit"]["approval_status"] == "APPROVED")
        r = U["store2"].req("POST", f"/api/gate/visits/{vid}/decline", {"reason_code": "VD-IN-MEETING"})
        check(F3, "a later answer is refused: 'Already approved by …' (409)", r.status_code == 409 and "Already approved" in r.text, r.text[:200])
        check(F3, "the others see who answered (GATE_VISIT_ANSWERED)", bool(notes_for(U["store2"], vid, "GATE_VISIT_ANSWERED")))
        inside = w.post(f"/api/gate/visits/{vid}/in", {})
        check(F3, "escort defaults to 'host collects at gate'", inside.get("escort") == "HOST", inside.get("escort"))
        r = w.req("POST", f"/api/gate/visits/{vid}/out", {})
        check(F3, "out", r.status_code == 200, r.status_code)

    F4 = "C4 Delivery"

    @step(F4, "Delivery needs no approval; Stores is told")
    def _():
        visit, _code = walk_in(U, department="STORES", purpose="VP-DELIVERY")
        vid = visit["id"]
        check(F4, "no approval needed, Let in open", visit.get("needs_approval") is False and visit.get("can_let_in") is True, visit.get("approval_status"))
        check(F4, "Stores told (GATE_VISIT_DELIVERY)", bool(notes_for(U["store"], vid, "GATE_VISIT_DELIVERY")))
        inside = w.post(f"/api/gate/visits/{vid}/in", {})
        check(F4, "let in at once", inside["status"] == "IN")
        w.post(f"/api/gate/visits/{vid}/out", {})

    F5 = "C5 Privacy and roles"

    @step(F5, "host never sees the visitor's mobile; Watchman-only has no My visitors; override needs the plant head")
    def _():
        number = mobile()
        body = {"request_id": str(uuid.uuid4()), "gate_id": CTX["gate"]["id"], "mobile": number, "name": f"{TAG} Private", "purpose_code": "VP-MEETING",
                "people": 1, "safety_ack": True, "host_user_id": CTX["sales_host"]["id"]}
        visit = w.post("/api/gate/visits", body)["visit"]
        mine = sales.get("/api/gate/my-visitors")
        row = next((r for r in mine["waiting"] if r["id"] == visit["id"]), None)
        check(F5, "the visit is in the host's 'Waiting for me' with buttons", bool(row and row.get("can_answer")), row and row.get("approval_status"))
        check(F5, "My visitors carries no mobile or photo", row is not None and "mobile" not in row and "photo_url" not in row and number not in json.dumps(mine))
        r = sales.req("GET", f"/api/gate/visits/{visit['id']}/photo")
        check(F5, "visitor photo refused to the host (403)", r.status_code == 403, r.status_code)
        r = w.req("GET", "/api/gate/my-visitors")
        check(F5, "Watchman-only login gets no My visitors (403)", r.status_code == 403, r.status_code)
        r = w.req("POST", f"/api/gate/visits/{visit['id']}/in", {"override_code": "VO-HOST-UNREACHABLE"})
        check(F5, "watchman cannot override (403)", r.status_code == 403, r.status_code)
        done = U["pm"].post(f"/api/gate/visits/{visit['id']}/in", {"override_code": "VO-HOST-UNREACHABLE"})
        check(F5, "plant head lets in with a reason (logged)", done["status"] == "IN" and done.get("approval_channel") == "OVERRIDE" and bool(done.get("override_reason")))
        U["pm"].post(f"/api/gate/visits/{visit['id']}/out", {})

    F6 = "C6 Safety tick (public)"

    @step(F6, "the visitor's own check-in needs the safety tick")
    def _():
        token = (CTX["gate"].get("qr_token") or "")
        if not token:
            token = next(g for g in rows(U["admin"].get("/api/gate/gates")) if g["code"] == "MAIN").get("qr_token") or ""
        form = requests.get(f"{BFF}/api/public/visit/{token}", timeout=30).json()
        check(F6, "public form carries the safety rules (EN + HI)", bool(form.get("safety_rules_en")) and bool(form.get("safety_rules_hi")))
        body = {"request_id": str(uuid.uuid4()), "mobile": mobile(), "name": f"{TAG} Self", "purpose_code": "VP-MEETING", "people": 1,
                "host_user_id": CTX["sales_host"]["id"]}
        r = requests.post(f"{BFF}/api/public/visit/{token}", json=body, timeout=30)
        check(F6, "without the tick: refused (422)", r.status_code == 422, r.text[:200])
        r = requests.post(f"{BFF}/api/public/visit/{token}", json={**body, "request_id": str(uuid.uuid4()), "safety_ack": True}, timeout=30)
        ok = r.status_code == 200 and r.json()["pass"].get("stage") == "WAITING_APPROVAL"
        check(F6, "with the tick: pass 'waiting for approval'", ok, r.text[:200])
        if ok:
            vid = sql("inventorydb", "SELECT id::text FROM gate_visits WHERE pass_token = %s", (r.json()["pass_token"],))[0][0]
            sales.post(f"/api/gate/visits/{vid}/decline", {"reason_code": "VD-NOT-EXPECTED"})
            w.post(f"/api/gate/visits/{vid}/close-declined", {})


# ───────────────────────────────────────────────────────────── timers: 3 min reminder, 6 min plant head, phone approval
def timers(U):
    F = "C7 Timers 3 / 6 min"
    w, sales = U["watchman"], U["sales"]

    @step(F, "reminder + department at 3 min, plant head at 6 min, once each; phone approval")
    def _():
        visit, _code = walk_in(U)
        vid = visit["id"]
        sql("inventorydb", "UPDATE gate_visits SET arrived_at = arrived_at - interval '4 minutes' WHERE id = %s AND status = 'ARRIVED'", (vid,))
        reminded = notes_for(sales, vid, "GATE_VISIT_REMIND", wait=TIMER_WAIT)
        check(F, "host reminded after 3 min", bool(reminded), "worker runs every GATE_VISIT_TIMER_SECONDS (30 s)")
        check(F, "plant head not told yet at 4 min", not notes_for(U["pm"], vid, "GATE_VISIT_ESCALATE", wait=0))
        sql("inventorydb", "UPDATE gate_visits SET arrived_at = arrived_at - interval '3 minutes' WHERE id = %s AND status = 'ARRIVED'", (vid,))
        escalated = notes_for(U["pm"], vid, "GATE_VISIT_ESCALATE", wait=TIMER_WAIT)
        check(F, "plant head told after 6 min", bool(escalated))
        time.sleep(35)  # one more timer cycle: nothing is sent twice
        log = sql("inventorydb", "SELECT kind, count(*) FROM gate_notice_log WHERE key = %s GROUP BY kind", (vid,))
        counts = {kind: n for kind, n in log}
        check(F, "notice log: one reminder, one plant-head notice", counts.get("VISIT_REMIND") == 1 and counts.get("VISIT_ESCALATE") == 1, counts)
        check(F, "no second reminder", len(notes_for(sales, vid, "GATE_VISIT_REMIND", wait=0)) == 1)
        mine = U["pm"].get("/api/gate/my-visitors")
        check(F, "plant head sees it in My visitors after 6 min", any(r["id"] == vid for r in mine["waiting"]))
        row = w.post(f"/api/gate/visits/{vid}/phone-approval", {"host_name": CTX["sales_host"]["name"]})
        check(F, "watchman records 'Approved on phone' (logged by phone)",
              row.get("approval_channel") == "PHONE" and any(e.get("action") == "approved_by_phone" for e in row.get("events") or []), row.get("approval_channel"))
        inside = w.post(f"/api/gate/visits/{vid}/in", {})
        check(F, "Let in works after phone approval", inside["status"] == "IN")
        w.post(f"/api/gate/visits/{vid}/out", {})


# ───────────────────────────────────────────────────────────── invites
def invites(U):
    F = "C8 Invite pass"
    w, sales = U["watchman"], U["sales"]

    @step(F, "invite: pre-approved, works in its window once, fails the next day")
    def _():
        start = max(0, NOW_IST.hour - 1)
        body = {"request_id": str(uuid.uuid4()), "name": f"{TAG} Invitee", "mobile": mobile(), "company": "Akshat Papers", "expected_date": TODAY.isoformat(),
                "window_start": f"{start:02d}:00", "window_end": "23:59", "purpose_code": "VP-VENDOR", "people": 1}
        made = sales.post("/api/gate/invites", body)
        vid = made["visit"]["id"]
        check(F, "invite is EXPECTED and pre-approved by the host", made["visit"]["status"] == "EXPECTED" and made["visit"]["approval_channel"] == "INVITE")
        check(F, "pass link returned for WhatsApp", made.get("pass_path", "").startswith("/visit/pass/"), made.get("pass_path"))
        code = "HARIOM|VISIT|" + made["pass_path"].rsplit("/", 1)[1]
        mine = sales.get("/api/gate/my-visitors")
        check(F, "My visitors › Expected today lists it", any(r["id"] == vid for r in mine["expected"]))
        desk = w.get("/api/gate/desk", params={"gate_id": CTX["gate"]["id"]})
        check(F, "gate desk › Expected today lists it", any(r["id"] == vid for r in desk.get("expected") or []))
        scanned = w.post("/api/gate/visits/scan", {"code": code})
        check(F, "scan: 'Pre-approved by <host> · today …'", scanned.get("action") == "ARRIVED" and scanned.get("message", "").startswith("Pre-approved by"), scanned.get("message"))
        inside = w.post(f"/api/gate/visits/{vid}/in", {})
        check(F, "Let in at once (no waiting)", inside["status"] == "IN")
        arrived = notes_for(sales, vid, "GATE_VISIT_ARRIVED")
        check(F, "host gets 'Your visitor has arrived'", bool(arrived) and arrived[0]["title"].startswith("Your visitor has arrived"))
        w.post("/api/gate/visits/scan", {"code": code})
        r = w.req("POST", "/api/gate/visits/scan", {"code": code})
        check(F, "second use refused (410)", r.status_code == 410, r.text[:200])

        later = sales.post("/api/gate/invites", {**body, "request_id": str(uuid.uuid4()), "name": f"{TAG} Tomorrow", "mobile": mobile(),
                                                 "expected_date": (TODAY + dt.timedelta(days=1)).isoformat(), "window_start": "00:00"})
        code2 = "HARIOM|VISIT|" + later["pass_path"].rsplit("/", 1)[1]
        r = w.req("POST", "/api/gate/visits/scan", {"code": code2})
        check(F, "an invite for tomorrow is refused today (409)", r.status_code == 409, r.text[:200])
        sql("inventorydb", "UPDATE gate_visits SET expected_date = %s WHERE id = %s AND status = 'EXPECTED'", (TODAY - dt.timedelta(days=1), later["visit"]["id"]))
        r = w.req("POST", "/api/gate/visits/scan", {"code": code2})
        check(F, "the day after its date the pass fails (409/410)", r.status_code in (409, 410), r.text[:200])
        third = sales.post("/api/gate/invites", {**body, "request_id": str(uuid.uuid4()), "name": f"{TAG} Cancelled", "mobile": mobile()})
        sales.post(f"/api/gate/invites/{third['visit']['id']}/cancel")
        r = w.req("POST", "/api/gate/visits/scan", {"code": "HARIOM|VISIT|" + third["pass_path"].rsplit("/", 1)[1]})
        check(F, "a cancelled invite's pass is refused (410)", r.status_code == 410, r.text[:200])


# ───────────────────────────────────────────────────────────── user mobile, host contacts, push endpoints
def push_and_mobile(U):
    F = "C9 Mobile + phone alerts"
    admin, sales, w = U["admin"], U["sales"], U["watchman"]

    @step(F, "user mobile validated; the gate's Call list; push subscribe / unsubscribe")
    def _():
        sales_user = CTX["users"]["nverify.sales.a@example.com"]
        r = admin.req("PUT", f"/api/auth/users/{sales_user['id']}", {"mobile": "12345"})
        check(F, "a bad mobile is refused (422)", r.status_code == 422, r.text[:200])
        saved = admin.put(f"/api/auth/users/{sales_user['id']}", {"mobile": "+91 98765 43210"})
        check(F, "mobile saved as 10 digits", saved.get("mobile") == "9876543210", saved.get("mobile"))
        contacts = rows(w.get("/api/gate/host-contacts"))
        check(F, "gate desk Call list has the host's mobile", any(c["id"] == sales_user["id"] and c["mobile"] == "9876543210" for c in contacts))
        r = sales.req("GET", "/api/gate/host-contacts")
        check(F, "a host cannot read the Call list (403)", r.status_code == 403, r.status_code)
        form_hosts = requests.get(f"{BFF}/api/public/visit/{(CTX['gate'].get('qr_token') or 'x' * 22)}/hosts", timeout=30)
        check(F, "the visitor's public host list has no mobile", "9876543210" not in form_hosts.text)
        config = sales.get("/api/auth/push/config")
        check(F, "push config: enabled with a VAPID public key", config.get("enabled") is True and len(config.get("public_key") or "") >= 80, config)
        again = sales.get("/api/auth/push/config")
        check(F, "the VAPID key is made once (same key twice)", again.get("public_key") == config.get("public_key"))
        r = sales.req("POST", "/api/auth/push/subscriptions", {"endpoint": "https://127.0.0.1/steal", "keys": {"p256dh": "B" * 87, "auth": "a" * 22}})
        check(F, "a non-push endpoint is refused (422)", r.status_code == 422, r.text[:200])
        endpoint = f"https://fcm.googleapis.com/fcm/send/e2e-{TAG}-{uuid.uuid4().hex}"
        sub = sales.post("/api/auth/push/subscriptions", {"endpoint": endpoint, "keys": {"p256dh": "B" * 87, "auth": "a" * 22}, "device_label": "E2E"})
        check(F, "subscribe this device", sub.get("ok") is True and sub.get("devices", 0) >= 1, sub)
        gone = sales.post("/api/auth/push/subscriptions/remove", {"endpoint": endpoint})
        check(F, "unsubscribe this device", gone.get("removed") == 1, gone)
        test = sales.post("/api/auth/push/test")
        check(F, "test alert with no device says so (no send)", test.get("ok") is False and test.get("devices") == 0, test)
        settings = w.get("/api/gate/settings")
        check(F, "gate settings carry the 3 / 6 minute rules", settings.get("remind_minutes") and settings.get("escalate_minutes"), settings.get("remind_minutes"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="core,timers,invite,push")
    ap.add_argument("--fast", action="store_true", help="skip the timer checks (they wait for the gate worker)")
    args = ap.parse_args()
    parts = set(args.only.split(","))
    print(f"run {TAG} against {BFF}")
    U = users()
    CTX["gate"] = next((g for g in rows(U["admin"].get("/api/gate/gates")) if g["code"] == "MAIN"), CTX["gate"])
    if "push" in parts:
        push_and_mobile(U)  # first: the fake device is removed before any visitor alert is sent
    if "core" in parts:
        core(U)
    if "invite" in parts:
        invites(U)
    if "timers" in parts and not args.fast:
        timers(U)
    width = max(len(f) for f, *_ in RESULTS) if RESULTS else 10
    print()
    print(f"{'Flow':<{width}}  {'Result':<6}  Check")
    print("-" * (width + 80))
    for flow, name, res, detail in RESULTS:
        print(f"{flow:<{width}}  {res:<6}  {name}" + (f"\n{'':<{width}}          ↳ {detail}" if res == "FAIL" or os.getenv("E2E_VERBOSE") else ""))
    fails = sum(1 for r in RESULTS if r[2] == "FAIL")
    print(f"\n{len(RESULTS) - fails} PASS · {fails} FAIL · run {TAG}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
