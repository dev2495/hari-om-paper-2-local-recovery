#!/usr/bin/env python3
# ───────────────────────────────────────────────────────────────────────────────────────────────────────────────
# NEVER POINT THIS AT LIVE. It reads the local Postgres databases directly and, for the low-stock rule check,
# sets ONE material's reorder level for a moment (restored in a finally block). It refuses to run unless
# ERP_ISOLATED_VERIFY=1 is set, the BFF and Postgres are on loopback, and every database it opens carries the
# isolated prefix (hariom_nverify_). See orchestration/RUNBOOK.md.
# ───────────────────────────────────────────────────────────────────────────────────────────────────────────────
"""End-to-end API check for Stream E of the 30 Nov 2026 build (real numbers and the Stock overview).

    . orchestration/local_env.sh        # sets ERP_ISOLATED_VERIFY=1 and ERP_DB_PREFIX=hariom_nverify_
    hariom-erp/venv-verify/bin/python hari-om-erp/scripts/e2e/flows_2026_11_30_E.py [--only timing,kpi,all,fail,stock,low]

Parts:
- timing: every report endpoint through the BFF, ms and whether it returned data (FAIL over 3 s locally).
- kpi:    each fixed KPI against a count made straight from the local Postgres databases.
- all:    All plants adds up per plant (Owner), with a plant row each on Plants.
- fail:   a part the role may not read comes back as an error with its reason, never a 0.
- stock:  Stock overview summary totals = DB sums (helper flows_2026_11_30_E_stock.py).
- low:    low stock follows the reorder rule (sets one reorder level for a moment, then restores it).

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

PW = os.getenv("E2E_USER_PASSWORD", "Nverify_User1!")
PA = "00000000-0000-0000-0000-0000000000a1"
PB = "00000000-0000-0000-0000-0000000000b2"
IST = ZoneInfo("Asia/Kolkata")
TODAY = dt.datetime.now(IST).date()
START = TODAY.replace(day=1)
PERIOD = {"start_date": START.isoformat(), "end_date": TODAY.isoformat(), "granularity": "day"}
MAX_MS = 3000
RESULTS: list[tuple[str, str, str, str]] = []
TIMINGS: list[tuple[str, str, int, int, str]] = []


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

    def timed(self, path, params=None, plant=None):
        began = time.perf_counter()
        r = self.get(path, params, plant)
        return r, round((time.perf_counter() - began) * 1000)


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


def check(flow: str, name: str, cond: bool, detail: str = ""):
    RESULTS.append((flow, name, "PASS" if cond else "FAIL", str(detail)[:300]))
    return cond


def guarded(flow: str, name: str, fn):
    try:
        fn()
    except Exception as exc:  # noqa: BLE001
        RESULTS.append((flow, name, "FAIL", f"{type(exc).__name__}: {str(exc)[:280]}"))


# IST day window as UTC naive bounds (the services store UTC).
LOWER = dt.datetime.combine(START, dt.time()) - dt.timedelta(hours=5, minutes=30)
UPPER = dt.datetime.combine(TODAY + dt.timedelta(days=1), dt.time()) - dt.timedelta(hours=5, minutes=30)

REPORTS = [
    ("Owner pack", "/api/analytics/reports/owner-pack", PERIOD),
    ("Production", "/api/analytics/reports/production", PERIOD),
    ("Sales", "/api/analytics/reports/sales", PERIOD),
    ("Quality", "/api/analytics/reports/quality", PERIOD),
    ("Dispatch", "/api/analytics/reports/dispatch", PERIOD),
    ("Inventory health", "/api/analytics/reports/inventory-health", PERIOD),
    ("Plants", "/api/analytics/reports/plant-compare", PERIOD),
    ("Exceptions", "/api/analytics/reports/exceptions", PERIOD),
    ("Variance", "/api/analytics/reports/variance", PERIOD),
    ("Dashboard overview", "/api/analytics/dashboard/overview", None),
    ("Machine use heat map", "/api/analytics/deep/machine-utilization", {"start_date": START.isoformat(), "end_date": TODAY.isoformat()}),
    ("Operators", "/api/analytics/deep/operator-productivity", {"start_date": START.isoformat(), "end_date": TODAY.isoformat()}),
    ("Lead time", "/api/analytics/deep/leadtime-anatomy", {"start_date": START.isoformat(), "end_date": TODAY.isoformat()}),
    ("Rejections ladder", "/api/analytics/deep/scrap-cost-ladder", {"start_date": START.isoformat(), "end_date": TODAY.isoformat()}),
    ("Customer 360", "/api/analytics/deep/customer-360", {"start_date": START.isoformat(), "end_date": TODAY.isoformat()}),
    ("Item velocity", "/api/analytics/deep/item-velocity", None),
    ("Stock value", "/api/analytics/inventory/valuation", None),
    ("Loss by supplier", "/api/analytics/loss/supplier-loss", {"start_date": START.isoformat(), "end_date": TODAY.isoformat()}),
    ("Loss by GSM / BF", "/api/analytics/loss/gsm-bf-loss", {"start_date": START.isoformat(), "end_date": TODAY.isoformat()}),
    ("Winder machine use", "/api/analytics/production/winder", {"start_date": START.isoformat(), "end_date": TODAY.isoformat()}),
    ("Stock overview", "/api/inventory/stock/summary", None),
    ("Planning performance", "/api/production/reports/planning", {"date_from": START.isoformat(), "date_to": TODAY.isoformat()}),
    ("Employee performance", "/api/production/reports/employees", {"date_from": START.isoformat(), "date_to": TODAY.isoformat()}),
]


def has_data(body) -> bool:
    if isinstance(body, list):
        return bool(body)
    if not isinstance(body, dict):
        return False
    for key in ("summary", "headline", "rows", "machines", "stages", "tiles", "breakdown", "items"):
        value = body.get(key)
        if isinstance(value, dict) and any(v not in (None, 0, [], {}) for v in value.values()):
            return True
        if isinstance(value, list) and value:
            return True
    return False


# ── timing ──────────────────────────────────────────────────────────────────────────────────────────────────
def flow_timing_real(owner: Api):
    for plant in (PA, "ALL"):
        for label, path, params in REPORTS:
            if plant == "ALL" and "/api/production/reports/" in path:
                continue
            r, ms = owner.timed(path, params, plant)
            try:
                body = r.json()
            except ValueError:
                body = None
            TIMINGS.append((label, "All plants" if plant == "ALL" else "Plant A", r.status_code, ms, "yes" if r.status_code == 200 and has_data(body) else "no"))
            check("timing", f"{label} ({'ALL' if plant == 'ALL' else 'A'}) answers in < {MAX_MS} ms", r.status_code == 200 and ms <= MAX_MS, f"{r.status_code} {ms} ms")
    # A second call within two minutes is served from the cache.
    _, cold = owner.timed("/api/analytics/reports/owner-pack", PERIOD, PA)
    _, warm = owner.timed("/api/analytics/reports/owner-pack", PERIOD, PA)
    check("timing", "Owner pack again within 2 min is quicker (cache)", warm <= max(cold, 50), f"{cold} ms then {warm} ms")


# ── KPI against the databases ──────────────────────────────────────────────────────────────────────────────
def flow_kpi(owner: Api):
    prod = owner.get("/api/analytics/reports/production", PERIOD).json()
    sales = owner.get("/api/analytics/reports/sales", PERIOD).json()
    quality = owner.get("/api/analytics/reports/quality", PERIOD).json()
    inventory = owner.get("/api/analytics/reports/inventory-health", PERIOD).json()
    stock = owner.get("/api/inventory/stock/summary").json()

    open_cards = sql("productiondb", "SELECT count(*) FROM job_cards WHERE plant_id::text = %s AND upper(status) NOT IN ('COMPLETED','CANCELLED','CLOSED')", (PA,))[0][0]
    check("kpi", "Open job cards = DB count (no 500 cap)", prod["summary"]["active_job_cards"] == open_cards, f"{prod['summary']['active_job_cards']} vs DB {open_cards}")

    inspections = sql("productiondb", "SELECT count(*), count(*) FILTER (WHERE upper(status)='PASS'), count(*) FILTER (WHERE upper(status)='FAIL') FROM quality_inspections "
                      "WHERE plant_id::text = %s AND created_at >= %s AND created_at < %s", (PA, LOWER, UPPER))[0]
    s = quality["summary"]
    check("kpi", "Inspections checked / passed / failed = DB counts (no 100 cap)", (s["checked"], s["passed"], s["failed"]) == tuple(inspections), f"{(s['checked'], s['passed'], s['failed'])} vs DB {tuple(inspections)}")
    expected_rate = round(inspections[1] * 100.0 / (inspections[1] + inspections[2]), 2) if inspections[1] + inspections[2] else None
    check("kpi", "QC pass rate = passed ÷ (passed + failed)", s["pass_rate"] == expected_rate, f"{s['pass_rate']} vs {expected_rate}")

    backlog = sql("salesdb", "SELECT count(*) FROM sales_orders WHERE upper(plant_id) = upper(%s) AND lower(status::text) IN ('released','partially_released','partially_dispatched')", (PA,))[0][0]
    check("kpi", "Order backlog = DB count (no 100 cap)", sales["summary"]["backlog_orders"] == backlog, f"{sales['summary']['backlog_orders']} vs DB {backlog}")
    dispatched = sql("salesdb", "SELECT coalesce(sum(l.qty), 0) FROM sales_order_dispatch_logs l JOIN sales_order_lines sl ON sl.id = l.line_id JOIN sales_orders o ON o.id = sl.sales_order_id "
                     "WHERE upper(o.plant_id) = upper(%s) AND l.created_at >= %s AND l.created_at < %s", (PA, LOWER, UPPER))[0][0]
    check("kpi", "Dispatched pcs in the period = DB sum of dispatch logs", abs(float(sales["summary"]["dispatch_qty"] or 0) - float(dispatched)) < 0.01, f"{sales['summary']['dispatch_qty']} vs DB {dispatched}")
    closed = sql("salesdb", "SELECT count(*) FROM sales_orders o WHERE upper(o.plant_id) = upper(%s) AND lower(o.status::text) = 'closed' AND coalesce(o.closure_kind,'') <> 'CANCELLED' "
                 "AND coalesce((SELECT max(l.created_at) FROM sales_order_dispatch_logs l JOIN sales_order_lines sl ON sl.id = l.line_id WHERE sl.sales_order_id = o.id), o.closure_at) >= %s "
                 "AND coalesce((SELECT max(l.created_at) FROM sales_order_dispatch_logs l JOIN sales_order_lines sl ON sl.id = l.line_id WHERE sl.sales_order_id = o.id), o.closure_at) < %s",
                 (PA, LOWER, UPPER))[0][0]
    check("kpi", "Closed orders follow the period (last dispatch in it)", sales["summary"]["closed_orders"] == closed, f"{sales['summary']['closed_orders']} vs DB {closed}")
    last_year = owner.get("/api/analytics/reports/sales", {"start_date": "2025-01-01", "end_date": "2025-01-31"}).json()
    check("kpi", "OTIF / closed change with the period (a past month has none)", (last_year["summary"]["closed_orders"] or 0) == 0 and last_year["summary"]["otif_percent"] is None,
          f"Jan 2025 closed {last_year['summary']['closed_orders']}, OTIF {last_year['summary']['otif_percent']}")

    packed = sql("productiondb", "SELECT coalesce(sum(qty), 0) FROM fg_boxes WHERE plant_id::text = %s AND upper(status) NOT IN ('VOID','VOIDED','CANCELLED','UNPACKED','REMOVED','DELETED') "
                 "AND coalesce(business_date, (packed_at + interval '330 minutes')::date) BETWEEN %s AND %s", (PA, START, TODAY))[0][0]
    check("kpi", "Packed in period ≥ boxes packed (DB)", float(prod["summary"]["packed_qty"] or 0) >= float(packed), f"{prod['summary']['packed_qty']} vs boxes {packed}")
    runs = sql("productiondb", "SELECT count(*) FROM continuous_stage_entries e JOIN job_cards j ON j.id = e.job_card_id WHERE j.plant_id::text = %s AND e.status='SUBMITTED' "
               "AND e.kind='PRODUCTION' AND e.stage IN ('SLITTING','WINDER','OVEN','PROCESS','PACKING') AND e.business_date BETWEEN %s AND %s", (PA, START, TODAY))[0][0]
    check("kpi", "Floor runs ≥ batch entries in the DB (plus old card forms)", int(prod["summary"]["runs"] or 0) >= runs, f"{prod['summary']['runs']} vs DB batch {runs}")

    machines = prod.get("machine_utilization") or []
    bad = [m for m in machines if m["available_hours"] and m["utilization_percent"] is not None and abs(m["utilization_percent"] - round(m["run_hours"] * 100.0 / m["available_hours"], 1)) > 0.11]
    check("kpi", "Machine use = run hours ÷ available shift hours (every machine)", bool(machines) and not bad, f"{len(machines)} machines, {len(bad)} off")
    days = (TODAY - START).days + 1
    check("kpi", "Available shift hours = days in period × 24 h", all(m["available_hours"] == days * 24.0 for m in machines), f"{days} days")
    winder = owner.get("/api/analytics/production/winder", {"start_date": START.isoformat(), "end_date": TODAY.isoformat()}).json()
    same = all(row.get("available_hours") == row.get("winders", 0) * 24.0 for row in winder) if isinstance(winder, list) else False
    check("kpi", "Winder report uses the same machine-use definition", same, f"{len(winder) if isinstance(winder, list) else winder}")

    total = (stock.get("value") or {}).get("total_inr")
    check("kpi", "Stock value in the reports = the stock summary ₹ (not a kg + pcs sum)", inventory["summary"]["total_value"] == total, f"{inventory['summary']['total_value']} vs {total}")
    check("kpi", "Items with no cost listed, not counted as ₹0", inventory["summary"]["no_cost_count"] == ((stock.get("value") or {}).get("no_cost") or {}).get("count"),
          f"{inventory['summary']['no_cost_count']}")
    by_type = sum(float(row["value_inr"]) for row in inventory["summary"]["value_by_type"])
    check("kpi", "Value by type adds up to the stock value", abs(by_type - float(total or 0)) < 1, f"{by_type} vs {total}")
    check("kpi", "Low stock in reports = stock-alert rule count", inventory["summary"]["low_stock_count"] == (stock.get("low_stock") or {}).get("count"),
          f"{inventory['summary']['low_stock_count']} vs {(stock.get('low_stock') or {}).get('count')}")
    check("kpi", "Every KPI report carries ⓘ data (calculated_at, period, parts)", all(r.get("meta", {}).get("calculated_at") and r["meta"].get("parts") for r in (prod, sales, quality, inventory)), "")

    variance = owner.get("/api/analytics/reports/variance", PERIOD).json()
    close = sql("productiondb", "SELECT count(*) FROM monthly_material_close WHERE plant_id::text = %s AND month_start = %s", (PA, START))[0][0]
    check("kpi", "Variance reads the month-end close (theoretical kg present, actual blank until entered)",
          variance["summary"]["theoretical_kg"] is not None and (variance["summary"]["actual_entered"] or variance["summary"]["actual_kg"] is None), f"close rows {close}, {variance['summary']}")


# ── All plants ─────────────────────────────────────────────────────────────────────────────────────────────
def flow_all(owner: Api):
    a = owner.get("/api/analytics/reports/production", PERIOD, PA).json()["summary"]
    b = owner.get("/api/analytics/reports/production", PERIOD, PB).json()["summary"]
    every = owner.get("/api/analytics/reports/production", PERIOD, "ALL").json()["summary"]
    check("all", "All plants open cards = Plant A + Plant B", every["active_job_cards"] == (a["active_job_cards"] or 0) + (b["active_job_cards"] or 0),
          f"{every['active_job_cards']} = {a['active_job_cards']} + {b['active_job_cards']}")
    sa = owner.get("/api/analytics/reports/sales", PERIOD, PA).json()["summary"]
    sb = owner.get("/api/analytics/reports/sales", PERIOD, PB).json()["summary"]
    sall = owner.get("/api/analytics/reports/sales", PERIOD, "ALL").json()["summary"]
    check("all", "All plants dispatched pcs = sum of plants", abs(float(sall["dispatch_qty"] or 0) - float(sa["dispatch_qty"] or 0) - float(sb["dispatch_qty"] or 0)) < 0.01, f"{sall['dispatch_qty']}")
    plants = owner.get("/api/analytics/reports/plant-compare", PERIOD, "ALL").json()
    check("all", "Plants has one row per plant", {row["plant_id"] for row in plants.get("rows") or []} >= {PA, PB}, f"{len(plants.get('rows') or [])} rows")
    va = owner.get("/api/analytics/reports/inventory-health", PERIOD, PA).json()["summary"]["total_value"] or 0
    vb = owner.get("/api/analytics/reports/inventory-health", PERIOD, PB).json()["summary"]["total_value"] or 0
    vall = owner.get("/api/analytics/reports/inventory-health", PERIOD, "ALL").json()["summary"]["total_value"] or 0
    check("all", "All plants stock value = sum of plants", abs(vall - va - vb) < 1, f"{vall} = {va} + {vb}")
    pr = owner.get("/api/purchase/open-orders/reports/vendor-on-time", {"from": START.strftime("%Y-%m"), "to": TODAY.strftime("%Y-%m")}, "ALL")
    check("all", "Purchase reports on All plants answer with a reason (the page says 'Pick a plant at the top')", pr.status_code == 400 and "ALL" in pr.text, f"{pr.status_code} {pr.text[:120]}")


# ── a failed part is an error, never 0 ─────────────────────────────────────────────────────────────────────
def flow_fail():
    store = Api("nverify.store.a@example.com")
    body = store.get("/api/analytics/reports/production", PERIOD).json()
    status = (body.get("meta", {}).get("parts") or {}).get("schedule_adherence_percent") or {}
    check("fail", "Store: adherence is null with a reason (Planning performance is not theirs)", body["summary"]["schedule_adherence_percent"] is None and status.get("ok") is False and bool(status.get("error")),
          f"{body['summary']['schedule_adherence_percent']} / {status}")
    check("fail", "Store: the other production parts still load", body["summary"]["active_job_cards"] is not None, f"{body['summary']['active_job_cards']}")
    owner_pack = store.get("/api/analytics/reports/owner-pack", PERIOD)
    check("fail", "Store: owner pack refused with a reason (not an empty pack of zeros)", owner_pack.status_code == 403 and "capability" in owner_pack.text.lower(), f"{owner_pack.status_code}")


# ── stock overview against the DB ──────────────────────────────────────────────────────────────────────────
def flow_stock(owner: Api):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from flows_2026_11_30_E_stock import check_stock_summary

    def get(path, plant):
        return owner.get(path, None, plant)

    def ro_sql(name, query, params=()):
        return sql(name, query, params)

    for plant in (PA, PB):
        for name, ok, detail in check_stock_summary(get, ro_sql, plant):
            check("stock", f"{'A' if plant == PA else 'B'}: {name}", ok, detail)


# ── low stock by the reorder rule ──────────────────────────────────────────────────────────────────────────
def flow_low(owner: Api):
    before = owner.get("/api/inventory/stock/summary", {"sections": "low_stock"}).json()["low_stock"]
    low_ids = {row["item_id"] for row in before.get("rows") or []}
    check("low", "No reorder level → never low (rows all carry a level)", all(row.get("reorder_level") for row in before.get("rows") or []), f"{before.get('count')} low")
    candidates = sql("inventorydb", "SELECT id::text, name, reorder_level, safety_stock FROM item_master WHERE plant_id = %s AND coalesce(reorder_level, 0) = 0 "
                     "AND type::text IN ('ADHESIVE','PARCHMENT','RAW_PAPER') AND id NOT IN (SELECT item_id FROM stock_alert_policies WHERE status = 'ACTIVE' AND item_id IS NOT NULL) "
                     "ORDER BY name LIMIT 1", (PA,))
    if not candidates:
        check("low", "A material without reorder level to test with", False, "none found")
        return
    item_id, name, level, safety = candidates[0]
    check("low", f"{name} has no reorder level, so it is not low", item_id not in low_ids, "")
    try:
        sql("inventorydb", "UPDATE item_master SET reorder_level = %s WHERE id = %s::uuid", (10_000_000, item_id))
        after = owner.get("/api/inventory/stock/summary", {"sections": "low_stock"}).json()["low_stock"]
        row = next((r for r in after.get("rows") or [] if r["item_id"] == item_id), None)
        check("low", f"{name} below a reorder level of 1,00,00,000 → shown as low", row is not None and row.get("source") == "ITEM", f"{row}")
        # The analytics service keeps each part 2 min per sign-in and the stock part has no period, so the
        # owner's Exceptions call earlier in this run (timing flow) would answer from the cache: ask as the
        # plant head (Plant A), a sign-in this script has not used for analytics.
        report = Api("nverify.pm.a@example.com").get("/api/analytics/reports/exceptions", {**PERIOD, "end_date": TODAY.isoformat(), "start_date": (TODAY - dt.timedelta(days=1)).isoformat()}).json()
        check("low", "Exceptions low stock follows the same rule", any(r.get("item_id") == item_id for r in report.get("low_stock") or []), "")
    finally:
        sql("inventorydb", "UPDATE item_master SET reorder_level = %s WHERE id = %s::uuid", (level or 0, item_id))


FLOWS = {"timing": flow_timing_real, "kpi": flow_kpi, "all": flow_all, "fail": lambda owner: flow_fail(), "stock": flow_stock, "low": flow_low}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default=",".join(FLOWS))
    args = parser.parse_args()
    owner = Api("nverify.owner@example.com")
    for name in [part.strip() for part in args.only.split(",") if part.strip()]:
        guarded(name, "flow ran", lambda name=name: FLOWS[name](owner))
    if TIMINGS:
        print("\nReport endpoints (first call, ms):")
        print(f"  {'Report':28s} {'Scope':10s} {'HTTP':>4s} {'ms':>7s}  data")
        for label, scope, status, ms, data in TIMINGS:
            print(f"  {label:28s} {scope:10s} {status:>4d} {ms:>7d}  {data}")
    print()
    failed = 0
    for flow, name, verdict, detail in RESULTS:
        failed += verdict == "FAIL"
        print(f"{verdict} [{flow}] {name}{' — ' + detail if detail else ''}")
    print(f"\n{len(RESULTS) - failed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
