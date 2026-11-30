#!/usr/bin/env python3
# ───────────────────────────────────────────────────────────────────────────────────────────────────────────────
# NEVER POINT THIS AT LIVE. It signs in as the local test users and saves (then restores) their sidebar
# shortcuts through the BFF. It refuses to run unless ERP_ISOLATED_VERIFY=1 is set, the BFF is on loopback and
# the database prefix is the isolated hariom_nverify_. See orchestration/RUNBOOK.md.
# ───────────────────────────────────────────────────────────────────────────────────────────────────────────────
"""End-to-end check for the 30 Nov 2026 sidebar (Stream D: 8 workspaces, My shortcuts, Ctrl K record search).

    . orchestration/local_env.sh
    hari-om-erp/hariom-erp/venv-verify/bin/python hari-om-erp/scripts/e2e/flows_2026_11_30_D.py [--only model,roles,prefs,search] [--out DIR]

Flows
  model   (no stack needed) For every role: every route the old sidebar (946c740, nav_legacy_2026_11_29.json)
          showed is still reachable in the new workspaces (apps/web-ui/lib/nav-model.json), nothing beyond the
          agreed new pages is added, and the role → workspaces / pages counts match the plan's table.
          With --out, writes nav_routes_<role>.json (route → "Workspace › Page › Tab") for a Playwright check.
  roles   The same check for every local test login, with its real roles from /api/auth/me.
  prefs   My shortcuts: GET / PUT /api/auth/me/preferences round trip, bad addresses refused, per login, restored.
  search  /api/search/records finds SO/26/11/02, job card 26/11/01, AIT 00001, GRN P/26/001, vendor Seema and
          customer Sunrise, and never returns a hit the caller's roles cannot open (Watchman: refused).

Prints one PASS / FAIL line per check and exits 1 when anything failed.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from pathlib import Path
from urllib.parse import urlparse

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
ADMIN_EMAIL = os.getenv("E2E_ADMIN_EMAIL", "admin@hariom.com")
ADMIN_PW = os.getenv("E2E_ADMIN_PASSWORD", "admin123")
PW = os.getenv("E2E_USER_PASSWORD", "Nverify_User1!")
PA = "00000000-0000-0000-0000-0000000000a1"

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
MODEL = json.loads((REPO / "apps/web-ui/lib/nav-model.json").read_text())
LEGACY = json.loads((HERE / "nav_legacy_2026_11_29.json").read_text())["entries"]

RESULTS: list[tuple[str, str, str, str]] = []

# The plan's table (section 11): role → (workspaces, pages). Watchman: the gate only, as today.
PLAN_COUNTS = {"Owner": (8, 40), "PlantManager": (8, 31), "Planner": (6, 17), "Store": (7, 20), "QC": (5, 15),
               "Dispatch": (7, 15), "Sales": (7, 12), "Accounts": (5, 10), "Operator": (3, 8)}
ALL_ROLES = ["Owner", "Admin", "PlantManager", "Planner", "Store", "GRN", "RMIssue", "QC", "InwardQC", "InProcessQC",
             "Sales", "Dispatch", "Transport", "Accounts", "Operator", "Watchman"]
# Pages agreed in the plan that the old sidebar did not have.
AGREED_NEW_PATHS = {"/my-visitors", "/system/job-card-layout", "/inventory/balances",  # balances tab added 30 Nov (it was reachable from the Stock page before)
                    # 30 Nov reports redo (R0): Material check (/reports/variance) joins All reports for the roles its page already
                    # admits (Plant head, Planner, QC), and the Owner pack absorbs Intelligence for the plant head (decision 3).
                    "/reports/variance", "/reports/owner"}
# 30 Nov reports redo (R0): old report addresses that now redirect to the page answering the same question
# (lib/nav-model.json reportRedirects). An old route is still reachable when its redirect target is.
REDIRECTS = {row["from"]: row for row in MODEL.get("reportRedirects") or []}


def redirect_target(href: str, roles: set[str]) -> str | None:
    row = REDIRECTS.get(path_of(href))
    if not row:
        return None
    may = not row.get("roles") or bool(roles & {"Owner", "Admin"}) or bool(roles & set(row["roles"]))
    return path_of((row["to"] if may else row.get("else") or row["to"]).split("#")[0])
# Old links that pointed at a page the role is refused on, now left out (the page itself refuses them).
KNOWN_DEAD_LINKS = {("Dispatch", "/masters/order-close-reasons"): "masters layout lets only Owner, Admin, Sales, Plant Manager and Planner open order close reasons"}

LOCAL_USERS = [ADMIN_EMAIL, "nverify.owner@example.com"] + [f"nverify.{name}@example.com" for name in (
    "pm.a", "store.a", "qc.a", "ipqc.a", "dispatch.a", "planner.a", "watchman.a", "grn.a", "operator.a", "supervisor.a", "sales.a", "approver.a")]


def check(flow: str, name: str, cond: bool, detail: str = "") -> bool:
    RESULTS.append((flow, name, "PASS" if cond else "FAIL", str(detail)[:400]))
    return cond


# ───────────────────────────────────────────────────────────── the model (same rules as lib/nav-model.ts)
def path_of(href: str) -> str:
    return href.split("?")[0]


def gate_only(roles: set[str]) -> bool:
    return "Watchman" in roles and roles <= {"Watchman"}


def can_see_link(item: dict, roles: set[str]) -> bool:
    if gate_only(roles):
        return item["href"] == "/gate"
    if item.get("ownerOnly"):
        return "Owner" in roles
    wanted = item.get("roles") or []
    return not wanted or bool(roles & {"Owner", "Admin"}) or bool(roles & set(wanted))


def can_see_tab(tab: dict, roles: set[str]) -> bool:
    if tab.get("ownerOnly"):
        return "Owner" in roles
    wanted = tab.get("roles") or []
    return not wanted or bool(roles & {"Owner", "Admin"}) or bool(roles & set(wanted))


def old_routes(roles: set[str]) -> set[str]:
    """What the old sidebar showed: each entry (or its tabs) and the tabs under it. The QC desk's tab list was
    never shown (sidebar-nav skipped the Quality group's sub-links)."""
    out = set()
    for entry in LEGACY:
        if not can_see_link(entry, roles):
            continue
        tabs = [] if entry["group"] == "Quality" else [tab for tab in entry["tabs"] if can_see_tab(tab, roles)]
        out.update(tab["href"] for tab in tabs)
        if not tabs:
            out.add(entry["href"])
    return out


def visible_reports(roles: set[str]) -> list[dict]:
    return [] if gate_only(roles) else [report for report in MODEL["reports"] if can_see_link(report, roles)]


def new_model(roles: set[str]) -> list[dict]:
    """Visible workspaces with their visible pages and tabs."""
    reports = visible_reports(roles)
    out = []
    for workspace in MODEL["workspaces"]:
        pages = []
        for page in workspace["pages"]:
            if not (bool(reports) if page.get("reports") else can_see_link(page, roles)):
                continue
            pages.append({**page, "tabs": [tab for tab in page.get("tabs") or [] if can_see_tab(tab, roles)]})
        if pages:
            out.append({**workspace, "pages": pages})
    return out


def new_routes(roles: set[str]) -> dict[str, str]:
    """Route → where it sits in the new sidebar."""
    out: dict[str, str] = {}
    workspaces = new_model(roles)
    for workspace in workspaces:
        out.setdefault(f"/workspace/{workspace['key']}", f"{workspace['name']} (home)")
        for page in workspace["pages"]:
            if page["tabs"]:
                for tab in page["tabs"]:
                    out.setdefault(tab["href"], f"{workspace['name']} › {page['name']} › {tab['name']}")
            else:
                out.setdefault(page["href"], f"{workspace['name']} › {page['name']}")
    for report in visible_reports(roles):
        out.setdefault(report["href"], f"Reports › All reports › {report['name']}")
        for tab in report.get("tabs") or []:
            if can_see_tab(tab, roles):
                out.setdefault(tab["href"], f"Reports › All reports › {report['name']} › {tab['name']}")
    if not gate_only(roles):
        out.setdefault(MODEL["guide"]["href"], "Guide (bottom)")
    return out


def counts(roles: set[str]) -> tuple[int, int]:
    workspaces = new_model(roles)
    return len([w for w in workspaces if not w.get("bottom")]), sum(len(w["pages"]) for w in workspaces)


def compare(flow: str, label: str, roles: set[str]) -> dict[str, str]:
    old = old_routes(roles)
    new = new_routes(roles)
    new_paths = {path_of(href) for href in new}
    lost = sorted(href for href in old - set(new)
                  if not any(role in roles and (role, href) in KNOWN_DEAD_LINKS for role in roles)
                  and redirect_target(href, roles) not in new_paths)
    check(flow, f"{label}: every old sidebar route still reachable ({len(old)} old)", not lost, f"missing: {lost}")
    old_paths = {path_of(href) for href in old}
    extra = sorted(href for href in set(new) - old
                   if path_of(href) not in old_paths and path_of(href) not in AGREED_NEW_PATHS and not href.startswith("/workspace/"))
    check(flow, f"{label}: no page added beyond the agreed new ones", not extra, f"added: {extra}")
    return new


def flow_model(out_dir: str | None):
    flow = "model"
    for role in ALL_ROLES:
        roles = {role}
        routes = compare(flow, role, roles)
        if out_dir:
            Path(out_dir).mkdir(parents=True, exist_ok=True)
            (Path(out_dir) / f"nav_routes_{role}.json").write_text(json.dumps(routes, indent=1, ensure_ascii=False))
    rows = []
    for role, (want_ws, want_pages) in PLAN_COUNTS.items():
        got = counts({role})
        rows.append(f"{role} {got[0]}/{got[1]}")
        check(flow, f"{role}: {got[0]} workspaces / {got[1]} pages (plan {want_ws} / {want_pages})", got == (want_ws, want_pages), f"got {got}")
    watch = new_routes({"Watchman"})
    check(flow, "Watchman: gate only, as today", set(watch) == {"/gate", "/workspace/dispatch"} and old_routes({"Watchman"}) == {"/gate"}, f"{sorted(watch)}")
    check(flow, "every old entry is named on a new page (legacy names)", not ({e["name"] for e in LEGACY} - {n for w in MODEL["workspaces"] for p in w["pages"] for n in p.get("legacy") or []} - {r["legacy"] for r in MODEL["reports"]} - {r["name"] for r in MODEL.get("reportRedirects") or []} - {"Guide"}), "")
    print("Counts (workspaces/pages):", ", ".join(rows))


# ───────────────────────────────────────────────────────────── stack helpers
class Api:
    def __init__(self, email: str, pw: str = PW, plant: str = PA):
        self.email, self.plant = email, plant
        self.s = requests.Session()
        r = self.s.post(f"{BFF}/api/auth/login", json={"email": email, "password": pw}, timeout=30)
        if r.status_code != 200:
            raise RuntimeError(f"login {email}: {r.status_code} {r.text[:200]}")
        me = self.s.get(f"{BFF}/api/auth/me", timeout=30).json()
        self.roles = {str(role) for role in (me.get("roles") or []) if role} | ({str(me["role"])} if me.get("role") else set())

    def req(self, method, path, body=None, params=None):
        return self.s.request(method, BFF + path, headers={"X-Plant-ID": self.plant}, json=body, params=params, timeout=60)


SESSIONS: dict[str, Api] = {}


def login(email: str) -> Api | None:
    if email not in SESSIONS:
        try:
            SESSIONS[email] = Api(email, ADMIN_PW if email == ADMIN_EMAIL else PW)
        except Exception as exc:  # noqa: BLE001
            check("login", email, False, str(exc))
            return None
    return SESSIONS[email]


# Every page or tab address with the page it belongs to, longest first: the owner of a hit's address.
BASES = sorted(
    [(path_of(tab["href"]), page, tab) for w in MODEL["workspaces"] for page in w["pages"] for tab in [page, *(page.get("tabs") or [])] if not page.get("reports")]
    + [(path_of(report["href"]), report, report) for report in MODEL["reports"]],
    key=lambda row: -len(row[0]),
)


def may_open(href: str, roles: set[str]) -> bool:
    path = path_of(href)
    owners = [(page, tab) for base, page, tab in BASES if path == base or path.startswith(base + "/")]
    if not owners:
        return False
    best = len(next(base for base, *_ in BASES if path == base or path.startswith(base + "/")))
    return any(can_see_link(page, roles) and (tab is page or can_see_tab(tab, roles))
               for base, page, tab in BASES if (path == base or path.startswith(base + "/")) and len(base) == best)


def flow_roles():
    flow = "roles"
    for email in LOCAL_USERS:
        api = login(email)
        if not api:
            continue
        compare(flow, f"{email} {sorted(api.roles)}", api.roles)


def flow_prefs():
    flow = "prefs"
    store, sales = login("nverify.store.a@example.com"), login("nverify.sales.a@example.com")
    if not store or not sales:
        return
    r = store.req("GET", "/api/auth/me/preferences")
    if not check(flow, "GET /api/auth/me/preferences", r.status_code == 200 and "shortcuts" in r.json(), f"{r.status_code} {r.text[:200]}"):
        return
    original = r.json()["shortcuts"]
    mine = ["/purchase/inward", "/inventory", "/inventory/stock-control?tab=book", "/reports/inventory"]
    try:
        r = store.req("PUT", "/api/auth/me/preferences", {"shortcuts": mine + ["/inventory"]})
        check(flow, "PUT saves the list (repeats dropped)", r.status_code == 200 and r.json().get("shortcuts") == mine, f"{r.status_code} {r.text[:200]}")
        again = Api("nverify.store.a@example.com").req("GET", "/api/auth/me/preferences").json()
        check(flow, "a new sign-in (the phone) reads the same shortcuts", again.get("shortcuts") == mine, again)
        bad = store.req("PUT", "/api/auth/me/preferences", {"shortcuts": ["https://evil.example/x"]})
        check(flow, "an address outside the app is refused (422)", bad.status_code == 422, f"{bad.status_code} {bad.text[:160]}")
        check(flow, "the bad save changed nothing", store.req("GET", "/api/auth/me/preferences").json().get("shortcuts") == mine)
        other = sales.req("GET", "/api/auth/me/preferences").json().get("shortcuts")
        check(flow, "another login does not see them", other != mine, other)
        reset = store.req("PUT", "/api/auth/me/preferences", {"shortcuts": None}).json()
        check(flow, "null puts the role's defaults back", reset.get("shortcuts") is None, reset)
    finally:
        store.req("PUT", "/api/auth/me/preferences", {"shortcuts": original})
    watch = login("nverify.watchman.a@example.com")
    if watch:
        r = watch.req("GET", "/api/auth/me/preferences")
        check(flow, "Watchman (gate-only) may read its own preferences", r.status_code == 200, f"{r.status_code}")


QUERIES = ["SO/26/11/02", "26/11/01", "AIT 00001", "P/26/001", "Seema", "Sunrise"]


def hits(api: Api, q: str) -> tuple[int, list[dict], list]:
    r = api.req("GET", "/api/search/records", params={"q": q})
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    return r.status_code, body.get("items") or [], body.get("warnings") or []


def flow_search():
    flow = "search"
    owner = login("nverify.owner@example.com")
    if owner:
        want = {"SO/26/11/02": ("sales_order", "SO/26/11/02"), "26/11/01": ("job_card", "26/11/01"), "AIT 00001": ("reel", "AIT 00001"),
                "P/26/001": ("grn", "P/26/001"), "Seema": ("vendor", "Seema"), "Sunrise": ("customer", "Sunrise")}
        for q, (kind, label) in want.items():
            status, items, warnings = hits(owner, q)
            found = [hit for hit in items if hit["kind"] == kind and label.lower() in hit["label"].lower()]
            check(flow, f"Owner finds {kind} {q}", status == 200 and bool(found), f"{status} {[(h['kind'], h['label']) for h in items][:8]} warnings={warnings}")
        status, items, _ = hits(owner, "Seema")
        check(flow, "Owner's vendor hit opens the vendor master", any(h["kind"] == "vendor" and h["href"].startswith("/masters/vendors?edit=") for h in items), items[:3])
        status, items, _ = hits(owner, "x")
        check(flow, "one letter searches nothing", status == 200 and not items)
    expect = {
        "nverify.operator.a@example.com": {"SO/26/11/02": {"sales_order": False}, "26/11/01": {"job_card": True}, "AIT 00001": {"reel": False}, "P/26/001": {"grn": False}, "Seema": {"vendor": False}},
        "nverify.store.a@example.com": {"SO/26/11/02": {"sales_order": False}, "AIT 00001": {"reel": True}, "P/26/001": {"grn": True}, "Seema": {"vendor": True}, "Sunrise": {"customer": False}},
        "nverify.sales.a@example.com": {"SO/26/11/02": {"sales_order": True}, "AIT 00001": {"reel": False}, "Seema": {"vendor": False}, "Sunrise": {"customer": True}},
        "nverify.qc.a@example.com": {"26/11/01": {"job_card": True}, "P/26/001": {"grn": True}, "AIT 00001": {"reel": False}, "SO/26/11/02": {"sales_order": False}},
        "nverify.dispatch.a@example.com": {"AIT 00001": {"reel": True}, "P/26/001": {"grn": False}, "SO/26/11/02": {"sales_order": True}},
        "nverify.grn.a@example.com": {"P/26/001": {"grn": True}, "AIT 00001": {"reel": True}, "26/11/01": {"job_card": False}},
    }
    for email, wants in expect.items():
        api = login(email)
        if not api:
            continue
        for q, kinds in wants.items():
            status, items, warnings = hits(api, q)
            for kind, present in kinds.items():
                got = any(hit["kind"] == kind for hit in items)
                check(flow, f"{email.split('@')[0]} {q!r}: {kind} {'found' if present else 'not offered'}", status == 200 and got == present, f"{status} {[(h['kind'], h['label']) for h in items][:8]} warnings={warnings}")
    store = login("nverify.store.a@example.com")
    if store:
        _, items, _ = hits(store, "Seema")
        check(flow, "Store's vendor hit opens the vendor's purchase orders", any(h["kind"] == "vendor" and h["href"].startswith("/purchase?q=") for h in items), items[:3])
    # Nobody gets a hit whose page their roles cannot open.
    for email in LOCAL_USERS:
        api = login(email)
        if not api:
            continue
        if gate_only(api.roles):
            status, _, _ = hits(api, "AIT 00001")
            check(flow, f"{email}: gate-only login is refused the record search", status == 403, status)
            continue
        bad = []
        for q in QUERIES:
            status, items, _ = hits(api, q)
            bad += [(q, h["kind"], h["href"]) for h in items if not may_open(h["href"], api.roles)]
        check(flow, f"{email}: every hit opens a page the role may open", not bad, bad[:6])


FLOWS = {"model": flow_model, "roles": flow_roles, "prefs": flow_prefs, "search": flow_search}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--only", default=",".join(FLOWS), help="comma list of flows: " + ",".join(FLOWS))
    parser.add_argument("--out", default=None, help="folder for nav_routes_<role>.json (route → workspace)")
    args = parser.parse_args()
    for name in [part.strip() for part in args.only.split(",") if part.strip()]:
        try:
            FLOWS[name](args.out) if name == "model" else FLOWS[name]()
        except Exception as exc:  # noqa: BLE001
            RESULTS.append((name, "flow crashed", "FAIL", f"{type(exc).__name__}: {exc}"))
            if os.getenv("E2E_TRACE"):
                traceback.print_exc()
    width = max((len(f"{flow} · {name}") for flow, name, *_ in RESULTS), default=10)
    for flow, name, status, detail in RESULTS:
        print(f"{status}  {f'{flow} · {name}':<{width}}  {detail if status == 'FAIL' else ''}".rstrip())
    failed = sum(1 for row in RESULTS if row[2] == "FAIL")
    print(f"\n{len(RESULTS) - failed} passed, {failed} failed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
