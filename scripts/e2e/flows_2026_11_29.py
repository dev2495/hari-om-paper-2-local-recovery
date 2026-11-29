#!/usr/bin/env python3
# ───────────────────────────────────────────────────────────────────────────────────────────────────────────────
# NEVER POINT THIS AT LIVE. It writes test data through the BFF AND edits the local Postgres databases directly
# (it moves rows back in time). It refuses to run unless ERP_ISOLATED_VERIFY=1 is set, the BFF and Postgres are
# on loopback, and every database it opens carries the isolated prefix (hariom_nverify_). See RUNBOOK.md.
# ───────────────────────────────────────────────────────────────────────────────────────────────────────────────
"""End-to-end API check for the 29 Nov 2026 release (R1 quick fixes + R3 transport), through the BFF.

Runs against the LOCAL isolated stack only (loopback BFF, test users and values from orchestration/RUNBOOK.md).
Every run makes its own uniquely named data (run tag), so it can be run again and again. A few checks need
data older than today (back-dated issue, trips open > 24 h, PUC expiry); the script moves those rows back in
the local Postgres databases directly (loopback only), exactly as the plan's acceptance checks describe.

    . orchestration/local_env.sh        # sets ERP_ISOLATED_VERIFY=1 and ERP_DB_PREFIX=hariom_nverify_
    hariom-erp/venv-verify/bin/python hari-om-erp/scripts/e2e/flows_2026_11_29.py [--only r1,r3,smoke]

Credentials come from E2E_ADMIN_EMAIL / E2E_ADMIN_PASSWORD (bootstrap admin) and E2E_USER_PASSWORD (every
nverify.* user); only once the guard is satisfied do they default to the local test values in RUNBOOK.md.

Prints a PASS / FAIL table and exits 1 when anything failed.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import random
import string
import sys
import traceback
import uuid
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from urllib.parse import urlparse

import psycopg2
import requests

# ── Isolation guard: the local verify stack only, never live ──────────────────────────────────────────────────
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
ISOLATED_PREFIX = "hariom_nverify_"
BFF = os.getenv("BFF", "http://127.0.0.1:24000")
DB_PREFIX = os.getenv("ERP_DB_PREFIX", ISOLATED_PREFIX)
PG = dict(host=os.getenv("PGHOST_E2E", "127.0.0.1"), port=int(os.getenv("PGPORT_E2E", "5432")))


def isolation_problems(env=os.environ, bff=BFF, db_prefix=DB_PREFIX, pg_host=PG["host"]) -> list[str]:
    """Why this run must not start (empty = the isolated local stack)."""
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
# Test credentials: from the environment, else the local stack's test values (only reached once the guard passed).
ADMIN_EMAIL = os.getenv("E2E_ADMIN_EMAIL", "admin@hariom.com")
ADMIN_PW = os.getenv("E2E_ADMIN_PASSWORD", "admin123")
PW = os.getenv("E2E_USER_PASSWORD", "Nverify_User1!")
PA = "00000000-0000-0000-0000-0000000000a1"
PB = "00000000-0000-0000-0000-0000000000b2"
IST = ZoneInfo("Asia/Kolkata")
NOW_IST = dt.datetime.now(IST)
TODAY = NOW_IST.date()
RUN = "".join(random.choice(string.digits) for _ in range(4))
TAG = f"E2E{TODAY:%d%m}-{RUN}"

RESULTS: list[tuple[str, str, str, str]] = []  # (flow, check, PASS/FAIL, detail)
CTX: dict = {}


# ───────────────────────────────────────────────────────────── helpers
class Api:
    def __init__(self, email: str, pw: str = PW, plant: str = PA):
        self.email, self.plant = email, plant
        self.s = requests.Session()
        r = self.s.post(f"{BFF}/api/auth/login", json={"email": email, "password": pw}, timeout=30)
        if r.status_code != 200:
            raise RuntimeError(f"login {email}: {r.status_code} {r.text[:200]}")
        self.me = r.json().get("user") or {}

    def req(self, method, path, body=None, params=None, plant=None):
        for attempt in range(6):  # services restart for ~30 s when the orchestrator merges
            try:
                r = self.s.request(method, BFF + path, headers={"X-Plant-ID": plant or self.plant}, json=body, params=params, timeout=90)
                if r.status_code in (502, 503, 504) and attempt < 5:
                    raise requests.ConnectionError(f"{r.status_code}")
                return r
            except requests.ConnectionError:
                import time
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
    patch = lambda self, p, b=None, **k: self.ok("PATCH", p, b, **k)  # noqa: E731
    put = lambda self, p, b=None, **k: self.ok("PUT", p, b, **k)  # noqa: E731


def rows(x):
    if isinstance(x, list):
        return x
    if isinstance(x, dict):
        for k in ("items", "rows", "results", "orders", "bills", "vendors", "customers", "lots", "data"):
            if isinstance(x.get(k), list):
                return x[k]
    return []


def check(flow: str, name: str, cond: bool, detail: str = ""):
    RESULTS.append((flow, name, "PASS" if cond else "FAIL", str(detail)[:300]))
    return cond


def step(flow: str, name: str):
    """Decorator-free guard: run fn, record an exception as FAIL."""
    def run(fn):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            RESULTS.append((flow, name, "FAIL", f"{type(exc).__name__}: {str(exc)[:280]}"))
            if os.getenv("E2E_TRACE"):
                traceback.print_exc()
    return run


def expect_status(api: Api, method: str, path: str, body, status: int | tuple, **kw):
    r = api.req(method, path, body, **kw)
    want = status if isinstance(status, tuple) else (status,)
    return r.status_code in want, r


def db(name: str):
    if isolation_problems():  # every direct write re-checks: never a database outside the isolated prefix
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


def rid(tag: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_DNS, f"hariom-e2e-{TAG}/{tag}"))


def money(x) -> Decimal:
    return Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def near(a, b, tol=0.011) -> bool:
    try:
        return abs(float(a) - float(b)) <= tol
    except (TypeError, ValueError):
        return False


# ───────────────────────────────────────────────────────────── users
def users():
    U = {}
    U["admin"] = Api(ADMIN_EMAIL, ADMIN_PW)
    for key, email in (("owner", "nverify.owner@example.com"), ("pm", "nverify.pm.a@example.com"), ("store", "nverify.store.a@example.com"),
                       ("qc", "nverify.qc.a@example.com"), ("dispatch", "nverify.dispatch.a@example.com"),
                       ("planner", "nverify.planner.a@example.com"), ("watchman", "nverify.watchman.a@example.com"),
                       ("sales", "nverify.sales.a@example.com"), ("approver", "nverify.approver.a@example.com"),
                       ("pm_b", "nverify.pm.b@example.com"), ("dispatch_b", "nverify.dispatch.b@example.com"),
                       ("store_b", "nverify.store.b@example.com"), ("qc_b", "nverify.qc.b@example.com")):
        U[key] = Api(email, plant=PB if key.endswith("_b") else PA)
    existing = {u["email"].lower() for u in rows(U["admin"].get("/api/auth/users"))}
    for key, email, roles in (("transport", "nverify.transport.a@example.com", ["Transport"]),
                              ("accounts", "nverify.accounts.a@example.com", ["Accounts"]),
                              ("inwardqc", "nverify.inwardqc.a@example.com", ["InwardQC"])):
        if email not in existing:
            U["admin"].post("/api/auth/users", {"name": f"Nverify {key.title()} A", "email": email, "password": PW, "plant_id": PA,
                                                "role_names": roles, "allowed_plant_ids": [PA], "is_owner_all_plants": False})
        U[key] = Api(email)
    return U


# ───────────────────────────────────────────────────────────── fixture: a job card with 6 ready boxes
STRIPE = "RED / WHITE STRIPE"  # a parchment colour whose own master name has " / " (R1 fix 4)


def build_ready_job_card(U, pcs=300, per_box=50):
    """New SO (unique PO no.) → approve → release with the striped colour → job card → floor walk → boxes ready."""
    o, pm, planner = U["owner"], U["pm"], U["planner"]
    boxes = rows(o.get("/api/master/packaging/boxes"))
    if not any(b["code"] == "BX-E2E" for b in boxes):
        o.post("/api/master/packaging/boxes", {"code": "BX-E2E", "length_mm": 600, "width_mm": 400, "height_mm": 300, "size_label": "24x16x12", "weight_kg": 0.8})
    spec = next(x for x in rows(o.get("/api/spec/specifications/packing-setup")) if x["status"] == "approved")
    if spec["packing"].get("qty_per_box") != per_box or spec["packing"].get("box_code") != "BX-E2E":
        o.put(f"/api/spec/specifications/{spec['id']}/packing", {"request_id": str(uuid.uuid4()), "expected_version": spec["write_revision"],
              "box_code": "BX-E2E", "qty_per_box": per_box, "plastic_sku": None, "plastic_per_box": 0, "fadda_sku": None, "fadda_per_box": 0})
    o.ok("POST", "/api/master/parchments", {"vendor_name": "Amma", "color_name": STRIPE}, want=(200, 201, 409, 400))
    colour = next(c for c in rows(o.get("/api/master/parchments")) if c.get("color_name") == STRIPE)
    cust = next(c for c in rows(o.get("/api/master/customers")) if str(c["customer_code"]).startswith("NVA"))
    so = U["sales"].post("/api/sales/orders", {"customer_id": cust["id"], "origin": "CUSTOMER_PO", "po_number": f"{TAG}-PO", "po_date": TODAY.isoformat(),
                         "notes": "E2E 29 Nov release check", "lines": [{"approved_spec_id": spec["id"], "product_code": "NV-FG-125", "qty": pcs,
                         "due_date": (TODAY + dt.timedelta(days=8)).isoformat(), "rate_per_pc": 12.5}]})
    if so["status"] in ("draft", "submitted"):
        U["approver"].post(f"/api/sales/orders/{so['id']}/approve")
    so = o.get(f"/api/sales/orders/{so['id']}")
    winder = next(m for m in rows(o.get("/api/production/machines")) if m.get("department") in ("WINDER", "WINDING") or str(m.get("code", "")).startswith("WINDER"))
    line = so["lines"][0]
    planner.post(f"/api/sales/orders/lines/{line['id']}/release", {"release_qty": pcs, "winder_machine_id": winder["id"],
                 "parchment_color_id": colour["id"], "parchment_color": f"{STRIPE} / Amma"})
    so = o.get(f"/api/sales/orders/{so['id']}")
    lot = so["lines"][0]["release_lots"][0]
    planner.post(f"/api/production/sales-orders/{so['id']}/release-sync", {"release_rows": [{
        "release_lot_id": lot["id"], "sales_order_line_id": lot["line_id"], "release_qty": pcs, "winder_machine_id": lot["winder_machine_id"],
        "product_code": "NV-FG-125", "parchment_color": f"{STRIPE} / Amma"}]})
    jc = next(j for j in rows(o.get("/api/production/job-cards")) if str(j.get("release_lot_id")) == lot["id"])
    jid = jc["id"]
    emps = {e["employee_code"]: e for e in rows(o.get("/api/master/employees"))}
    ms = {m["code"]: m for m in rows(o.get("/api/production/machines"))}
    flow = lambda: o.get(f"/api/production/job-cards/{jid}/flow")  # noqa: E731
    stage = lambda n: next(s for s in flow()["stages"] if s["stage"] == n)  # noqa: E731
    samples = lambda r: [{"sample_id": str(uuid.uuid4()), "readings": r} for _ in range(2)]  # noqa: E731
    for s, m in (("WINDER", "WINDER_01"), ("OVEN", "OVEN_01"), ("PROCESS", "PROCESS_01")):
        pm.post(f"/api/production/job-cards/{jid}/assign-machine", {"stage": s, "machine_id": ms[m]["id"], "sequence_no": 1,
                "plan_date": TODAY.isoformat(), "shift_code": "SHIFT_A"})
    snap = o.get(f"/api/production/job-cards/{jid}")["spec_snapshot"]
    bamboo = (snap.get("qc_profile") or {}).get("refs", {}).get("WINDING_LENGTH") or 600
    bamboos = max(1, round(pcs / 12))
    readings = {"WINDER": {"id": 125, "od": 137, "height": bamboo, "weight": 92 * 10 * 1.1, "cs": 180},
                "OVEN": {"pre_weight": 1000, "post_weight": 910, "pre_moisture": 10, "post_moisture": 8, "cs": 190},
                "PROCESS": {"id": 125, "od": 137, "height": 120, "weight": 92, "cs": 190, "moisture": 8}}
    for s, prod, inp in (("WINDER", bamboos, 0), ("OVEN", bamboos, bamboos), ("PROCESS", pcs, bamboos)):
        pm.post(f"/api/production/job-cards/{jid}/entries", {"request_id": f"{TAG}-{s}-{jid}", "stage": s, "business_date": TODAY.isoformat(),
                "shift_code": "SHIFT_A", "operator_id": emps["EMP-" + s]["id"], "produced": prod, "accepted": prod, "input_quantity": inp,
                "samples": samples(readings[s]), "submit": True,
                # Every run adds a 600-pc card to today's SHIFT_A on the same machines, so a busy test day passes the
                # +10% shift capacity: logged through the floor's own override (an OVERRIDE reason), not a weaker rule.
                "details": {"overproduction_reason_code": "OV-PLAN-CHANGE", "overproduction_reason_note": "E2E run: test cards on one shift"}})
        pm.post(f"/api/production/job-cards/{jid}/stages/{s}/close", {"request_id": f"{TAG}-c-{s}-{jid}", "expected_version": stage(s)["row_version"]})
    f = flow()
    return {"job_card_id": jid, "job_card_no": jc.get("job_card_no"), "so_id": so["id"], "so_no": so.get("order_no"), "boxes": f["boxes"], "colour_id": colour["id"]}


# ───────────────────────────────────────────────────────────── R3 · 6 masters, 7 route km
def r3_masters(U):
    t, F = U["transport"], "6 Transport masters"
    T = "/api/transport"
    drivers = {}

    @step(F, "drivers with default incentive")
    def _():
        for name, inc in ((f"Anil Kumar {RUN}", 150), (f"Nathulal {RUN}", 120)):
            d = t.post(f"{T}/drivers", {"name": name, "phone": "98250" + RUN + "1", "licence_no": f"GJ05-{RUN}", "licence_valid_till": (TODAY + dt.timedelta(days=400)).isoformat(),
                                        "default_incentive": inc, "active": True})
            drivers[name.split()[0]] = d
        check(F, "drivers with default incentive", all(near(d["default_incentive"], v) for d, v in zip(drivers.values(), (150, 120))), [d.get("default_incentive") for d in drivers.values()])
    CTX["drivers"] = drivers

    @step(F, "CNG tempo GJ15AV7527 stored GJ-15AV-7527, unit kg")
    def _():
        r = t.req("POST", f"{T}/vehicles", {"vehicle_no": "GJ15AV7527", "vehicle_type": "TEMPO", "make": "Eicher", "model": "Pro 2049", "body_size": "17 ft",
                                             "capacity_kg": 2500, "fuel_type": "CNG", "opening_odometer_km": 67971, "opening_odometer_date": TODAY.isoformat(),
                                             "service_interval_km": 10000, "service_interval_months": 6})
        v = r.json() if r.status_code in (200, 201) else next(x for x in rows(t.get(f"{T}/vehicles", params={"q": "7527"})) if x["vehicle_no"] == "GJ-15AV-7527")
        CTX["v7527"] = v
        check(F, "CNG tempo GJ15AV7527 stored GJ-15AV-7527, unit kg", v["vehicle_no"] == "GJ-15AV-7527" and v["fuel_unit"] == "kg", f"{r.status_code} {v['vehicle_no']} {v['fuel_unit']}")

    @step(F, "duplicate vehicle no. → 409 plain message")
    def _():
        r = t.req("POST", f"{T}/vehicles", {"vehicle_no": "gj 15 av 7527", "vehicle_type": "TEMPO", "fuel_type": "CNG"})
        detail = (r.json() or {}).get("detail") if r.headers.get("content-type", "").startswith("application/json") else r.text
        check(F, "duplicate vehicle no. → 409 plain message", r.status_code == 409 and isinstance(detail, str) and "GJ-15AV-7527" in detail, f"{r.status_code} {detail}")

    def vehicle(no, **kw):
        body = {"vehicle_no": no, "vehicle_type": "TEMPO", "fuel_type": "DIESEL", "opening_odometer_km": 1000, "opening_odometer_date": TODAY.isoformat(), **kw}
        return t.post(f"{T}/vehicles", body)

    @step(F, "run vehicles: CNG tempo, diesel tempo, forklift, mileage tempo")
    def _():
        CTX["vc"] = vehicle(f"GJ05CE{RUN}", fuel_type="CNG", make="Tata", body_size="14 ft", capacity_kg=2000, default_driver_id=drivers["Anil"]["id"],
                            documents=[{"doc_type": "PUC", "number": f"PUC{RUN}", "valid_till": (TODAY + dt.timedelta(days=10)).isoformat()},
                                       {"doc_type": "INSURANCE", "number": f"INS{RUN}", "valid_till": (TODAY + dt.timedelta(days=200)).isoformat()}])
        CTX["vd"] = vehicle(f"GJ05DE{RUN}", fuel_type="DIESEL", make="Ashok Leyland", default_driver_id=drivers["Nathulal"]["id"])
        CTX["vf"] = vehicle(f"FORKLIFT {RUN}", vehicle_type="FORKLIFT", fuel_type="DIESEL", opening_odometer_km=0)
        CTX["vm"] = vehicle(f"GJ05ME{RUN}", fuel_type="DIESEL", opening_odometer_km=5000)
        ok = (CTX["vc"]["fuel_unit"] == "kg" and CTX["vd"]["fuel_unit"] == "L" and CTX["vf"]["vehicle_type"] == "FORKLIFT"
              and CTX["vf"]["tyre_positions"] == ["FL", "FR", "RL", "RR"] and CTX["vc"]["vehicle_no"] == f"GJ-05CE-{RUN}")
        check(F, "run vehicles: CNG tempo, diesel tempo, forklift, mileage tempo", ok,
              [CTX[k]["vehicle_no"] for k in ("vc", "vd", "vf", "vm")] + [CTX["vf"]["tyre_positions"]])
        pucs = CTX["vc"].get("expiring_documents") or []
        check(F, "vehicle shows expiring PUC (≤ 15 days)", any(d["doc_type"] == "PUC" and d["days_left"] == 10 for d in pucs), pucs)

    @step(F, "transporter + fuel station with account")
    def _():
        CTX["tp"] = t.post(f"{T}/transporters", {"name": f"Shree Ganesh Roadlines {RUN}", "phone": "9824000000", "contact_person": "Mahesh", "gstin": "24AAACS1234A1Z5", "usual_rate_note": "₹2,500 per trip Surat"})
        CTX["fs"] = t.post(f"{T}/fuel-stations", {"name": f"Tanu Motors CNG {RUN}", "has_account": True, "opening_balance": 1000})
        CTX["fs_cash"] = t.post(f"{T}/fuel-stations", {"name": f"HP Petrol Pump {RUN}", "has_account": False})
        check(F, "transporter + fuel station with account", CTX["fs"]["has_account"] and near(CTX["fs"].get("balance"), 1000), CTX["fs"])

    @step(F, "opening tyre load (vehicle detail tyres)")
    def _():
        vid = CTX["vc"]["id"]
        rows_ = [{"position": p, "serial_no": f"OPN{p}{RUN}", "make": "MRF", "fitted_on": (TODAY - dt.timedelta(days=90)).isoformat(), "rate": 6500}
                 for p in ("FL", "FR")]
        reg = t.post(f"{T}/vehicles/{vid}/tyres/opening", rows_)
        pos = {p["position"]: p for p in reg.get("positions", [])}
        again = t.req("POST", f"{T}/vehicles/{vid}/tyres/opening", rows_)
        check(F, "opening tyre load (vehicle detail tyres)", pos.get("FL", {}).get("serial_no") == f"OPNFL{RUN}" and again.status_code in (409, 422),
              f"{list(pos)} second load -> {again.status_code}")

    @step(F, "vehicle detail payload has open trip / next service / documents")
    def _():
        v = t.get(f"{T}/vehicles/{CTX['vc']['id']}")
        check(F, "vehicle detail payload has open trip / next service / documents", "open_trip" in v and "next_service" in v and len(v.get("documents") or []) == 2, {k: v.get(k) for k in ("open_trip", "next_service", "last_odometer_km")})

    F7 = "7 Customer route km"

    @step(F7, "route km saved and returned")
    def _():
        o = U["owner"]
        cust = next(c for c in rows(o.get("/api/master/customers")) if str(c["customer_code"]).startswith("NVA"))
        o.put(f"/api/master/customers/{cust['id']}", {"route_km": 135})
        back = next(c for c in rows(o.get("/api/master/customers")) if c["id"] == cust["id"])
        check(F7, "partial update keeps the rest of the customer", back.get("name") == cust.get("name") and back.get("address") == cust.get("address"), back.get("name"))
        CTX["customer"] = back
        check(F7, "route km saved and returned", near(back.get("route_km"), 135), back.get("route_km"))


# ───────────────────────────────────────────────────────────── R3 · 8 dispatch challans → trips
T = "/api/transport"


def challan_snapshot(U, jc, box, transport=None, legacy=None):
    """The snapshot the challan screen sends (captured from /logistics/dispatch/new), for one box."""
    pcs = int(box.get("qty") or 50)
    tube_g = 92
    snap = {"job_card_no": jc["job_card_no"], "date": TODAY.isoformat(), "remarks": f"{TAG} e2e",
            "items": [{"description": "NV-FG-125", "packing_type": "Box", "qty_units": 1, "pcs_per_unit": pcs, "total_pcs": pcs,
                       "net_weight": round(pcs * tube_g / 1000, 1), "net_weight_source": "SPEC", "tube_weight_g": tube_g, "remarks": ""}],
            "box_ids": [box["id"]]}
    if transport is not None:
        snap["transport"] = transport
        name = transport.get("transporter_name") if transport["mode"] == "TRANSPORTER" else ("Customer pickup" if transport["mode"] == "CUSTOMER_PICKUP" else "Own vehicle")
        snap["transporter"] = {"vehicle_no": transport.get("vehicle_no") or "", "lr_no": transport.get("lr_no") or "", "name": name}
    if legacy is not None:
        snap["transporter"] = legacy
    return snap


def seal(U, jc, box, transport=None, legacy=None, who="dispatch"):
    body = {"job_card_id": jc["job_card_id"], "status": "SEALED", "dispatch_request_id": str(uuid.uuid4()),
            "dispatch_snapshot": challan_snapshot(U, jc, box, transport, legacy)}
    return U[who].req("POST", "/api/dispatch", body)


def r3_dispatch(U, jc):
    F, t, d = "8 Dispatch → trips", U["transport"], U["dispatch"]
    boxes = [b for b in (d.get(f"/api/production/job-cards/{jc['job_card_id']}/boxes").get("boxes") or []) if str(b.get("status", "")).upper() == "PACKED" and not b.get("dispatch_id")]
    boxes = sorted(boxes, key=lambda b: b.get("seq_no") or 0)
    check(F, "fixture job card has 8 ready boxes", len(boxes) >= 8, [(b.get("box_code"), b.get("status")) for b in boxes])
    vc, drv = CTX["vc"], CTX["drivers"]["Anil"]
    company = {"mode": "COMPANY", "vehicle_id": vc["id"], "vehicle_no": vc["vehicle_no"], "driver_id": drv["id"], "driver_name": drv["name"],
               "driver_phone": drv.get("phone"), "helpers": 1, "trip_action": "JOIN"}
    CTX["cost_before"] = {b: U["owner"].get(f"{T}/reports/customer-cost", params={"basis": b}) for b in ("running", "full")}

    @step(F, "mode validation messages")
    def _():
        bad = [({**company, "driver_id": None, "driver_name": None}, "driver"),
               ({"mode": "TRANSPORTER", "vehicle_no": "GJ05ZZ1111", "transporter_name": "X Roadlines"}, "driver"),
               ({"mode": "CUSTOMER_PICKUP"}, "vehicle"),
               ({"mode": "TWO_FOUR_WHEELER"}, "vehicle")]
        outs = []
        for transport, word in bad:
            r = seal(U, jc, boxes[0], transport)
            outs.append((r.status_code, word in r.text.lower(), r.text[:140]))
        check(F, "mode validation messages", all(400 <= s < 500 and w for s, w, _ in outs), outs)

    @step(F, "company challan seals → trip TR/.. opening km = odometer")
    def _():
        r = seal(U, jc, boxes[0], company)
        assert r.status_code == 200, r.text[:300]
        CTX["dA"] = r.json()
        trip = t.get(f"{T}/vehicles/{vc['id']}/open-trip")
        CTX["T1"] = trip
        full = t.get(f"{T}/trips/{trip['id']}")
        check(F, "company challan seals → trip TR/.. opening km = odometer",
              full["trip_no"].startswith("TR/") and near(full["opening_km"], 1000) and full["challan_count" if "challan_count" in full else "total_kg"] and len(full["challans"]) == 1
              and near(full["route_km"], 270), {k: full.get(k) for k in ("trip_no", "opening_km", "route_km", "total_kg")})
        snap = CTX["dA"]["dispatch_snapshot"]
        check(F, "sealed snapshot keeps legacy transporter + link", snap.get("transporter", {}).get("name") == "Own vehicle" and (snap.get("transport_link") or {}).get("status") == "LINKED", snap.get("transport_link"))

    @step(F, "second challan joins the same open trip (previous-day flag)")
    def _():
        # The trip opened yesterday: move it back 26 h so the join is flagged and the 24 h reminder fires (sec. 16).
        sql("productiondb", "UPDATE transport_trips SET opened_at = opened_at - interval '26 hours', trip_date = (opened_at - interval '26 hours' + interval '330 minutes')::date WHERE id = %s", (CTX["T1"]["id"],))
        r = seal(U, jc, boxes[1], company)
        assert r.status_code == 200, r.text[:300]
        full = t.get(f"{T}/trips/{CTX['T1']['id']}")
        check(F, "second challan joins the same open trip (previous-day flag)", len(full["challans"]) == 2 and "PREVIOUS_DAY_OPEN" in full["flags"],
              {"challans": len(full["challans"]), "flags": full["flags"], "kg": full["total_kg"]})
        CTX["T1"] = full

    @step(F, "'Start a new trip' without the closing km: the challan still seals, the link waits (FAILED)")
    def _():
        # Review 29 Nov 2026 (M5): a vehicle has one open trip. 'Start a new trip' needs the open trip's closing km;
        # without it the seal never fails, the trip link waits and Transport links it on the Trips desk.
        r = seal(U, jc, boxes[2], {**company, "trip_action": "NEW"})
        assert r.status_code == 200, r.text[:300]
        link = (r.json().get("dispatch_snapshot") or {}).get("transport_link") or {}
        CTX["d_new"] = r.json()
        unlinked = [x["dispatch_id"] for x in rows(t.get(f"{T}/trips/unlinked"))]
        check(F, "'Start a new trip' without the closing km: the challan still seals, the link waits (FAILED)",
              link.get("status") == "FAILED" and "closing km" in (link.get("error") or "") and CTX["d_new"]["id"] in unlinked, link)

    @step(F, "'Start a new trip' with the closing km: the open trip closes there, the new one starts from it")
    def _():
        # Transport links that challan with the closing km (as the challan would have sent it): T1 closes at 1,060 km
        # (flagged 'Expenses to add'), and T2 opens at 1,060 km with this challan.
        res = t.post(f"{T}/trips/attach-dispatch/{CTX['d_new']['id']}", {"vehicle_id": vc["id"], "trip_action": "NEW", "previous_closing_km": 1060})
        t1 = t.get(f"{T}/trips/{CTX['T1']['id']}")
        CTX["T2"] = res["trip"]
        open_now = t.get(f"{T}/vehicles/{vc['id']}/open-trip")
        check(F, "'Start a new trip' with the closing km: the open trip closes there, the new one starts from it",
              t1["status"] == "CLOSED" and near(t1["closing_km"], 1060) and "EXPENSES_PENDING" in t1["flags"] and near(CTX["T2"]["opening_km"], 1060)
              and len(CTX["T2"]["challans"]) == 1 and open_now and open_now["id"] == CTX["T2"]["id"] and res["transport_link"].get("closed_trip_no") == t1["trip_no"],
              {"T1": (t1["status"], t1["closing_km"], t1["flags"]), "T2": (CTX["T2"]["trip_no"], CTX["T2"]["opening_km"]), "open": open_now and open_now.get("trip_no")})
        CTX["T1"] = t1

    @step(F, "one open trip per vehicle: a manual trip on it is refused naming the open trip")
    def _():
        r = t.req("POST", f"{T}/trips", {"purpose": "PICKUP", "mode": "COMPANY", "vehicle_id": vc["id"], "driver_id": drv["id"], "trip_date": TODAY.isoformat()})
        detail = r.json().get("detail") if r.status_code != 500 else r.text
        check(F, "one open trip per vehicle: a manual trip on it is refused naming the open trip",
              r.status_code == 409 and CTX["T2"]["trip_no"] in str(detail) and "one open trip" in str(detail), (r.status_code, detail))

    @step(F, "transporter challan with freight")
    def _():
        tp = CTX["tp"]
        r = seal(U, jc, boxes[3], {"mode": "TRANSPORTER", "transporter_id": tp["id"], "transporter_name": tp["name"], "transporter_phone": tp["phone"],
                                   "vehicle_no": f"GJ05TR{RUN}", "driver_name": "Ramesh", "driver_phone": "9000000001", "lr_no": f"LR-{RUN}", "freight_amount": 2500})
        assert r.status_code == 200, r.text[:300]
        trip = next(x for x in rows(t.get(f"{T}/trips", params={"status": "ALL", "q": f"LR-{RUN}"})) or
                    rows(t.get(f"{T}/trips", params={"status": "ALL", "mode": "TRANSPORTER"})) if x.get("lr_no") == f"LR-{RUN}")
        CTX["T3"] = trip
        check(F, "transporter challan with freight", trip["mode"] == "TRANSPORTER" and near(trip.get("freight_amount"), 2500) and trip["status"] == "OPEN",
              {k: trip.get(k) for k in ("trip_no", "mode", "freight_amount", "transporter_name", "status")})

    @step(F, "second challan on the hired truck keeps its LR no. and freight (trip freight = sum)")
    def _():
        tp = CTX["tp"]
        r = seal(U, jc, boxes[6], {"mode": "TRANSPORTER", "transporter_id": tp["id"], "transporter_name": tp["name"], "transporter_phone": tp["phone"],
                                   "vehicle_no": f"gj 05 tr {RUN}", "driver_name": "Ramesh", "lr_no": f"LR2-{RUN}", "freight_amount": 1500})
        assert r.status_code == 200, r.text[:300]
        snap = r.json().get("dispatch_snapshot") or {}
        trip = t.get(f"{T}/trips/{CTX['T3']['id']}")
        CTX["T3"] = trip
        lines = sorted((c.get("lr_no"), c.get("freight_amount")) for c in trip["challans"])
        check(F, "second challan on the hired truck keeps its LR no. and freight (trip freight = sum)",
              (snap.get("transport_link") or {}).get("trip_id") == trip["id"] and near(trip["freight_amount"], 4000)
              and lines == sorted([(f"LR-{RUN}", 2500.0), (f"LR2-{RUN}", 1500.0)]) and snap["transport"]["vehicle_no"] == f"GJ-05TR-{RUN}",
              {"freight": trip["freight_amount"], "lines": lines, "typed": snap.get("transport", {}).get("vehicle_no")})

    @step(F, "customer pickup challan → closed ₹0 trip")
    def _():
        r = seal(U, jc, boxes[4], {"mode": "CUSTOMER_PICKUP", "vehicle_no": f"MH04PK{RUN}", "driver_name": "Customer driver"})
        assert r.status_code == 200, r.text[:300]
        trip = next(x for x in rows(t.get(f"{T}/trips", params={"status": "ALL", "mode": "CUSTOMER_PICKUP"})) if x.get("vehicle_no") == f"MH-04PK-{RUN}")
        CTX["T4"] = trip
        check(F, "customer pickup challan → closed ₹0 trip", trip["status"] == "CLOSED" and trip.get("cost") and near(trip["cost"]["running"], 0),
              {k: trip.get(k) for k in ("trip_no", "status", "cost")})

    @step(F, "company vehicle not in the master: seals PENDING_VEHICLE; Transport adds it and links")
    def _():
        r = seal(U, jc, boxes[7], {"mode": "COMPANY", "vehicle_no": f"gj05pv{RUN}", "driver_name": "Typed Driver", "driver_phone": "9000000002"})
        assert r.status_code == 200, r.text[:300]
        dispatch = r.json()
        link = (dispatch.get("dispatch_snapshot") or {}).get("transport_link") or {}
        listed = next((x for x in rows(t.get(f"{T}/trips/unlinked")) if x["dispatch_id"] == dispatch["id"]), {})
        early = t.req("POST", f"{T}/trips/attach-dispatch/{dispatch['id']}", {})
        # N-E (final fix round): 'Start a new trip' on the tempo with the km its open trip T2 started at (it carries a
        # challan) is refused in words, and T2 stays open; the challan stays unlinked.
        t2_before = t.get(f"{T}/trips/{CTX['T2']['id']}")
        same_km = t.req("POST", f"{T}/trips/attach-dispatch/{dispatch['id']}", {"vehicle_id": vc["id"], "trip_action": "NEW", "previous_closing_km": t2_before["opening_km"]})
        t2_after = t.get(f"{T}/trips/{CTX['T2']['id']}")
        want = f"Type the km the vehicle shows now; {t2_before['trip_no']} started at {int(t2_before['opening_km']):,} km"
        check(F, "'Start a new trip' again with the same km is refused in words; the open trip stays open",
              same_km.status_code == 422 and want in (same_km.json().get("detail") or "") and t2_after["status"] == "OPEN" and len(t2_after["challans"]) == 1,
              (same_km.status_code, same_km.text[:200], t2_after["status"]))
        added = t.post(f"{T}/vehicles", {"vehicle_no": f"GJ05PV{RUN}", "vehicle_type": "TEMPO", "fuel_type": "DIESEL", "opening_odometer_km": 3000,
                                         "opening_odometer_date": TODAY.isoformat()})
        done = t.post(f"{T}/trips/attach-dispatch/{dispatch['id']}", {})
        CTX["v_pending"], CTX["T_pending"] = added, done["trip"]
        check(F, "company vehicle not in the master: seals PENDING_VEHICLE; Transport adds it and links",
              link.get("status") == "PENDING_VEHICLE" and link.get("vehicle_no") == f"GJ-05PV-{RUN}" and listed.get("status") == "PENDING_VEHICLE"
              and early.status_code == 409 and done["transport_link"]["status"] == "LINKED" and done["trip"]["vehicle_id"] == added["id"]
              and near(done["trip"]["opening_km"], 3000) and done["trip"]["driver_name"] == "Typed Driver"
              and not any(x["dispatch_id"] == dispatch["id"] for x in rows(t.get(f"{T}/trips/unlinked"))),
              {"link": link, "listed": listed.get("status"), "early": early.status_code, "done": done.get("transport_link")})

    F18 = "18 Smoke old paths"

    @step(F18, "old-style challan (no transport block) seals, no trip")
    def _():
        r2 = seal(U, jc, boxes[5], legacy={"vehicle_no": "", "lr_no": "", "name": ""})
        check(F18, "old-style challan still needs vehicle + transporter", r2.status_code in (400, 409, 422) and ("vehicle" in r2.text.lower()), r2.text[:200])
        r = seal(U, jc, boxes[5], legacy={"vehicle_no": "GJ05OLD" + RUN, "lr_no": "OLD-LR", "name": "Old Roadways"})
        ok = r.status_code == 200
        snap = r.json().get("dispatch_snapshot", {}) if ok else {}
        CTX["legacy_dispatch"] = r.json() if ok else None
        check(F18, "old-style challan (no transport block) seals, no trip", ok and "transport_link" not in snap and snap.get("transporter", {}).get("name") == "Old Roadways",
              r.text[:200] if not ok else snap.get("transport_link"))

    F9 = "9 Gate trip match"

    @step(F9, "watchman: vehicle no. matches the open trip; unknown → none")
    def _():
        w = U["watchman"]
        m = w.get(f"{T}/trips/match", params={"vehicle_no": f"gj05ce{RUN}"})
        items = rows(m) if not isinstance(m, list) else m
        unknown = w.get(f"{T}/trips/match", params={"vehicle_no": "GJ01XX9999"})
        check(F9, "watchman: vehicle no. matches the open trip; unknown → none", any(x.get("vehicle_no") == vc["vehicle_no"] for x in items) and not rows(unknown),
              {"match": [x.get("trip_no") for x in items], "unknown": unknown})
        r = w.req("GET", f"{T}/trips")
        check(F9, "watchman reaches only the trip match (trip list 403)", r.status_code == 403, r.status_code)


# ───────────────────────────────────────────────────────────── R3 · 11 fuel (before closing, so the month rate is known)
def r3_fuel(U):
    F, t = "11 Fuel", U["transport"]
    vc, vd, fs, cash = CTX["vc"], CTX["vd"], CTX["fs"], CTX["fs_cash"]

    @step(F, "CNG fill in kg on the station account")
    def _():
        e = t.post(f"{T}/fuel", {"date": TODAY.isoformat(), "vehicle_id": vc["id"], "qty": 10, "rate": 82.16, "station_id": fs["id"], "bill_no": f"TM-{RUN}",
                                 "odometer_km": 1000, "paid_by": "ACCOUNT"})
        CTX["fuel_vc"] = e
        check(F, "CNG fill in kg on the station account", e["unit"] == "kg" and near(e["amount"], 821.60), {k: e.get(k) for k in ("unit", "qty", "rate", "amount")})

    @step(F, "diesel fills in L; lower odometer flagged, not refused")
    def _():
        e1 = t.post(f"{T}/fuel", {"date": TODAY.isoformat(), "vehicle_id": vd["id"], "qty": 50, "rate": 92.5, "station_id": cash["id"], "odometer_km": 1500, "paid_by": "CASH"})
        r = t.req("POST", f"{T}/fuel", {"date": TODAY.isoformat(), "vehicle_id": vd["id"], "qty": 20, "rate": 92.5, "station_id": cash["id"], "odometer_km": 1400, "paid_by": "CASH"})
        body = r.json() if r.status_code in (200, 201) else {}
        flagged = bool(body.get("warnings") or body.get("flags") or body.get("odometer_warning"))
        check(F, "diesel fills in L; lower odometer flagged, not refused", e1["unit"] == "L" and near(e1["amount"], 4625) and r.status_code in (200, 201) and flagged,
              {"status": r.status_code, "warnings": body.get("warnings"), "flags": body.get("flags")})

    @step(F, "ACCOUNT needs a station with an account; qty/rate > 0")
    def _():
        r1 = t.req("POST", f"{T}/fuel", {"date": TODAY.isoformat(), "vehicle_id": vd["id"], "qty": 5, "rate": 90, "station_id": cash["id"], "paid_by": "ACCOUNT"})
        r2 = t.req("POST", f"{T}/fuel", {"date": TODAY.isoformat(), "vehicle_id": vd["id"], "qty": 0, "rate": 90, "paid_by": "CASH"})
        check(F, "ACCOUNT needs a station with an account; qty/rate > 0", r1.status_code in (409, 422) and r2.status_code == 422, (r1.status_code, r1.text[:120], r2.status_code))

    @step(F, "station payment → ledger balance")
    def _():
        t.post(f"{T}/fuel-stations/{fs['id']}/payments", {"date": TODAY.isoformat(), "amount": 1500, "ref": f"NEFT-{RUN}", "note": "e2e"})
        led = t.get(f"{T}/fuel-stations/{fs['id']}/ledger")
        lrows = rows(led)
        st = next(x for x in rows(t.get(f"{T}/fuel-stations")) if x["id"] == fs["id"])
        last = lrows[-1]["balance"] if lrows else None
        check(F, "station payment → ledger balance", near(st["balance"], 1000 + 821.60 - 1500) and near(last, 321.60) and {r["kind"] for r in lrows} >= {"FILL", "PAYMENT"},
              {"balance": st["balance"], "ledger": [(r["kind"], r["amount"], r["balance"]) for r in lrows]})


# ───────────────────────────────────────────────────────────── R3 · 10 trips (close, edit, manual, void)
def r3_trips(U):
    F, t, pm, d = "10 Trips", U["transport"], U["pm"], U["dispatch"]
    T1, T2 = CTX["T1"], CTX["T2"]
    exp1 = {"toll": 50, "road_tax": 0, "unloading": 200, "food": 100, "misc": 0, "incentive": 150, "helper_pay": 100, "helpers": 1}
    exp2 = {"toll": 0, "road_tax": 0, "unloading": 0, "food": 100, "misc": 0, "incentive": 150, "helper_pay": 0, "helpers": 1}

    @step(F, "closing < opening refused")
    def _():
        r = t.req("POST", f"{T}/trips/{T2['id']}/close", {"opening_km": 1060, "closing_km": 1050, **exp2})
        check(F, "closing < opening refused", r.status_code == 422, r.text[:160])

    @step(F, "> 1,500 km needs the tick")
    def _():
        r = t.req("POST", f"{T}/trips/{T2['id']}/close", {"opening_km": 1060, "closing_km": 2700, **exp2})
        check(F, "> 1,500 km needs the tick", r.status_code == 422 and ("1,500" in r.text or "1500" in r.text), r.text[:160])

    @step(F, "opening km below the last reading refused (out-of-order km)")
    def _():
        r = t.req("POST", f"{T}/trips/{T2['id']}/close", {"opening_km": 1030, "closing_km": 1100, **exp2})
        check(F, "opening km below the last reading refused (out-of-order km)", r.status_code == 422 and "below the last reading" in r.text, r.text[:200])

    @step(F, "T1 (closed from the challan at 60 km): Dispatch adds its expenses once, no reason")
    def _():
        c = d.patch(f"{T}/trips/{T1['id']}", exp1)
        again = d.req("PATCH", f"{T}/trips/{T1['id']}", {"toll": 60})
        CTX["T1"] = c
        check(F, "T1 (closed from the challan at 60 km): Dispatch adds its expenses once, no reason",
              c["status"] == "CLOSED" and near(c["actual_km"], 60) and near(c["expenses_total"], 600) and "KM_OVER_ROUTE" not in c["flags"]
              and "EXPENSES_PENDING" not in c["flags"] and again.status_code == 403,
              {**{k: c.get(k) for k in ("trip_no", "actual_km", "expenses_total", "flags")}, "again": again.status_code})

    @step(F, "0 km close of a trip carrying a challan needs 'The vehicle did not move'")
    def _():
        t2 = t.get(f"{T}/trips/{T2['id']}")
        r = t.req("POST", f"{T}/trips/{T2['id']}/close", {"opening_km": t2["opening_km"], "closing_km": t2["opening_km"], **exp2})
        still = t.get(f"{T}/trips/{T2['id']}")
        check(F, "0 km close of a trip carrying a challan needs 'The vehicle did not move'",
              r.status_code == 422 and "The vehicle did not move" in r.text and still["status"] == "OPEN", (r.status_code, r.text[:200], still["status"]))

    @step(F, "over-route flagged (T2 400 km vs route 270)")
    def _():
        t2 = t.get(f"{T}/trips/{T2['id']}")
        c = t.post(f"{T}/trips/{T2['id']}/close", {"opening_km": t2["opening_km"], "closing_km": float(t2["opening_km"]) + 400, **exp2})
        CTX["T2"] = c
        check(F, "T2 ('start a new trip' while T1 was out) opens at T1's closing km once T1 closes", near(t2["opening_km"], 1060), t2["opening_km"])
        check(F, "over-route flagged (T2 400 km vs route 270)", "KM_OVER_ROUTE" in c["flags"] and near(c["actual_km"], 400), c["flags"])

    @step(F, "a closed trip edited into the next trip's km is refused (overlap)")
    def _():
        r = pm.req("PATCH", f"{T}/trips/{T1['id']}", {"closing_km": 1100, "reason": "odometer re-read"})
        km_rep = t.get(f"{T}/reports/km")
        row = next((x for x in rows(km_rep) if x.get("vehicle_id") == CTX["vc"]["id"]), {})
        check(F, "a closed trip edited into the next trip's km is refused (overlap)",
              r.status_code == 422 and "overlaps trip" in r.text and near(row.get("trip_km"), 460),
              (r.status_code, r.text[:200], row.get("trip_km")))

    @step(F, "transporter trip closes with freight + bill no., km optional")
    def _():
        lines = [{"dispatch_id": x["dispatch_id"], "lr_no": x.get("lr_no"), "freight_amount": x.get("freight_amount")} for x in CTX["T3"]["challans"]]
        c = t.post(f"{T}/trips/{CTX['T3']['id']}/close", {"challans": lines, "transporter_bill_no": f"SG-{RUN}"})
        CTX["T3"] = c
        check(F, "transporter trip closes with freight + bill no., km optional", c["status"] == "CLOSED" and near(c["cost"]["running"], 4000)
              and near(c["cost"]["per_kg_running"], 4000 / float(c["total_kg"]), 0.006), c.get("cost"))

    @step(F, "closed trip cost = hand calculation (fuel ₹/km of the month)")
    def _():
        t1, t2 = t.get(f"{T}/trips/{T1['id']}"), t.get(f"{T}/trips/{T2['id']}")
        rate = Decimal("821.60") / Decimal(460)
        want1 = money(Decimal(60) * rate + 600)
        want2 = money(Decimal(400) * rate + 250)
        CTX["T1"], CTX["T2"] = t1, t2
        check(F, "closed trip cost = hand calculation (fuel ₹/km of the month)", near(t1["cost"]["running"], want1) and near(t2["cost"]["running"], want2),
              {"T1": (t1["cost"]["running"], str(want1)), "T2": (t2["cost"]["running"], str(want2)), "per_kg": t1["cost"]["per_kg_running"]})
        check(F, "cost per kg = running ÷ kg", near(t1["cost"]["per_kg_running"], float(want1) / float(t1["total_kg"]), 0.006), (t1["cost"]["per_kg_running"], t1["total_kg"]))

    @step(F, "closed trip: PlantManager edits with a reason; Transport/Dispatch cannot")
    def _():
        r_t = t.req("PATCH", f"{T}/trips/{T1['id']}", {"food": 120, "reason": "bill came late"})
        r_d = d.req("PATCH", f"{T}/trips/{T1['id']}", {"food": 120, "reason": "bill came late"})
        r_nr = pm.req("PATCH", f"{T}/trips/{T1['id']}", {"food": 120})
        r_pm = pm.req("PATCH", f"{T}/trips/{T1['id']}", {"food": 120, "reason": "Lunch bill came late"})
        after = t.get(f"{T}/trips/{T1['id']}")
        check(F, "closed trip: PlantManager edits with a reason; Transport/Dispatch cannot",
              r_t.status_code == 403 and r_d.status_code == 403 and r_nr.status_code == 422 and r_pm.status_code == 200 and near(after["food"], 120)
              and any("Lunch bill" in (h.get("note") or "") for h in after.get("history", [])),
              (r_t.status_code, r_d.status_code, r_nr.status_code, r_pm.status_code, after.get("food")))
        pm.patch(f"{T}/trips/{T1['id']}", {"food": 100, "reason": "Back to the bill amount"})

    @step(F, "manual service trip; void a trip with no challans; a trip with challans can't be voided")
    def _():
        vd, nath = CTX["vd"], CTX["drivers"]["Nathulal"]
        m = t.post(f"{T}/trips", {"purpose": "SERVICE", "mode": "COMPANY", "vehicle_id": vd["id"], "driver_id": nath["id"], "helpers": 0, "trip_date": TODAY.isoformat(), "notes": "To the service centre"})
        v = t.post(f"{T}/trips/{m['id']}/void", {"reason": "Entered twice"})
        r = t.req("POST", f"{T}/trips/{CTX['T1']['id']}/void", {"reason": "try"})
        m2 = t.post(f"{T}/trips", {"purpose": "PICKUP", "mode": "COMPANY", "vehicle_id": vd["id"], "driver_id": nath["id"], "trip_date": TODAY.isoformat()})
        c2 = t.post(f"{T}/trips/{m2['id']}/close", {"opening_km": m2["opening_km"], "closing_km": float(m2["opening_km"] or 1000) + 30, "incentive": 120})
        check(F, "manual service trip; void a trip with no challans; a trip with challans can't be voided",
              m["purpose"] == "SERVICE" and v["status"] == "VOID" and r.status_code == 409 and c2["status"] == "CLOSED" and not c2["challans"],
              (m["trip_no"], v["status"], r.status_code, c2.get("cost")))

    @step(F, "oversized numbers and impossible dates are plain 422s")
    def _():
        vd = CTX["vd"]
        probe = t.post(f"{T}/trips", {"purpose": "OTHER", "mode": "COMPANY", "vehicle_id": vd["id"], "driver_name": "Bounds", "trip_date": TODAY.isoformat()})
        tries = {
            "closing km 1e12": t.req("POST", f"{T}/trips/{probe['id']}/close", {"opening_km": probe["opening_km"], "closing_km": 1e12}),
            "toll 1e15": t.req("POST", f"{T}/trips/{probe['id']}/close", {"opening_km": probe["opening_km"], "closing_km": float(probe["opening_km"]) + 5, "toll": 1e15}),
            "helpers 1e12": t.req("POST", f"{T}/trips/{probe['id']}/close", {"opening_km": probe["opening_km"], "closing_km": float(probe["opening_km"]) + 5, "helpers": 1e12}),
            "fuel qty 1e9": t.req("POST", f"{T}/fuel", {"date": TODAY.isoformat(), "vehicle_id": vd["id"], "qty": 1e9, "rate": 90, "paid_by": "CASH"}),
            "fuel dated 2999": t.req("POST", f"{T}/fuel", {"date": "2999-11-29", "vehicle_id": vd["id"], "qty": 5, "rate": 90, "paid_by": "CASH"}),
            "capacity 1e12": t.req("POST", f"{T}/vehicles", {"vehicle_no": f"GJ05BD{RUN}", "vehicle_type": "TEMPO", "fuel_type": "DIESEL", "capacity_kg": 1e12}),
            "trip dated 2999": t.req("POST", f"{T}/trips", {"purpose": "PICKUP", "mode": "TRANSPORTER", "vehicle_no": f"GJ05BT{RUN}", "driver_name": "X", "transporter_name": "Y", "trip_date": "2999-01-01"}),
        }
        t.post(f"{T}/trips/{probe['id']}/void", {"reason": "e2e bounds probe"})
        out = {k: (r.status_code, (r.json().get("detail") if r.headers.get("content-type", "").startswith("application/json") else r.text)[:90]) for k, r in tries.items()}
        check(F, "oversized numbers and impossible dates are plain 422s", all(code == 422 and isinstance(detail, str) and detail for code, detail in out.values()), out)

    @step(F, "trip list counts + awaiting km filter")
    def _():
        lst = t.get(f"{T}/trips", params={"status": "OPEN"})
        aw = rows(t.get(f"{T}/trips", params={"status": "OPEN", "awaiting_km": "true"}))
        check(F, "trip list counts + awaiting km filter", set((lst.get("counts") or {}).keys()) >= {"open", "awaiting_km", "over_24h"}
              and all(x["mode"] in ("COMPANY", "TWO_FOUR_WHEELER") and x.get("closing_km") is None for x in aw), lst.get("counts"))


# ───────────────────────────────────────────────────────────── R3 · 12 maintenance
def r3_maintenance(U):
    F, t = "12 Maintenance", U["transport"]
    vc, vd, vf = CTX["vc"], CTX["vd"], CTX["vf"]

    @step(F, "spare change, 2 tyres, serial 00B17 kept; old tyre closes with km run")
    def _():
        ev = t.post(f"{T}/maintenance", {"date": TODAY.isoformat(), "vehicle_id": vc["id"], "type": "SPARE_CHANGE", "garage": "Sai Tyres", "bill_no": f"ST-{RUN}",
                                         "odometer_km": 1060, "description": "Two new tyres", "total_cost": 13000,
                                         "parts": [{"spare_type": "TYRE", "position": "FL", "serial_no": "00B17", "make": "MRF", "qty": 1, "rate": 6500, "removed_serial_no": f"OPNFL{RUN}"},
                                                   {"spare_type": "TYRE", "position": "RRO", "serial_no": f"mrf{RUN}x", "make": "MRF", "qty": 1, "rate": 6500}]})
        CTX["mt_spare"] = ev
        reg = t.get(f"{T}/vehicles/{vc['id']}/tyres")
        pos = {p["position"]: p for p in reg["positions"]}
        old = next((h for h in reg["history"] if h["serial_no"] == f"OPNFL{RUN}"), {})
        check(F, "spare change, 2 tyres, serial 00B17 kept; old tyre closes with km run",
              pos["FL"]["serial_no"] == "00B17" and pos["RRO"]["serial_no"] == f"mrf{RUN}x" and old.get("removed_on") and near(old.get("km_run"), 60),
              {"FL": pos["FL"].get("serial_no"), "RRO": pos["RRO"].get("serial_no"), "old": old})

    @step(F, "breakdown with downtime; Fastag expense; forklift service")
    def _():
        b = t.post(f"{T}/maintenance", {"date": TODAY.isoformat(), "vehicle_id": vd["id"], "type": "BREAKDOWN", "garage": "Highway garage", "odometer_km": 1510,
                                        "description": "Clutch plate", "total_cost": 3500, "downtime_days": 2})
        e = t.post(f"{T}/maintenance", {"date": TODAY.isoformat(), "vehicle_id": vd["id"], "type": "EXPENSE", "expense_category": "FASTAG", "total_cost": 500, "description": "Fastag recharge"})
        f = t.post(f"{T}/maintenance", {"date": TODAY.isoformat(), "vehicle_id": vf["id"], "type": "REGULAR_SERVICE", "total_cost": 1800.5, "description": "Forklift service"})
        CTX["mt_breakdown"] = b
        check(F, "breakdown with downtime; Fastag expense; forklift service", b["downtime_days"] == 2 and e["expense_category"] == "FASTAG" and near(f["total_cost"], 1800.5),
              (b.get("downtime_days"), e.get("expense_category"), f.get("total_cost")))

    @step(F, "spare change with no serial refused")
    def _():
        r = t.req("POST", f"{T}/maintenance", {"date": TODAY.isoformat(), "vehicle_id": vc["id"], "type": "SPARE_CHANGE", "total_cost": 100,
                                               "parts": [{"spare_type": "TYRE", "position": "FR", "serial_no": "", "qty": 1, "rate": 100}]})
        r2 = t.req("POST", f"{T}/maintenance", {"date": TODAY.isoformat(), "vehicle_id": vc["id"], "type": "SPARE_CHANGE", "total_cost": 100, "parts": []})
        check(F, "spare change with no serial refused", r.status_code == 422 and r2.status_code == 422, (r.text[:120], r2.status_code))

    @step(F, "bill photo attaches to the Doc Vault against the entry")
    def _():
        ev = CTX["mt_breakdown"]
        import io
        from PIL import Image, ImageDraw
        buf = io.BytesIO()
        img = Image.new("RGB", (800, 1000), "white")
        ImageDraw.Draw(img).text((40, 40), f"Highway garage · bill BILL-{RUN} · Rs 3,500", fill="black")
        img.save(buf, "JPEG", quality=80)
        r = t.s.post(f"{BFF}/api/documents", headers={"X-Plant-ID": PA}, files={"file": ("garage-bill.jpg", buf.getvalue(), "image/jpeg")},
                     data={"kind": "EXPENSE_BILL", "request_id": str(uuid.uuid4()), "link_entity_type": "MAINTENANCE", "link_entity_id": ev["id"],
                           "ref_no": f"BILL-{RUN}", "amount": "3500"}, timeout=60)
        ok = r.status_code in (200, 201)
        lst = t.req("GET", "/api/documents", params={"entity_type": "MAINTENANCE", "entity_id": ev["id"]})
        check(F, "bill photo attaches to the Doc Vault against the entry", ok and lst.status_code == 200 and rows(lst.json()),
              (r.status_code, r.text[:200], lst.status_code, lst.text[:200]))


# ───────────────────────────────────────────────────────────── R3 · 13 driver pay
def r3_driver_pay(U):
    F, t = "13 Driver pay", U["transport"]
    anil = CTX["drivers"]["Anil"]
    month = f"{TODAY:%Y-%m}"

    @step(F, "month rows match the trips; advance → net payable")
    def _():
        t.post(f"{T}/driver-payments", {"driver_id": anil["id"], "date": TODAY.isoformat(), "kind": "ADVANCE", "amount": 1000, "note": "e2e advance"})
        t.post(f"{T}/driver-payments", {"driver_id": anil["id"], "date": TODAY.isoformat(), "kind": "ALLOWANCE", "amount": 200, "note": "night halt"})
        pay = t.get(f"{T}/driver-pay", params={"month": month})
        row = next(r for r in rows(pay) if r["driver_id"] == anil["id"])
        trips_this_month = sum(1 for k in ("T1", "T2") if str(CTX[k]["trip_date"])[:7] == month)
        total = 300 + 100 + 200 + 200  # incentive + helper pay + food + allowance
        check(F, "month rows match the trips; advance → net payable",
              row["trips"] == trips_this_month and near(row["km"], 460 if trips_this_month == 2 else row["km"]) and near(row["incentive"], 300) and near(row["helper_pay"], 100)
              and near(row["food"], 200) and near(row["payments"]["ADVANCE"], 1000) and near(row["total"], total) and near(row.get("net_payable"), total - 1000),
              {k: row.get(k) for k in ("trips", "km", "incentive", "helper_pay", "food", "payments", "total", "net_payable")})


# ───────────────────────────────────────────────────────────── R3 · 14 reports
REPORTS = ["customer-cost", "vehicle-monthly", "mileage", "km", "driver-benefit", "maintenance-history", "tyre-life", "transporter-payable"]


def r3_reports(U):
    F, t, o = "14 Reports", U["transport"], U["owner"]
    month = f"{TODAY:%Y-%m}"

    @step(F, "mileage: 120 km of closed trips + 12 L → 10 km/L")
    def _():
        vm, nath = CTX["vm"], CTX["drivers"]["Nathulal"]
        for km in (70, 50):
            m = t.post(f"{T}/trips", {"purpose": "DELIVERY", "mode": "COMPANY", "vehicle_id": vm["id"], "driver_id": nath["id"], "trip_date": TODAY.isoformat()})
            t.post(f"{T}/trips/{m['id']}/close", {"opening_km": m["opening_km"], "closing_km": float(m["opening_km"]) + km})
        t.post(f"{T}/fuel", {"date": TODAY.isoformat(), "vehicle_id": vm["id"], "qty": 12, "rate": 90, "paid_by": "CASH", "odometer_km": 5120})
        rep = t.get(f"{T}/reports/mileage", params={"vehicle_id": vm["id"]})
        row = next(r for r in rows(rep) if str(r.get("month", "")).startswith(month))
        check(F, "mileage: 120 km of closed trips + 12 L → 10 km/L", near(row["km"], 120) and near(row["fuel_qty"], 12) and near(row["mileage"], 10), row)
        vmr = t.get(f"{T}/reports/vehicle-monthly", params={"month": month})
        vrow = next(r for r in rows(vmr) if r.get("vehicle_no") == vm["vehicle_no"])
        # The driver's default incentive (₹120) pre-fills on each closed trip: total 1,080 + 2 × 120 = 1,320 → ₹11/km.
        check(F, "vehicle-monthly: km 120, mileage 10, fuel ₹1,080, incentives ₹240, ₹/km 11", near(vrow["km"], 120) and near(vrow["mileage"], 10) and near(vrow["fuel_cost"], 1080)
              and near(vrow["incentives"], 240) and near(vrow["total"], 1320) and near(vrow["cost_per_km"], 11), vrow)

    @step(F, "customer ₹/kg = hand calculation (delta of this run)")
    def _():
        cust_id = CTX["customer"]["id"]
        for basis in ("running", "full"):
            before = next((r for r in rows(CTX["cost_before"][basis]) if r["customer_id"] == cust_id), {"cost": 0, "kg": 0, "trips": 0})
            after_rep = o.get(f"{T}/reports/customer-cost", params={"basis": basis})
            after = next(r for r in rows(after_rep) if r["customer_id"] == cust_id)
            company = Decimal("821.60") + 600 + 250  # all of vc's month fuel goes to its two trips, plus their expenses
            if basis == "full":
                company += Decimal(13000)  # the spare change on vc this month, spread over the same 460 km
            want = company + 4000  # + transporter freight (2 LRs: ₹2,500 + ₹1,500); the pickup is ₹0
            d_cost = Decimal(str(after["cost"])) - Decimal(str(before["cost"]))
            d_kg = float(after["kg"]) - float(before["kg"])
            # 6 costed challans of 4.6 kg: T1 ×2, T2, T3 ×2 (hired truck), the pickup; the not-yet-closed trip is not costed.
            check(F, f"customer ₹/kg = hand calculation ({basis})", near(d_cost, want, 0.03) and near(d_kg, 4.6 * 6, 0.05) and near(after["cost_per_kg"], float(after["cost"]) / float(after["kg"]), 0.006),
                  {"delta_cost": str(d_cost), "want": str(want), "delta_kg": d_kg, "row": {k: after.get(k) for k in ("trips", "kg", "cost", "cost_per_kg")}})

    @step(F, "all 8 reports load with rows, totals and notes")
    def _():
        out = {}
        for key in REPORTS:
            params = {"month": month} if key in ("vehicle-monthly", "transporter-payable") else {}
            r = t.req("GET", f"{T}/reports/{key}", params=params)
            body = r.json() if r.status_code == 200 else {}
            out[key] = (r.status_code, len(body.get("rows") or []), isinstance(body.get("totals"), dict), isinstance(body.get("notes"), list))
        check(F, "all 8 reports load with rows, totals and notes", all(v[0] == 200 and v[2] and v[3] for v in out.values()), out)

    @step(F, "report totals add up (sum of rows = totals)")
    def _():
        bad = []
        for key, cols in (("customer-cost", ("kg", "cost", "trips")), ("vehicle-monthly", ("km", "fuel_cost", "total")), ("km", ("trips", "trip_km")),
                          ("driver-benefit", ("incentive", "total")), ("transporter-payable", ("freight", "trips"))):
            params = {"month": month} if key in ("vehicle-monthly", "transporter-payable") else {}
            body = t.get(f"{T}/reports/{key}", params=params)
            for col in cols:
                if col in (body.get("totals") or {}):
                    s = sum(float(r.get(col) or 0) for r in body["rows"])
                    if not near(s, body["totals"][col], 0.05):
                        bad.append((key, col, s, body["totals"][col]))
        check(F, "report totals add up (sum of rows = totals)", not bad, bad)

    @step(F, "notes explain gaps (vehicle with no fuel)")
    def _():
        v = CTX["v7527"]  # never fuelled: a short manual trip gives it km with no fuel
        left = t.get(f"{T}/vehicles/{v['id']}/open-trip")
        if left:
            t.post(f"{T}/trips/{left['id']}/close", {"opening_km": left["opening_km"], "closing_km": float(left["opening_km"] or 0) + 1})
        m = t.post(f"{T}/trips", {"purpose": "OTHER", "mode": "COMPANY", "vehicle_id": v["id"], "driver_name": "Yard driver", "trip_date": TODAY.isoformat()})
        t.post(f"{T}/trips/{m['id']}/close", {"opening_km": m["opening_km"], "closing_km": float(m["opening_km"] or 0) + 2})
        body = t.get(f"{T}/reports/vehicle-monthly", params={"month": month})
        check(F, "notes explain gaps (vehicle with no fuel)", any("GJ-15AV-7527 has no fuel entries" in n for n in body.get("notes", [])), body.get("notes", [])[:4])

    @step(F, "tyre life + transporter payable rows")
    def _():
        tl = t.get(f"{T}/reports/tyre-life")
        tpay = t.get(f"{T}/reports/transporter-payable", params={"month": month})
        trow = next((r for r in rows(tpay) if r.get("transporter_name") == CTX["tp"]["name"]), {})
        lrs = sorted(b.get("lr_no") for b in trow.get("bills", []) if b.get("bill_no") == f"SG-{RUN}")
        check(F, "tyre life + transporter payable rows (every LR listed)", any(r.get("serial_no") == f"OPNFL{RUN}" and near(r.get("km_run"), 60) for r in rows(tl))
              and near(trow.get("freight"), 4000) and lrs == sorted([f"LR-{RUN}", f"LR2-{RUN}"]), {"payable": trow})


# ───────────────────────────────────────────────────────────── R3 · 15 roles, 16 reminders
def r3_roles(U):
    F = "15 Roles"

    @step(F, "Transport user: lands on /transport/trips, writes trips, no sales/purchase")
    def _():
        t = U["transport"]
        check(F, "Transport user: role + permissions", "Transport" in t.me.get("roles", []), t.me.get("roles"))
        codes = {p: t.req("GET", p).status_code for p in ("/api/sales/orders", "/api/purchase/orders", "/api/transport/trips", "/api/transport/reports/km")}
        writes = {p: t.req("POST", p, {}).status_code for p in ("/api/sales/orders", "/api/purchase/orders")}
        check(F, "Transport user: transport reads OK; cannot write sales or purchase", codes["/api/transport/trips"] == 200 and codes["/api/transport/reports/km"] == 200
              and all(v in (401, 403) for v in writes.values()), (codes, writes))

    @step(F, "Accounts reads reports + pickers, cannot write")
    def _():
        a = U["accounts"]
        reads = {p: a.req("GET", p).status_code for p in ("/api/transport/reports/customer-cost", "/api/transport/reports/transporter-payable", "/api/transport/vehicles", "/api/transport/drivers")}
        writes = {p: a.req("POST", p, {}).status_code for p in ("/api/transport/vehicles", "/api/transport/fuel", "/api/transport/maintenance", "/api/transport/trips", "/api/transport/driver-payments")}
        check(F, "Accounts reads reports + pickers, cannot write", all(v == 200 for v in reads.values()) and all(v == 403 for v in writes.values()), (reads, writes))

    @step(F, "Plant B cannot see Plant A vehicles or trips")
    def _():
        b = U["pm_b"]
        vs = rows(b.get(f"{T}/vehicles"))
        tr = rows(b.get(f"{T}/trips", params={"status": "ALL"}))
        cross = b.req("GET", f"{T}/vehicles/{CTX['vc']['id']}")
        forged = b.req("GET", f"{T}/vehicles", plant=PA)
        check(F, "Plant B cannot see Plant A vehicles or trips", not any(v["plant_id"] == PA for v in vs) and not any(x["plant_id"] == PA for x in tr) and cross.status_code == 404
              and forged.status_code in (403, 404), (len(vs), len(tr), cross.status_code, forged.status_code))


def r3_reminders(U):
    F = "16 Reminders"

    @step(F, "trip open > 24 h and PUC ≤ 15 days → one notification each, right links")
    def _():
        import subprocess
        here = os.path.dirname(os.path.abspath(__file__))
        svc = os.path.join(here, "..", "..", "hariom-erp", "services", "production-service")
        py = os.path.join(here, "..", "..", "hariom-erp", "venv-verify", "bin", "python")
        # A still-open trip for the reminder: a manual trip on the diesel tempo, opened 30 h ago.
        t = U["transport"]
        m = t.post(f"{T}/trips", {"purpose": "PICKUP", "mode": "COMPANY", "vehicle_id": CTX["vd"]["id"], "driver_id": CTX["drivers"]["Nathulal"]["id"], "trip_date": TODAY.isoformat()})
        sql("productiondb", "UPDATE transport_trips SET opened_at = opened_at - interval '30 hours' WHERE id = %s", (m["id"],))
        env = {**os.environ, "DATABASE_URL": f"postgresql://{os.getenv('USER')}@{PG['host']}:{PG['port']}/{DB_PREFIX}productiondb"}
        code = "from src.transport_worker import sweep_once; print(sweep_once()); print(sweep_once())"
        out = subprocess.run([py, "-c", code], cwd=svc, env=env, capture_output=True, text=True, timeout=120)
        counts = [int(x) for x in out.stdout.split() if x.strip().isdigit()]
        sent = sql("productiondb", "SELECT body::json->'notify'->>'title', body::json->'notify'->>'href' FROM audit_outbox WHERE body::json->>'entity_id' IN (%s, %s) ORDER BY occurred_at",
                   (m["id"], CTX["vc"]["id"]))
        trip_n = [s for s in sent if s[1] == f"/transport/trips?trip={m['id']}"]
        puc_n = [s for s in sent if "PUC" in (s[0] or "") and s[1] == f"/masters/transport/vehicles/{CTX['vc']['id']}"]
        check(F, "trip open > 24 h and PUC ≤ 15 days → one notification each, right links", len(trip_n) == 1 and len(puc_n) == 1 and len(counts) == 2 and counts[1] == 0,
              {"counts": counts, "err": out.stderr[-300:], "sent": sent})
        # Live, the supervised audit relay delivers the outbox to auth's notifications; the local direct runtime has no
        # relay, so deliver production's outbox once here with the same code (shared/audit_relay.py).
        relay = os.path.join(here, "..", "..", "hariom-erp", "shared")
        code = ("import sys; sys.path.insert(0, '.'); from audit_relay import deliver_batch; from sqlalchemy import create_engine; "
                f"e = create_engine('{env['DATABASE_URL'].replace('postgresql://', 'postgresql+psycopg2://')}'); n = 1\n"
                "while n: n = deliver_batch(e, 'http://127.0.0.1:28001/audit-events/ingest', 'hariom-internal-events', notify_endpoint='http://127.0.0.1:28001/notifications/events')")
        subprocess.run([py, "-c", code], cwd=relay, capture_output=True, text=True, timeout=300)
        notes = rows(t.get("/api/auth/notifications"))
        check(F, "the Transport user receives them in the bell", any(m["id"] in str(n.get("href") or n.get("link") or "") for n in notes), [n.get("title") for n in notes[:5]])
        t.post(f"{T}/trips/{m['id']}/void", {"reason": "e2e reminder trip"})


# ───────────────────────────────────────────────────────────── R1 · fixtures: receipts + QC (+ dated back in the DB)
def receive(U, tag, item, vendor, reels=None, qty=None, form="REEL", rate=62.0, gate_entry=None, who="store"):
    body = {"request_id": rid("rcpt-" + tag), "received_date": TODAY.isoformat(), "supplier_challan_no": f"{TAG}-{tag}",
            "invoice_no": f"INV-{TAG}-{tag}", "invoice_date": TODAY.isoformat(), "currency": "INR", "mill_name": "Seema",
            "supplier_id": vendor["id"], "supplier_name": vendor["name"], "reason_code": "MR-URGENT", "reason_note": "E2E: PO to follow",
            "lines": [({"item_id": item["id"], "invoice_rate": rate, "quantity": qty} if qty else
                       {"item_id": item["id"], "invoice_rate": rate,
                        "lots": [{"source_reel_no": f"{TAG}-{rn}", "net_weight_kg": w, "gross_weight_kg": w + 6, "tare_weight_kg": 6, "width_mm": 850,
                                  "physical_form": form} for rn, w in reels]})]}
    if gate_entry:
        body["gate_entry_id"] = gate_entry["id"]
    return U[who].post("/api/purchase/v2/manual-receipts", body)


def bill_of(U, challan, who="qc"):
    # Search by challan: the plain list shows at most 200 bills, and a busy local DB (many runs a day) has more.
    bl = next(b for b in rows(U[who].get("/api/inventory/quality/incoming/bills", params={"q": challan})) if challan in b["challan_nos"])
    return bl["key"], U[who].get("/api/inventory/quality/incoming/bills/" + bl["key"])


def qc_accept_all(U, challan, readings, who="qc"):
    key, d = bill_of(U, challan, who)
    rr = [{"entity_type": l["entity_type"], "entity_id": l["entity_id"], "actual_qty": l.get("bill_qty") or l.get("qty"), "readings": readings,
           "decision": "ACCEPT", "idempotency_key": f"{TAG}-qc-{l['entity_id']}"} for l in d["lots"]]
    out = U[who].post(f"/api/inventory/quality/incoming/bills/{key}/entries", {"rows": rr})
    return d["lots"], out


def age(lot_ids_reel=(), lot_ids_batch=(), days=7):
    if lot_ids_reel:
        sql("inventorydb", "UPDATE paper_reels SET inward_date = inward_date - %s, created_at = created_at - make_interval(days => %s) WHERE id::text = ANY(%s)", (days, days, list(lot_ids_reel)))
    ids = list(lot_ids_reel) + list(lot_ids_batch)
    sql("inventorydb", "UPDATE inventory_quality_inspections SET created_at = created_at - make_interval(days => %s) WHERE entity_id::text = ANY(%s)", (days, ids))
    if lot_ids_batch:
        sql("inventorydb", "UPDATE stock_transaction SET effective_date = effective_date - %s, created_at = created_at - make_interval(days => %s) "
                           "WHERE batch_id::text = ANY(%s) AND transaction_type IN ('INWARD', 'OPENING')", (days, days, list(lot_ids_batch)))


def future_shift():
    h = NOW_IST.hour
    if 8 <= h < 20:
        return {"date": TODAY.isoformat(), "shift": "B"}
    base = TODAY if h >= 20 else TODAY - dt.timedelta(days=1)
    return {"date": (base + dt.timedelta(days=1)).isoformat(), "shift": "A"}


def r1_issue(U):
    o = U["owner"]
    items = {i["item_code"]: i for i in rows(o.get("/api/inventory/items"))}
    vendors = rows(o.get("/api/master/vendors"))
    mill = next(v for v in vendors if v["name"] == "Seema Paper Mills Ltd")
    glue_v = next(v for v in vendors if "Vinsol" in v["name"])
    parch_v = next(v for v in vendors if v["category"] == "PARCHMENT")
    paper_read = {"gsm": 352, "moisture_pct": 7.4, "caliper_mm": 0.54, "bf": 19, "width_mm": 850}
    receive(U, "RL", items["NVA-P350"], mill, reels=[("A", 600), ("B", 610), ("C", 620)])
    aged, _ = qc_accept_all(U, f"{TAG}-RL", paper_read)
    receive(U, "RN", items["NVA-P350"], mill, reels=[("D", 630)])
    fresh, _ = qc_accept_all(U, f"{TAG}-RN", paper_read)
    receive(U, "AD", items["ADH-TL4"], glue_v, qty=200, rate=48.0)
    adh, _ = qc_accept_all(U, f"{TAG}-AD", {})
    receive(U, "PC", items["PARCH-60"], parch_v, reels=[("P1", 150)], form="COIL", rate=95.0)
    pch, _ = qc_accept_all(U, f"{TAG}-PC", {})
    age([l["entity_id"] for l in aged + pch], [l["entity_id"] for l in adh], days=7)
    reel_ids = [l["entity_id"] for l in aged]
    two_back = {"date": (TODAY - dt.timedelta(days=2)).isoformat(), "shift": "B"}
    five_back = {"date": (TODAY - dt.timedelta(days=5)).isoformat(), "shift": "A"}
    s, pm = U["store"], U["pm"]

    def reel(rid_, issued_for=None, who=s):
        r = who.req("GET", "/api/inventory/reels", params={"reel_ids": rid_, "limit": 1})
        row = rows(r.json())[0]
        body = {"reel_id": rid_, "issued_weight_kg": float(row["current_weight_kg"]), "request_id": str(uuid.uuid4())}
        if issued_for:
            body["issued_for"] = issued_for
        return who.req("POST", "/api/inventory/reel-issues", body)

    F = "1 Reel issue desk"

    def outward(day):
        st = s.get("/api/inventory/stock-control/statement", params={"start_date": day, "end_date": day})
        return next((float(r["outward_qty"]) for r in rows(st) if r["item_id"] == items["NVA-P350"]["id"]), 0.0)

    @step(F, "back-dated 2 days Shift B as Store → tagged on that business day")
    def _():
        CTX["out_before"] = (outward(two_back["date"]), outward((TODAY - dt.timedelta(days=1)).isoformat()))
        r = reel(reel_ids[0], two_back)
        b = r.json()
        hist = s.get("/api/inventory/issue-history", params={"date_from": two_back["date"], "date_to": two_back["date"], "kind": "REEL"})
        mine = [h for h in rows(hist) if h.get("backdated") and (h.get("reel_code") == b.get("reel_code") or h.get("code") == b.get("reel_code") or b.get("reel_code") in json.dumps(h))]
        check(F, "back-dated 2 days Shift B as Store → tagged on that business day",
              r.status_code == 200 and b.get("backdated") and b.get("issue_date") == two_back["date"] and b.get("shift") in ("B", "SHIFT_B") and mine,
              {"status": r.status_code, "resp": {k: b.get(k) for k in ("issue_date", "shift", "shift_label", "backdated", "entered_at")}, "history_rows": len(mine)})
        CTX["backdated_reel"] = b

    @step(F, "stock ledger counts it on that day")
    def _():
        b = CTX["backdated_reel"]
        after = (outward(two_back["date"]), outward((TODAY - dt.timedelta(days=1)).isoformat()))
        before = CTX["out_before"]
        weight = float(b.get("issued_weight_kg") or 600)
        check(F, "stock ledger counts it on that day", near(after[0] - before[0], weight, 0.01) and near(after[1], before[1], 0.01),
              {"stock statement outward (that day, next day)": (before, after), "weight": weight})

    @step(F, "future shift refused")
    def _():
        r = reel(reel_ids[1], future_shift())
        check(F, "future shift refused", r.status_code == 422 and "future" in r.text.lower(), r.text[:160])

    @step(F, "5 days back: Store refused, PlantManager allowed")
    def _():
        r = reel(reel_ids[1], five_back)
        r2 = reel(reel_ids[1], five_back, who=pm)
        check(F, "5 days back: Store refused, PlantManager allowed", r.status_code == 409 and r2.status_code == 200 and r2.json().get("backdated"),
              (r.status_code, r.text[:120], r2.status_code, r2.text[:120]))

    @step(F, "before the reel's QC pass refused")
    def _():
        r = reel(fresh[0]["entity_id"], {"date": (TODAY - dt.timedelta(days=1)).isoformat(), "shift": "A"})
        check(F, "before the reel's QC pass refused", r.status_code == 409 and ("passed QC" in r.text or "came in" in r.text), r.text[:200])

    @step(F, "default (no change) issues now")
    def _():
        r = reel(reel_ids[2])
        b = r.json()
        check(F, "default (no change) issues now", r.status_code == 200 and not b.get("backdated") and b.get("issue_date") in (TODAY.isoformat(), (TODAY - dt.timedelta(days=1)).isoformat()),
              {k: b.get(k) for k in ("issue_date", "shift", "backdated")})

    F2 = "2 Material issue desk"
    adh_item, parch_item = items["ADH-TL4"], items["PARCH-60"]

    def glue(qty, issued_for=None, who=s):
        body = {"item_id": adh_item["id"], "qty": qty, "reason_code": "FLOOR_ISSUE", "notes": TAG, "external_ref": f"FLOOR:{uuid.uuid4()}"}
        if issued_for:
            body["issued_for"] = issued_for
        return who.req("POST", "/api/inventory/issue", body)

    def parch(qty, issued_for=None, who=s):
        body = {"item_id": parch_item["id"], "qty_kg": qty, "request_id": str(uuid.uuid4()), "notes": TAG}
        if issued_for:
            body["issued_for"] = issued_for
        return who.req("POST", "/api/inventory/reel-issues/by-weight", body)

    @step(F2, "adhesive back-dated 2 days, Shift B")
    def _():
        r = glue(20, two_back)
        b = r.json()
        check(F2, "adhesive back-dated 2 days, Shift B", r.status_code == 200 and b.get("backdated") and str(b.get("effective_date")) == two_back["date"], r.text[:240])

    @step(F2, "adhesive: future refused, 5 days Store refused / PM allowed, now default")
    def _():
        rf, rs, rp, rn = glue(5, future_shift()), glue(5, five_back), glue(5, five_back, pm), glue(5)
        check(F2, "adhesive: future refused, 5 days Store refused / PM allowed, now default",
              rf.status_code == 422 and rs.status_code == 409 and rp.status_code == 200 and rn.status_code == 200 and not rn.json().get("backdated"),
              (rf.status_code, rs.status_code, rp.status_code, rp.text[:100], rn.status_code))

    @step(F2, "adhesive: a lot that passed QC today can't be dated 2 days back")
    def _():
        receive(U, "AF", items["ADH-TL4"], glue_v, qty=50, rate=48.0)
        fresh_lot, _ = qc_accept_all(U, f"{TAG}-AF", {})
        body = {"item_id": adh_item["id"], "batch_id": fresh_lot[0]["entity_id"], "qty": 5, "reason_code": "FLOOR_ISSUE", "external_ref": f"FLOOR:{uuid.uuid4()}", "issued_for": two_back}
        r = s.req("POST", "/api/inventory/issue", body)
        check(F2, "adhesive: a lot that passed QC today can't be dated 2 days back", r.status_code == 409 and "passed QC" in r.text, r.text[:220])

    @step(F2, "parchment by weight back-dated; future refused; 5 days Store refused")
    def _():
        r = parch(10, two_back)
        rf, rs = parch(5, future_shift()), parch(5, five_back)
        b = r.json() if r.status_code == 200 else {}
        check(F2, "parchment by weight back-dated; future refused; 5 days Store refused", r.status_code == 200 and rf.status_code == 422 and rs.status_code == 409,
              (r.status_code, r.text[:160], rf.status_code, rs.status_code))
        hist = s.get("/api/inventory/issue-history", params={"date_from": two_back["date"], "date_to": two_back["date"]})
        tagged = [h for h in rows(hist) if h.get("backdated")]
        check(F2, "issue history lists the back-dated material rows on that day", len(tagged) >= 3, [(h.get("code") or h.get("item_code"), h.get("qty"), h.get("shift")) for h in tagged][:6])


# ───────────────────────────────────────────────────────────── R1 · back-dated issue after an approved count (review M2)
def r1_after_count(U):
    """Plant B (no other test data): an approved month-end count, then a back-dated issue typed in after it.
    The issue keeps its real entry time, so the count shows "changed after the count"; the book still counts
    it on the chosen day. Re-runnable: an already approved count of the month is reused."""
    F = "1b Back-dated after an approved count"
    o, sb, qb, pmb = U["owner"], U["store_b"], U["qc_b"], U["pm_b"]
    month_start = TODAY.replace(day=1)
    next_month = (month_start + dt.timedelta(days=32)).replace(day=1)
    if TODAY >= next_month - dt.timedelta(days=3):  # the running month's count opens in its last 3 days
        counted, cutoff = month_start, TODAY - dt.timedelta(days=1)
    else:
        counted = (month_start - dt.timedelta(days=1)).replace(day=1)
        cutoff = month_start - dt.timedelta(days=1)
    month = f"{counted:%Y-%m}"
    items = {i["item_code"]: i for i in rows(o.get("/api/inventory/items", plant=PB))}
    paper = items["NVB-P250"]
    mill = next(v for v in rows(o.get("/api/master/vendors", plant=PB)) if v["name"] == "Seema Paper Mills Ltd")
    read = {"gsm": 256, "moisture_pct": 7.4, "caliper_mm": 0.35, "bf": 19, "width_mm": 850}
    receive(U, "BC", paper, mill, reels=[("BC1", 540)], who="store_b")
    lots, _ = qc_accept_all(U, f"{TAG}-BC", read, who="qc_b")
    reel_id = lots[0]["entity_id"]
    age([reel_id], days=(TODAY - cutoff).days + 3)
    C = "/api/inventory/counts"

    @step(F, "the month-end count is approved (Plant B)")
    def _():
        count = o.post(C, {"kind": "MONTH_END", "month": month}, plant=PB)
        count = count.get("count") or count
        cid = count["id"]
        if str(count.get("status")) == "DRAFT":
            detail = sb.get(f"{C}/{cid}", plant=PB)
            for rack in detail.get("racks") or []:
                view = sb.get(f"{C}/{cid}/racks/{rack['key']}", plant=PB)
                for n, row in enumerate(view.get("expected") or []):
                    if not row.get("entry_id"):
                        sb.post(f"{C}/{cid}/scan", {"rack": rack["key"], "code": row["code"], "counted_qty": row.get("qty"),
                                                    "client_ref": f"{TAG}-m2-{rack['key'][:8]}-{n}"}, plant=PB)
                if (rack.get("status") or "") != "DONE":
                    sb.post(f"{C}/{cid}/racks/{rack['key']}/done", {}, plant=PB)
            sb.post(f"{C}/{cid}/submit", {}, plant=PB)
            o.post(f"{C}/{cid}/approve", {}, plant=PB)
        after = o.get(f"{C}/{cid}", plant=PB)
        head = after.get("count") or after
        CTX["m2_count"] = head
        check(F, "the month-end count is approved (Plant B)", bool(head.get("approved_at")), {k: head.get(k) for k in ("status", "month", "approved_at")})

    def outward(day):
        st = sb.get("/api/inventory/stock-control/statement", params={"start_date": day, "end_date": day})
        return next((float(r["outward_qty"]) for r in rows(st) if r["item_id"] == paper["id"]), 0.0)

    def changed_row():
        figures = o.get("/api/inventory/stock-control/month-figures", params={"month": month}, plant=PB)
        me = figures.get("month_end_count") or {}
        return me, next((row for row in me.get("changed_items") or [] if row.get("item_id") == paper["id"]), {})

    @step(F, "a back-dated issue typed in after the approval is flagged as a change after the count")
    def _():
        before = (outward(cutoff.isoformat()), outward(TODAY.isoformat()))
        _, was = changed_row()
        r = pmb.req("POST", "/api/inventory/reel-issues", {"reel_id": reel_id, "issued_weight_kg": 540.0, "request_id": str(uuid.uuid4()),
                                                          "issued_for": {"date": cutoff.isoformat(), "shift": "A"}})
        b = r.json() if r.status_code == 200 else {}
        me, mine = changed_row()
        # The item-level figures must move by exactly this issue. The per-item document list is capped at 5
        # (stock_control.changes_after_count), so re-runs on the same item can push this reel off that list.
        grew = int(mine.get("rows") or 0) == int(was.get("rows") or 0) + 1 and near(abs(float(mine.get("qty") or 0) - float(was.get("qty") or 0)), 540.0, 0.01)
        check(F, "a back-dated issue typed in after the approval is flagged as a change after the count",
              r.status_code == 200 and b.get("backdated") and me.get("changed_after_count") is True and grew
              and (mine.get("first_day") or "9999") <= cutoff.isoformat(),
              {"issue": (r.status_code, b.get("issue_date"), b.get("entered_at"), r.text[:120] if r.status_code != 200 else ""),
               "changed_before": was, "changed_after": mine, "flag": me.get("changed_after_count")})
        after = (outward(cutoff.isoformat()), outward(TODAY.isoformat()))
        check(F, "the stock statement still counts it on the chosen day, not today",
              near(after[0] - before[0], 540.0, 0.01) and near(after[1], before[1], 0.01), {"before": before, "after": after, "day": cutoff.isoformat()})


# ───────────────────────────────────────────────────────────── R1 · 3 incoming QC decision lock
def r1_qc_lock(U):
    F, o, qc = "3 Incoming QC lock", U["owner"], U["qc"]
    items = {i["item_code"]: i for i in rows(o.get("/api/inventory/items"))}
    mill = next(v for v in rows(o.get("/api/master/vendors")) if v["name"] == "Seema Paper Mills Ltd")
    gate = next(g for g in rows(o.get("/api/gate/gates")) if g["code"] == "MAIN")
    ge = o.post("/api/gate/entries", {"request_id": rid("gate-qc"), "gate_id": gate["id"], "category_code": "GB-MATERIAL", "vendor_id": mill["id"],
                                      "vendor_name": mill["name"], "vehicle_no": "MH12AB1234", "note": f"{TAG} QC lock bill"})
    ge = ge.get("entry") or ge
    receive(U, "QL", items["NVA-P350"], mill, reels=[("Q1", 600), ("Q2", 605), ("Q3", 610), ("Q4", 615)], gate_entry=ge)
    key, d = bill_of(U, f"{TAG}-QL")
    lots = sorted(d["lots"], key=lambda l: str(l.get("code") or l.get("entity_id")))
    read = {"gsm": 352, "moisture_pct": 7.4, "caliper_mm": 0.54, "bf": 19, "width_mm": 850}
    url = f"/api/inventory/quality/incoming/bills/{key}"

    def row(lot, decision="ACCEPT", **kw):
        return {"entity_type": lot["entity_type"], "entity_id": lot["entity_id"], "actual_qty": lot.get("bill_qty") or lot.get("qty"), "readings": read,
                "decision": decision, "idempotency_key": f"{TAG}-{uuid.uuid4()}", **kw}

    @step(F, "weigh and accept one reel → locked 'Accepted · usable · <name>, <time>'")
    def _():
        qc.post(f"{url}/entries", {"rows": [row(lots[0])]})
        lot = next(l for l in qc.get(url)["lots"] if l["entity_id"] == lots[0]["entity_id"])
        dec = lot.get("decision") or {}
        check(F, "weigh and accept one reel → locked 'Accepted · usable · <name>, <time>'", lot.get("decided") and dec.get("words") == "Accepted · usable" and dec.get("by") and dec.get("at")
              and set(lot.get("can_change_to") or []) == {"HOLD", "REJECT"}, {k: lot.get(k) for k in ("decided", "decision", "can_change_to")})
        CTX["qc_by"] = dec.get("by")

    @step(F, "stale direct decision on a decided lot → 409")
    def _():
        r = qc.req("POST", f"{url}/entries", {"rows": [row(lots[0], "REJECT", reason_code="IQ-GSM")]})
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        first = (body.get("rows") or [{}])[0] if isinstance(body, dict) else {}
        status = r.status_code if r.status_code != 200 else first.get("status_code")
        check(F, "stale direct decision on a decided lot → 409", status == 409 and "already decided" in r.text, r.text[:240])

    @step(F, "InwardQC-only user cannot change a decision")
    def _():
        r = U["inwardqc"].req("POST", f"{url}/change-decision", {"entity_type": "REEL", "entity_id": lots[0]["entity_id"], "decision": "HOLD",
                                                                  "change_reason_code": "QD-RETEST", "reason_code": "IQ-GSM", "idempotency_key": f"{TAG}-iq-{uuid.uuid4()}"})
        check(F, "InwardQC-only user cannot change a decision", r.status_code == 403, (r.status_code, r.text[:120]))

    @step(F, "QC changes Accept → Hold with a reason")
    def _():
        nr = qc.req("POST", f"{url}/change-decision", {"entity_type": "REEL", "entity_id": lots[0]["entity_id"], "decision": "HOLD",
                                                        "change_reason_code": "", "idempotency_key": f"{TAG}-nr-{uuid.uuid4()}"})
        r = qc.req("POST", f"{url}/change-decision", {"entity_type": "REEL", "entity_id": lots[0]["entity_id"], "decision": "HOLD", "change_reason_code": "QD-RETEST",
                                                       "change_reason_note": "Re-tested at 3 pm", "reason_code": "IQ-GSM", "idempotency_key": f"{TAG}-ch-{uuid.uuid4()}"})
        lot = next(l for l in qc.get(url)["lots"] if l["entity_id"] == lots[0]["entity_id"])
        check(F, "QC changes Accept → Hold with a reason", nr.status_code == 422 and r.status_code == 200 and (lot.get("decision") or {}).get("kind") == "HOLD"
              and (lot.get("decision") or {}).get("changed"), (nr.status_code, r.status_code, r.text[:160], lot.get("decision")))

    @step(F, "batch 'accept all' with a decided row: the others still save")
    def _():
        # The held row comes from a tab opened before the change (stale base): refused; the others still save.
        # (A held lot with fresh readings is a re-test, checked below.)
        r = qc.req("POST", f"{url}/entries", {"rows": [row(lots[0], base_inspection_id=""), row(lots[1]), row(lots[2])]})
        after = {l["entity_id"]: l for l in qc.get(url)["lots"]}
        check(F, "batch 'accept all' with a decided row: the others still save",
              (after[lots[1]["entity_id"]].get("decision") or {}).get("kind") == "ACCEPT" and (after[lots[0]["entity_id"]].get("decision") or {}).get("kind") == "HOLD",
              (r.status_code, r.text[:200]))
    CTX["qc_bill_key"] = key

    def lot_now(entity_id):
        return next(l for l in qc.get(url)["lots"] if l["entity_id"] == entity_id)

    def change(user, lot, decision, **kw):
        body = {"entity_type": "REEL", "entity_id": lot["entity_id"], "decision": decision, "change_reason_code": "QD-RETEST",
                "change_reason_note": "e2e review M3", "reason_code": "IQ-GSM", "base_inspection_id": (lot.get("last_inspection") or {}).get("id") or "",
                "idempotency_key": f"{TAG}-m3-{uuid.uuid4()}", **kw}
        return user.req("POST", f"{url}/change-decision", body)

    def entry(user, lot, decision="ACCEPT", **kw):
        r = user.req("POST", f"{url}/entries", {"rows": [{"entity_type": "REEL", "entity_id": lot["entity_id"], "actual_qty": None, "decision": decision,
                                                          "base_inspection_id": (lot.get("last_inspection") or {}).get("id") or "",
                                                          "idempotency_key": f"{TAG}-m3-{uuid.uuid4()}", **kw}]})
        return r, ((r.json().get("rows") or [{}])[0] if r.status_code == 200 else {})

    @step(F, "Change decision never accepts (held lot, no readings)")
    def _():
        held = lot_now(lots[0]["entity_id"])
        r1 = change(o, held, "ACCEPT")
        r2, row2 = entry(o, held, "ACCEPT", change=True, change_reason_code="QD-RETEST", close_holds=True, reason_code="IQ-GSM", readings={})
        after = lot_now(lots[0]["entity_id"])
        check(F, "Change decision never accepts (held lot, no readings)",
              r1.status_code == 422 and row2.get("status_code") == 409 and (after.get("decision") or {}).get("kind") == "HOLD" and after.get("stock_status") != "UNRESTRICTED"
              and set(after.get("can_change_to") or []) == {"REJECT"} and after.get("can_retest"),
              {"change ACCEPT": r1.status_code, "entries change ACCEPT": row2.get("status_code"), "now": (after.get("decision") or {}).get("kind"),
               "stock": after.get("stock_status"), "targets": after.get("can_change_to")})

    # Every measured check of NVA-P350 (width is record-only): a Change-decision hold needs all of them (N-A).
    full = {**read, "ply_bond": 360, "cobb": 115}

    @step(F, "N-A: a Change-decision hold is read-only for Inward QC; QC's re-test needs every measured check")
    def _():
        held = next(l for l in U["inwardqc"].get(url)["lots"] if l["entity_id"] == lots[0]["entity_id"])
        note = held.get("retest_locked_note") or ""
        # The reviewer's case: Inward QC sends Accept with one record-only reading and close_holds.
        _, sneak = entry(U["inwardqc"], held, "ACCEPT", readings={"width_mm": 850}, close_holds=True, reason_code="IQ-GSM", reason_note="re-test")
        _, sneak_full = entry(U["inwardqc"], held, "ACCEPT", readings=full, close_holds=True, reason_code="IQ-GSM", reason_note="re-test")
        _, one = entry(qc, held, "ACCEPT", readings={"width_mm": 850})
        after = lot_now(lots[0]["entity_id"])
        check(F, "N-A: a Change-decision hold is read-only for Inward QC; QC's re-test needs every measured check",
              held.get("retest_roles") == ["Admin", "Owner", "QC"] and note.startswith("Held by ") and note.endswith("Only QC or the owner can release it after a re-test.")
              and sneak.get("status_code") == 403 and "Only QC or the owner" in (sneak.get("message") or "") and sneak_full.get("status_code") == 403
              and one.get("status_code") == 422 and "GSM" in (one.get("message") or "") and after.get("stock_status") == "QC_HOLD"
              and set(after.get("retest_checks") or []) >= {"gsm", "moisture_pct", "caliper_mm", "bf"} and "width_mm" not in (after.get("retest_checks") or []),
              {"roles": held.get("retest_roles"), "note": note, "inward": (sneak.get("status_code"), sneak.get("message")), "inward full": sneak_full.get("status_code"),
               "qc one": (one.get("status_code"), one.get("message")), "stock": after.get("stock_status"), "checks": after.get("retest_checks")})

    @step(F, "held lot re-test: no readings refused, in-band readings release it")
    def _():
        held = lot_now(lots[0]["entity_id"])
        _, empty = entry(qc, held, "ACCEPT", readings={})
        _, ok = entry(qc, held, "ACCEPT", readings=full)
        after = lot_now(lots[0]["entity_id"])
        check(F, "held lot re-test: no readings refused, in-band readings release it",
              empty.get("status_code") == 422 and "fresh readings" in (empty.get("message") or "") and ok.get("ok") and ok.get("released")
              and after.get("stock_status") == "UNRESTRICTED" and (after.get("decision") or {}).get("kind") == "ACCEPT",
              {"empty": (empty.get("status_code"), empty.get("message")), "retest": ok.get("message"), "stock": after.get("stock_status")})

    @step(F, "out-of-band re-test stays held; in band with 'close the earlier hold' releases it")
    def _():
        q4 = lot_now(lots[3]["entity_id"])
        _, first = entry(qc, q4, "ACCEPT", actual_qty=q4.get("bill_qty"), readings={**read, "gsm": 340}, reason_code="IQ-GSM", reason_note="GSM low on receipt")
        held = lot_now(lots[3]["entity_id"])
        _, still = entry(qc, held, "ACCEPT", readings={**read, "gsm": 345}, close_holds=True, reason_code="IQ-GSM", reason_note="still low on re-test")
        held2 = lot_now(lots[3]["entity_id"])
        _, ok = entry(qc, held2, "ACCEPT", readings=read, close_holds=True, reason_code="IQ-GSM", reason_note="re-test in band")
        after = lot_now(lots[3]["entity_id"])
        check(F, "out-of-band re-test stays held; in band with 'close the earlier hold' releases it",
              first.get("ok") and not first.get("released") and held.get("retest_checks") == ["gsm"] and still.get("ok") and not still.get("released")
              and held2.get("stock_status") == "QC_HOLD" and ok.get("released") and after.get("stock_status") == "UNRESTRICTED" and not after.get("inspection_holds"),
              {"first": first.get("message"), "checks": held.get("retest_checks"), "still": still.get("message"), "ok": ok.get("message"), "stock": after.get("stock_status")})

    @step(F, "plant head may reject; only QC / owner take a rejected lot back to Hold")
    def _():
        acc = lot_now(lots[1]["entity_id"])
        rj = change(U["pm"], acc, "REJECT")
        rejected = lot_now(lots[1]["entity_id"])
        pm_back = change(U["pm"], rejected, "HOLD")
        qc_back = change(qc, rejected, "HOLD")
        after = lot_now(lots[1]["entity_id"])
        check(F, "plant head may reject; only QC / owner take a rejected lot back to Hold",
              rj.status_code == 200 and (rejected.get("decision") or {}).get("kind") == "REJECT" and (rejected.get("change_roles") or {}).get("HOLD") == ["Admin", "Owner", "QC"]
              and pm_back.status_code == 403 and qc_back.status_code == 200 and (after.get("decision") or {}).get("kind") == "HOLD",
              {"pm reject": rj.status_code, "pm back": pm_back.status_code, "qc back": qc_back.status_code, "now": (after.get("decision") or {}).get("kind")})

    F4 = "4 COBB line band"

    @step(F4, "COBB band on one paper line → message + out-of-band flag at incoming QC")
    def _():
        ps = {p["parameter_key"]: p for p in rows(o.get("/api/inventory/quality/standards/parameters", params={"material_type": "RAW_PAPER", "include_inactive": True}))}
        if not ps["cobb"]["active"]:
            o.put(f"/api/inventory/quality/standards/parameters/{ps['cobb']['id']}", {"label": "COBB", "unit": "s", "input_type": "number", "required": False, "active": True})
        o.put("/api/inventory/quality/standards/tolerances", {"material_type": "RAW_PAPER", "scope": "ITEM", "scope_key": "NVA-P350",
              "lines": [{"parameter_key": "cobb", "mode": "RANGE", "min_value": 105, "max_value": 125}], "reason_code": "QV-FIRST-SETUP"})
        tol = o.get("/api/inventory/quality/standards/tolerances", params={"material_type": "RAW_PAPER"})
        band = next(i for i in tol["items"] if i["item_code"] == "NVA-P350")["bands"].get("cobb") or {}
        type_rule = any(t["scope"] == "TYPE" and t["parameter_key"] == "cobb" for t in tol["tolerances"])
        receive(U, "CB", items["NVA-P350"], mill, reels=[("C1", 600)])
        bkey, bd = bill_of(U, f"{TAG}-CB")
        lot = bd["lots"][0]
        r = qc.post(f"/api/inventory/quality/incoming/bills/{bkey}/entries", {"rows": [{**row(lot), "readings": {**read, "ply_bond": 360, "cobb": 130}}]})
        first = (r.get("rows") or [{}])[0]
        check(F4, "COBB band on one paper line → message + out-of-band flag at incoming QC",
              band.get("source") == "ITEM" and band.get("min") == 105 and not type_rule and not first.get("ok") and "COBB is out of band" in (first.get("message") or ""),
              {"band": band, "type_rule": type_rule, "row": first.get("message")})


# ───────────────────────────────────────────────────────────── 18 smoke: PO → gate bill → QC → GRN; SO; job card
def smoke(U):
    F, o, s = "18 Smoke old paths", U["owner"], U["store"]
    items = {i["item_code"]: i for i in rows(o.get("/api/inventory/items"))}
    mill = next(v for v in rows(o.get("/api/master/vendors")) if v["name"] == "Seema Paper Mills Ltd")

    @step(F, "normal PO receives through gate bill → QC → GRN (partial)")
    def _():
        po = s.post("/api/purchase/orders", {"request_id": rid("po"), "category": "RM_PM", "supplier_id": mill["id"], "supplier_name": mill["name"],
                                             "expected_date": (TODAY + dt.timedelta(days=5)).isoformat(),
                                             "lines": [{"item_id": items["NVA-P350"]["id"], "uom": "KG", "qty_ordered": 3000, "unit_cost": 62}]})
        for step_, extra in (("submit", {}), ("approve", {}), ("send", {"channel": "EMAIL"})):
            cur = o.get(f"/api/purchase/orders/{po['id']}")
            o.post(f"/api/purchase/orders/{po['id']}/{step_}", {"expected_version": cur["version"], **extra})
        po = o.get(f"/api/purchase/orders/{po['id']}")
        gate = next(g for g in rows(o.get("/api/gate/gates")) if g["code"] == "MAIN")
        ge = U["watchman"].post("/api/gate/entries", {"request_id": rid("gate-po"), "gate_id": gate["id"], "category_code": "GB-MATERIAL", "vendor_id": mill["id"],
                                                      "vendor_name": mill["name"], "vehicle_no": "GJ05AB1234", "note": f"{TAG} PO bill"})
        ge = ge.get("entry") or ge
        line = po["lines"][0]
        rc = s.post("/api/purchase/v2/receipts", {"request_id": rid("grn-po"), "purchase_order_id": po["id"], "received_date": TODAY.isoformat(),
                                                  "supplier_challan_no": f"{TAG}-POCH", "invoice_no": f"INV-{TAG}-PO", "invoice_date": TODAY.isoformat(),
                                                  "mill_name": "Seema", "gate_entry_id": ge["id"],
                                                  "lines": [{"po_line_id": line["id"], "invoice_rate": 62, "lots": [
                                                      {"source_reel_no": f"{TAG}-PO1", "net_weight_kg": 600, "gross_weight_kg": 606, "tare_weight_kg": 6, "width_mm": 850, "physical_form": "REEL"},
                                                      {"source_reel_no": f"{TAG}-PO2", "net_weight_kg": 610, "gross_weight_kg": 616, "tare_weight_kg": 6, "width_mm": 850, "physical_form": "REEL"}]}]})
        lots, out = qc_accept_all(U, f"{TAG}-POCH", {"gsm": 352, "moisture_pct": 7.4, "caliper_mm": 0.54, "bf": 19, "width_mm": 850})
        po2 = o.get(f"/api/purchase/orders/{po['id']}")
        ln = po2["lines"][0]
        check(F, "normal PO receives through gate bill → QC → GRN (partial)",
              rc.get("grn_no") and len(lots) == 2 and all(r.get("ok", True) for r in (out or {}).get("rows", [])) and float(ln.get("qty_received") or ln.get("received_qty") or 0) > 0,
              {"grn": rc.get("grn_no"), "po": po2["po_no"], "status": po2["status"], "line": {k: ln.get(k) for k in ("qty_ordered", "qty_received", "received_qty", "status")}})

    @step(F, "a sales order is created; a job card opens")
    def _():
        jc = CTX.get("jc") or {}
        card = o.get(f"/api/production/job-cards/{jc['job_card_id']}")
        check(F, "a sales order is created; a job card opens", bool(jc.get("so_no")) and card.get("id") == jc["job_card_id"], (jc.get("so_no"), card.get("job_card_no")))


# ───────────────────────────────────────────────────────────── R2 · open PO → planner → dated POs
P = "/api/purchase"


def pdf_text(content: bytes, shot_name: str) -> str:
    """Text of a PDF (poppler's pdftotext, layout kept) and a JPEG of page 1 in orchestration/e2e-shots."""
    import shutil
    import subprocess
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        pdf = os.path.join(tmp, "doc.pdf")
        open(pdf, "wb").write(content)
        out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "orchestration", "e2e-shots")
        if shutil.which("pdftoppm") and os.path.isdir(out):
            subprocess.run(["pdftoppm", "-jpeg", "-r", "110", "-f", "1", "-l", "1", "-singlefile", pdf, os.path.join(out, f"{shot_name}-desktop-light")], capture_output=True)
        if not shutil.which("pdftotext"):
            return "(pdftotext missing)"
        return subprocess.run(["pdftotext", "-layout", pdf, "-"], capture_output=True, text=True).stdout


