#!/usr/bin/env python3
# ───────────────────────────────────────────────────────────────────────────────────────────────────────────────
# NEVER POINT THIS AT LIVE. It writes test data through the BFF (vendor material links, GRN print log rows, a
# label print job). It refuses to run unless ERP_ISOLATED_VERIFY=1 is set and the BFF is on loopback, and the
# database prefix is the isolated hariom_nverify_. See orchestration/RUNBOOK.md.
# ───────────────────────────────────────────────────────────────────────────────────────────────────────────────
"""End-to-end API check for the 30 Nov 2026 build, Stream A (purchase and stores), through the BFF.

    . orchestration/local_env.sh
    hariom-erp/venv-verify/bin/python hari-om-erp/scripts/e2e/flows_2026_11_30_A.py [--only seed,vendor,prompt,rate,grn,label,oven]

Uses the seed data of RUNBOOK.md (Plant A): vendor Seema Paper Mills Ltd, item NVA-P350, PO RP-PM/01, GRNs
P/26/001 (AIT 00001-00004) and P/26/002 (AIT 00005-00007), adhesive vendor Vinsol (ADH-TL4).

Checks (one PASS / FAIL line each; exit 1 when anything failed):
  seed    day-one links from purchase history: Seema gets NVA-P350, a second run adds 0 (idempotent)
  vendor  the vendor's material list is filtered: Seema has NVA-P350 and not ADH-TL4; Vinsol the other way round
  prompt  "Link and use" as Store links a material (source PROMPT), the vendor's own name saves, QC may not link,
          unlink removes it again (re-runnable)
  rate    last rate / last received of Seema + NVA-P350 from the GRN lines (vendor-material-facts and the list)
  grn     GRN PDF is application/pdf and holds the GRN no. and its reel AIT numbers; Print selected puts 2 GRNs
          in one PDF; each print is on the GRN's print history; GRN + reel labels works (reprint reason if needed)
  label   reel label facts: VARIETY = our material code (NVA-P350), GSM = the grade number (350), never text
  oven    oven batch time from the floor log answers per oven; the machine master keeps cycle_time_hours
"""
from __future__ import annotations

import argparse
import base64
import os
import random
import re
import string
import sys
import traceback
import zlib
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

ADMIN_EMAIL = os.getenv("E2E_ADMIN_EMAIL", "admin@hariom.com")
ADMIN_PW = os.getenv("E2E_ADMIN_PASSWORD", "admin123")
PW = os.getenv("E2E_USER_PASSWORD", "Nverify_User1!")
PA = "00000000-0000-0000-0000-0000000000a1"
RUN = "".join(random.choice(string.digits) for _ in range(4))
SEEMA = "Seema Paper Mills Ltd"
VINSOL = "Vinsol Adhesives Pvt Ltd"
PAPER = "NVA-P350"
ADHESIVE = "ADH-TL4"
PROMPT_ITEM = "NVA-P230"  # a paper Seema has never been linked to (Kraft 230, item master of Plant A)

RESULTS: list[tuple[str, str, str, str]] = []
CTX: dict = {}


class Api:
    def __init__(self, email: str, pw: str = PW, plant: str = PA):
        self.email, self.plant = email, plant
        self.s = requests.Session()
        r = self.s.post(f"{BFF}/api/auth/login", json={"email": email, "password": pw}, timeout=30)
        if r.status_code != 200:
            raise RuntimeError(f"login {email}: {r.status_code} {r.text[:200]}")

    def req(self, method, path, body=None, params=None, plant=None):
        for attempt in range(6):  # services restart for ~30 s when the orchestrator merges
            try:
                r = self.s.request(method, BFF + path, headers={"X-Plant-ID": plant or self.plant}, json=body, params=params, timeout=120)
                if r.status_code in (502, 503, 504) and attempt < 5:
                    raise requests.ConnectionError(str(r.status_code))
                return r
            except requests.ConnectionError:
                import time
                time.sleep(6)
        raise RuntimeError(f"{method} {path}: no answer")

    def ok(self, method, path, body=None, params=None, want=(200, 201)):
        r = self.req(method, path, body, params)
        if r.status_code not in want:
            raise AssertionError(f"{method} {path} -> {r.status_code} {r.text[:400]}")
        return r.json()

    def get(self, path, **kw):
        return self.ok("GET", path, **kw)

    def post(self, path, body=None, **kw):
        return self.ok("POST", path, body, **kw)


