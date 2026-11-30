#!/usr/bin/env python3
"""Day-one vendor materials (30 Nov 2026 release, plan section 3): link every vendor to every material it appeared
with on a PO, an open PO or a GRN, plant by plant, and print the count per vendor for the release note.

Runs through the BFF as the Owner (or an Admin), so both services apply their own rules and plant isolation:

    ERP_OWNER_EMAIL=… ERP_OWNER_PASSWORD=… \\
    python scripts/release/seed_vendor_materials_2026_11_30.py --bff http://127.0.0.1:8000 [--plant <id>]… [--out counts.json]

- Every plant the login can see, unless --plant is given (once or more).
- Safe to run again: links that exist are kept as they are (a second run reports "+0 linked now").
- Each new link is written to the audit log (one line per vendor) with the source "from history".
- Nothing else changes: POs, open POs and GRNs are only read.

The same work is one call per plant: POST /api/master/vendor-materials/seed-from-history with X-Plant-ID.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import requests


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--bff", required=True, help="BFF base URL, e.g. http://127.0.0.1:8000")
    parser.add_argument("--plant", action="append", default=[], help="plant id (repeat); default every plant of the login")
    parser.add_argument("--out", help="write the counts as JSON here")
    args = parser.parse_args()
    email, password = os.getenv("ERP_OWNER_EMAIL"), os.getenv("ERP_OWNER_PASSWORD")
    if not email or not password:
        sys.exit("Set ERP_OWNER_EMAIL and ERP_OWNER_PASSWORD (an Owner or Admin login).")
    base = args.bff.rstrip("/")
    session = requests.Session()
    login = session.post(f"{base}/api/auth/login", json={"email": email, "password": password}, timeout=30)
    if login.status_code != 200:
        sys.exit(f"Login failed: {login.status_code} {login.text[:200]}")
    plants = args.plant
    if not plants:
        listed = session.get(f"{base}/api/auth/plants", timeout=30)
        rows = listed.json() if listed.status_code == 200 else []
        rows = rows if isinstance(rows, list) else rows.get("items", [])
        plants = [str(row.get("id")) for row in rows if row.get("id") and str(row.get("id")).upper() != "ALL"]
    if not plants:
        sys.exit("No plant to seed (pass --plant).")
    report, failed = {}, 0
    for plant in plants:
        response = session.post(f"{base}/api/master/vendor-materials/seed-from-history", headers={"X-Plant-ID": plant}, timeout=300)
        if response.status_code != 200:
            failed += 1
            print(f"Plant {plant}: FAILED {response.status_code} {response.text[:300]}")
            continue
        body = response.json()
        report[plant] = body
        print(f"Plant {plant}: {body.get('history_pairs', 0)} vendor-material pairs in the history · "
              f"+{body.get('linked_now', 0)} linked now · {body.get('already_linked', 0)} already linked · {body.get('skipped_rows', 0)} skipped")
        for vendor in body.get("vendors", []):
            print(f"  {vendor.get('supplier_name')} ({vendor.get('supplier_code')}): +{vendor.get('linked_now')} now, "
                  f"{vendor.get('already_linked')} already, {vendor.get('total_linked')} in all")
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            json.dump(report, handle, indent=2)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
