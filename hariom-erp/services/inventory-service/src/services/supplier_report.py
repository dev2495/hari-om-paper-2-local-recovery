"""The Suppliers & paper feed (30 Nov 2026 Reports R4, server addition 5). Read-only, grouped SQL per plant.

What the analytics ``/reports/suppliers`` answer adds up per supplier (it calls this once per plant):
- Received: paper and parchment reels on GRNs dated in the period (slit coils are not "received" again),
  their billed kg, and ₹ at the reel's rate (else the GRN line's rate). Reels with no rate are counted apart.
- QC: each received reel's first incoming inspection (passed first time or not) and its latest (rejected =
  blocked / rejected / scrapped, or the reel went back to the supplier). Reels never inspected are not lots.
- Weight short: bill kg − weighed kg over the period's final bill weight checks (the 20 / 50 kg rule of
  ``services/weight_variance``); per grade and per reel the reel's own billed − weighed kg.
- On time: the vendor on-time report (dated POs due in the months the period touches).
- Rate by month: ₹/kg per grade for the six months ending with the period, from the same reels.
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from typing import Any, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

IST_OFFSET = timedelta(hours=5, minutes=30)
REJECTED_STATES = {"BLOCKED", "REJECTED", "SCRAP", "SCRAPPED", "RETURNED"}
REJECTED_DISPOSITIONS = {"REJECT", "BLOCK", "SCRAP", "RETURN"}
TREND_MONTHS = 6
REEL_CAP = 2500


def grade_name(name: Any, gsm: Any = None, bf: Any = None) -> str:
    """"Kraft 350 350 GSM" → "Kraft 350"; no name → "350 GSM · BF 18"."""
    text_value = re.sub(r"\s+", " ", str(name or "").strip())
    match = re.match(r"^(.*?\b(\d+(?:\.\d+)?))\s+\2\s*GSM$", text_value, flags=re.IGNORECASE)
    if match:
        return match.group(1).strip()
    if text_value:
        return text_value
    parts = [f"{gsm:g} GSM" if isinstance(gsm, (int, float)) else None, f"BF {bf:g}" if isinstance(bf, (int, float)) else None]
    return " · ".join(part for part in parts if part) or "Paper"


def first_pass_and_rejected(first_status: Any, last_status: Any, last_disposition: Any, stock_status: Any) -> tuple[bool, bool, bool]:
    """(passed first time, rejected, returned) of one inspected lot. Pure (unit-tested)."""
    passed = str(first_status or "").upper() == "PASS"
    returned = str(stock_status or "").upper() == "RETURNED"
    rejected = (str(last_disposition or "").upper() in REJECTED_DISPOSITIONS or str(last_status or "").upper() == "FAIL"
                or str(stock_status or "").upper() in REJECTED_STATES)
    return passed, rejected, returned


def month_key(day: date) -> str:
    return f"{day.year:04d}-{day.month:02d}"


def months_back(end: date, count: int) -> date:
    year, month = end.year, end.month - (count - 1)
    while month <= 0:
        month += 12
        year -= 1
    return date(year, month, 1)


def _f(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if number == number else 0.0


def _rows(db: Session, sql: str, params: dict[str, Any]) -> list[Any]:
    return list(db.execute(text(sql), params).fetchall())


_REEL_SQL = """
    SELECT r.id::text, r.reel_code, pr.received_date, pr.grn_no, pr.id::text,
           COALESCE(pr.supplier_id, r.supplier_id)::text,
           COALESCE(NULLIF(pr.supplier_name_snapshot, ''), NULLIF(r.supplier_name_snapshot, ''), NULLIF(r.supplier_name, '')),
           i.name, i.item_code, r.gsm, r.bf, r.inward_weight_kg, r.actual_qty,
           COALESCE(NULLIF(r.unit_cost, 0), NULLIF(l.unit_cost, 0), l.po_rate::float), r.stock_status, r.physical_form,
           fi.status, li.status, li.disposition, i.type::text
    FROM paper_reels r
    JOIN purchase_receipt_lines l ON l.id = r.purchase_receipt_line_id
    JOIN purchase_receipts pr ON pr.id = l.receipt_id
    LEFT JOIN item_master i ON i.id = r.paper_id
    LEFT JOIN LATERAL (
        SELECT q.status FROM inventory_quality_inspections q
        WHERE q.entity_type = 'REEL' AND q.entity_id = r.id AND COALESCE(q.source, 'INWARD') = 'INWARD'
        ORDER BY q.created_at ASC LIMIT 1) fi ON TRUE
    LEFT JOIN LATERAL (
        SELECT q.status, q.disposition FROM inventory_quality_inspections q
        WHERE q.entity_type = 'REEL' AND q.entity_id = r.id AND COALESCE(q.source, 'INWARD') = 'INWARD'
        ORDER BY q.created_at DESC LIMIT 1) li ON TRUE
    WHERE r.plant_id::text = :plant AND r.parent_reel_id IS NULL AND COALESCE(pr.status, '') <> 'VOID'
      AND pr.received_date >= :start AND pr.received_date <= :end
    ORDER BY pr.received_date DESC, r.reel_code