def r2_open_po(U):
    F, o = "R2 Open PO", U["owner"]
    items = {i["item_code"]: i for i in rows(o.get("/api/inventory/items"))}
    for code, variety, gsm in (("NVA-P230", "Kraft 230", 230), ("NVA-P400", "Kraft 400", 400)):
        if code not in items:
            o.ok("POST", "/api/master/papers", {"code": code, "variety": variety, "gsm": gsm, "bf": 18, "bulk_factor": 1.55, "thickness_mm": round(gsm * 0.00155, 4), "ply_bond": 300}, want=(200, 201, 409))
            o.post("/api/inventory/items/sync-masters")
            items = {i["item_code"]: i for i in rows(o.get("/api/inventory/items"))}
    mill = next(v for v in rows(o.get("/api/master/vendors")) if v["name"] == "Seema Paper Mills Ltd")
    grades = ["NVA-P230", "NVA-P250", "NVA-P300", "NVA-P350", "NVA-P400", "20100-A"]
    CTX["r2_items"] = items

    @step(F, "print settings: prefix + letterhead (System › Plants)")
    def _():
        st = o.get(f"{P}/settings")
        if st["open_po_prefix"] != "U-II" or not st["letterhead"].get("email"):
            o.put(f"{P}/settings", {"expected_version": st["version"], "open_po_prefix": "U-II", "terms": st["terms"],
                                    "letterhead": {"tagline": "MFG. PAPER TUBES & CORES", "email": "purchase@planta.example.com", "phone": "+91 261 000 0000"}})
        st = o.get(f"{P}/settings")
        check(F, "print settings: prefix + letterhead (System › Plants)", st["open_po_prefix"] == "U-II" and len(st["terms"]) == 7, {k: st[k] for k in ("open_po_prefix", "letterhead")})

    @step(F, "Owner open PO: 6 grades, 1,50,000 kg, active at once")
    def _():
        lines = [{"item_id": items[g]["id"], "rate": r, "qty_kg": q, "width_mm": 102, "diameter_in": 42, "cobb": "170"} for g, r, q in
                 zip(grades, [35.35, 31.85, 33.10, None, None, None], [40000, 30000, 30000, None, None, None])]
        oo = o.post(f"{P}/open-orders", {"request_id": rid("open-po"), "supplier_id": mill["id"], "supplier_name": mill["name"], "contact_person": "Mr. Sundeepji", "total_qty_kg": 150000,
                                         "valid_till": (TODAY + dt.timedelta(days=120)).isoformat(), "special_instruction": f"{TAG} e2e", "lines": lines})
        CTX["oo"] = oo
        check(F, "Owner open PO: 6 grades, 1,50,000 kg, active at once", oo["status"] == "ACTIVE" and len(oo["lines"]) == 6 and str(oo.get("open_po_no", "")).startswith("U-II/")
              and near(oo.get("total_qty_kg"), 150000), {k: oo.get(k) for k in ("open_po_no", "status", "total_qty_kg", "version")})

    @step(F, "open PO print: sample format (– for blank qty, terms, letterhead)")
    def _():
        r = o.req("GET", f"{P}/open-orders/{CTX['oo']['id']}/pdf")
        ok_pdf = r.status_code == 200 and r.content[:4] == b"%PDF"
        text = ""
        text = pdf_text(r.content, "purchase-open-po-print") if ok_pdf else ""
        CTX["oo_pdf_text"] = text
        check(F, "open PO print: sample format (– for blank qty, terms, letterhead)", ok_pdf and "PURCHASE ORDER" in text.upper() and "MFG. PAPER TUBES" in text.upper()
              and CTX["oo"]["open_po_no"] in text and ("–" in text or "-" in text) and "Freight excluded" in text, text[:300].replace("\n", " | "))

    @step(F, "rate amendment needs a reason; new version")
    def _():
        oo = o.get(f"{P}/open-orders/{CTX['oo']['id']}")
        line = next(l for l in oo["lines"] if l.get("rate") in (None, 0) or l.get("rate") is None)
        nr = o.req("POST", f"{P}/open-orders/{oo['id']}/amend", {"expected_version": oo["version"], "lines": [{"line_id": line["id"], "rate": 36.5}]})
        r = o.req("POST", f"{P}/open-orders/{oo['id']}/amend", {"expected_version": oo["version"], "lines": [{"line_id": line["id"], "rate": 36.5}],
                                                                  "reason_code": "OA-RATE-AGREED", "reason_note": "Rate fixed on call"})
        after = o.get(f"{P}/open-orders/{oo['id']}")
        CTX["oo"] = after
        check(F, "rate amendment needs a reason; new version", nr.status_code == 422 and r.status_code == 200 and after["version"] == oo["version"] + 1
              and near(next(l for l in after["lines"] if l["id"] == line["id"])["rate"], 36.5), (nr.status_code, nr.text[:120], r.status_code, r.text[:160]))


