#!/usr/bin/env python3
# ───────────────────────────────────────────────────────────────────────────────────────────────────────────────
# NEVER POINT THIS AT LIVE. Read-only: it signs in as the local test users and GETs the report answers through
# the BFF. It refuses to run unless ERP_ISOLATED_VERIFY=1 is set, the BFF is on loopback and the database prefix
# is the isolated hariom_nverify_. See orchestration/RUNBOOK.md.
# ───────────────────────────────────────────────────────────────────────────────────────────────────────────────
"""API check for the reports redo, R0 (30 Nov 2026): previous-period compare (server addition 4).

    . orchestration/local_env.sh
    hariom-erp/venv-verify/bin/python hari-om-erp/scripts/e2e/flows_2026_11_30_reports_r0.py [--only compare,now,lengths]

- compare: every period report (owner pack, production, sales, quality, dispatch, plants, variance) answers a
           `compare` block for the period before (same length; a whole month → the whole month before), its
           figures are a subset of the summary's period figures, right-now figures are listed in now_keys, the
           change says points for percentages, compare=none leaves the answer as before, and every report
           answers in time (FAIL over 4 s locally with the compare on).
- now:     stock health and exceptions say their figures stand as of now (no period before is fetched).
- lengths: 7 days compares with the 7 days before; today with yesterday; a custom 16-day period with the 16
           days before.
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

import requests

# ── Isolation guard: the local verify stack only, never live ──────────────────────────────────────────────────
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
ISOLATED_PREFIX = "hariom_nverify_"
BFF = os.getenv("BFF", "http://127.0.0.1:24000")
DB_PREFIX = os.getenv("ERP_DB_PREFIX", ISOLATED_PREFIX)


def isolation_problems(env=os.environ, bff=BFF, db_prefix=DB_PREFIX) -> list[str]:
    problems = []
    if env.get("ERP_ISOLATED_VERIFY") != "1":
        problems.append("ERP_ISOLATED_VERIFY=1 is not set (source orchestration/local_env.sh)")
    if (urlparse(bff).hostname or "") not in LOOPBACK:
        problems.append(f"the BFF {bff!r} is not on loopback")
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

PERIOD_REPORTS = {
    "/api/analytics/reports/owner-pack": "owner_pack",
    "/api/analytics/reports/production": "production",
    "/api/analytics/reports/sales": "sales",
    "/api/analytics/reports/quality": "quality",
    "/api/analytics/reports/dispatch": "dispatch",
    "/api/analytics/reports/plant-compare": "plants",
    "/api/analytics/reports/variance": "variance",
}
NOW_REPORTS = ["/api/analytics/reports/inventory-health", "/api/analytics/reports/exceptions"]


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


def flow_compare(api: Api):
    flow = "compare"
    start = TODAY.replace(day=1)
    want = previous_period(start, TODAY)
    for path, kind in PERIOD_REPORTS.items():
        r, ms = api.get(path, period(start, TODAY))
        if not check(flow, f"{kind}: answers 200", r.status_code == 200, f"{r.status_code} {r.text[:200]}"):
            continue
        body = r.json()
        check(flow, f"{kind}: answers in {ms} ms (≤ {MAX_MS})", ms <= MAX_MS, f"{ms} ms")
        compare = body.get("compare") or {}
        check(flow, f"{kind}: compare is the period before ({want[0]} – {want[1]})",
              compare.get("period") == {"start_date": want[0].isoformat(), "end_date": want[1].isoformat()}, compare.get("period"))
        check(flow, f"{kind}: compare ok", compare.get("ok") is True, compare.get("error"))
        if kind == "plants":
            rows = compare.get("rows") or {}
            check(flow, "plants: one compare per plant row", set(rows) == {row.get("plant_id") for row in body.get("rows") or []}, sorted(rows))
            continue
        summary = body.get("headline") if kind == "owner_pack" else body.get("summary")
        summary = summary or {}
        before = compare.get("summary") or {}
        check(flow, f"{kind}: compared figures are the summary's period figures", set(before) <= set(summary) and bool(before), sorted(set(before) - set(summary)))
        check(flow, f"{kind}: right-now figures are named, not compared", not (set(compare.get("now_keys") or []) & set(before)), compare.get("now_keys"))
        for key, change in (compare.get("change") or {}).items():
            points = key.endswith("_percent") or key == "pass_rate"
            ok = change.get("kind") == ("points" if points else "relative") and change.get("previous") == before.get(key)
            check(flow, f"{kind}.{key}: change in {'points' if points else '%'} from the period before", ok, change)
        for key, value in before.items():
            if value is None:
                check(flow, f"{kind}.{key}: a missing figure before has no change line", key not in (compare.get("change") or {}), compare.get("change", {}).get(key))
        if kind == "owner_pack":
            check(flow, "owner pack: each section has its compare", set((compare.get("sections") or {})) == {"production", "sales", "quality", "dispatch", "variance"}
                  and all((body.get(name) or {}).get("compare") for name in ("production", "sales", "quality", "dispatch", "variance")), list((compare.get("sections") or {}).keys()))
            check(flow, "owner pack: existing fields kept", {"headline", "production", "sales", "quality", "dispatch", "inventory", "plant_compare", "exceptions", "reconciliation", "variance", "meta"} <= set(body), sorted(body))
        r, _ = api.get(path, period(start, TODAY, compare="none"))
        check(flow, f"{kind}: compare=none answers without it", r.status_code == 200 and "compare" not in r.json(), r.status_code)
    r, _ = api.get("/api/analytics/reports/sales", period(start, TODAY))
    if r.status_code == 200:
        summary = r.json().get("summary") or {}
        check(flow, "sales: dispatch ₹ is in the summary (dispatch_value)", "dispatch_value" in summary, sorted(summary))


def flow_now(api: Api):
    flow = "now"
    start = TODAY.replace(day=1)
    for path in NOW_REPORTS:
        r, _ = api.get(path, period(start, TODAY))
        if not check(flow, f"{path}: answers 200", r.status_code == 200, f"{r.status_code} {r.text[:200]}"):
            continue
        compare = r.json().get("compare") or {}
        check(flow, f"{path}: figures stand as of now (no period before)", compare.get("period") is None and compare.get("summary") == {} and bool(compare.get("now_keys")), compare)


def flow_lengths(api: Api):
    flow = "lengths"
    cases = {
        "7 days": (TODAY - dt.timedelta(days=6), TODAY),
        "today": (TODAY, TODAY),
        "custom 16 days": (TODAY - dt.timedelta(days=25), TODAY - dt.timedelta(days=10)),
    }
    for label, (start, end) in cases.items():
        want = previous_period(start, end)
        r, _ = api.get("/api/analytics/reports/dispatch", period(start, end))
        compare = (r.json() if r.status_code == 200 else {}).get("compare") or {}
        check(flow, f"{label}: compared with {want[0]} – {want[1]}",
              compare.get("period") == {"start_date": want[0].isoformat(), "end_date": want[1].isoformat()}, compare.get("period"))
        if start.day != 1:
            length = (end - start).days
            got = compare.get("period") or {}
            if got:
                check(flow, f"{label}: same length", (dt.date.fromisoformat(got["end_date"]) - dt.date.fromisoformat(got["start_date"])).days == length, got)


FLOWS = {"compare": flow_compare, "now": flow_now, "lengths": flow_lengths}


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
