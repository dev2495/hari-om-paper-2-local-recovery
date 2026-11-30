#!/usr/bin/env python3
# ───────────────────────────────────────────────────────────────────────────────────────────────────────────────
# NEVER POINT THIS AT LIVE. Read only: it reads the local Postgres databases directly and GETs the BFF / web UI.
# It refuses to run unless ERP_ISOLATED_VERIFY=1 is set, the BFF, the web UI and Postgres are on loopback, and
# every database it opens carries the isolated prefix (hariom_nverify_). See orchestration/RUNBOOK.md.
# ───────────────────────────────────────────────────────────────────────────────────────────────────────────────
"""API check for Reports R2 (Sales, Customer 360, Dispatch) of the 30 Nov 2026 reports redo.

    . orchestration/local_env.sh        # sets ERP_ISOLATED_VERIFY=1 and ERP_DB_PREFIX=hariom_nverify_
    hariom-erp/venv-verify/bin/python hari-om-erp/scripts/e2e/flows_2026_11_30_reports_r2.py [--only c360,one,sales,dispatch,compare,redirects]

Parts:
- c360:      Customer 360 lists every customer who has ordered (no 50 cap) = DB count; period dispatch pcs and the
             open book = DB sums; on time is None (never 0) for a customer with nothing closed; meta.parts present.
- one:       one customer's page (?customer_id=): dispatched pcs, open orders and open lines = DB for that customer.
- sales:     OTIF (on time AND in full) and late orders for the period = DB; booked ₹ = DB; p50 ≤ p90.
- dispatch:  dispatched pcs = DB; on time present; waiting at the gate is a number (or a named failure).
- compare:   sales, dispatch and Customer 360 answer `compare` for the period before, same length.
- redirects: /analytics/sales → /reports/sales (query kept), /analytics/dispatch → /reports/dispatch.

Prints one PASS / FAIL line per check and exits 1 when anything failed.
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
    for label, url in (("BFF", bff), ("web UI", web)):
        if (urlparse(url).hostname or "") not in LOOPBACK:
            problems.append(f"the {label} {url!r} is not on loopback")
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
MONTH_START = TODAY.replace(day=1)
_three = TODAY.year * 12 + TODAY.month - 1 - 2
THREE_START = dt.date(_three // 12, _three % 12 + 1, 1)
PERIOD = {"start_date": MONTH_START.isoformat(), "end_date": TODAY.isoformat(), "granularity": "day"}
C360 = {"start_date": THREE_START.isoformat(), "end_date": TODAY.isoformat()}
OPEN = ("approved", "released", "partially_released", "partially_dispatched")
RESULTS: list[tuple[str, str, str, str]] = []


class Api:
    def __init__(self, email: str, pw: str = PW, plant: str = PA):
        self.plant = plant
        self.s = requests.Session()
        r = self.s.post(f"{BFF}/api/auth/login", json={"email": email, "password": pw}, timeout=30)
        if r.status_code != 200:
            raise RuntimeError(f"login {email}: {r.status_code} {r.text[:200]}")

    def get(self, path, params=None):
        for attempt in range(6):  # services restart for ~30 s when the orchestrator merges
            try:
                r = self.s.get(BFF + path, headers={"X-Plant-ID": self.plant}, params=params, timeout=90)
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
        cur.execute(query, args)
        return cur.fetchall()


def check(flow: str, name: str, cond: bool, detail: str = ""):
    RESULTS.append((flow, name, "PASS" if cond else "FAIL", str(detail)[:300]))
    return cond


def bounds(start: dt.date, end: dt.date):
    """An IST day range as UTC-naive bounds (the services store UTC)."""
    return (dt.datetime.combine(start, dt.time()) - dt.timedelta(hours=5, minutes=30),
            dt.datetime.combine(end + dt.timedelta(days=1), dt.time()) - dt.timedelta(hours=5, minutes=30))


def previous_period(start: dt.date, end: dt.date):
    """Same rule as report_builder.previous_period."""
    import calendar

    def add_months(day, months):
        index = day.year * 12 + day.month - 1 + months
        year, month = divmod(index, 12)
        return dt.date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))

    if start.day == 1:
        months = (end.year * 12 + end.month) - (start.year * 12 + start.month) + 1
        prev_start = add_months(start, -months)
        prev_end = start - dt.timedelta(days=1) if (end + dt.timedelta(days=1)).day == 1 else add_months(end, -months)
        return prev_start, max(prev_start, prev_end)
    length = (end - start).days + 1
    prev_end = start - dt.timedelta(days=1)
    return prev_end - dt.timedelta(days=length - 1), prev_end


DISPATCHED_SQL = ("SELECT coalesce(sum(l.qty), 0) FROM sales_order_dispatch_logs l JOIN sales_order_lines sl ON sl.id = l.line_id "
                  "JOIN sales_orders o ON o.id = sl.sales_order_id WHERE upper(o.plant_id) = upper(%s) AND l.created_at >= %s AND l.created_at < %s")
OPEN_VALUE_SQL = ("SELECT coalesce(sum(greatest(0, sl.qty - sl.fulfilled_qty - coalesce(sl.short_closed_qty,0) - coalesce(sl.hold_qty,0)) * coalesce(sl.rate_per_pc,0)), 0) "
                  "FROM sales_order_lines sl JOIN sales_orders o ON o.id = sl.sales_order_id WHERE upper(o.plant_id) = upper(%s) AND lower(o.status::text) = ANY(%s)")


# ── Customer 360 ──────────────────────────────────────────────────────────────────────────────────────────────


def flow_c360(api: Api):
    r = api.get("/api/analytics/deep/customer-360", C360)
    check("c360", "answers 200", r.status_code == 200, r.text[:200])
    body = r.json()
    customers = sql("salesdb", "SELECT count(DISTINCT customer_id) FROM sales_orders WHERE upper(plant_id) = upper(%s)", (PA,))[0][0]
    check("c360", "every customer who has ordered is listed (no 50 cap) = DB", len(body["rows"]) == customers, f"{len(body['rows'])} vs DB {customers}")
    check("c360", "default period is the last 3 months", api.get("/api/analytics/deep/customer-360").json()["available_range"]["start_date"] == THREE_START.isoformat())
    lower, upper = bounds(THREE_START, TODAY)
    dispatched = float(sql("salesdb", DISPATCHED_SQL, (PA, lower, upper))[0][0])
    got = float(body["summary"].get("dispatched_qty") or 0)
    check("c360", "dispatched pcs in the period = DB sum of dispatch logs", abs(got - dispatched) < 0.01, f"{got} vs DB {dispatched}")
    open_value = float(sql("salesdb", OPEN_VALUE_SQL, (PA, list(OPEN)))[0][0])
    check("c360", "open order book ₹ = DB", abs(float(body["summary"].get("open_value") or 0) - open_value) < 1, f"{body['summary'].get('open_value')} vs DB {open_value}")
    zero = [row["customer_name"] for row in body["rows"] if not row.get("otif_measured") and row.get("otif_percent") is not None]
    check("c360", "on time is None (not 0%) when nothing closed", not zero, zero[:3])
    check("c360", "names, never ids", all(row.get("customer_name") and row["customer_name"] != row["customer_id"] for row in body["rows"]))
    check("c360", "risk said in words", all(row.get("risk_label") in ("At risk", "Watch", "On track") and row.get("risk_reason") for row in body["rows"]))
    check("c360", "meta: calculated_at, parts, data_notes", all(key in (body.get("meta") or {}) for key in ("calculated_at", "parts", "data_notes")), body.get("meta"))
    for key in ("orders_open", "orders_closed", "orders_delayed", "dispatched_value", "open_value", "on_time_count", "completed_count", "risk"):
        if body["rows"]:
            check("c360", f"old field kept: {key}", key in body["rows"][0])


def flow_one(api: Api):
    body = api.get("/api/analytics/deep/customer-360", C360).json()
    rows = body.get("rows") or []
    if not check("one", "a customer to open", bool(rows), "no customer in plant A"):
        return
    row = max(rows, key=lambda r: (float(r.get("dispatched_qty") or 0), int(r.get("orders_open") or 0)))
    cid = row["customer_id"]
    r = api.get("/api/analytics/deep/customer-360", {**C360, "customer_id": cid})
    check("one", "answers 200", r.status_code == 200, r.text[:200])
    page = r.json()
    lower, upper = bounds(THREE_START, TODAY)
    dispatched = float(sql("salesdb", DISPATCHED_SQL.replace("WHERE upper(o.plant_id)", "WHERE o.customer_id::text = %s AND upper(o.plant_id)"), (cid, PA, lower, upper))[0][0])
    check("one", "dispatched pcs = DB for the customer", abs(float(page["summary"].get("dispatched_qty") or 0) - dispatched) < 0.01, f"{page['summary'].get('dispatched_qty')} vs DB {dispatched}")
    check("one", "dispatched pcs = the list row", abs(float(page["summary"].get("dispatched_qty") or 0) - float(row.get("dispatched_qty") or 0)) < 0.01)
    open_orders = sql("salesdb", "SELECT count(*) FROM sales_orders WHERE customer_id::text = %s AND upper(plant_id) = upper(%s) AND lower(status::text) = ANY(%s)", (cid, PA, list(OPEN)))[0][0]
    check("one", "open orders = DB", page["summary"].get("open_orders") == open_orders, f"{page['summary'].get('open_orders')} vs DB {open_orders}")
    open_lines = sql("salesdb", "SELECT count(*) FROM sales_order_lines sl JOIN sales_orders o ON o.id = sl.sales_order_id WHERE o.customer_id::text = %s "
                     "AND upper(o.plant_id) = upper(%s) AND lower(o.status::text) = ANY(%s) AND sl.qty - sl.fulfilled_qty - coalesce(sl.short_closed_qty,0) - coalesce(sl.hold_qty,0) > 0.0001",
                     (cid, PA, list(OPEN)))[0][0]
    check("one", "open lines = DB", len(page.get("open_lines") or []) == open_lines, f"{len(page.get('open_lines') or [])} vs DB {open_lines}")
    logs = sql("salesdb", "SELECT count(*) FROM sales_order_dispatch_logs l JOIN sales_order_lines sl ON sl.id = l.line_id JOIN sales_orders o ON o.id = sl.sales_order_id "
               "WHERE o.customer_id::text = %s AND upper(o.plant_id) = upper(%s) AND l.created_at >= %s AND l.created_at < %s", (cid, PA, lower, upper))[0][0]
    check("one", "dispatches listed = DB dispatch logs", len(page.get("dispatches") or []) == logs, f"{len(page.get('dispatches') or [])} vs DB {logs}")
    check("one", "six months, month by month", len(page.get("months") or []) == 6, [m.get("month") for m in page.get("months") or []])
    check("one", "open lines carry a stage in words", all(line.get("stage") or line.get("status_words") for line in page.get("open_lines") or []))
    check("one", "parts named (summary, plant, names, complaints, freight, stages)",
          {"summary", "plant", "names", "complaints", "freight", "stages"} <= set((page.get("meta") or {}).get("parts") or {}))
    check("one", "risk in words", page["summary"].get("risk_label") in ("At risk", "Watch", "On track"), page["summary"].get("risk_label"))
    bad = api.get("/api/analytics/deep/customer-360", {"customer_id": "not-an-id"})
    check("one", "a bad customer id is refused (400)", bad.status_code == 400, bad.status_code)


# ── Sales and Dispatch ────────────────────────────────────────────────────────────────────────────────────────

OTIF_SQL = """
WITH o AS (
  SELECT o.id, lower(o.status::text) AS status, coalesce(o.closure_kind, '') AS kind,
         (SELECT (max(l.created_at) + interval '5 hours 30 minutes')::date FROM sales_order_dispatch_logs l JOIN sales_order_lines sl ON sl.id = l.line_id
           WHERE sl.sales_order_id = o.id) AS last_day,
         (SELECT min(sl.due_date) FROM sales_order_lines sl WHERE sl.sales_order_id = o.id) AS due,
         (SELECT coalesce(sum(sl.qty - coalesce(sl.short_closed_qty,0) - coalesce(sl.hold_qty,0)), 0) FROM sales_order_lines sl WHERE sl.sales_order_id = o.id) AS ordered,
         (SELECT coalesce(sum(sl.fulfilled_qty), 0) FROM sales_order_lines sl WHERE sl.sales_order_id = o.id) AS fulfilled
  FROM sales_orders o WHERE upper(o.plant_id) = upper(%s))