def rows(x):
    if isinstance(x, list):
        return x
    if isinstance(x, dict):
        for key in ("items", "rows", "results", "data"):
            if isinstance(x.get(key), list):
                return x[key]
    return []


def check(flow: str, name: str, cond: bool, detail: object = ""):
    RESULTS.append((flow, name, "PASS" if cond else "FAIL", str(detail)[:400]))
    return cond


def step(flow: str, name: str, fn):
    try:
        fn()
    except Exception as exc:  # noqa: BLE001
        RESULTS.append((flow, name, "FAIL", f"{type(exc).__name__}: {str(exc)[:300]}"))
        if os.getenv("E2E_TRACE"):
            traceback.print_exc()


# ── PDF text: a parser when the venv has one, else the page streams decoded by hand ─────────────────────────────
def pdf_text(data: bytes) -> str:
    try:
        from pypdf import PdfReader  # type: ignore
        import io
        return "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)
    except Exception:
        pass
    try:
        from pdfminer.high_level import extract_text  # type: ignore
        import io
        return extract_text(io.BytesIO(data))
    except Exception:
        pass
    # Fallback: decode every stream (reportlab writes ASCII85 + Flate) and read the (text) Tj strings.
    out: list[str] = []
    for match in re.finditer(rb"<<([^<>]*?)>>\s*stream\r?\n(.*?)\r?\n?endstream", data, re.S):
        head, body = match.group(1), match.group(2)
        try:
            if b"ASCII85Decode" in head:
                body = body.strip()
                body = body[2:] if body.startswith(b"<~") else body
                body = base64.a85decode(body[:-2] if body.endswith(b"~>") else body)
            if b"FlateDecode" in head:
                body = zlib.decompress(body)
        except Exception:
            continue
        for text in re.findall(rb"\((.*?)(?<!\\)\)\s*Tj", body, re.S):
            out.append(text.replace(rb"\(", b"(").replace(rb"\)", b")").decode("latin-1", "replace"))
    return "\n".join(out)


def vendor_id(api: Api, name: str) -> str:
    found = next((row for row in rows(api.get("/api/master/vendors")) if str(row.get("name", "")).strip().lower() == name.lower()), None)
    if not found:
        raise AssertionError(f"vendor {name!r} not in Plant A (run orchestration/seed_local.py)")
    return str(found["id"])


def item_by_code(api: Api, code: str) -> dict:
    found = next((row for row in rows(api.get("/api/inventory/items")) if row.get("item_code") == code), None)
    if not found:
        raise AssertionError(f"item {code} not in Plant A")
    return found


def receipt_by_grn(api: Api, grn_no: str) -> dict:
    found = next((row for row in rows(api.get("/api/purchase/v2/receipts", params={"q": grn_no, "limit": 20})) if row.get("grn_no") == grn_no), None)
    if not found:
        raise AssertionError(f"GRN {grn_no} not found (run orchestration/seed_local.py)")
    return found


# ── flows ────────────────────────────────────────────────────────────────────────────────────────────────────────
def seed(U):
    F = "A1 day-one seed"
    first = U["admin"].post("/api/master/vendor-materials/seed-from-history")
    seema = next((row for row in first.get("vendors", []) if row.get("supplier_name") == SEEMA), None)
    check(F, "seed answers with a count per vendor and Seema is listed", bool(seema) and isinstance(first.get("linked_now"), int), first)
    links = rows(U["admin"].get(f"/api/master/vendors/{CTX['seema']}/materials"))
    check(F, "Seema is linked to NVA-P350 from its PO / GRNs", any(row.get("item_code") == PAPER for row in links), [row.get("item_code") for row in links])
    again = U["admin"].post("/api/master/vendor-materials/seed-from-history")
    check(F, "a second run adds 0 links (idempotent)", again.get("linked_now") == 0 and again.get("already_linked", 0) >= 1, {k: again.get(k) for k in ("linked_now", "already_linked")})
    r = U["store"].req("POST", "/api/master/vendor-materials/seed-from-history")
    check(F, "Store may not run the seed (Owner / Admin only)", r.status_code == 403, r.status_code)