"""


def supplier_feed(db: Session, plant_id: str, start: date, end: date, on_time: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """One plant's supplier figures for the period (see the module notes)."""
    suppliers: dict[str, dict[str, Any]] = {}
    grades: dict[str, dict[str, Any]] = {}
    grns: dict[str, dict[str, Any]] = {}
    reels: list[dict[str, Any]] = []
    no_rate = 0
    no_supplier = 0

    def supplier(key: str, supplier_id: Optional[str], name: Optional[str]) -> dict[str, Any]:
        return suppliers.setdefault(key, {
            "supplier_key": key, "supplier_id": supplier_id, "supplier_name": name or "Unknown supplier",
            "reels": 0, "kg": 0.0, "value_inr": 0.0, "rated_kg": 0.0, "lots": 0, "first_pass": 0, "rejected": 0, "returned": 0,
            "weighed_lots": 0, "reel_short_kg": 0.0, "short_kg": 0.0, "bills": 0, "bills_short": 0,
            "due": 0, "on_time_in_full": 0, "late": 0, "short": 0, "not_delivered": 0, "open": 0,
            "grade_cells": defaultdict(lambda: {"kg": 0.0, "reels": 0}),
        })

    for row in _rows(db, _REEL_SQL, {"plant": plant_id, "start": start, "end": end}):
        (reel_id, code, received, grn_no, receipt_id, supplier_id, supplier_name, item_name, item_code, gsm, bf, billed, actual, rate,
         stock_status, form, first_status, last_status, last_disposition, item_type) = row
        key = supplier_id or (supplier_name or "unknown").strip().lower()
        if not supplier_id and not supplier_name:
            no_supplier += 1
        s = supplier(key, supplier_id, supplier_name)
        kg = _f(billed)
        grade = grade_name(item_name, gsm, bf)
        s["reels"] += 1
        s["kg"] += kg
        s["grade_cells"][grade]["kg"] += kg
        s["grade_cells"][grade]["reels"] += 1
        rate_value = _f(rate)
        if rate_value > 0:
            s["value_inr"] += kg * rate_value
            s["rated_kg"] += kg
        else:
            no_rate += 1
        inspected = first_status is not None
        passed, rejected, returned = first_pass_and_rejected(first_status, last_status, last_disposition, stock_status)
        if inspected:
            s["lots"] += 1
            s["first_pass"] += 1 if passed else 0
            s["rejected"] += 1 if rejected else 0
            s["returned"] += 1 if returned else 0
        short = None
        if actual is not None:
            s["weighed_lots"] += 1
            short = round(kg - _f(actual), 3)
            s["reel_short_kg"] += max(0.0, short)
        g = grades.setdefault(grade, {"grade": grade, "item_code": item_code, "gsm": gsm, "bf": bf, "material_type": item_type, "suppliers": set(),
                                      "reels": 0, "kg": 0.0, "value_inr": 0.0, "rated_kg": 0.0, "lots": 0, "first_pass": 0, "rejected": 0, "short_kg": 0.0})
        g["suppliers"].add(s["supplier_name"])
        g["reels"] += 1
        g["kg"] += kg
        if rate_value > 0:
            g["value_inr"] += kg * rate_value
            g["rated_kg"] += kg
        if inspected:
            g["lots"] += 1
            g["first_pass"] += 1 if passed else 0
            g["rejected"] += 1 if rejected else 0
        if short is not None:
            g["short_kg"] += max(0.0, short)
        grn = grns.setdefault(receipt_id, {"receipt_id": receipt_id, "grn_no": grn_no, "received_date": received.isoformat() if received else None,
                                           "supplier_key": key, "supplier_name": s["supplier_name"], "reels": 0, "kg": 0.0, "weighed": 0, "short_kg": 0.0,
                                           "rejected": 0})
        grn["reels"] += 1
        grn["kg"] += kg
        grn["weighed"] += 1 if actual is not None else 0
        grn["short_kg"] += max(0.0, short or 0.0)
        grn["rejected"] += 1 if rejected and inspected else 0
        if len(reels) < REEL_CAP:
            reels.append({
                "reel_id": reel_id, "reel_code": code, "received_date": received.isoformat() if received else None, "grn_no": grn_no,
                "receipt_id": receipt_id, "supplier_key": key, "supplier_name": s["supplier_name"], "grade": grade, "gsm": gsm, "bf": bf,
                "form": form, "billed_kg": round(kg, 3), "weighed_kg": round(_f(actual), 3) if actual is not None else None, "short_kg": short,
                "rate_per_kg": round(rate_value, 2) if rate_value > 0 else None, "stock_status": stock_status,
                "qc": "Not inspected" if not inspected else ("Rejected" if rejected else ("Passed first time" if passed else "Passed after a fix")),
            })

    # Bills weighed in the period (final checks only; a check in progress is "so far" and not a shortage yet).
    lo = datetime.combine(start, time.min) - IST_OFFSET
    hi = datetime.combine(end + timedelta(days=1), time.min) - IST_OFFSET
    for row in _rows(db, """
        SELECT COALESCE(w.supplier_id::text, ''), w.supplier_name, COUNT(*),
               COUNT(*) FILTER (WHERE w.band IN ('OWNER_DECIDES', 'AUTO_DEBIT')),
               SUM(CASE WHEN w.short_qty > 0 THEN w.short_qty ELSE 0 END)
        FROM purchase_weight_variances w
        WHERE w.plant_id = :plant AND w.is_final AND UPPER(COALESCE(w.uom, 'KG')) IN ('KG', 'KGS')
          AND COALESCE(w.final_at, w.created_at) >= :lo AND COALESCE(w.final_at, w.created_at) < :hi
        GROUP BY 1, 2""", {"plant": plant_id, "lo": lo, "hi": hi}):
        key = row[0] or (row[1] or "unknown").strip().lower()
        s = supplier(key, row[0] or None, row[1])
        s["bills"] += int(row[2] or 0)
        s["bills_short"] += int(row[3] or 0)
        s["short_kg"] += _f(row[4])

    for row in (on_time or {}).get("rows") or []:
        key = str(row.get("supplier_id") or "") or str(row.get("supplier_name") or "unknown").strip().lower()
        s = supplier(key, row.get("supplier_id"), row.get("supplier_name"))
        for field in ("due", "on_time_in_full", "late", "short", "not_delivered", "open"):
            s[field] += int(row.get(field) or 0)

    trend_start = months_back(end, TREND_MONTHS)
    rate_by_month = []
    for row in _rows(db, """
        SELECT to_char(pr.received_date, 'YYYY-MM'), i.name, r.gsm, r.bf,
               SUM(r.inward_weight_kg), SUM(r.inward_weight_kg * COALESCE(NULLIF(r.unit_cost, 0), NULLIF(l.unit_cost, 0), l.po_rate::float))
        FROM paper_reels r
        JOIN purchase_receipt_lines l ON l.id = r.purchase_receipt_line_id
        JOIN purchase_receipts pr ON pr.id = l.receipt_id
        LEFT JOIN item_master i ON i.id = r.paper_id
        WHERE r.plant_id::text = :plant AND r.parent_reel_id IS NULL AND COALESCE(pr.status, '') <> 'VOID'
          AND pr.received_date >= :start AND pr.received_date <= :end
          AND COALESCE(NULLIF(r.unit_cost, 0), NULLIF(l.unit_cost, 0), l.po_rate::float) > 0
        GROUP BY 1, 2, 3, 4""", {"plant": plant_id, "start": trend_start, "end": end}):
        rate_by_month.append({"month": row[0], "grade": grade_name(row[1], row[2], row[3]), "rated_kg": round(_f(row[4]), 3), "value_inr": round(_f(row[5]), 2)})

    supplier_rows = []
    for s in suppliers.values():
        cells = s.pop("grade_cells")
        supplier_rows.append({**{k: round(v, 3) if isinstance(v, float) else v for k, v in s.items()},
                              "grades": sorted(({"grade": g, "kg": round(c["kg"], 3), "reels": c["reels"]} for g, c in cells.items()), key=lambda c: -c["kg"])})
    supplier_rows.sort(key=lambda row: -row["kg"])
    grade_rows = [{**{k: round(v, 3) if isinstance(v, float) else v for k, v in g.items() if k != "suppliers"}, "suppliers": sorted(g["suppliers"])}
                  for g in grades.values()]
    grade_rows.sort(key=lambda row: -row["kg"])
    return {
        "plant_id": plant_id,
        "date_from": start.isoformat(),
        "date_to": end.isoformat(),
        "suppliers": supplier_rows,
        "grades": grade_rows,
        "rate_by_month": rate_by_month,
        "grns": [{**g, "kg": round(g["kg"], 3), "short_kg": round(g["short_kg"], 3)} for g in grns.values()],
        "reels": reels,
        "notes": {"reels_without_rate": no_rate, "reels_without_supplier": no_supplier, "reels_capped": len(reels) >= REEL_CAP,
                  "on_time_rule": (on_time or {}).get("rule")},
    }
