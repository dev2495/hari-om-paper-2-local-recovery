#!/usr/bin/env python3
# ───────────────────────────────────────────────────────────────────────────────────────────────────────────────
# NEVER POINT THIS AT LIVE. It saves job card layout versions through the BFF. It refuses to run unless
# ERP_ISOLATED_VERIFY=1 is set, the BFF and Postgres are on loopback, and the database prefix is the isolated one
# (hariom_nverify_). See orchestration/RUNBOOK.md.
# ───────────────────────────────────────────────────────────────────────────────────────────────────────────────
"""Stream B (30 Nov 2026): job card layout setting and the printed card's facts, through the BFF.

    . orchestration/local_env.sh
    hari-om-erp/hariom-erp/venv-verify/bin/python hari-om-erp/scripts/e2e/flows_2026_11_30_B.py

Checks
- Layout API: Plant A's layout starts at v1 = "Client design (Nov 2026)"; a save makes the next version with who and
  when; the versions list is newest first and ends at v1; a stale save is refused (409); Plant B is untouched;
  "All plants" is read only (no save); PlantManager / Planner are refused (403). The script puts Plant A back to the
  layout it found (one more version), so the printed card looks the same afterwards.
- Print facts for job card 26/11/01 (seed): header facts (vendor = the parchment maker of the card's colour), paper
  weights all above 0 and summing to the front's paper total, moisture bands present or explicitly null, the live
  layout; the card is not found from Plant B; the gate-only Watchman is refused.

Prints one PASS / FAIL line per check and exits 1 when anything failed.
"""
from __future__ import annotations

import copy
import os
import sys
from urllib.parse import urlparse

import requests

# ── Isolation guard: the local verify stack only, never live ──────────────────────────────────────────────────
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
ISOLATED_PREFIX = "hariom_nverify_"
BFF = os.getenv("BFF", "http://127.0.0.1:24000")
DB_PREFIX = os.getenv("ERP_DB_PREFIX", ISOLATED_PREFIX)
PG_HOST = os.getenv("PGHOST_E2E", "127.0.0.1")


def isolation_problems(env=os.environ, bff=BFF, db_prefix=DB_PREFIX, pg_host=PG_HOST) -> list[str]:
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
PB = "00000000-0000-0000-0000-0000000000b2"
SEED_CARD_NO = "26/11/01"
SEED_CARD_ID = "60711c81-a21f-45b6-859f-ba5d0a09ee0b"
LAYOUT = "/api/production/job-card-layout"
RESULTS: list[tuple[str, str, str]] = []


class Api:
    def __init__(self, email: str, pw: str = PW, plant: str = PA):
        self.email, self.plant = email, plant
        self.s = requests.Session()
        r = self.s.post(f"{BFF}/api/auth/login", json={"email": email, "password": pw}, timeout=30)
        if r.status_code != 200:
            raise RuntimeError(f"login {email}: {r.status_code} {r.text[:200]}")

    def req(self, method, path, body=None, plant=None, params=None):
        return self.s.request(method, BFF + path, headers={"X-Plant-ID": plant or self.plant}, json=body, params=params, timeout=60)


def check(name: str, cond: bool, detail="") -> bool:
    RESULTS.append(("PASS" if cond else "FAIL", name, str(detail)[:400]))
    return cond


def guarded(name: str):
    def run(fn):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            RESULTS.append(("FAIL", name, f"{type(exc).__name__}: {str(exc)[:300]}"))
    return run