def r2_dated(U):
    F, o, pl = "R2 Planner + dated POs", U["owner"], U["planner"]
    oo = o.get(f"{P}/open-orders/{CTX['oo']['id']}")
    L = {l["item_code"] if "item_code" in l else l.get("item", {}).get("item_code"): l for l in oo["lines"]}
    line1, line2 = oo["lines"][0], oo["lines"][1]
    no_rate = next(l for l in oo["lines"] if l.get("rate") in (None, 0))
    day = lambda n: (TODAY + dt.timedelta(days=n)).isoformat()  # noqa: E731

    def book(who, lines, n_days, **kw):
        return U[who].req("POST", f"{P}/open-orders/{oo['id']}/dated-orders", {"request_id": str(uuid.uuid4()), "delivery_date": day(n_days), "lines": lines, **kw})

    @step(F, "planner shows the open PO balance and which open POs carry a grade")
    def _():
        plan = o.get(f"{P}/open-orders/planner")
        mine = next(x for x in plan["open_orders"] if x["id"] == oo["id"])
        carriers = plan["carriers"].get(line1["item_id"]) or []
        check(F, "planner shows the open PO balance and which open POs carry a grade", near(mine["balance_kg"], 150000) and any(c["open_order_id"] == oo["id"] and near(c["rate"], 35.35) for c in carriers),
              {"balance": mine["balance_kg"], "carriers": [(c["open_order_no"], c["rate"]) for c in carriers]})

    @step(F, "Owner books a delivery → approved dated PO numbered <open>/<n>")
    def _():
        r = book("owner", [{"open_order_line_id": line1["id"], "qty_kg": 12000}, {"open_order_line_id": line2["id"], "qty_kg": 8000}], 5)
        body = r.json() if r.status_code == 200 else {}
        po = body.get("purchase_order") or {}
        CTX["dated1"] = po
        check(F, "Owner books a delivery → approved dated PO numbered <open>/<n>", r.status_code == 200 and po.get("status") == "APPROVED" and str(po.get("po_no", "")).startswith(oo["open_po_no"] + "/"),
              {"status": r.status_code, "po": po.get("po_no"), "state": po.get("status"), "msg": body.get("message")})
        after = o.get(f"{P}/open-orders/{oo['id']}")
        check(F, "open PO rolls up called off / balance", near(after["called_off_kg"], 20000) and near(after["balance_kg"], 130000), {k: after.get(k) for k in ("called_off_kg", "received_kg", "balance_kg")})

    @step(F, "Planner booking is a draft for the Owner's approval")
    def _():
        r = book("planner", [{"open_order_line_id": line1["id"], "qty_kg": 5000}], 9)
        po = (r.json() if r.status_code == 200 else {}).get("purchase_order") or {}
        CTX["dated_planner"] = po
        check(F, "Planner booking is a draft for the Owner's approval", r.status_code == 200 and po.get("status") == "SUBMITTED", (r.status_code, po.get("po_no"), po.get("status"), r.text[:160]))

    @step(F, "zero-rate approval refused")
    def _():
        r = book("owner", [{"open_order_line_id": no_rate["id"], "qty_kg": 3000}], 11)
        po = (r.json() if r.status_code == 200 else {}).get("purchase_order") or {}
        appr = o.req("POST", f"{P}/orders/{po.get('id')}/approve", {"expected_version": po.get("version")}) if po.get("id") else None
        hand = U["store"].post(f"{P}/orders", {"request_id": rid("zero-po"), "category": "RM_PM", "supplier_id": oo["supplier_id"], "supplier_name": oo["supplier_name"],
                                               "expected_date": day(6), "lines": [{"item_id": line1["item_id"], "uom": "KG", "qty_ordered": 100, "unit_cost": 0}]})
        cur = o.get(f"{P}/orders/{hand['id']}")
        sub = o.req("POST", f"{P}/orders/{hand['id']}/submit", {"expected_version": cur["version"]})
        cur = o.get(f"{P}/orders/{hand['id']}")
        hand_appr = o.req("POST", f"{P}/orders/{hand['id']}/approve", {"expected_version": cur["version"]})
        check(F, "zero-rate approval refused", r.status_code == 200 and po.get("status") != "APPROVED" and appr is not None and appr.status_code in (409, 422)
              and hand_appr.status_code in (409, 422) and cur["status"] != "APPROVED",
              {"dated": (po.get("status"), appr.status_code if appr is not None else None, appr.text[:120] if appr is not None else None),
               "hand-made": (sub.status_code, hand_appr.status_code, hand_appr.text[:120])})

    @step(F, "over-release: desk 409; Owner +10% with a reason; beyond 409")
    def _():
        left = 40000 - 12000 - 5000  # line 1 (the planner's draft counts as called off)
        desk = book("planner", [{"open_order_line_id": line1["id"], "qty_kg": left + 1000}], 12)
        no_reason = book("owner", [{"open_order_line_id": line1["id"], "qty_kg": left + 1000}], 12)
        ok = book("owner", [{"open_order_line_id": line1["id"], "qty_kg": left + 1000}], 12, over_release_reason_code="OA-EXTRA-NEED", over_release_reason_note="e2e")
        beyond = book("owner", [{"open_order_line_id": line1["id"], "qty_kg": 10000}], 13, over_release_reason_code="OA-EXTRA-NEED")
        check(F, "over-release: desk 409; Owner +10% with a reason; beyond 409", desk.status_code == 409 and no_reason.status_code in (409, 422) and ok.status_code == 200 and beyond.status_code == 409,
              {"desk": (desk.status_code, desk.text[:110]), "owner_no_reason": (no_reason.status_code, no_reason.text[:110]), "owner": ok.status_code, "beyond": (beyond.status_code, beyond.text[:110])})

    @step(F, "dated PO print: against open PO + delivery date + spec lines")
    def _():
        po = CTX["dated1"]
        r = o.req("GET", f"{P}/orders/{po['id']}/pdf")
        text = pdf_text(r.content, "purchase-dated-po-print") if r.status_code == 200 and r.content[:4] == b"%PDF" else r.text[:200]
        check(F, "dated PO print: against open PO + delivery date + spec lines", po["po_no"] in text and oo["open_po_no"] in text and "Delivery" in text and "DIA" in text and "COBB" in text,
              text[:300].replace("\n", " | "))

    @step(F, "gate bill → QC → GRN partial on the dated PO")
    def _():
        po = o.get(f"{P}/orders/{CTX['dated1']['id']}")
        mill = {"id": oo["supplier_id"], "name": oo["supplier_name"]}
        gate = next(g for g in rows(o.get("/api/gate/gates")) if g["code"] == "MAIN")
        ge = U["watchman"].post("/api/gate/entries", {"request_id": rid("gate-dated"), "gate_id": gate["id"], "category_code": "GB-MATERIAL", "vendor_id": mill["id"],
                                                      "vendor_name": mill["name"], "vehicle_no": "GJ05AB4321", "note": f"{TAG} dated PO bill"})
        ge = ge.get("entry") or ge
        ln = po["lines"][0]
        rc = U["store"].post(f"{P}/v2/receipts", {"request_id": rid("grn-dated"), "purchase_order_id": po["id"], "received_date": TODAY.isoformat(),
                                                  "supplier_challan_no": f"{TAG}-DTCH", "invoice_no": f"{po['po_no']}-INV", "invoice_date": TODAY.isoformat(), "mill_name": "Seema",
                                                  "gate_entry_id": ge["id"], "lines": [{"po_line_id": ln["id"], "invoice_rate": ln.get("unit_cost") or 35.35, "lots": [
                                                      {"source_reel_no": f"{TAG}-D{i}", "net_weight_kg": 1000, "gross_weight_kg": 1006, "tare_weight_kg": 6, "width_mm": 102, "physical_form": "REEL"} for i in range(4)]}]})
        lots, out = qc_accept_all(U, f"{TAG}-DTCH", {"gsm": 232, "moisture_pct": 7.4, "caliper_mm": 0.36, "bf": 19, "width_mm": 102})
        after = o.get(f"{P}/orders/{po['id']}")
        oo2 = o.get(f"{P}/open-orders/{oo['id']}")
        CTX["dated1"] = after
        check(F, "gate bill → QC → GRN partial on the dated PO", rc.get("grn_no") and after["status"] == "PARTIALLY_RECEIVED" and near(oo2["received_kg"], 4000),
              {"grn": rc.get("grn_no"), "po": after["status"], "open": {k: oo2.get(k) for k in ("called_off_kg", "received_kg", "balance_kg")}})

    @step(F, "short close of a dated PO returns its balance to the open PO")
    def _():
        before = o.get(f"{P}/open-orders/{oo['id']}")
        po = o.get(f"{P}/orders/{CTX['dated1']['id']}")
        r = o.req("POST", f"{P}/orders/{po['id']}/short-close", {"expected_version": po["version"], "reason_code": "PC-NOT-NEEDED", "reason_note": "e2e"})
        after = o.get(f"{P}/open-orders/{oo['id']}")
        open_kg = sum(float(l["qty_ordered"]) - float(l.get("qty_received") or 0) for l in po["lines"])
        check(F, "short close of a dated PO returns its balance to the open PO", r.status_code == 200 and near(after["balance_kg"] - before["balance_kg"], open_kg, 0.5),
              {"status": r.status_code, "returned": after["balance_kg"] - before["balance_kg"], "open_kg": open_kg, "err": r.text[:120] if r.status_code != 200 else ""})

    @step(F, "GRN quick actions: pull next delivery; make a dated PO from the open PO")
    def _():
        a = book("owner", [{"open_order_line_id": line2["id"], "qty_kg": 3000}], 2).json()["purchase_order"]
        b = book("owner", [{"open_order_line_id": line2["id"], "qty_kg": 2000}], 6).json()["purchase_order"]
        r = o.req("POST", f"{P}/open-orders/dated/{a['id']}/pull-next", {"expected_version": a["version"], "reason_code": "PV-QTY", "reason_note": "One truck brought both deliveries"})
        a2, b2 = o.get(f"{P}/orders/{a['id']}"), o.get(f"{P}/orders/{b['id']}")
        moved = near(sum(float(l["qty_ordered"]) for l in a2["lines"]), 5000) and near(sum(float(l["qty_ordered"]) - float(l.get("qty_short_closed") or 0) for l in b2["lines"]), 0)
        u = U["store"].req("POST", f"{P}/open-orders/{oo['id']}/dated-orders", {"request_id": str(uuid.uuid4()), "delivery_date": TODAY.isoformat(), "unscheduled": True,
                                                                               "lines": [{"open_order_line_id": line2["id"], "qty_kg": 1500}]})
        upo = (u.json() if u.status_code == 200 else {}).get("purchase_order") or {}
        check(F, "GRN quick actions: pull next delivery; make a dated PO from the open PO", r.status_code == 200 and moved and u.status_code == 200 and upo.get("status") == "SUBMITTED",
              {"pull": (r.status_code, r.text[:120]), "a": [l["qty_ordered"] for l in a2["lines"]], "b": (b2["status"], [l["qty_ordered"] for l in b2["lines"]]),
               "unscheduled": (u.status_code, upo.get("po_no"), upo.get("status"))})

    @step(F, "vendor on-time report")
    def _():
        rep = o.get(f"{P}/open-orders/reports/vendor-on-time", params={"from": f"{TODAY - dt.timedelta(days=60):%Y-%m}", "to": f"{TODAY + dt.timedelta(days=31):%Y-%m}"})
        rws = rows(rep)
        check(F, "vendor on-time report", isinstance(rws, list) and any(r.get("supplier_name") == oo["supplier_name"] or r.get("vendor") == oo["supplier_name"] for r in rws),
              json.dumps(rws[:2])[:300])


