#!/usr/bin/env python3
# ───────────────────────────────────────────────────────────────────────────────────────────────────────────────
# NEVER POINT THIS AT LIVE. Read-only: it reads the local Postgres databases directly (SELECT only) and calls the
# BFF and the web UI on loopback. It refuses to run unless ERP_ISOLATED_VERIFY=1 is set, the BFF, the web UI and
# Postgres are on loopback, and every database it opens carries the isolated prefix (hariom_nverify_).
# See orchestration/RUNBOOK.md.
# ───────────────────────────────────────────────────────────────────────────────────────────────────────────────
"""API check for Reports R4 of the 30 Nov 2026 reports redo (Material check, Suppliers & paper, Slitting,
Stock overview movers, redirects).

    . orchestration/local_env.sh        # sets ERP_ISOLATED_VERIFY=1 and ERP_DB_PREFIX=hariom_nverify_
    hariom-erp/venv-verify/bin/python hari-om-erp/scripts/e2e/flows_2026_11_30_reports_r4.py [--only variance,suppliers,slitting,movers,redirects,roles]

Parts:
- variance:  per material status against the DB month-end actuals; never "Within the limit" without a count
             (the 30 Nov Kraft 350 bug); no variance % until all are counted; kg and pcs totals apart; the
             slitter reason matches the DB count of reels with no slitting card; previous-period compare.
- suppliers: received kg / reels / first pass per supplier = DB sums over the GRN reels of the period; compare.
- slitting:  reels sent and cards pending = DB counts; wastage is None (not 0) when no card is written.
- movers:    Stock overview movers: not-moving items had nothing out in 30 days (DB), fast ones did, units kept.
- redirects: /reports/inventory and /analytics/inventory → /inventory#movers, /analytics/loss → /reports/loss,
             with the query kept.
- roles:     a role that may not read the supplier feed gets a named error and None figures, never 0; a role
             that may not open the month-end close still never sees "Within" without a count.

Credentials come from E2E_USER_PASSWORD (every nverify.* user); only once the guard is satisfied does it default
to the local test value in RUNBOOK.md. Prints one PASS / FAIL line per check and exits 1 when anything failed.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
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
MONTH_END = (START.replace(day=28) + dt.timedelta(days=4)).replace(day=1) - dt.timedelta(days=1)
PERIOD = {"start_date": START.isoformat(), "end_date": TODAY.isoformat(), "granularity": "day"}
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


def sql(name: str, query: str, args=()):
    if isolation_problems():
        raise RuntimeError("not the isolated stack: " + "; ".join(isolation_problems()))
    dbname = f"{DB_PREFIX}{name}"
    assert dbname.startswith(ISOLATED_PREFIX), dbname
    with psycopg2.connect(dbname=dbname, **PG) as conn, conn.cursor() as cur:
        conn.set_session(readonly=True)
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


def close(a, b, tol=0.6):
    return a is not None and b is not None and abs(float(a) - float(b)) <= tol


# ── Material check ─────────────────────────────────────────────────────────────────────────────────────────────
def flow_variance(owner: Api):
    r = owner.get("/api/analytics/reports/variance", PERIOD)
    check("variance", "Material check answers", r.status_code == 200, f"HTTP {r.status_code}")
    body = r.json()
    summary, materials = body.get("summary") or {}, body.get("materials")
    check("variance", "Per-material status is in the answer (server addition 1)", isinstance(materials, list) and "counted_items" in summary, f"keys {sorted(summary)[:8]}")
    if not isinstance(materials, list):
        return
    uncounted_within = [m["code"] for m in materials if not m.get("counted") and m.get("status") in ("WITHIN", "OVER", "UNDER")]
    check("variance", "Never Within / Over / Under without a count", not uncounted_within, f"{uncounted_within}")
    items_bad = [i.get("item_code") for i in body.get("items") or [] if i.get("counted") is False and i.get("status") == "WITHIN"]
    check("variance", "Old item rows agree (no 'Within' without a count)", not items_bad, f"{items_bad}")
    kraft = next((m for m in materials if m["code"] == "NVA-P350"), None)
    if kraft is not None:
        check("variance", "Kraft 350 (issued, not counted) reads Count needed with a grey provisional gap",
              kraft["counted"] or (kraft["status"] == "COUNT_NEEDED" and close(kraft["provisional_gap"], kraft["issued"] - kraft["recipe"])),
              f"{kraft['status']} gap {kraft.get('provisional_gap')} issued {kraft['issued']} recipe {kraft['recipe']}")

    # Counted = a month-end actual entered (DB) or an approved month-end count.
    db_counted = {row[0].strip().upper() for row in sql("productiondb",
        "SELECT item_code FROM monthly_material_actuals WHERE plant_id::text = %s AND month_start = %s GROUP BY item_code HAVING SUM(actual_consumed_weight_kg) <> 0",
        (PA, START))}
    listed = {m["code"] for m in materials if not m.get("matched_to")}
    approved = owner.get("/api/production/month-end/overview", {"month": START.strftime("%Y-%m")}).json().get("actual_known")
    if not approved:
        api_counted = {m["code"] for m in materials if m.get("counted") and not m.get("matched_to")}
        check("variance", "Counted materials = the month-end actuals entered in the DB", api_counted == (db_counted & listed), f"API {sorted(api_counted)} DB {sorted(db_counted & listed)}")
    check("variance", "counted_items of total_items add up", summary.get("counted_items") == sum(1 for m in materials if m.get("counted") and not m.get("matched_to"))
          and summary.get("total_items") == len(listed), f"{summary.get('counted_items')} of {summary.get('total_items')}")
    active = [m for m in materials if not m.get("matched_to") and (m["recipe"] > 0 or m["issued"] > 0 or m.get("counted"))]
    all_counted = bool(active) and all(m.get("counted") for m in active)
    check("variance", "No variance % until every material in use is counted", all_counted or summary.get("variance_percent") is None, f"{summary.get('variance_percent')}")

    totals = {g["unit"]: g for g in summary.get("totals_by_unit") or []}
    for unit, group in totals.items():
        recipe = sum(m["recipe"] for m in materials if m["unit"] == unit and not m.get("matched_to"))
        check("variance", f"Recipe total in {unit} is that unit only", close(group["recipe"], recipe, 0.05), f"{group['recipe']} vs {recipe}")
    if "kg" in totals:
        check("variance", "theoretical_kg is kg only (no pcs added)", close(summary.get("theoretical_kg"), totals["kg"]["recipe"], 0.05), f"{summary.get('theoretical_kg')} vs {totals['kg']['recipe']}")

    pending = sql("inventorydb", "SELECT COUNT(*), COALESCE(SUM(ri.issued_weight_kg), 0) FROM reel_issues ri JOIN paper_reels r ON r.id = ri.reel_id "
                  "JOIN item_master i ON i.id = r.paper_id WHERE ri.plant_id::text = %s AND ri.issue_mode = 'FLOOR' AND ri.issue_section = 'SLITTING_SECTION' "
                  "AND ri.slitting_card IS NULL AND ri.issue_date BETWEEN %s AND %s AND upper(i.item_code) = 'NVA-P350'", (PA, START, MONTH_END))[0]
    if kraft is not None and pending[0] and kraft["recipe"] <= 0:
        text = " ".join(reason["text"] for reason in kraft.get("reasons") or [])
        check("variance", "Slitter reason names the DB count of reels with no card", f"{int(pending[0])} reel" in text, f"DB {pending[0]} reels · {text[:160]}")
    compare = body.get("compare") or {}
    check("variance", "Compare with the period before is there", compare.get("mode") == "previous" and compare.get("period") is not None, f"{compare.get('period')}")


# ── Suppliers & paper ─────────────────────────────────────────────────────────────────────────────────────────
def flow_suppliers(owner: Api):
    r = owner.get("/api/analytics/reports/suppliers", {"start_date": START.isoformat(), "end_date": TODAY.isoformat()})
    check("suppliers", "Suppliers & paper answers", r.status_code == 200, f"HTTP {r.status_code} {r.text[:120] if r.status_code != 200 else ''}")
    if r.status_code != 200:
        return
    body = r.json()
    s = body.get("summary") or {}
    rows = sql("inventorydb", """
        SELECT COALESCE(pr.supplier_id, r.supplier_id)::text, COUNT(*), COALESCE(SUM(r.inward_weight_kg), 0)
        FROM paper_reels r JOIN purchase_receipt_lines l ON l.id = r.purchase_receipt_line_id JOIN purchase_receipts pr ON pr.id = l.receipt_id
        WHERE r.plant_id::text = %s AND r.parent_reel_id IS NULL AND COALESCE(pr.status, '') <> 'VOID' AND pr.received_date BETWEEN %s AND %s
        GROUP BY 1""", (PA, START, TODAY))
    db_kg = sum(float(row[2]) for row in rows)
    db_reels = sum(int(row[1]) for row in rows)
    check("suppliers", "Paper received kg = DB sum over the period's GRN reels", close(s.get("received_kg"), db_kg, 0.5), f"API {s.get('received_kg')} DB {db_kg}")
    check("suppliers", "Reels received = DB count", s.get("received_reels") == db_reels, f"API {s.get('received_reels')} DB {db_reels}")
    by_id = {row["supplier_id"]: row for row in body.get("suppliers") or [] if row.get("supplier_id")}
    for supplier_id, reels, kg in rows:
        row = by_id.get(supplier_id)
        check("suppliers", f"Supplier {str(supplier_id)[:8]}: kg and reels = DB", row is not None and close(row["kg"], kg, 0.5) and row["reels"] == reels,
              f"API {row and (row['kg'], row['reels'])} DB {(float(kg), reels)}")
    lots = sql("inventorydb", """
        SELECT COUNT(*), COUNT(*) FILTER (WHERE fi.status = 'PASS')
        FROM paper_reels r JOIN purchase_receipt_lines l ON l.id = r.purchase_receipt_line_id JOIN purchase_receipts pr ON pr.id = l.receipt_id
        JOIN LATERAL (SELECT q.status FROM inventory_quality_inspections q WHERE q.entity_type = 'REEL' AND q.entity_id = r.id
                      AND COALESCE(q.source, 'INWARD') = 'INWARD' ORDER BY q.created_at ASC LIMIT 1) fi ON TRUE
        WHERE r.plant_id::text = %s AND r.parent_reel_id IS NULL AND COALESCE(pr.status, '') <> 'VOID' AND pr.received_date BETWEEN %s AND %s""", (PA, START, TODAY))[0]
    check("suppliers", "Lots inspected and first pass = DB (first inspection per reel)", s.get("lots_inspected") == lots[0] and s.get("first_pass_lots") == lots[1],
          f"API {s.get('lots_inspected')}/{s.get('first_pass_lots')} DB {lots[0]}/{lots[1]}")
    check("suppliers", "Reels behind the rows are listed", len(body.get("reels") or []) == min(db_reels, 3000), f"{len(body.get('reels') or [])} reels")
    compare = body.get("compare") or {}
    check("suppliers", "Compare with the period before", compare.get("mode") == "previous" and "received_kg" in (compare.get("summary") or {}), f"{compare.get('period')}")
    check("suppliers", "meta with calculated_at and parts", bool((body.get("meta") or {}).get("calculated_at")) and "summary" in (body.get("meta") or {}).get("parts", {}), "")


# ── Slitting ─────────────────────────────────────────────────────────────────────────────────────────────────
def flow_slitting(owner: Api):
    body = owner.get("/api/inventory/reel-issues/slitting-report", {"date_from": START.isoformat(), "date_to": TODAY.isoformat()}).json()
    s = body.get("summary") or {}
    sent, pending = sql("inventorydb", "SELECT COUNT(*), COUNT(*) FILTER (WHERE slitting_card IS NULL) FROM reel_issues WHERE plant_id::text = %s AND issue_mode = 'FLOOR' "
                        "AND issue_section = 'SLITTING_SECTION' AND issue_date BETWEEN %s AND %s", (PA, START, TODAY))[0]
    check("slitting", "Reels sent = DB count", s.get("reels_issued") == sent, f"API {s.get('reels_issued')} DB {sent}")
    check("slitting", "Cards pending = DB count", s.get("cards_pending") == pending, f"API {s.get('cards_pending')} DB {pending}")
    if not s.get("cards_written"):
        check("slitting", "No card written → wastage % is None (the page says Not recorded, never 0 kg)", s.get("wastage_pct") is None, f"{s.get('wastage_pct')}")


# ── Stock overview movers ─────────────────────────────────────────────────────────────────────────────────────
def flow_movers(owner: Api):
    r = owner.get("/api/inventory/stock/summary", {"sections": "movers"})
    movers = (r.json() if r.status_code == 200 else {}).get("movers")
    check("movers", "Stock summary has the movers section", isinstance(movers, dict), f"HTTP {r.status_code}")
    if not isinstance(movers, dict):
        return
    for row in movers.get("not_moving") or []:
        out = sql("inventorydb", """
            SELECT (SELECT COUNT(*) FROM reel_issues ri JOIN paper_reels p ON p.id = ri.reel_id WHERE p.paper_id::text = %s AND ri.issue_date > %s - 30 AND ri.issue_date <= %s)
                 + (SELECT COUNT(*) FROM stock_transaction t WHERE t.item_id::text = %s AND t.transaction_type::text IN ('ISSUE_PRODUCTION', 'DISPATCH')
                    AND COALESCE(t.effective_date, t.created_at::date) > %s - 30 AND COALESCE(t.effective_date, t.created_at::date) <= %s)""",
                  (row["item_id"], TODAY, TODAY, row["item_id"], TODAY, TODAY))[0][0]
        check("movers", f"Not moving: {row['name'][:30]} had nothing out in 30 days (DB)", out == 0, f"{out} movements")
    for row in movers.get("fast") or []:
        check("movers", f"Moving fast: {row['name'][:30]} went out and has cover ≤ 90 days", row["out_30d"] > 0 and (row["cover_days"] or 0) <= 90, f"{row['out_30d']} {row['unit']}, {row['cover_days']} days")
    fg = [row for group in ("fast", "slow", "not_moving") for row in movers.get(group) or [] if row.get("type") == "FINISHED_GOODS"]
    check("movers", "Finished goods are in their own unit (not kg)", all(row["unit"] != "kg" for row in fg), f"{[(row['name'][:20], row['unit']) for row in fg]}")


# ── Redirects ────────────────────────────────────────────────────────────────────────────────────────────────
def flow_redirects(owner: Api):
    for path, want in (("/reports/inventory?period=last-month", "/inventory"), ("/analytics/inventory", "/inventory"), ("/analytics/loss?period=last-month", "/reports/loss")):
        r = requests.get(WEB + path, allow_redirects=False, timeout=60)
        location = r.headers.get("location") or ""
        if r.status_code == 200:
            # next dev answers a server redirect() with 200 and the NEXT_REDIRECT marker (307 + Location in production).
            import html as html_lib
            import re
            found = re.search(r"NEXT_REDIRECT;(?:replace|push);([^;\"]+);30[78]", html_lib.unescape(r.text))
            location = found.group(1).replace("\\u0026", "&") if found else ""
        ok = r.status_code in (200, 301, 302, 303, 307, 308) and bool(location) and urlparse(location).path == want
        if "period=" in path:
            ok = ok and "period=last-month" in location
        if want == "/inventory":
            ok = ok and location.endswith("#movers")
        check("redirects", f"{path} → {want}{'#movers' if want == '/inventory' else ''}", ok, f"HTTP {r.status_code} → {location}")


# ── Roles: honest errors, never a false 0 ────────────────────────────────────────────────────────────────────
def flow_roles(owner: Api):
    sales = Api("nverify.sales.a@example.com")
    r = sales.get("/api/analytics/reports/suppliers", {"start_date": START.isoformat(), "end_date": TODAY.isoformat(), "compare": "none"})
    if r.status_code == 200:
        body = r.json()
        part = ((body.get("meta") or {}).get("parts") or {}).get("summary") or {}
        check("roles", "Sales may not read the supplier feed: named error, figures None", part.get("ok") is False and part.get("error") and (body.get("summary") or {}).get("received_kg") is None,
              f"{part} {(body.get('summary') or {}).get('received_kg')}")
    else:
        check("roles", "Sales may not read the supplier feed: refused", r.status_code in (401, 403), f"HTTP {r.status_code}")
    planner = Api("nverify.planner.a@example.com")
    body = planner.get("/api/analytics/reports/variance", PERIOD).json()
    bad = [m["code"] for m in body.get("materials") or [] if not m.get("counted") and m.get("status") == "WITHIN"]
    check("roles", "Planner (no month-end close): still never Within without a count", not bad, f"{bad}")
    month_end = ((body.get("meta") or {}).get("parts") or {}).get("month_end") or {}
    check("roles", "Planner: the month-end part is named when refused (or readable)", month_end.get("ok") is True or bool(month_end.get("error")), f"{month_end}")


FLOWS = {"variance": flow_variance, "suppliers": flow_suppliers, "slitting": flow_slitting, "movers": flow_movers, "redirects": flow_redirects, "roles": flow_roles}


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