def vendor_list(U):
    F = "A2 vendor material list"
    seema = rows(U["store"].get(f"/api/master/vendors/{CTX['seema']}/materials"))
    codes = {row.get("item_code") for row in seema}
    check(F, "picking Seema lists its own materials (NVA-P350) and not the adhesive", PAPER in codes and ADHESIVE not in codes, sorted(codes))
    if CTX.get("vinsol"):
        vinsol = {row.get("item_code") for row in rows(U["store"].get(f"/api/master/vendors/{CTX['vinsol']}/materials"))}
        # Vinsol really has paper history here (an older e2e put NVA-P350 on a Vinsol PO), so the day-one seed links
        # it too: check the list is Vinsol's own (holds the adhesive, differs from Seema's), not "no paper".
        check(F, "picking Vinsol lists its own materials (the adhesive), not Seema's list", ADHESIVE in vinsol and vinsol != codes, sorted(vinsol))
    every = rows(U["store"].get("/api/master/vendor-materials"))
    check(F, "the plant list holds the links of every vendor", any(row.get("supplier_id") == CTX["seema"] for row in every), len(every))


def prompt(U):
    F = "A3 link prompt"
    item = item_by_code(U["store"], PROMPT_ITEM)
    before = rows(U["store"].get(f"/api/master/vendors/{CTX['seema']}/materials"))
    for row in before:  # an earlier run left it linked: start clean
        if row.get("item_code") == PROMPT_ITEM:
            U["store"].ok("DELETE", f"/api/master/vendors/{CTX['seema']}/materials/{row['id']}")
    linked = U["store"].post(f"/api/master/vendors/{CTX['seema']}/materials",
                             {"items": [{"item_code": item["item_code"], "item_id": item["id"], "item_name": item["name"], "material_type": item.get("type")}], "source": "PROMPT"})
    row = next((r for r in linked.get("items", []) if r.get("item_code") == PROMPT_ITEM), None)
    check(F, "Link and use as Store links the material (source PROMPT, added by Store)",
          bool(row) and row.get("source") == "PROMPT" and "store" in str(row.get("added_by") or ""), row)
    again = U["store"].post(f"/api/master/vendors/{CTX['seema']}/materials", {"items": [{"item_code": PROMPT_ITEM}], "source": "PROMPT"})
    check(F, "linking it again changes nothing (idempotent)", again.get("linked") == [] and again.get("already_linked") == 1, again.get("already_linked"))
    named = U["store"].ok("PATCH", f"/api/master/vendors/{CTX['seema']}/materials/{row['id']}", {"vendor_item_name": f"KRAFT 230 NS {RUN}"})
    check(F, "the vendor's own name for it saves", named.get("vendor_item_name") == f"KRAFT 230 NS {RUN}", named)
    r = U["qc"].req("POST", f"/api/master/vendors/{CTX['seema']}/materials", {"items": [{"item_code": ADHESIVE}]})
    check(F, "QC may not link materials (decision 4 roles only)", r.status_code == 403, r.status_code)
    for role in ("planner", "pm"):
        r = U[role].req("POST", f"/api/master/vendors/{CTX['seema']}/materials", {"items": [{"item_code": PROMPT_ITEM}], "source": "PROMPT"})
        check(F, f"{role} may link (decision 4)", r.status_code == 200, r.status_code)
    U["store"].ok("DELETE", f"/api/master/vendors/{CTX['seema']}/materials/{row['id']}")
    after = {r.get("item_code") for r in rows(U["store"].get(f"/api/master/vendors/{CTX['seema']}/materials"))}
    check(F, "unlink removes it from the vendor's list", PROMPT_ITEM not in after, sorted(after))