def r2_review(U):
    """Checks for the 29 Nov expert review of R2: M1 (no path pass-through, inventory checks the vendor), M7 (a dated
    PO stays on its open PO), M8 (one delivery date), M9 (pull next = moved, not short) and the over-receipt balance."""
    F, o, st = "R2 Review fixes", U["owner"], U["store"]
    oo = o.get(f"{P}/open-orders/{CTX['oo']['id']}")
    grade = next(l for l in oo["lines"] if l.get("qty_kg") is None and l.get("rate"))  # rate agreed, no qty per grade
    items = CTX.get("r2_items") or {}
    day = lambda n: (TODAY + dt.timedelta(days=n)).isoformat()  # noqa: E731
    INV = os.getenv("INVENTORY", "http://127.0.0.1:28005")

    def book(n_days, qty, line=None, who="owner"):
        r = U[who].req("POST", f"{P}/open-orders/{oo['id']}/dated-orders", {"request_id": str(uuid.uuid4()), "delivery_date": day(n_days),
                                                                         "lines": [{"open_order_line_id": (line or grade)["id"], "qty_kg": qty}]})
        assert r.status_code == 200, r.text[:300]
        return r.json()["purchase_order"]

    def revise(po, *, lines=None, supplier=None, expected=None, reason="PV-QTY"):
        cur = o.get(f"{P}/orders/{po['id']}")
        body = {"request_id": str(uuid.uuid4()), "expected_version": cur["version"], "category": cur["category"],
                "supplier_id": supplier or cur["supplier_id"], "supplier_name": cur["supplier_name"], "expected_date": expected or cur["expected_date"],
                "reason_code": reason, "reason_note": "e2e review",
                "lines": lines or [{"item_id": l["item_id"], "logical_line_id": l["logical_line_id"], "qty_ordered": l["qty_ordered"],
                                    "unit_cost": l["unit_cost"], "uom": l["uom"]} for l in cur["lines"]]}
        return o.req("POST", f"{P}/orders/{po['id']}/revisions", body), cur

    @step(F, "M1: path tricks past /open-orders/ are never proxied")
    def _():
        before = o.get(f"{P}/open-orders", params={"limit": 1})["total"]
        probes = [("GET", f"{P}/open-orders/..%2F..%2F..%2Fhealth"), ("GET", f"{P}/open-orders/..%2F..%2F..%2Freel-issues"),
                  ("GET", f"{P}/open-orders/%2E%2E/%2E%2E/%2E%2E/health"), ("POST", f"{P}/open-orders/x%2F.."),
                  ("POST", f"{P}/open-orders/{oo['id']}/..%2F..%2Forders"), ("GET", f"{P}/open-orders/not-a-uuid")]
        got = []
        for method, path in probes:
            r = st.s.request(method, BFF + path, headers={"X-Plant-ID": PA}, timeout=30,
                             json={"request_id": str(uuid.uuid4()), "supplier_id": str(uuid.uuid4()), "supplier_name": "Made Up Mills", "total_qty_kg": 1,
                                   "vendor_snapshot": {"supplier_gst_no": "99FAKE0000F1Z9"}, "lines": [{"item_id": grade["item_id"]}]} if method == "POST" else None)
            got.append((path.rsplit("/open-orders/", 1)[-1], r.status_code, "healthy" in r.text))
        after = o.get(f"{P}/open-orders", params={"limit": 1})["total"]
        check(F, "M1: path tricks past /open-orders/ are never proxied", all(code in (404, 405) and not healthy for _, code, healthy in got) and after == before, got)

    @step(F, "M1: inventory itself refuses an unknown vendor and ignores a typed name / GSTIN")
    def _():
        token = o.s.cookies.get("token")
        headers = {"Authorization": f"Bearer {token}", "X-Plant-ID": PA}
        body = {"request_id": str(uuid.uuid4()), "supplier_id": str(uuid.uuid4()), "supplier_name": "Made Up Mills", "total_qty_kg": 1000,
                "vendor_snapshot": {"supplier_gst_no": "99FAKE0000F1Z9"}, "lines": [{"item_id": grade["item_id"], "rate": 30}]}
        fake = requests.post(f"{INV}/inventory/purchase/open-orders", json=body, headers=headers, timeout=30)
        real = requests.post(f"{INV}/inventory/purchase/open-orders", json={**body, "request_id": str(uuid.uuid4()), "supplier_id": oo["supplier_id"]}, headers=headers, timeout=30)
        made = real.json() if real.status_code == 200 else {}
        if made.get("id"):  # tidy: nothing is called off, so it can be cancelled
            o.req("POST", f"{P}/open-orders/{made['id']}/cancel", {"expected_version": made["version"], "reason_code": "PC-DUPLICATE", "reason_note": "e2e"})
        check(F, "M1: inventory itself refuses an unknown vendor and ignores a typed name / GSTIN",
              fake.status_code == 422 and real.status_code == 200 and made.get("supplier_name") == oo["supplier_name"]
              and (made.get("vendor_snapshot") or {}).get("supplier_gst_no") != "99FAKE0000F1Z9",
              {"fake": (fake.status_code, fake.text[:120]), "real": (real.status_code, made.get("supplier_name"), (made.get("vendor_snapshot") or {}).get("supplier_gst_no"))})

    @step(F, "M7: a dated PO keeps its open PO (no other material, no other vendor, no line past +10%)")
    def _():
        po = book(8, 1000)
        CTX["review_po"] = po
        cur = o.get(f"{P}/orders/{po['id']}")
        keep = [{"item_id": l["item_id"], "logical_line_id": l["logical_line_id"], "qty_ordered": l["qty_ordered"], "unit_cost": l["unit_cost"], "uom": l["uom"]} for l in cur["lines"]]
        stranger = items.get("ADH-TL4") or next(i for code, i in items.items() if code not in oo["grades"] and i.get("uom") == "KG")
        unlinked, _ = revise(po, lines=[*keep, {"item_id": stranger["id"], "qty_ordered": 50000, "unit_cost": 1, "uom": "KG"}])
        other_vendor = next(v for v in rows(o.get("/api/master/vendors")) if v["id"] != oo["supplier_id"])
        vendor, _ = revise(po, supplier=other_vendor["id"])
        huge, _ = revise(po, lines=[*keep, {"item_id": grade["item_id"], "qty_ordered": 500000, "unit_cost": keep[0]["unit_cost"], "uom": "KG"}])
        after = o.get(f"{P}/open-orders/{oo['id']}")
        check(F, "M7: a dated PO keeps its open PO (no other material, no other vendor, no line past +10%)",
              unlinked.status_code == 422 and vendor.status_code == 409 and huge.status_code == 409 and "Against open P.O." not in vendor.text
              and o.get(f"{P}/orders/{po['id']}")["supplier_id"] == oo["supplier_id"] and after["called_off_kg"] < after["total_qty_kg"] * 1.1,
              {"unlinked": (unlinked.status_code, unlinked.text[:120]), "vendor": (vendor.status_code, vendor.text[:120]), "huge": (huge.status_code, huge.text[:120])})

    @step(F, "M8: a new delivery date reaches the print, the PDF and the planner")
    def _():
        po = CTX["review_po"]
        new_day = TODAY + dt.timedelta(days=20)
        r, _ = revise(po, expected=new_day.isoformat(), reason="PV-DATE")
        doc = (o.get(f"{P}/orders/{po['id']}/print") or {}).get("document") or {}
        pdf = o.req("GET", f"{P}/orders/{po['id']}/pdf")
        text = pdf_text(pdf.content, "purchase-dated-po-moved") if pdf.status_code == 200 and pdf.content[:4] == b"%PDF" else ""
        plan = o.get(f"{P}/open-orders/planner", params={"start": TODAY.isoformat(), "end": (TODAY + dt.timedelta(days=40)).isoformat()})
        chips = [c["date"] for c in plan["deliveries"] if c["po_id"] == po["id"]]
        want = new_day.strftime("%d-%b-%y")
        check(F, "M8: a new delivery date reaches the print, the PDF and the planner",
              r.status_code == 200 and r.json().get("delivery_date") == new_day.isoformat() and want in (doc.get("delivery_text") or "") and want in text
              and chips == [new_day.isoformat()],
              {"revise": (r.status_code, r.text[:120] if r.status_code != 200 else r.json().get("delivery_date")), "print": doc.get("delivery_text"), "chips": chips})

    @step(F, "M9: pull next marks the later PO \"moved into\", and vendor on-time does not count it short")
    def _():
        a, b = book(1, 700), book(5, 300)
        r = st.req("POST", f"{P}/open-orders/dated/{a['id']}/pull-next", {"expected_version": a["version"], "reason_code": "PV-ONE-TRUCK", "reason_note": "e2e review"})
        b2 = o.get(f"{P}/orders/{b['id']}")
        detail = o.get(f"{P}/open-orders/{oo['id']}")
        row = next((d for d in detail["dated_pos"] if d["id"] == b["id"]), {})
        rep = o.get(f"{P}/open-orders/reports/vendor-on-time", params={"from": f"{TODAY:%Y-%m}", "to": f"{TODAY + dt.timedelta(days=31):%Y-%m}", "supplier_id": oo["supplier_id"]})
        pulled = next((e for e in detail["events"] if e["event_type"] == "PULLED_NEXT"), {})
        check(F, "M9: pull next marks the later PO \"moved into\", and vendor on-time does not count it short",
              r.status_code == 200 and b2.get("moved_into") == [a["po_no"]] and not (b2.get("metadata_json") or {}).get("short_close_reason")
              and row.get("status_key") == "moved" and row.get("short_closed_kg") == 0 and rep["totals"].get("moved", 0) >= 1
              and any("moved from" in c for c in pulled.get("changes") or []),
              {"pull": (r.status_code, r.text[:100]), "b": (b2.get("status"), b2.get("moved_into")), "row": (row.get("status_word"), row.get("short_closed_kg")),
               "report": {k: rep["totals"].get(k) for k in ("due", "short", "moved", "not_delivered")}})

    @step(F, "over-receipt: what came beyond the dated PO comes off the open PO balance")
    def _():
        po = book(0, 1000)
        before = next(l for l in o.get(f"{P}/open-orders/{oo['id']}")["lines"] if l["id"] == grade["id"])
        ln = po["lines"][0]
        rc = st.req("POST", f"{P}/v2/receipts", {"request_id": rid("grn-over"), "purchase_order_id": po["id"], "received_date": TODAY.isoformat(),
                                                 "supplier_challan_no": f"{TAG}-OVCH", "invoice_no": f"{po['po_no']}-INV", "invoice_date": TODAY.isoformat(), "mill_name": "Seema",
                                                 "over_receipt_reason_code": "OR-ROLL-WEIGHT", "over_receipt_reason_note": "e2e",
                                                 "lines": [{"po_line_id": ln["id"], "invoice_rate": ln.get("unit_cost") or 36.5, "lots": [
                                                     {"source_reel_no": f"{TAG}-OV{i}", "net_weight_kg": 550, "gross_weight_kg": 556, "tare_weight_kg": 6, "width_mm": 102, "physical_form": "REEL"} for i in range(2)]}]})
        after = next(l for l in o.get(f"{P}/open-orders/{oo['id']}")["lines"] if l["id"] == grade["id"])
        check(F, "over-receipt: what came beyond the dated PO comes off the open PO balance",
              # 1,000 kg were already called off by the booking; the 100 kg that came on top come off the balance too.
              rc.status_code == 200 and near(after["called_off_kg"] - before["called_off_kg"], 100, 0.01) and near(after["received_kg"] - before["received_kg"], 1100, 0.01)
              and near(after["balance_kg"] if after["balance_kg"] is not None else 0, before["balance_kg"] - 100 if before["balance_kg"] is not None else 0, 0.01),
              {"grn": (rc.status_code, rc.text[:160] if rc.status_code != 200 else rc.json().get("grn_no")),
               "called_off": (before["called_off_kg"], after["called_off_kg"]), "received": (before["received_kg"], after["received_kg"])})


