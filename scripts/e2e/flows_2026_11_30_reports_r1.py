#!/usr/bin/env python3
# ───────────────────────────────────────────────────────────────────────────────────────────────────────────────
# NEVER POINT THIS AT LIVE. Read-only: it signs in as the local test users and GETs the report answers through
# the BFF and the report pages from the web UI. It refuses to run unless ERP_ISOLATED_VERIFY=1 is set, the BFF
# and the web UI are on loopback and the database prefix is the isolated hariom_nverify_. See orchestration/RUNBOOK.md.
# ───────────────────────────────────────────────────────────────────────────────────────────────────────────────
"""API check for the reports redo, R1 Owner (30 Nov 2026): the Owner daily pack, Exceptions, the absorbed
addresses and the 2-page PDF / printable pack.

    . orchestration/local_env.sh
    hariom-erp/venv-verify/bin/python hari-om-erp/scripts/e2e/flows_2026_11_30_reports_r1.py [--only pack,today,roles,redirects,exceptions,exports]

- pack:       the owner pack (this month) answers the compare block for the month before; every headline key is a
              number / bool or has a reason in headline_reasons (honest null); the R1 keys are there; machine use is
              "not measured" with a reason while runs have no times (decision 10); the new period figures are
              compared, the right-now ones are not; needs_decision has at most 7 lines, each with who / where.
- today:      the Today strip's answer (today only) compares with yesterday.
- roles:      Owner and PlantManager can open the pack (decision 3), Sales cannot (403); the redirect table sends
              Owner / Admin / PlantManager to the pack and the managers to All reports.
- redirects:  every absorbed address answers (a role-aware page, or a server redirect: 307 in production, 200 with
              the NEXT_REDIRECT marker on the dev server) and keeps the query.
- exceptions: the one Exceptions answer has every list (late, stopped, held, short, review), counts that match
              the lists, and says its figures stand as of now.
- exports:    the PDF is two A4 pages, the printable pack is the screen's layout with no "None" in it.
Prints one PASS / FAIL line per check and exits 1 when anything failed.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import requests

# ── Isolation guard: the local verify stack only, never live ──────────────────────────────────────────────────
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
ISOLATED_PREFIX = "hariom_nverify_"
BFF = os.getenv("BFF", "http://127.0.0.1:24000")
WEB = os.getenv("WEB", os.getenv("PLAYWRIGHT_BASE_URL", "http://127.0.0.1:23000"))
DB_PREFIX = os.getenv("ERP_DB_PREFIX", ISOLATED_PREFIX)


def isolation_problems(env=os.environ, bff=BFF, db_prefix=DB_PREFIX) -> list[str]:
    problems = []
    if env.get("ERP_ISOLATED_VERIFY") != "1":
        problems.append("ERP_ISOLATED_VERIFY=1 is not set (source orchestration/local_env.sh)")
    if (urlparse(bff).hostname or "") not in LOOPBACK:
        problems.append(f"the BFF {bff!r} is not on loopback")
    if (urlparse(WEB).hostname or "") not in LOOPBACK:
        problems.append(f"the web UI {WEB!r} is not on loopback")
    if not db_prefix.startswith(ISOLATED_PREFIX):
        problems.append(f"the database prefix {db_prefix!r} is not the isolated {ISOLATED_PREFIX!r}")
    return problems


if __name__ == "__main__" and isolation_problems():
    sys.exit("Refusing to run (this script must never point at live): " + "; ".join(isolation_problems()))

# Test credentials: from the environment, else the local stack's test values (only reached once the guard passed).
PW = os.getenv("E2E_USER_PASSWORD", "Nverify_User1!")
PA = "00000000-0000-0000-0000-0000000000a1"
IST = ZoneInfo("Asia/Kolkata")
TODAY = dt.datetime.now(IST).date()
MAX_MS = 4000
RESULTS: list[tuple[str, str, str, str]] = []


def check(flow: str, name: str, cond: bool, detail: str = "") -> bool:
    RESULTS.append((flow, name, "PASS" if cond else "FAIL", str(detail)[:300]))
    return cond


class Api:
    def __init__(self, email: str, pw: str = PW, plant: str = PA):
        self.email, self.plant = email, plant
        self.s = requests.Session()
        r = self.s.post(f"{BFF}/api/auth/login", json={"email": email, "password": pw}, timeout=30)
        if r.status_code != 200:
            raise RuntimeError(f"login {email}: {r.status_code} {r.text[:200]}")

    def get(self, path, params=None):
        for attempt in range(6):  # services restart for ~30 s when the orchestrator merges
            try:
                began = time.perf_counter()
                r = self.s.get(BFF + path, headers={"X-Plant-ID": self.plant}, params=params, timeout=90)
                if r.status_code in (502, 503, 504) and attempt < 5:
                    raise requests.ConnectionError(str(r.status_code))
                return r, round((time.perf_counter() - began) * 1000)
            except requests.ConnectionError:
                time.sleep(6)
        raise RuntimeError(f"GET {path}: no answer")


# ── the same rule as src/report_builder.previous_period and components/reports/frame/period.ts ──────────────────
def _add_months(day: dt.date, months: int) -> dt.date:
    import calendar

    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    return dt.date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def previous_period(start: dt.date, end: dt.date) -> tuple[dt.date, dt.date]:
    if start.day == 1:
        months = (end.year * 12 + end.month) - (start.year * 12 + start.month) + 1
        prev_start = _add_months(start, -months)
        prev_end = start - dt.timedelta(days=1) if (end + dt.timedelta(days=1)).day == 1 else _add_months(end, -months)
        return prev_start, max(prev_start, prev_end)
    length = (end - start).days + 1
    prev_end = start - dt.timedelta(days=1)
    return prev_end - dt.timedelta(days=length - 1), prev_end


def period(start: dt.date, end: dt.date, **extra) -> dict:
    return {"start_date": start.isoformat(), "end_date": end.isoformat(), "granularity": "day", **extra}


PACK = "/api/analytics/reports/owner-pack"
NAV_MODEL = Path(__file__).resolve().parents[2] / "apps" / "web-ui" / "lib" / "nav-model.json"
OLD_HEADLINE = {"active_job_cards", "backlog_orders", "dispatch_qty", "dispatch_value", "inventory_value", "otif_percent", "blocked_jobs",
                "low_stock_items", "active_qc_holds", "adherence_percent", "machine_use_percent"}
R1_HEADLINE = {"packed_qty", "orders_created", "closed_orders", "order_to_dispatch_days", "open_value", "open_orders", "approval_queue",
               "delayed_orders", "sealed_dispatches", "ready_job_count", "qc_pass_percent", "qc_checked", "qc_failed", "floor_entries_to_review",
               "runs", "untimed_runs", "timed_runs", "machine_use_measured"}
R1_PERIOD = {"packed_qty", "orders_created", "closed_orders", "order_to_dispatch_days", "sealed_dispatches", "qc_pass_percent", "qc_checked",
             "qc_failed", "runs", "untimed_runs", "timed_runs"}
R1_NOW = {"open_value", "open_orders", "approval_queue", "delayed_orders", "ready_job_count", "floor_entries_to_review"}
PACK_ROLES = {"Owner", "Admin", "PlantManager"}  # decision 3


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not (isinstance(value, float) and value != value)


def flow_pack(api: Api):
    flow = "pack"
    start = TODAY.replace(day=1)
    r, ms = api.get(PACK, {"start_date": start.isoformat(), "end_date": TODAY.isoformat(), "granularity": "week"})
    if not check(flow, "owner pack answers 200", r.status_code == 200, f"{r.status_code} {r.text[:200]}"):
        return
    body = r.json()
    check(flow, f"owner pack answers in {ms} ms (≤ {MAX_MS})", ms <= MAX_MS, f"{ms} ms")
    headline, reasons = body.get("headline") or {}, body.get("headline_reasons")
    check(flow, "headline keeps every old key", OLD_HEADLINE <= set(headline), sorted(OLD_HEADLINE - set(headline)))
    check(flow, "headline has the R1 keys", R1_HEADLINE <= set(headline), sorted(R1_HEADLINE - set(headline)))
    check(flow, "headline_reasons is a {key: reason} map", isinstance(reasons, dict), type(reasons).__name__)
    reasons = reasons if isinstance(reasons, dict) else {}
    for key, value in headline.items():
        honest = _is_number(value) or isinstance(value, bool) or (value is None and bool(reasons.get(key)))
        check(flow, f"headline.{key}: a number, or empty with a reason (never a silent null)", honest, f"{value!r} / {reasons.get(key)!r}")
    measured = headline.get("machine_use_measured")
    runs, untimed = headline.get("runs"), headline.get("untimed_runs")
    if _is_number(runs) and _is_number(untimed):
        check(flow, "machine use is measured only when a run has times (decision 10)", measured is ((runs - untimed) > 0), f"runs {runs}, untimed {untimed}, measured {measured}")
        if measured is False:
            check(flow, "machine use not measured: the reason is given", bool(reasons.get("machine_use_percent")), reasons)
    compare = body.get("compare") or {}
    want = previous_period(start, TODAY)
    check(flow, f"compare is the period before ({want[0]} – {want[1]})", compare.get("period") == {"start_date": want[0].isoformat(), "end_date": want[1].isoformat()}, compare.get("period"))
    check(flow, "compare ok", compare.get("ok") is True, compare.get("error"))
    before = compare.get("summary") or {}
    check(flow, "the R1 period figures are compared", R1_PERIOD <= set(before), sorted(R1_PERIOD - set(before)))
    check(flow, "the R1 right-now figures are named, never compared", not (R1_NOW & set(before)) and R1_NOW <= set(compare.get("now_keys") or []),
          sorted(R1_NOW & set(before)))
    change = (compare.get("change") or {}).get("qc_pass_percent")
    if change:
        check(flow, "QC pass rate changes in points", change.get("kind") == "points", change)
    needs = body.get("needs_decision")
    if check(flow, "needs_decision is a list of at most 7", isinstance(needs, list) and len(needs) <= 7, type(needs).__name__ if not isinstance(needs, list) else len(needs)):
        for item in needs:
            ok = all(item.get(key) for key in ("kind", "title", "detail", "who", "href", "action")) and item.get("tone") in ("alert", "warn") and str(item.get("href")).startswith("/")
            check(flow, f"needs_decision.{item.get('kind')}: says what, who acts and where", ok, item)
        kinds = [item.get("kind") for item in needs]
        first = [kind for kind in kinds if kind in ("late_orders", "stopped_cards")]
        check(flow, "needs_decision: late orders and stopped cards come first", kinds[: len(first)] == first, kinds)
        late = headline.get("delayed_orders")
        if _is_number(late):
            check(flow, "needs_decision names the late orders when there are any", (late > 0) == ("late_orders" in kinds), f"late {late}, kinds {kinds}")
    stages = (body.get("production") or {}).get("series") or []
    check(flow, "output by stage keeps each stage apart (bamboos and pcs never added)", all("total" not in row for row in stages) and
          all({"winder_qty", "oven_qty", "process_qty", "packing_qty"} <= set(row) for row in stages), stages[:1])


def flow_today(api: Api):
    flow = "today"
    r, _ = api.get(PACK, {"start_date": TODAY.isoformat(), "end_date": TODAY.isoformat(), "granularity": "day"})
    if not check(flow, "today's pack answers 200", r.status_code == 200, r.status_code):
        return
    body = r.json()
    yesterday = (TODAY - dt.timedelta(days=1)).isoformat()
    check(flow, "today compares with yesterday", (body.get("compare") or {}).get("period") == {"start_date": yesterday, "end_date": yesterday}, (body.get("compare") or {}).get("period"))
    headline = body.get("headline") or {}
    for key in ("packed_qty", "dispatch_value", "dispatch_qty", "orders_created", "blocked_jobs", "delayed_orders"):
        value = headline.get(key)
        check(flow, f"Today strip: {key} is a number or has a reason", _is_number(value) or bool((body.get("headline_reasons") or {}).get(key)), value)


def _redirect_entry(table: list[dict], path: str) -> dict | None:
    return next((row for row in table if row.get("from") == path), None)


def _target(entry: dict, roles: set[str] | None, search: str = "") -> str:
    """The same rule as lib/nav-model.ts reportRedirectTarget."""
    may = not entry.get("roles") or roles is None or "Owner" in roles or "Admin" in roles or any(role in roles for role in entry["roles"])
    target = entry["to"] if may else (entry.get("else") or entry["to"])
    before_hash, _, hash_ = target.partition("#")
    path, _, own = before_hash.partition("?")
    from urllib.parse import parse_qsl, urlencode

    query = dict(parse_qsl(search.lstrip("?")))
    query.update(dict(parse_qsl(own)))
    text = urlencode(query)
    return f"{path}{'?' + text if text else ''}{'#' + hash_ if hash_ else ''}"


def flow_roles(api: Api):
    flow = "roles"
    start = TODAY.replace(day=1)
    q = {"start_date": start.isoformat(), "end_date": TODAY.isoformat(), "granularity": "week", "compare": "none"}
    for email, want in (("nverify.pm.a@example.com", 200), ("nverify.sales.a@example.com", 403)):
        try:
            r, _ = Api(email).get(PACK, q)
            check(flow, f"{email.split('@')[0]}: owner pack answers {want}", r.status_code == want, r.status_code)
        except RuntimeError as exc:
            check(flow, f"{email.split('@')[0]}: signs in", False, exc)
    table = json.loads(NAV_MODEL.read_text()).get("reportRedirects") or []
    for path in ("/analytics", "/analytics/dashboard", "/reports/plants", "/analytics/plants"):
        entry = _redirect_entry(table, path)
        if not check(flow, f"{path}: in the redirect table", entry is not None, path):
            continue
        check(flow, f"{path}: Owner, Admin and plant head go to the Owner pack (decision 3)", set(entry.get("roles") or []) == PACK_ROLES and
              all(_target(entry, {role}).startswith("/reports/owner") for role in PACK_ROLES), entry)
        for role in ("Planner", "Store", "Sales", "QC", "Dispatch"):
            check(flow, f"{path}: {role} goes to All reports", _target(entry, {role}).startswith("/workspace/reports"), _target(entry, {role}))
        if "plants" in path:
            check(flow, f"{path}: lands on the plants panel", _target(entry, {"Owner"}, "?period=last-month") == "/reports/owner?period=last-month#plants",
                  _target(entry, {"Owner"}, "?period=last-month"))


def _web_redirect(path: str) -> tuple[int, str | None]:
    """(status, target) of a server redirect: 307/308 + Location in production, 200 + NEXT_REDIRECT marker in dev."""
    import html as html_lib

    r = requests.get(WEB + path, allow_redirects=False, timeout=120)
    if r.status_code in (301, 302, 303, 307, 308):
        return r.status_code, r.headers.get("location")
    found = re.search(r"NEXT_REDIRECT;(?:replace|push);([^;\"]+);30[78]", html_lib.unescape(r.text))
    # The dev server writes the target inside a JSON string: "&" arrives as \u0026.
    return r.status_code, found.group(1).replace("\\u0026", "&") if found else None


def flow_redirects(api: Api):
    flow = "redirects"
    del api
    for path, want in (("/analytics/production", "/reports/production?period=last-month&tab=output"),
                       ("/analytics/operations", "/reports/production?period=last-month&tab=machines"),
                       ("/analytics/exceptions", "/reports/exceptions?period=last-month")):
        try:
            status, target = _web_redirect(f"{path}?period=last-month")
        except requests.RequestException as exc:
            check(flow, f"{path}: answers", False, exc)
            continue
        got = urlparse(target or "")
        ok = bool(target) and got.path == urlparse(want).path and dict(p.split("=") for p in got.query.split("&") if p) == dict(p.split("=") for p in urlparse(want).query.split("&") if p)
        check(flow, f"{path}: redirects to {want} ({status})", ok, f"{status} {target}")
    for path in ("/analytics", "/analytics/dashboard", "/reports/plants", "/analytics/plants", "/reports/owner", "/reports/exceptions"):
        try:
            r = requests.get(WEB + path, allow_redirects=False, timeout=120)
            check(flow, f"{path}: the page answers (role-aware, in the browser)", r.status_code in (200, 307, 308), r.status_code)
        except requests.RequestException as exc:
            check(flow, f"{path}: answers", False, exc)


def flow_exceptions(api: Api):
    flow = "exceptions"
    start = TODAY.replace(day=1)
    r, _ = api.get("/api/analytics/reports/exceptions", {"start_date": start.isoformat(), "end_date": TODAY.isoformat(), "granularity": "day"})
    if not check(flow, "exceptions answers 200", r.status_code == 200, r.status_code):
        return
    body = r.json()
    summary = body.get("summary") or {}
    pairs = {"delayed_orders": "delayed_orders", "blocked_jobs": "blocked_jobs", "active_qc_holds": "active_holds", "low_stock_items": "low_stock",
             "floor_entries_to_review": "unscheduled_entries"}
    for count_key, list_key in pairs.items():
        rows = body.get(list_key)
        if not check(flow, f"{list_key}: a list (drillable rows)", isinstance(rows, list), type(rows).__name__):
            continue
        count = summary.get(count_key)
        if _is_number(count) and list_key != "unscheduled_entries":
            check(flow, f"{count_key}: the count matches its list", int(count) == len(rows), f"{count} vs {len(rows)}")
    rows = body.get("delayed_orders") or []
    check(flow, "late orders: each opens its order", all(row.get("order_id") for row in rows), rows[:1])
    rows = body.get("blocked_jobs") or []
    check(flow, "stopped cards: each opens its card", all(row.get("job_card_id") for row in rows), rows[:1])
    compare = body.get("compare") or {}
    check(flow, "exceptions stand as of now (no period before)", compare.get("period") is None, compare.get("period"))


def flow_exports(api: Api):
    flow = "exports"
    start = TODAY.replace(day=1)
    q = {"start_date": start.isoformat(), "end_date": TODAY.isoformat(), "granularity": "week"}
    r, _ = api.get(PACK + "/pdf", q)
    if check(flow, "PDF answers 200 as a PDF", r.status_code == 200 and r.content[:4] == b"%PDF", f"{r.status_code} {r.headers.get('content-type')}"):
        check(flow, "PDF is two A4 pages (decision 11)", b"/Count 2" in r.content and b"/MediaBox [ 0 0 595.2756 841.8898 ]" in r.content, len(r.content))
    r, _ = api.get(PACK + "/html", q)
    if check(flow, "printable pack answers 200", r.status_code == 200, r.status_code):
        text = r.text
        for words in ("Owner daily pack", "Orders &amp; money", "Floor", "Quality &amp; stock", "Needs your decision", "Where the order book is",
                      "The floor", "Material check", 'class="page2"'):
            check(flow, f"printable pack has {words!r}", words in text, "")
        check(flow, "printable pack: no None / nan printed", "None" not in text and ">nan" not in text.lower(), re.findall(r".{30}None.{30}", text)[:2])
        check(flow, "printable pack: compares with the period before", "compared with" in text, "")
        try:
            r, _ = Api("nverify.pm.a@example.com").get(PACK + "/html", q)
            check(flow, "plant head can open the printable pack", r.status_code == 200, r.status_code)
        except RuntimeError as exc:
            check(flow, "plant head signs in", False, exc)


FLOWS = {"pack": flow_pack, "today": flow_today, "roles": flow_roles, "redirects": flow_redirects, "exceptions": flow_exceptions, "exports": flow_exports}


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