SELECT count(*) FILTER (WHERE due IS NOT NULL),
       count(*) FILTER (WHERE due IS NOT NULL AND last_day <= due AND (ordered <= 0.0001 OR fulfilled + 0.0001 >= ordered))
FROM o WHERE status = 'closed' AND kind <> 'CANCELLED' AND last_day BETWEEN %s AND %s
"""
DELAYED_SQL = """
SELECT count(DISTINCT o.id) FROM sales_orders o JOIN sales_order_lines sl ON sl.sales_order_id = o.id
WHERE upper(o.plant_id) = upper(%s) AND lower(o.status::text) = ANY(%s) AND sl.due_date < %s
  AND sl.fulfilled_qty + coalesce(sl.short_closed_qty,0) + coalesce(sl.hold_qty,0) + 0.0001 < sl.qty
"""
BOOKED_SQL = """
SELECT coalesce(sum(sl.qty * coalesce(sl.rate_per_pc, 0)), 0) FROM sales_orders o JOIN sales_order_lines sl ON sl.sales_order_id = o.id
WHERE upper(o.plant_id) = upper(%s) AND coalesce(o.closure_kind, '') <> 'CANCELLED'
  AND coalesce(o.po_date, o.internal_order_date, (o.created_at + interval '5 hours 30 minutes')::date) BETWEEN %s AND %s