# ───────────────────────────────────────────────────────────── main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="r1,r3,smoke")
    args = ap.parse_args()
    parts = set(args.only.split(","))
    print(f"run {TAG} against {BFF}")
    U = users()
    if "r1" in parts:
        step("1 Reel issue desk", "fixtures + issue desks")(lambda: r1_issue(U))
        step("1b Back-dated after an approved count", "fixture + count")(lambda: r1_after_count(U))
        step("3 Incoming QC lock", "fixture bill")(lambda: r1_qc_lock(U))
    if "r3" in parts or "smoke" in parts:
        def fixture():
            CTX["jc"] = build_ready_job_card(U, pcs=600)  # 50 bamboos of 12, 12 boxes of 50
        step("8 Dispatch → trips", "fixture job card with 8 boxes")(fixture)
    if "r3" in parts:
        r3_masters(U)
        if CTX.get("jc"):
            r3_dispatch(U, CTX["jc"])
        r3_fuel(U)
        if CTX.get("T1") and CTX.get("T2"):
            r3_trips(U)
        r3_maintenance(U)
        if CTX.get("T1"):
            r3_driver_pay(U)
        r3_reports(U)
        r3_roles(U)
        r3_reminders(U)
    if "smoke" in parts:
        smoke(U)
    if "r2" in parts:
        r2_open_po(U)
        if CTX.get("oo"):
            r2_dated(U)
            r2_review(U)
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