def layout_checks(owner: Api, owner_all: Api, pm: Api, planner: Api):
    r = owner.req("GET", LAYOUT)
    if not check("layout: Owner reads Plant A's layout", r.status_code == 200, r.text[:200]):
        return
    page = r.json()
    live = page["live"]
    presets = {row["key"]: row for row in page.get("presets", [])}
    check("layout: both presets are offered", {"CLIENT_NOV_2026", "PREVIOUS_OCT_2026"} <= set(presets), list(presets))
    client = presets.get("CLIENT_NOV_2026", {}).get("config", {})
    check("layout: client preset = marked card (vendor box, blank readings, empty combination, dispatch on back)",
          [b["field"] for b in client.get("header", [])][:6] == ["date", "customer", "denier", "vendor", "mandrel", "lot_no"]
          and client.get("reading_ranges") == "BLANK" and client.get("combination") == "EMPTY" and client.get("dispatch") == "BACK", client)

    versions = owner.req("GET", f"{LAYOUT}/versions").json()["versions"]
    oldest = versions[-1]
    check("layout: the first version is v1 = Client design (Nov 2026)",
          oldest["version"] == 1 and oldest.get("preset_key") == "CLIENT_NOV_2026" and oldest["config"]["combination"] == "EMPTY",
          {k: oldest.get(k) for k in ("version", "preset_key", "stored")})
    if not live["stored"]:
        check("layout: a plant that never saved prints v1 (the client preset)", live["version"] == 1 and live["config"] == client, live.get("version"))

    b_before = owner_all.req("GET", LAYOUT, plant=PB).json().get("live", {}).get("version")
    original = copy.deepcopy(live["config"])
    changed = dict(copy.deepcopy(original), reading_ranges="PRINT" if original["reading_ranges"] == "BLANK" else "BLANK")
    r = owner.req("POST", LAYOUT, {"config": changed, "base_version": live["version"], "note": "E2E Stream B check"})
    if check("layout: save makes the next version", r.status_code == 200 and r.json()["live"]["version"] == live["version"] + 1, r.text[:300]):
        saved = r.json()["live"]
        check("layout: the saved version keeps who and when", bool(saved.get("created_at")) and bool(saved.get("created_by_name") or saved.get("created_by")), saved)
        now = owner.req("GET", LAYOUT).json()["live"]
        check("layout: the saved version is live", now["version"] == saved["version"] and now["config"]["reading_ranges"] == changed["reading_ranges"], now.get("version"))
        listed = owner.req("GET", f"{LAYOUT}/versions").json()
        numbers = [row["version"] for row in listed["versions"]]
        check("layout: versions list is newest first and ends at v1", numbers[0] == saved["version"] and numbers[-1] == 1 and numbers == sorted(numbers, reverse=True), numbers)
        stale = owner.req("POST", LAYOUT, {"config": original, "base_version": live["version"]})
        check("layout: a save from an old version is refused (409)", stale.status_code == 409, stale.status_code)
        b_after = owner_all.req("GET", LAYOUT, plant=PB).json().get("live", {}).get("version")
        check("layout: Plant B is not changed by Plant A's save (plant isolation)", b_before == b_after, (b_before, b_after))
        # Put Plant A back to what it printed before (one more version), so the card looks the same afterwards.
        back = owner.req("POST", LAYOUT, {"config": original, "base_version": saved["version"], "note": "E2E Stream B: back to the layout before the check"})
        check("layout: restore the earlier layout as a new version", back.status_code == 200 and back.json()["live"]["config"] == original, back.text[:200])

    everything = owner_all.req("GET", LAYOUT, plant="ALL")
    body = everything.json() if everything.status_code == 200 else {}
    check("layout: All plants is a read-only list of each plant's layout",
          everything.status_code == 200 and body.get("read_only") is True and len(body.get("plants") or []) >= 2, everything.text[:200])
    no_all = owner_all.req("POST", LAYOUT, {"config": original, "base_version": 1}, plant="ALL")
    check("layout: no save under All plants", no_all.status_code in (400, 403), no_all.status_code)
    for who, api in (("PlantManager", pm), ("Planner", planner)):
        r_get, r_post = api.req("GET", LAYOUT), api.req("POST", LAYOUT, {"config": original, "base_version": 1})
        check(f"layout: {who} is refused (403)", r_get.status_code == 403 and r_post.status_code == 403, (r_get.status_code, r_post.status_code))


def seed_card_id(owner: Api) -> str:
    r = owner.req("GET", "/api/production/job-cards", params={"limit": 500})
    if r.status_code == 200:
        rows = r.json() if isinstance(r.json(), list) else r.json().get("items", [])
        for row in rows:
            if row.get("job_card_no") == SEED_CARD_NO:
                return str(row["id"])
    return SEED_CARD_ID