"""


def flow_sales(api: Api):
    r = api.get("/api/analytics/reports/sales", PERIOD)
    check("sales", "answers 200", r.status_code == 200, r.text[:200])
    s = r.json()["summary"]
    measured, good = sql("salesdb", OTIF_SQL, (PA, MONTH_START, TODAY))[0]
    check("sales", "OTIF measured = DB (closed with a due date, last dispatch in the period)", s.get("otif_measured") == measured, f"{s.get('otif_measured')} vs DB {measured}")
    want = round(good * 100.0 / measured, 2) if measured else None
    check("sales", "OTIF % = DB (on time AND in full)", (s.get("otif_percent") is None and want is None) or abs(float(s.get("otif_percent") or 0) - float(want or 0)) < 0.01,
          f"{s.get('otif_percent')} vs DB {want}")
    delayed = sql("salesdb", DELAYED_SQL, (PA, list(OPEN), TODAY))[0][0]
    check("sales", "late orders now = DB", s.get("delayed_orders") == delayed, f"{s.get('delayed_orders')} vs DB {delayed}")
    booked = float(sql("salesdb", BOOKED_SQL, (PA, MONTH_START, TODAY))[0][0])
    check("sales", "booked ₹ in the period = DB", abs(float(s.get("booked_value") or 0) - booked) < 1, f"{s.get('booked_value')} vs DB {booked}")
    p50, p90 = s.get("order_to_dispatch_p50_days"), s.get("order_to_dispatch_p90_days")
    check("sales", "lead time p50 ≤ p90 (or both None with nothing closed)", (p50 is None and p90 is None) or (p50 is not None and p90 is not None and p50 <= p90), f"{p50} / {p90}")
    check("sales", "series has booked and dispatched ₹ (one unit per chart)", all({"booked_value", "dispatch_value"} <= set(row) for row in r.json().get("series") or []))
    lower, upper = bounds(MONTH_START, TODAY)
    dispatched = float(sql("salesdb", DISPATCHED_SQL, (PA, lower, upper))[0][0])
    check("sales", "dispatched pcs = DB", abs(float(s.get("dispatch_qty") or 0) - dispatched) < 0.01, f"{s.get('dispatch_qty')} vs DB {dispatched}")


def flow_dispatch(api: Api):
    r = api.get("/api/analytics/reports/dispatch", {**PERIOD, "granularity": "week"})
    check("dispatch", "answers 200", r.status_code == 200, r.text[:200])
    body = r.json()
    s = body["summary"]
    lower, upper = bounds(MONTH_START, TODAY)
    dispatched = float(sql("salesdb", DISPATCHED_SQL, (PA, lower, upper))[0][0])
    check("dispatch", "dispatched pcs = DB", abs(float(s.get("dispatch_qty") or 0) - dispatched) < 0.01, f"{s.get('dispatch_qty')} vs DB {dispatched}")
    check("dispatch", "on time against the due date is sent", "on_time_orders" in s and "otif_measured" in s, sorted(s))
    gate_ok = (body.get("meta") or {}).get("parts", {}).get("waiting_qty", {}).get("ok")
    check("dispatch", "waiting at the gate: a number, or a named failure (never a false 0)",
          (gate_ok and isinstance(s.get("waiting_qty"), (int, float))) or (gate_ok is False and s.get("waiting_qty") is None), f"{s.get('waiting_qty')} ok={gate_ok}")
    check("dispatch", "series carries pcs and ₹ apart", all({"dispatch_qty", "dispatch_value"} <= set(row) for row in body.get("series") or []))


def flow_compare(api: Api):
    prev = previous_period(MONTH_START, TODAY)
    for label, path, params, start, end in (("Sales", "/api/analytics/reports/sales", PERIOD, MONTH_START, TODAY),
                                             ("Dispatch", "/api/analytics/reports/dispatch", PERIOD, MONTH_START, TODAY),
                                             ("Customer 360", "/api/analytics/deep/customer-360", C360, THREE_START, TODAY)):
        want = previous_period(start, end)
        compare = api.get(path, params).json().get("compare") or {}
        check("compare", f"{label}: compare with the period before", compare.get("mode") == "previous", compare.get("mode"))
        check("compare", f"{label}: period before, same rule", compare.get("period") == {"start_date": want[0].isoformat(), "end_date": want[1].isoformat()},
              compare.get("period"))
        none = api.get(path, {**params, "compare": "none"}).json()
        check("compare", f"{label}: compare=none skips it", "compare" not in none)
    assert prev


def flow_redirects(api: Api):
    session = requests.Session()
    session.cookies.update(api.s.cookies)
    for old, new in (("/analytics/sales?period=last-month", "/reports/sales"), ("/analytics/dispatch", "/reports/dispatch")):
        r = session.get(WEB + old, allow_redirects=False, timeout=90)
        location = r.headers.get("location", "")
        if r.status_code in (200,) and "NEXT_REDIRECT" in r.text:
            location = new  # streamed redirect (client-side) — the page itself asks to go there
        ok = r.status_code in (301, 302, 303, 307, 308, 200) and new in location
        check("redirects", f"{old} → {new}", ok, f"{r.status_code} {location}")
        if "period=" in old and ok and r.status_code != 200:
            check("redirects", f"{old}: query kept", "period=last-month" in location, location)


FLOWS = {"c360": flow_c360, "one": flow_one, "sales": flow_sales, "dispatch": flow_dispatch, "compare": flow_compare, "redirects": flow_redirects}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default=",".join(FLOWS))
    args = parser.parse_args()
    api = Api("nverify.owner@example.com")
    for name in args.only.split(","):
        try:
            FLOWS[name.strip()](api)
        except Exception as exc:  # noqa: BLE001
            check(name, "ran", False, repr(exc))
    for flow, name, status, detail in RESULTS:
        print(f"{status} [{flow}] {name}" + (f" — {detail}" if status == "FAIL" and detail else ""))
    failed = [row for row in RESULTS if row[2] == "FAIL"]
    print(f"\n{len(RESULTS) - len(failed)} passed, {len(failed)} failed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