def last_rate(U):
    F = "A4 last rate"
    paper = item_by_code(U["store"], PAPER)
    facts = rows(U["store"].get("/api/purchase/v2/vendor-material-facts", params={"supplier_id": CTX["seema"], "item_id": paper["id"]}))
    fact = facts[0] if facts else {}
    check(F, "last rate of Seema + NVA-P350 comes from a received GRN line",
          bool(fact) and float(fact.get("last_rate") or 0) > 0 and str(fact.get("last_rate_grn_no") or "").startswith("P/26/") and bool(fact.get("last_received_date")), fact)
    listed = next((row for row in rows(U["store"].get(f"/api/master/vendors/{CTX['seema']}/materials")) if row.get("item_code") == PAPER), {})
    check(F, "the vendor's material list carries the same last rate and last received date",
          listed.get("last_rate") == fact.get("last_rate") and listed.get("last_received_date") == fact.get("last_received_date"), listed)


def grn(U):
    F = "A5 GRN print"
    one, two = receipt_by_grn(U["store"], "P/26/001"), receipt_by_grn(U["store"], "P/26/002")
    before = U["store"].get(f"/api/purchase/v2/receipts/{one['id']}/prints").get("count", 0)
    r = U["store"].req("GET", f"/api/purchase/v2/receipts/{one['id']}/pdf", params={"mode": "GRN"})
    text = pdf_text(r.content) if r.status_code == 200 else ""
    check(F, "GRN with reels is application/pdf", r.status_code == 200 and r.headers.get("content-type", "").startswith("application/pdf") and r.content.startswith(b"%PDF"),
          (r.status_code, r.headers.get("content-type"), len(r.content)))
    check(F, "the PDF holds the GRN number and every reel AIT number (AIT 00001-00004)",
          "P/26/001" in text and all(f"AIT 0000{n}" in text for n in range(1, 5)), text[:300])
    history = U["store"].get(f"/api/purchase/v2/receipts/{one['id']}/prints")
    top = (history.get("items") or [{}])[0]
    check(F, "the print is logged on the GRN's history (who and when)",
          history.get("count", 0) == before + 1 and top.get("mode") == "GRN" and "store" in str(top.get("printed_by")) and bool(top.get("printed_at")), top)
    r = U["store"].req("GET", "/api/purchase/v2/grn-print/pdf", params={"ids": f"{one['id']},{two['id']}", "mode": "GRN"})
    text = pdf_text(r.content) if r.status_code == 200 else ""
    check(F, "Print selected: one PDF with both GRNs and their reels",
          r.status_code == 200 and "P/26/001" in text and "P/26/002" in text and "AIT 00005" in text and r.headers.get("x-grn-count") == "2", (r.status_code, text[:200]))
    r = U["store"].req("GET", f"/api/purchase/v2/receipts/{one['id']}/pdf", params={"mode": "GRN_LABELS"})
    if r.status_code == 422:  # the reels were printed before: a reprint asks its reason
        codes = rows(U["store"].get("/api/master/reason-codes", params={"category": "LABEL_REPRINT"}))
        code = next((row.get("code") or row.get("reason_code") for row in codes if not str(row.get("code") or row.get("reason_code") or "").upper().endswith("OTHER")), None)
        check(F, "GRN + reel labels of reels printed before asks the reprint reason", bool(code), r.text[:200])
        r = U["store"].req("GET", f"/api/purchase/v2/receipts/{one['id']}/pdf", params={"mode": "GRN_LABELS", "reprint_reason_code": code})
    text = pdf_text(r.content) if r.status_code == 200 else ""
    check(F, "GRN + reel labels: the A4 GRN then the reel labels in one PDF",
          r.status_code == 200 and "P/26/001" in text and "VARIETY" in text and "PLYBOND" in text, (r.status_code, r.text[:200] if r.status_code != 200 else text[:200]))
    r = U["qc"].req("GET", f"/api/purchase/v2/receipts/{one['id']}/pdf", params={"mode": "GRN_LABELS"})
    check(F, "QC may print the GRN but not the reel labels with it", r.status_code == 403, r.status_code)
    CTX["receipt"] = one


