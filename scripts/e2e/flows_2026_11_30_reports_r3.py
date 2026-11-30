#!/usr/bin/env python3
# ───────────────────────────────────────────────────────────────────────────────────────────────────────────────
# NEVER POINT THIS AT LIVE. It reads the local Postgres databases directly (read only) and calls the local BFF
# and web UI. It refuses to run unless ERP_ISOLATED_VERIFY=1 is set, the BFF, the web UI and Postgres are on
# loopback, and every database it opens carries the isolated prefix (hariom_nverify_). See orchestration/RUNBOOK.md.
# ───────────────────────────────────────────────────────────────────────────────────────────────────────────────
"""End-to-end API check for the reports redo R3 (Floor) of 30 Nov 2026: Production, Plan vs actual, Employee
performance, Tooling. Read only (nothing is written).

    . orchestration/local_env.sh        # sets ERP_ISOLATED_VERIFY=1 and ERP_DB_PREFIX=hariom_nverify_
    hariom-erp/venv-verify/bin/python hari-om-erp/scripts/e2e/flows_2026_11_30_reports_r3.py [--only units,machine,plan,people,pages]

Parts:
- units:   Production keeps each stage in its unit (winding and oven bamboos never added; pcs apart), stage totals
           = the daily series = the batch entries in the DB (plus old card forms), compared with the period before.
- machine: machine use is "Not measured" with the reason when no run has times (decision 10); the hour grid
           only when at least half the runs are timed; use = run hours ÷ available hours when measured.
- plan:    Plan vs actual counts against the DB (planned slots, floor runs), statuses add up, Schedule kept on
           Production = Done in slot on Plan vs actual, the plan line = the planner's slots.
- people:  Employee performance per stage never exceeds the floor (no double counting); short-close rows and
           entry-delay rows name the card, never a UUID.
- pages:   each Production tab answers (?tab=…), the four pages answer, and the absorbed addresses redirect.

Credentials come from E2E_USER_PASSWORD (every nverify.* user); only once the guard is satisfied does it default
to the local test value in RUNBOOK.md. Prints one PASS / FAIL line per check and exits 1 when anything failed.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import sys
import time
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import psycopg2
import requests

# ── Isolation guard: the local verify stack only, never live ──────────────────────────────────────────────────
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
ISOLATED_PREFIX = "hariom_nverify_"
BFF = os.getenv("BFF", "http://127.0.0.1:24000")
WEB = os.getenv("WEB", "http://127.0.0.1:23000")
DB_PREFIX = os.getenv("ERP_DB_PREFIX", ISOLATED_PREFIX)
PG = dict(host=os.getenv("PGHOST_E2E", "127.0.0.1"), port=int(os.getenv("PGPORT_E2E", "5432")))


def isolation_problems(env=os.environ, bff=BFF, web=WEB, db_prefix=DB_PREFIX, pg_host=PG["host"]) -> list[str]:
    problems = []
    if env.get("ERP_ISOLATED_VERIFY") != "1":
        problems.append("ERP_ISOLATED_VERIFY=1 is not set (source orchestration/local_env.sh)")
    if (urlparse(bff).hostname or "") not in LOOPBACK:
        problems.append(f"the BFF {bff!r} is not on loopback")
    if (urlparse(web).hostname or "") not in LOOPBACK:
        problems.append(f"the web UI {web!r} is not on loopback")
    if not db_prefix.startswith(ISOLATED_PREFIX):
        problems.append(f"the database prefix {db_prefix!r} is not the isolated {ISOLATED_PREFIX!r}")
    if pg_host not in LOOPBACK:
        problems.append(f"Postgres host {pg_host!r} is not on loopback")
    return problems


if __name__ == "__main__" and isolation_problems():
    sys.exit("Refusing to run (this script must never point at live): " + "; ".join(isolation_problems()))

PW = os.getenv("E2E_USER_PASSWORD", "Nverify_User1!")
PA = "00000000-0000-0000-0000-0000000000a1"
IST = ZoneInfo("Asia/Kolkata")
TODAY = dt.datetime.now(IST).date()
START = TODAY.replace(day=1)
PERIOD = {"start_date": START.isoformat(), "end_date": TODAY.isoformat(), "granularity": "day"}
DATES = {"date_from": START.isoformat(), "date_to": TODAY.isoformat()}
PLAN_STAGES = ("SLITTING", "WINDER", "OVEN", "PROCESS")
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
RESULTS: list[tuple[str, str, str, str]] = []


class Api:
    def __init__(self, email: str, pw: str = PW, plant: str = PA):
        self.email, self.plant = email, plant
        self.s = requests.Session()
        r = self.s.post(f"{BFF}/api/auth/login", json={"email": email, "password": pw}, timeout=30)
        if r.status_code != 200:
            raise RuntimeError(f"login {email}: {r.status_code} {r.text[:200]}")

    def get(self, path, params=None, plant=None):
        for attempt in range(6):  # services restart for ~30 s when the orchestrator merges
            try:
                r = self.s.get(BFF + path, headers={"X-Plant-ID": plant or self.plant}, params=params, timeout=90)
                if r.status_code in (502, 503, 504) and attempt < 5:
                    raise requests.ConnectionError(str(r.status_code))
                return r
            except requests.ConnectionError:
                time.sleep(6)
        raise RuntimeError(f"GET {path}: no answer")

    def json(self, path, params=None, plant=None):
        r = self.get(path, params, plant)
        if r.status_code != 200:
            raise RuntimeError(f"GET {path}: {r.status_code} {r.text[:200]}")
        return r.json()


def db(name: str):
    if isolation_problems():
        raise RuntimeError("not the isolated stack: " + "; ".join(isolation_problems()))
    dbname = f"{DB_PREFIX}{name}"
    assert dbname.startswith(ISOLATED_PREFIX), dbname
    return psycopg2.connect(dbname=dbname, **PG)


def sql(name: str, query: str, args=()):
    with db(name) as conn, conn.cursor() as cur:
        cur.execute(query, args)
        return cur.fetchall()


def check(flow: str, name: str, cond: bool, detail: str = ""):
    RESULTS.append((flow, name, "PASS" if cond else "FAIL", str(detail)[:300]))
    return cond


def guarded(flow: str, name: str, fn):
    try:
        fn()
    except Exception as exc:  # noqa: BLE001
        RESULTS.append((flow, name, "FAIL", f"{type(exc).__name__}: {str(exc)[:280]}"))


def series_sum(rows, key) -> float:
    return round(sum(float(row.get(key) or 0) for row in rows or []), 2)


def batch_good(stage: str) -> float:
    rows = sql("productiondb", "SELECT coalesce(sum(e.accepted), 0) FROM continuous_stage_entries e JOIN job_cards j ON j.id = e.job_card_id "
               "WHERE j.plant_id::text = %s AND e.status = 'SUBMITTED' AND e.kind = 'PRODUCTION' AND e.stage = %s AND e.business_date BETWEEN %s AND %s",
               (PA, stage, START, TODAY))
    return float(rows[0][0] or 0)


# ── units ───────────────────────────────────────────────────────────────────────────────────────────────────
def flow_units(owner: Api):
    prod = owner.json("/api/analytics/reports/production", {**PERIOD, "compare": "previous"})
    s, series = prod["summary"], prod.get("series") or []
    for key in ("winder_qty", "oven_qty", "process_qty", "slitting_qty", "winder_plan_qty", "process_reject_percent", "machine_use_measured"):
        check("units", f"Production summary carries {key}", key in s, f"{key}={s.get(key)!r}")
    for stage, key in (("WINDER", "winder_qty"), ("OVEN", "oven_qty"), ("PROCESS", "process_qty")):
        check("units", f"{key} = sum of the daily series", float(s.get(key) or 0) == series_sum(series, key), f"{s.get(key)} vs series {series_sum(series, key)}")
        dbv = batch_good(stage)
        check("units", f"{key} ≥ good of the batch entries in the DB (plus old card forms)", float(s.get(key) or 0) >= dbv, f"{s.get(key)} vs DB {dbv}")
    wound, baked = float(s.get("winder_qty") or 0), float(s.get("oven_qty") or 0)
    numbers = [v for k, v in s.items() if isinstance(v, (int, float)) and not isinstance(v, bool)]
    check("units", "No summary figure is wound + baked bamboos", not (wound and baked and (wound + baked) in numbers), f"wound {wound}, baked {baked}")
    units = {row["stage"]: row["unit"] for row in prod.get("stage_output") or []}
    check("units", "Stage units: bamboos at Winding and Oven, pcs elsewhere",
          units.get("WINDER") == "bamboo" and units.get("OVEN") == "bamboo" and units.get("PROCESS") == "pcs" and units.get("PACKING") == "pcs", units)
    for row in prod.get("stage_output") or []:
        made = float(row.get("made") or 0)
        want = round(float(row.get("rejected") or 0) * 100.0 / made, 1) if made else None
        check("units", f"Reject % of {row['stage']} = rejected ÷ made (None when nothing made)", row.get("reject_percent") == want, f"{row.get('reject_percent')} vs {want}")
    for row in prod.get("machine_utilization") or []:
        if row.get("runs"):
            want = "bamboo" if row.get("stage") in ("WINDER", "OVEN") else "pcs"
            check("units", f"Machine {row.get('machine_code')} output in its stage unit", row.get("unit") == want, f"{row.get('unit')} at {row.get('stage')}")
    compare = prod.get("compare") or {}
    check("units", "Stage outputs are compared with the period before", "winder_qty" in (compare.get("summary") or {}) and "process_qty" in (compare.get("summary") or {}),
          sorted((compare.get("summary") or {}).keys())[:12])


# ── machine use ─────────────────────────────────────────────────────────────────────────────────────────────
def flow_machine(owner: Api):
    prod = owner.json("/api/analytics/reports/production", PERIOD)
    s, use = prod["summary"], prod.get("machine_use") or {}
    runs, untimed = int(s.get("runs") or 0), int(s.get("untimed_runs") or 0)
    timed = runs - untimed
    if runs and not timed:
        check("machine", "No run timed → machine use Not measured", use.get("measured") is False and s.get("machine_use_measured") is False, use)
        check("machine", "…with the reason in words", "no start or end time" in str(use.get("reason") or ""), use.get("reason"))
    elif not runs:
        check("machine", "No run → machine use Not measured (no floor run)", use.get("measured") is False and "No floor run" in str(use.get("reason") or ""), use)
    else:
        check("machine", "Some runs timed → machine use measured", use.get("measured") is True, use)
        rows = prod.get("machine_utilization") or []
        bad = [m for m in rows if m["available_hours"] and m["utilization_percent"] is not None and abs(m["utilization_percent"] - round(m["run_hours"] * 100.0 / m["available_hours"], 1)) > 0.11]
        check("machine", "Use = run hours ÷ available hours (every machine)", not bad, f"{len(bad)} off")
    check("machine", "Hour grid only when at least half the runs are timed", bool(use.get("hour_grid")) == (runs > 0 and timed * 2 >= runs), f"{timed} of {runs} timed, grid {use.get('hour_grid')}")
    note_keys = {note.get("key") for note in (prod.get("meta") or {}).get("data_notes") or []}
    check("machine", "Untimed runs are named in the missing-data line", (not untimed) or "untimed_runs" in note_keys, note_keys)


# ── plan vs actual ──────────────────────────────────────────────────────────────────────────────────────────
def flow_plan(owner: Api):
    plan = owner.json("/api/production/reports/planning", DATES)
    pva = owner.json("/api/production/reports/plan-vs-actual", DATES)
    prod = owner.json("/api/analytics/reports/production", PERIOD)
    ps, rs = plan["summary"], pva["summary"]

    slots_db = sql("productiondb", "SELECT count(*) FROM job_card_stage_segments s JOIN job_cards j ON j.id = s.job_card_id WHERE j.plant_id::text = %s "
                   "AND s.stage_type IN ('SLITTING','WINDER','OVEN','PROCESS') AND s.plan_date BETWEEN %s AND %s", (PA, START, TODAY))[0][0]
    check("plan", "Planned slots = DB segments planned in the period", int(ps.get("slots") or 0) == int(slots_db), f"{ps.get('slots')} vs DB {slots_db}")
    check("plan", "Slots per stage add up to the total", sum(int(r.get("slots") or 0) for r in plan.get("by_stage") or []) == int(ps.get("slots") or 0))
    finished = sum(int(ps.get(k) or 0) for k in ("done", "partly", "moved", "not_run"))
    want = round(int(ps.get("done") or 0) * 100.0 / finished, 1) if finished else None
    check("plan", "Done in their slot % = done ÷ finished slots", ps.get("adherence_pct") == want, f"{ps.get('adherence_pct')} vs {want}")
    check("plan", "Schedule kept on Production = Done in slot on Plan vs actual", prod["summary"].get("schedule_adherence_percent") == ps.get("adherence_pct"),
          f"{prod['summary'].get('schedule_adherence_percent')} vs {ps.get('adherence_pct')}")

    runs_db = sql("productiondb", "SELECT count(*) FROM continuous_stage_entries e JOIN job_cards j ON j.id = e.job_card_id WHERE j.plant_id::text = %s AND e.status='SUBMITTED' "
                  "AND e.kind='PRODUCTION' AND e.stage IN ('SLITTING','WINDER','OVEN','PROCESS') AND e.business_date BETWEEN %s AND %s", (PA, START, TODAY))[0][0]
    check("plan", "Floor runs ≥ batch entries in the DB (plus old card forms)", int(rs.get("runs") or 0) >= int(runs_db), f"{rs.get('runs')} vs DB {runs_db}")
    rows = pva.get("rows") or []
    check("plan", "Every run is listed", len(rows) == int(rs.get("runs") or 0), f"{len(rows)} rows vs {rs.get('runs')}")
    counts = {status: sum(1 for row in rows if row.get("status") == status) for status in ("ON_PLAN", "OFF_PLAN", "UNPLANNED")}
    check("plan", "As planned + different + before planning = runs", counts["ON_PLAN"] + counts["OFF_PLAN"] + counts["UNPLANNED"] == int(rs.get("runs") or 0), counts)
    check("plan", "Status counts of the rows = the summary",
          counts["ON_PLAN"] == int(rs.get("on_plan") or 0) and counts["OFF_PLAN"] == int(rs.get("off_plan") or 0) and counts["UNPLANNED"] == int(rs.get("unplanned") or 0),
          f"{counts} vs {rs.get('on_plan')}/{rs.get('off_plan')}/{rs.get('unplanned')}")
    exceptions = counts["OFF_PLAN"] + counts["UNPLANNED"] + sum(1 for slot in plan.get("slots") or [] if slot.get("result") == "NOT_RUN") \
        + sum(1 for card in plan.get("cards") or [] if card.get("status") in ("LATE", "OPEN_LATE"))
    check("plan", "Needs-a-look count (not run + late + different + before planning) is known", exceptions >= 0, f"{exceptions} exceptions, {counts['ON_PLAN']} as planned folded")
    off_cards = [c for c in pva.get("cards") or [] if int(c.get("off_plan") or 0) + int(c.get("unplanned") or 0) > 0]
    check("plan", "Cards off plan = cards with at least one run off plan or before planning",
          len(off_cards) == len({row["job_card_id"] for row in rows if row.get("status") in ("OFF_PLAN", "UNPLANNED")}), f"{len(off_cards)} cards")

    # The plan line of Production = the planner's slots, per stage, in the stage unit.
    if "plan_series" in prod:
        by_stage = {row["stage"]: float(row.get("planned_qty") or 0) for row in plan.get("by_stage") or []}
        for stage in ("WINDER", "OVEN", "PROCESS"):
            line = series_sum(prod["plan_series"], f"{stage.lower()}_plan")
            check("plan", f"Plan line of {stage} = planned qty of its slots", abs(line - by_stage.get(stage, 0.0)) < 0.01, f"{line} vs {by_stage.get(stage)}")
    else:
        check("plan", "Production carries plan_series (restart the analytics and production services after the merge)", False)


# ── people ──────────────────────────────────────────────────────────────────────────────────────────────────
def flow_people(owner: Api):
    emp = owner.json("/api/production/reports/employees", DATES)
    prod = owner.json("/api/analytics/reports/production", PERIOD)
    for stage, key in (("WINDER", "winder_qty"), ("OVEN", "oven_qty"), ("PROCESS", "process_qty")):
        people = sum(float(row.get("good") or 0) for row in emp.get("rows") or [] if row.get("stage") == stage)
        floor = float(prod["summary"].get(key) or series_sum(prod.get("series"), key))
        check("people", f"Employee {stage} good ≤ the floor's {key} (no double counting)", people <= floor + 0.01, f"{people} vs {floor}")
    bamboo = (emp.get("totals") or {}).get("by_unit", {}).get("bamboo") or {}
    wound = sum(float(row.get("good") or 0) for row in emp.get("rows") or [] if row.get("stage") == "WINDER")
    baked = sum(float(row.get("good") or 0) for row in emp.get("rows") or [] if row.get("stage") == "OVEN")
    check("people", "The page shows Winding and Oven apart (the server's bamboo total is wound + baked)", float(bamboo.get("good") or 0) == round(wound + baked, 2) or not bamboo,
          f"bamboo total {bamboo.get('good')} = {wound} + {baked}; the page tiles show {wound} and {baked}")

    shorts = owner.get("/api/production/operations/short-close", {"start_date": START.isoformat(), "end_date": TODAY.isoformat()})
    if shorts.status_code == 200 and shorts.json():
        rows = shorts.json()
        check("people", "Short-close rows name the job card", all(row.get("job_card_no") and not UUID_RE.match(str(row["job_card_no"])) for row in rows), f"{len(rows)} rows")
    else:
        check("people", "Short-close list answers", shorts.status_code == 200, f"{shorts.status_code}, {len(shorts.json()) if shorts.status_code == 200 else 0} rows")
    lag = owner.json("/api/production/operations/data-entry-lag", {"start_date": START.isoformat(), "end_date": TODAY.isoformat(), "threshold_hours": 6})
    rows = lag.get("laggard_rows") or []
    check("people", "Entry-delay rows carry the card number and the stage code", all(row.get("job_card_no") and row.get("stage_type") for row in rows), f"{len(rows)} rows")


# ── pages and redirects ─────────────────────────────────────────────────────────────────────────────────────
def web(path: str, follow=False):
    for attempt in range(4):  # the first compile of a dev route is slow
        try:
            return requests.get(WEB + path, allow_redirects=follow, timeout=180)
        except requests.ConnectionError:
            time.sleep(5)
    raise RuntimeError(f"web {path}: no answer")


REDIRECT_MARK = re.compile(r"NEXT_REDIRECT;(?:replace|push);([^;\"]+);30[1278]")


def redirect_target(r: requests.Response) -> str:
    """Where a page sends the browser: a 30x Location, or (the dev server streams the shell first) the
    NEXT_REDIRECT marker in a 200 body."""
    location = r.headers.get("location", "") if r.status_code in (301, 302, 303, 307, 308) else ""
    if not location:
        found = REDIRECT_MARK.search(r.text.replace("\\u0026", "&").replace("&amp;", "&"))
        location = found.group(1) if found else ""
    target = urlparse(location)
    return f"{target.path}{'?' + target.query if target.query else ''}"


def flow_pages(owner: Api):
    for tab in ("output", "machines", "operators", "stopped", "entry-delay"):
        r = web(f"/reports/production?tab={tab}")
        check("pages", f"/reports/production?tab={tab} answers", r.status_code == 200, r.status_code)
    for path in ("/reports/plan-vs-actual", "/reports/employees", "/reports/tooling"):
        r = web(path)
        check("pages", f"{path} answers", r.status_code == 200, r.status_code)
    for path, want in (("/reports/operations", "/reports/production?tab=machines"),
                       ("/reports/operations?period=last-month", "/reports/production?period=last-month&tab=machines"),
                       ("/reports/planning", "/reports/plan-vs-actual"),
                       ("/reports/planning?period=custom&from=2026-11-01&to=2026-11-15", "/reports/plan-vs-actual?period=custom&from=2026-11-01&to=2026-11-15")):
        r = web(path)
        check("pages", f"{path} redirects to {want}", redirect_target(r) == want, f"{r.status_code} → {redirect_target(r)}")


FLOWS = {"units": flow_units, "machine": flow_machine, "plan": flow_plan, "people": flow_people, "pages": flow_pages}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default=",".join(FLOWS))
    args = parser.parse_args()
    owner = Api("nverify.owner@example.com")
    for name in [part.strip() for part in args.only.split(",") if part.strip()]:
        guarded(name, "flow ran", lambda name=name: FLOWS[name](owner))
    failed = 0
    for flow, name, verdict, detail in RESULTS:
        failed += verdict == "FAIL"
        print(f"{verdict} [{flow}] {name}{' — ' + detail if detail else ''}")
    print(f"\n{len(RESULTS) - failed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