def print_fact_checks(owner: Api, pm: Api, watchman: Api | None):
    card_id = seed_card_id(owner)
    r = owner.req("GET", f"/api/production/job-cards/{card_id}/print-facts")
    if not check(f"print facts: job card {SEED_CARD_NO} answers", r.status_code == 200, r.text[:300]):
        return
    facts = r.json()
    head = facts["header"]
    keys = {"date", "customer", "denier", "vendor", "mandrel", "lot_no", "size", "weight_g", "cs_kgf", "colour", "qty_pcs", "bamboo_count"}
    check("print facts: the 12 header facts of the client card are there", keys <= set(head), sorted(keys - set(head)))
    check("print facts: Lot no. is the job card number", head.get("lot_no") == SEED_CARD_NO, head.get("lot_no"))
    check("print facts: Vendor = the parchment maker of the card's colour (Natural → Amma)",
          str(head.get("vendor") or "").upper() == "AMMA" and head.get("vendor_source") in ("colour master", "colour label"),
          {k: head.get(k) for k in ("vendor", "vendor_source", "colour")})
    check("print facts: Mandrel prints the code and OD", bool(head.get("mandrel")) and head.get("mandrel_od_mm") not in (None, 0), head.get("mandrel"))
    paper = facts["back"]["paper"]
    weights = [row.get("weight_g") for row in paper.get("rows", [])]
    check("print facts: back paper rows all have a weight above 0 g (problem 1)", bool(weights) and all(w is not None and w > 0 for w in weights), weights)
    front = facts.get("front_totals", {}).get("paper_g")
    check("print facts: back total paper = the front's Paper g", front is not None and paper.get("total_weight_g") is not None
          and abs(float(paper["total_weight_g"]) - float(front)) < 0.02 and abs(sum(weights) - float(front)) < 0.05, (paper.get("total_weight_g"), front, sum(w or 0 for w in weights)))
    check("print facts: combined GSM and plies", (paper.get("total_gsm") or 0) > 0 and (paper.get("total_plies") or 0) > 0, (paper.get("total_gsm"), paper.get("total_plies")))
    wet_dry = facts["back"]["wet_dry"]
    for side in ("wet", "dry"):
        band = wet_dry[side].get("moisture", "missing")
        ok = band is None or (isinstance(band, dict) and (band.get("min") is not None or band.get("max") is not None))
        check(f"print facts: {side} moisture band is a band or explicitly null", "moisture" in wet_dry[side] and ok, band)
    check("print facts: dry moisture = the spec's final band (6–10 on the seed)", (wet_dry["dry"].get("moisture") or {}).get("min") == 6.0
          and (wet_dry["dry"]["moisture"] or {}).get("max") == 10.0, wet_dry["dry"].get("moisture"))
    loss, dry, wet = wet_dry.get("moisture_loss_pct"), wet_dry.get("dry_weight_g"), wet_dry.get("wet_weight_g")
    check("print facts: wet weight = dry ÷ (1 − loss)", None not in (loss, dry, wet) and abs(float(wet) - float(dry) / (1 - float(loss) / 100)) < 0.02, (dry, loss, wet))
    footer = facts["back"]["footer"]
    check("print facts: footer has spec no., version, status and the card", bool(footer.get("spec_no")) and str(footer.get("version", "")).startswith("V")
          and bool(footer.get("status")) and footer.get("job_card_no") == SEED_CARD_NO, footer)
    layout = facts.get("layout") or {}
    check("print facts: the live layout comes with the card", isinstance(layout.get("version"), int) and len((layout.get("config") or {}).get("header", [])) == 12, layout.get("version"))
    other_plant = owner.req("GET", f"/api/production/job-cards/{card_id}/print-facts", plant=PB)
    check("print facts: the card is not found from Plant B", other_plant.status_code in (403, 404), other_plant.status_code)
    check("print facts: PlantManager of the plant reads them", pm.req("GET", f"/api/production/job-cards/{card_id}/print-facts").status_code == 200)
    if watchman is not None:
        w = watchman.req("GET", f"/api/production/job-cards/{card_id}/print-facts")
        check("print facts: the gate-only Watchman is refused", w.status_code in (401, 403), w.status_code)


def main() -> int:
    print(f"Stream B job card layout + print facts against {BFF}")
    owner = Api(ADMIN_EMAIL, ADMIN_PW)  # Owner + Admin, Plant A
    owner_all = Api("nverify.owner@example.com")  # Owner, all plants
    pm = Api("nverify.pm.a@example.com")
    planner = Api("nverify.planner.a@example.com")
    try:
        watchman = Api("nverify.watchman.a@example.com")
    except RuntimeError:
        watchman = None
    guarded("layout API")(lambda: layout_checks(owner, owner_all, pm, planner))
    guarded("print facts")(lambda: print_fact_checks(owner, pm, watchman))
    for result, name, detail in RESULTS:
        print(f"{result}  {name}" + (f"\n      ↳ {detail}" if result == "FAIL" or os.getenv("E2E_VERBOSE") else ""))
    fails = sum(1 for row in RESULTS if row[0] == "FAIL")
    print(f"\n{len(RESULTS) - fails} PASS · {fails} FAIL")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