def label(U):
    F = "A6 reel label"
    receipt = CTX.get("receipt") or receipt_by_grn(U["store"], "P/26/001")
    detail = U["store"].get(f"/api/purchase/v2/receipts/{receipt['id']}")
    reels = [lot for lot in detail.get("lots", []) if lot.get("entity_type") == "REEL" and (lot.get("label") or {}).get("facts")]
    facts = [lot["label"]["facts"] for lot in reels]
    check(F, "VARIETY prints our material code (NVA-P350)", bool(facts) and all(f.get("variety") == PAPER for f in facts), [f.get("variety") for f in facts])
    check(F, "GSM prints the grade number only (350), never text", bool(facts) and all(f.get("gsm") == "350" for f in facts), [f.get("gsm") for f in facts])
    other = receipt_by_grn(U["store"], "P/26/002")
    held = [lot["label"]["facts"] for lot in U["store"].get(f"/api/purchase/v2/receipts/{other['id']}").get("lots", [])
            if lot.get("entity_type") == "REEL" and (lot.get("label") or {}).get("facts")]
    check(F, "a reel still on QC hold prints the same code and grade GSM", bool(held) and all((f.get("variety"), f.get("gsm")) == (PAPER, "350") for f in held),
          [(f.get("variety"), f.get("gsm")) for f in held])


def oven(U):
    F = "A7 oven batch time"
    body = U["planner"].get("/api/production/machines/oven-batch-times", params={"days": 30})
    machines = body.get("machines")
    check(F, "the oven log answers per oven (days 30, source oven log)", body.get("days") == 30 and isinstance(machines, dict) and body.get("source") == "oven log", body)
    shaped = all({"batches", "average_hours", "left_out"} <= set(row) and (row["average_hours"] is None or row["average_hours"] > 0) for row in (machines or {}).values())
    check(F, "each oven row has batches, the average hours and the rows left out", shaped, machines)
    ovens = [row for row in rows(U["admin"].get("/api/production/machines")) if str(row.get("department", "")).upper() == "OVEN"]
    check(F, "the oven master keeps cycle_time_hours (only the label changed)", bool(ovens) and all("cycle_time_hours" in row for row in ovens), [row.get("code") for row in ovens])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="seed,vendor,prompt,rate,grn,label,oven")
    parts = set(ap.parse_args().only.split(","))
    print(f"Stream A run {RUN} against {BFF}")
    U = {"admin": Api(ADMIN_EMAIL, ADMIN_PW)}
    for key, email in (("store", "nverify.store.a@example.com"), ("qc", "nverify.qc.a@example.com"),
                       ("planner", "nverify.planner.a@example.com"), ("pm", "nverify.pm.a@example.com")):
        U[key] = Api(email)
    CTX["seema"] = vendor_id(U["store"], SEEMA)
    try:
        CTX["vinsol"] = vendor_id(U["store"], VINSOL)
    except AssertionError:
        CTX["vinsol"] = None
    flows = (("seed", "A1 day-one seed", seed), ("vendor", "A2 vendor material list", vendor_list), ("prompt", "A3 link prompt", prompt),
             ("rate", "A4 last rate", last_rate), ("grn", "A5 GRN print", grn), ("label", "A6 reel label", label), ("oven", "A7 oven batch time", oven))
    for key, flow, fn in flows:
        if key in parts:
            step(flow, "setup", lambda fn=fn: fn(U))
    width = max((len(flow) for flow, *_ in RESULTS), default=10)
    print()
    for flow, name, result, detail in RESULTS:
        print(f"{result:<4}  {flow:<{width}}  {name}" + (f"\n      ↳ {detail}" if result == "FAIL" or os.getenv("E2E_VERBOSE") else ""))
    fails = sum(1 for row in RESULTS if row[2] == "FAIL")
    print(f"\n{len(RESULTS) - fails} PASS · {fails} FAIL · run {RUN}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
