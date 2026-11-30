"""Material check and Suppliers & paper (30 Nov 2026 Reports R4, plan section 12, server additions 1 and 5).

Material check (``/reports/variance``): the month-end close figures with an honest status per material.
- A material is **counted** when the month-end count gave its actual use (Month-end close, approved count) or a
  month-end actual was entered for it. Until then its status is "Count needed": never "Within the limit".
- Issued against recipe is a grey **provisional gap** while the count is missing (decision 9).
- Recipe use and issue under different codes get a reason in words: reels sent to the slitter with no slitting
  card, a recipe naming another paper, a general recipe code (ADHESIVE) matched to the stock item issued by type.
- kg and pcs are never added: totals come per unit.
- No variance % until every material is counted; meanwhile ``counted_variance_percent`` is "on N counted".

Suppliers & paper (``/reports/suppliers``): per supplier, from the inventory supplier feed (GRNs, reels, incoming
QC, bill weight checks, dated POs): received kg / reels / ₹, first-pass QC, rejects, weight short, on time,
₹/kg; per grade; the rate by month; the reels behind each row. Same report-builder rules: parts per plant side
by side with the 2-minute cache, a failed part named with its reason, ``meta`` and the period-before compare.
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, datetime
from typing import Any, Iterable, Optional

UNIT_ALIASES = {"KGS": "KG", "KILOGRAM": "KG", "PC": "PCS", "PIECE": "PCS", "PIECES": "PCS", "NOS": "PCS", "NO": "PCS", "EA": "PCS",
                "LTR": "L", "LITRE": "L", "LITER": "L"}
UNIT_WORDS = {"KG": "kg", "PCS": "pcs", "L": "litre", "M": "m"}
TYPE_LABELS = {"RAW_PAPER": "Paper", "ADHESIVE": "Adhesive", "PARCHMENT": "Parchment", "PACKAGING": "Packing", "FINISHED_GOOD": "Finished goods",
               "OTHER": "Other"}
# A month-end "kind" (unlinked general codes) or a bare general code → the material type it stands for.
KIND_TYPES = {"ADHESIVE": "ADHESIVE", "PARCHMENT": "PARCHMENT", "PAPER": "RAW_PAPER", "RAW_PAPER": "RAW_PAPER", "PACKING": "PACKAGING",
              "PACKAGING": "PACKAGING", "BOX": "PACKAGING", "BOXES": "PACKAGING"}
STATUS_LABELS = {
    "COUNT_NEEDED": "Count needed",
    "WITHIN": "Within the limit",
    "OVER": "Over the limit",
    "UNDER": "Under the limit",
    "NO_USE": "Not used",
    "MATCHED": "Counted under another code",
}
CLOSE_HREF = "/production/reconciliation"
SLITTING_HREF = "/reports/slitting"


def norm_unit(uom: Any) -> str:
    """The stock unit key; blank means kg (paper and adhesive carry no unit on the old rows)."""
    key = str(uom or "").strip().upper()
    if not key:
        return "KG"
    return UNIT_ALIASES.get(key, key)


def unit_word(uom: Any) -> str:
    key = norm_unit(uom)
    return UNIT_WORDS.get(key, key.lower())


def short_name(name: Any, code: Any = None) -> str:
    """"Kraft 350 350 GSM" → "Kraft 350" (the GSM said twice); empty → the code."""
    text = re.sub(r"\s+", " ", str(name or "").strip())
    if not text:
        return str(code or "")
    match = re.match(r"^(.*?\b(\d+(?:\.\d+)?))\s+\2\s*GSM$", text, flags=re.IGNORECASE)
    if match:
        return match.group(1).strip()
    return text


def _f(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if number == number else 0.0


def _r(value: Optional[float], digits: int = 2) -> Optional[float]:
    if value is None:
        return None
    rounded = round(float(value), digits)
    return 0.0 if rounded == 0 else rounded


def _join(names: list[str]) -> str:
    names = [name for name in dict.fromkeys(names) if name]
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def _num_words(value: float) -> str:
    """en-IN grouping for a sentence: 42690 → 42,690."""
    whole = int(round(abs(value)))
    text = str(whole)
    if len(text) > 3:
        head, tail = text[:-3], text[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        text = ",".join(groups + [tail])
    return ("-" if value < 0 and whole else "") + text


# ── Material check ──────────────────────────────────────────────────────────────────────────


def _month_end_index(month_end: Optional[dict[str, Any]]) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], bool]:
    """(items by code, unlinked general codes by code, actual known) of one plant's month-end page."""
    if not isinstance(month_end, dict):
        return {}, {}, False
    items = {str(row.get("item_code") or "").strip().upper(): row for row in month_end.get("items") or [] if isinstance(row, dict)}
    unlinked = {str(row.get("item_code") or "").strip().upper(): row for row in month_end.get("unlinked") or []
                if isinstance(row, dict) and str(row.get("link") or "NO_STOCK_ITEM") == "NO_STOCK_ITEM"}
    return items, unlinked, bool(month_end.get("actual_known"))


def _pending_slitting(slitting: Optional[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Reels sent to the slitter with no slitting card, per paper code: {reels, kg, days}."""
    out: dict[str, dict[str, Any]] = {}
    for row in (slitting or {}).get("rows") or []:
        if not isinstance(row, dict) or row.get("slitting_card"):
            continue
        code = str(row.get("paper_code") or "").strip().upper()
        if not code:
            continue
        entry = out.setdefault(code, {"reels": 0, "kg": 0.0, "days": set()})
        entry["reels"] += 1
        entry["kg"] += _f(row.get("issued_weight_kg"))
        if row.get("issue_date"):
            entry["days"].add(str(row.get("issue_date"))[:10])
    return out


def _day_list(days: Iterable[str]) -> str:
    out = []
    for value in sorted(days):
        try:
            out.append(f"{date.fromisoformat(value).day}")
        except ValueError:
            continue
    if not out:
        return ""
    try:
        month = date.fromisoformat(sorted(days)[-1]).strftime("%b")
    except ValueError:
        month = ""
    return f"{_join(out)} {month}".strip()


def material_rows(plant_id: str, close: dict[str, Any], month_end: Optional[dict[str, Any]], slitting: Optional[dict[str, Any]],
                  month_end_ok: bool) -> list[dict[str, Any]]:
    """One plant's materials with counted / status / reasons / unit. Pure (unit-tested)."""
    me_items, unlinked, actual_known = _month_end_index(month_end if month_end_ok else None)
    pending = _pending_slitting(slitting)
    rows: list[dict[str, Any]] = []
    for raw in close.get("rows") or []:
        code = str(raw.get("item_code") or "").strip().upper()
        me = me_items.get(code) or {}
        material_type = str(me.get("material_type") or raw.get("item_type") or "").strip().upper() or None
        general = code in unlinked or (not material_type and not raw.get("item_uom") and code in KIND_TYPES)
        if general and not material_type:
            kind = str((unlinked.get(code) or {}).get("kind") or code).strip().upper()
            material_type = KIND_TYPES.get(kind) or KIND_TYPES.get(code)
        unit_key = norm_unit(me.get("uom") or raw.get("item_uom") or (unlinked.get(code) or {}).get("uom"))
        recipe = _f(raw.get("theoretical_consumption_kg"))
        issued = _f(raw.get("ledger_issued_kg"))
        entered = _f(raw.get("actual_month_end_consumption_kg"))
        if actual_known and me.get("actual_used") is not None:
            counted, source, actual = True, "month_end_count", _f(me.get("actual_used"))
        elif entered != 0:
            counted, source, actual = True, "month_end_actual", entered
        else:
            counted, source, actual = False, None, None
        rows.append({
            "plant_id": plant_id, "code": code, "item_id": raw.get("item_id") or me.get("item_id"),
            "name": short_name(raw.get("item_name") or me.get("item_name"), code),
            "material_type": material_type, "material_label": TYPE_LABELS.get(material_type or "", "Other" if material_type else "Not linked"),
            "unit": unit_word(unit_key), "unit_key": unit_key, "general_code": bool(general),
            "recipe": recipe, "own_recipe": recipe, "issued": issued, "actual": actual, "counted": counted, "count_source": source,
            "tolerance": _f(raw.get("tolerance_kg")) if raw.get("tolerance_kg") is not None else None,
            "allowed_gap": _f(me.get("allowed_gap")) if me.get("allowed_gap") is not None else None,
            "month_end_status": me.get("status") if source == "month_end_count" else None,
            "over_tolerance": bool(raw.get("over_tolerance")), "notes": raw.get("notes"),
            "matched_to": None, "matched_from": [], "reasons": [],
            "fix": ({"href": (unlinked.get(code) or {}).get("fix_href"), "label": (unlinked.get(code) or {}).get("fix_label")}
                    if (unlinked.get(code) or {}).get("fix_href") else None),
        })

    # General recipe codes (ADHESIVE, PARCHMENT) → the stock item of that type that was issued.
    for row in [r for r in rows if r["general_code"]]:
        candidates = [r for r in rows if not r["general_code"] and r["material_type"] == row["material_type"] and r["issued"] > 0]
        candidates.sort(key=lambda r: -r["issued"])
        if candidates and row["material_type"]:
            target = candidates[0]
            row["matched_to"] = target["code"]
            target["matched_from"].append(row["code"])
            target["recipe"] += row["recipe"]
            others = f" (the largest of {len(candidates)} issued)" if len(candidates) > 1 else ""
            sentence = f"The recipe uses the general code {row['code']}; matched to {target['code']} by type{others}"
            target["reasons"].append({"key": "general_code", "text": sentence, "href": row["fix"]["href"] if row["fix"] else None,
                                      "href_label": row["fix"]["label"] if row["fix"] else None})
            row["reasons"].append({"key": "general_code", "text": f"{sentence}.", "href": None, "href_label": None})
        else:
            kind = (row["material_label"] or "material").lower()
            row["reasons"].append({"key": "general_code", "text": f"The recipe uses the general code {row['code']}; no {kind} was issued under a stock code this month",
                                   "href": row["fix"]["href"] if row["fix"] else None, "href_label": row["fix"]["label"] if row["fix"] else None})

    live = [r for r in rows if not r["matched_to"]]
    # Paper issued that no recipe used, and recipe paper that was not issued: say which is which.
    papers = [r for r in live if r["material_type"] == "RAW_PAPER"]
    issued_only = [r for r in papers if r["issued"] > 0 and r["recipe"] <= 0]
    recipe_only = [r for r in papers if r["recipe"] > 0 and r["issued"] <= 0]
    for row in issued_only:
        slit = pending.get(row["code"])
        if slit and slit["reels"]:
            days = _day_list(slit["days"])
            reels = "reel" if slit["reels"] == 1 else "reels"
            row["reasons"].append({"key": "slitting_card_missing",
                                   "text": f"{slit['reels']} {reels} ({_num_words(slit['kg'])} kg) issued to the slitter{' on ' + days if days else ''} "
                                           f"{'has' if slit['reels'] == 1 else 'have'} no slitting card",
                                   "href": SLITTING_HREF, "href_label": "Slitting"})
        if recipe_only:
            row["reasons"].append({"key": "other_paper",
                                   "text": f"Recipe paper ({_join([r['name'] for r in recipe_only])}) differs from the paper issued ({row['name']})",
                                   "href": None, "href_label": None})
    for row in recipe_only:
        if issued_only:
            row["reasons"].append({"key": "other_paper",
                                   "text": f"Recipe paper ({row['name']}) differs from the paper issued ({_join([r['name'] for r in issued_only])})",
                                   "href": None, "href_label": None})
    for row in live:
        if row["reasons"]:
            continue
        if row["issued"] > 0 and row["recipe"] <= 0:
            row["reasons"].append({"key": "no_recipe", "text": "Issued, but no job card's recipe uses this material this month", "href": None, "href_label": None})
        elif row["recipe"] > 0 and row["issued"] <= 0:
            row["reasons"].append({"key": "not_issued", "text": "The recipes use it, but nothing was issued from the store under this code", "href": None, "href_label": None})

    for row in rows:
        _status(row)
    return rows


def _status(row: dict[str, Any]) -> None:
    """status, status_label, gap (counted) or provisional_gap (not counted)."""
    row["recipe"] = _r(row["recipe"], 3) or 0.0
    row["issued"] = _r(row["issued"], 3) or 0.0
    if row["matched_to"]:
        row.update(status="MATCHED", status_label=f"Counted under {row['matched_to']}", gap=None, provisional_gap=None)
        return
    if not row["counted"]:
        idle = row["recipe"] <= 0 and row["issued"] <= 0
        row.update(status="NO_USE" if idle else "COUNT_NEEDED", status_label=STATUS_LABELS["NO_USE" if idle else "COUNT_NEEDED"], gap=None,
                   provisional_gap=None if idle else _r(row["issued"] - row["recipe"], 3))
        return
    gap = _r((row["actual"] or 0.0) - row["recipe"], 3)
    status = str(row.get("month_end_status") or "").upper()
    if status not in ("OK", "OVER", "UNDER"):
        limit = row["allowed_gap"] if row.get("allowed_gap") is not None else row.get("tolerance")
        over = abs(gap or 0.0) > (limit if limit is not None else 0.0) if limit is not None else bool(row["over_tolerance"])
        status = ("OVER" if (gap or 0) > 0 else "UNDER") if over else "OK"
    key = "WITHIN" if status == "OK" else status
    row.update(status=key, status_label=STATUS_LABELS[key], gap=gap, provisional_gap=None)


def unit_totals(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per unit (kg, pcs…): recipe, issued, provisional gap, counted actual; never kg + pcs."""
    order = {"kg": 0, "pcs": 1}
    groups: dict[str, dict[str, Any]] = {}
    for row in rows:
        if row["matched_to"]:
            continue
        group = groups.setdefault(row["unit"], {"unit": row["unit"], "items": 0, "active_items": 0, "counted_items": 0, "recipe": 0.0, "issued": 0.0,
                                                "counted_recipe": 0.0, "counted_actual": 0.0, "provisional_gap": 0.0})
        group["items"] += 1
        active = row["recipe"] > 0 or row["issued"] > 0 or row["counted"]
        group["active_items"] += 1 if active else 0
        group["recipe"] += row["recipe"]
        group["issued"] += row["issued"]
        if row["counted"]:
            group["counted_items"] += 1
            group["counted_recipe"] += row["recipe"]
            group["counted_actual"] += row["actual"] or 0.0
        elif row["provisional_gap"] is not None:
            group["provisional_gap"] += row["provisional_gap"]
    out = []
    for group in groups.values():
        all_counted = group["active_items"] > 0 and group["counted_items"] >= group["active_items"]
        out.append({
            **{key: _r(value, 3) if isinstance(value, float) else value for key, value in group.items()},
            "all_counted": all_counted,
            "actual": _r(group["counted_actual"], 3) if all_counted else None,
            "gap": _r(group["counted_actual"] - group["recipe"], 3) if all_counted else None,
            "counted_gap": _r(group["counted_actual"] - group["counted_recipe"], 3) if group["counted_items"] else None,
            "counted_gap_percent": _r((group["counted_actual"] - group["counted_recipe"]) * 100.0 / group["counted_recipe"], 2)
            if group["counted_items"] and group["counted_recipe"] else None,
        })
    out.sort(key=lambda row: (order.get(row["unit"], 9), row["unit"]))
    return out


def _month_facts(month_ends: dict[str, Any], plant_names: dict[str, str]) -> dict[str, Any]:
    states = {pid: str((me or {}).get("state") or "") for pid, me in month_ends.items() if isinstance(me, dict)}
    state = None
    if states:
        values = set(states.values())
        state = values.pop() if len(values) == 1 else "MIXED"
    count_href = None
    for me in month_ends.values():
        for step in (me or {}).get("checklist") or []:
            if isinstance(step, dict) and step.get("key") == "count" and step.get("action_href"):
                count_href = step["action_href"]
                break
    return {"state": state, "states": [{"plant_id": pid, "plant_name": plant_names.get(pid, pid), "state": value} for pid, value in states.items()],
            "count_href": count_href}


def enrich_variance(report: dict[str, Any], closes: dict[str, Any], month_ends: dict[str, Any], month_end_ok: bool, month_end_error: Optional[str],
                    slittings: dict[str, Any], plant_names: dict[str, str], month_start: date, close_ok: bool) -> dict[str, Any]:
    """Adds the honest status to a built variance report. Existing keys stay; the variance % and kg are
    only given once every material in use is counted (the counted-only figures are named apart)."""
    summary = report.setdefault("summary", {})
    month_word = month_start.strftime("%B")
    month_label = month_start.strftime("%B %Y")
    rows: list[dict[str, Any]] = []
    for plant_id, close in closes.items():
        rows.extend(material_rows(plant_id, close or {}, month_ends.get(plant_id), slittings.get(plant_id), plant_id in month_ends))
    by_key = {(row["plant_id"], row["code"]): row for row in rows}

    # The existing item rows get the new keys (same order, same figures).
    for item in report.get("items") or []:
        row = by_key.get((item.get("plant_id"), str(item.get("item_code") or "").strip().upper()))
        if not row:
            continue
        item.update({key: row[key] for key in ("counted", "count_source", "status", "status_label", "unit", "material_type", "material_label",
                                                "provisional_gap", "gap", "matched_to", "matched_from", "reasons")})
        item.update({"display_name": row["name"], "recipe": row["recipe"], "own_recipe": _r(row["own_recipe"], 3), "issued": row["issued"],
                     "counted_actual": row["actual"], "general_code": row["general_code"], "fix": row["fix"]})
    report["materials"] = sorted(
        [row for row in rows],
        key=lambda row: (row["status"] in ("MATCHED", "NO_USE"), -abs(row["provisional_gap"] if row["provisional_gap"] is not None else (row["gap"] or 0.0)), row["name"]),
    )

    materials = [row for row in rows if not row["matched_to"]]
    active = [row for row in materials if row["recipe"] > 0 or row["issued"] > 0 or row["counted"]]
    counted = [row for row in materials if row["counted"]]
    totals = unit_totals(rows)
    kg = next((group for group in totals if group["unit"] == "kg"), None)
    all_counted = bool(active) and all(row["counted"] for row in active)
    counted_kg = [row for row in counted if row["unit"] == "kg"]
    counted_recipe = sum(row["recipe"] for row in counted_kg)
    counted_actual = sum(row["actual"] or 0.0 for row in counted_kg)
    status_counts: dict[str, int] = defaultdict(int)
    for row in materials:
        status_counts[row["status"]] += 1
    summary.update({
        "total_items": len(materials) if close_ok else None,
        "active_items": len(active) if close_ok else None,
        "counted_items": len(counted) if close_ok else None,
        "count_needed_items": status_counts.get("COUNT_NEEDED", 0) if close_ok else None,
        "all_counted": all_counted if close_ok else None,
        "status_counts": dict(status_counts),
        "matched_codes": sum(1 for row in rows if row["matched_to"]),
        "totals_by_unit": totals,
        "kg": kg,
        "pcs": next((group for group in totals if group["unit"] == "pcs"), None),
        "provisional_gap_kg": kg["provisional_gap"] if kg and close_ok else None,
        "counted_variance_kg": _r(counted_actual - counted_recipe, 3) if close_ok and counted_kg else None,
        "counted_variance_percent": _r((counted_actual - counted_recipe) * 100.0 / counted_recipe, 2) if close_ok and counted_kg and counted_recipe else None,
        "month_label": month_label,
        "month_word": month_word,
        "close_href": f"{CLOSE_HREF}?month={month_start:%Y-%m}",
        "count_source": "month_end" if month_end_ok else "month_end_actuals",
        **{f"month_{key}": value for key, value in _month_facts(month_ends if month_end_ok else {}, plant_names).items()},
    })
    # 30 Nov fix: one counted test item out of 17 made "−96%" and "Actual 19 kg": no verdict until all are counted.
    if close_ok and not all_counted:
        summary["variance_kg"] = None
        summary["variance_percent"] = None
        summary["variance_value"] = None
        summary["count_vs_issued_kg"] = None
    if close_ok and kg:
        # The kg figures in kg only (the old totals added pcs into "Theoretical 506 kg").
        summary["theoretical_kg"] = kg["recipe"]
        summary["ledger_kg"] = kg["issued"]
        summary["issued_vs_theory_kg"] = _r(kg["issued"] - kg["recipe"], 3)

    notes = list((report.get("meta") or {}).get("data_notes") or [])
    if close_ok and rows:
        notes = [note for note in notes if note.get("key") != "actual_missing"]
        missing = len(active) - sum(1 for row in active if row["counted"])
        if missing:
            notes.insert(0, {"key": "actual_missing", "count": missing,
                             "text": f"Actual use is not counted for {missing} of {len(active)} {'material' if len(active) == 1 else 'materials'} used in {month_label}",
                             "href": f"{CLOSE_HREF}?month={month_start:%Y-%m}"})
        many = len(closes) > 1
        for row in rows:
            where = f"{plant_names.get(row['plant_id'], row['plant_id'])}: " if many else ""
            for reason in row["reasons"]:
                if reason["key"] == "slitting_card_missing":
                    notes.append({"key": f"slitting:{row['plant_id']}:{row['code']}", "count": 1, "text": where + reason["text"], "href": SLITTING_HREF})
                if reason["key"] == "general_code" and row["general_code"] and reason.get("href"):
                    notes.append({"key": f"general:{row['code']}", "count": 1, "text": f"{reason['text']} · {reason.get('href_label') or 'Fix'}", "href": reason["href"]})
    if not month_end_ok and month_end_error:
        notes.append({"key": "month_end_unavailable", "count": 1,
                      "text": f"The month-end close could not be read ({month_end_error.rstrip('.')}); counted = a month-end actual entered", "href": None})
    report.setdefault("meta", {})["data_notes"] = notes
    if "parts" in report["meta"]:
        report["meta"]["parts"]["status"] = {"ok": close_ok, "error": None if close_ok else report["meta"]["parts"].get("theoretical_kg", {}).get("error"),
                                             "ms": None, "cached": None}
        report["meta"]["parts"]["month_end"] = {"ok": month_end_ok, "error": month_end_error, "ms": None, "cached": None}
    return report


# ── Suppliers & paper ───────────────────────────────────────────────────────────────────────


SUPPLIER_SUM_KEYS = ("reels", "kg", "value_inr", "rated_kg", "lots", "first_pass", "rejected", "returned", "weighed_lots", "short_kg", "reel_short_kg", "bills",
                     "bills_short", "due", "on_time_in_full", "late", "short", "not_delivered", "open")
FLOAT_KEYS = frozenset({"kg", "value_inr", "rated_kg", "short_kg", "reel_short_kg"})


def _pct(part: float, whole: float, digits: int = 1) -> Optional[float]:
    return round(part * 100.0 / whole, digits) if whole else None


def merge_suppliers(feeds: dict[str, dict[str, Any]], plant_names: dict[str, str]) -> dict[str, Any]:
    """The supplier feeds of the plants in scope added up: per supplier, per grade, the rate by month and the
    reels. Pure (unit-tested). ₹/kg = value of rated kg ÷ rated kg (reels with no rate are left out and named)."""
    suppliers: dict[str, dict[str, Any]] = {}
    grades: dict[str, dict[str, Any]] = {}
    rates: dict[tuple[str, str], dict[str, float]] = defaultdict(lambda: {"kg": 0.0, "value": 0.0})
    reels: list[dict[str, Any]] = []
    grns: list[dict[str, Any]] = []
    no_rate_reels = 0
    unknown_supplier_reels = 0
    for plant_id, feed in feeds.items():
        # Vendors are copied per plant (plant isolation, 3 Nov 2026): one mill has an id per plant, so the plants
        # are added up by the supplier's name; the reels and GRNs follow the merged key.
        keys: dict[str, str] = {}
        for row in (feed or {}).get("suppliers") or []:
            name = str(row.get("supplier_name") or "").strip()
            key = name.lower() if name else str(row.get("supplier_key") or "?")
            keys[str(row.get("supplier_key"))] = key
            target = suppliers.setdefault(key, {"supplier_key": key, "supplier_id": row.get("supplier_id"), "supplier_ids": [], "supplier_name": name or "Unknown supplier",
                                                "plants": [], "grades": defaultdict(lambda: {"kg": 0.0, "reels": 0}),
                                                **{k: 0.0 if k in FLOAT_KEYS else 0 for k in SUPPLIER_SUM_KEYS}})
            for k in SUPPLIER_SUM_KEYS:
                target[k] += _f(row.get(k)) if k in FLOAT_KEYS else int(row.get(k) or 0)
            target["plants"].append(plant_names.get(plant_id, plant_id))
            if row.get("supplier_id") and row.get("supplier_id") not in target["supplier_ids"]:
                target["supplier_ids"].append(row.get("supplier_id"))
            for grade in row.get("grades") or []:
                cell = target["grades"][str(grade.get("grade") or "?")]
                cell["kg"] += _f(grade.get("kg"))
                cell["reels"] += int(grade.get("reels") or 0)
        for row in (feed or {}).get("grades") or []:
            key = str(row.get("grade") or "?")
            target = grades.setdefault(key, {"grade": key, "gsm": row.get("gsm"), "bf": row.get("bf"), "suppliers": set(), "reels": 0, "kg": 0.0,
                                             "value_inr": 0.0, "rated_kg": 0.0, "lots": 0, "first_pass": 0, "rejected": 0, "short_kg": 0.0})
            for k in ("reels", "lots", "first_pass", "rejected"):
                target[k] += int(row.get(k) or 0)
            for k in ("kg", "value_inr", "rated_kg", "short_kg"):
                target[k] += _f(row.get(k))
            target["suppliers"].update(row.get("suppliers") or [])
        for row in (feed or {}).get("rate_by_month") or []:
            cell = rates[(str(row.get("grade") or "?"), str(row.get("month") or ""))]
            cell["kg"] += _f(row.get("rated_kg"))
            cell["value"] += _f(row.get("value_inr"))
        for row in (feed or {}).get("reels") or []:
            reels.append({**row, "plant_id": plant_id, "supplier_key": keys.get(str(row.get("supplier_key")), row.get("supplier_key"))})
        for row in (feed or {}).get("grns") or []:
            grns.append({**row, "plant_id": plant_id, "supplier_key": keys.get(str(row.get("supplier_key")), row.get("supplier_key"))})
        no_rate_reels += int(((feed or {}).get("notes") or {}).get("reels_without_rate") or 0)
        unknown_supplier_reels += int(((feed or {}).get("notes") or {}).get("reels_without_supplier") or 0)

    supplier_rows = []
    for row in suppliers.values():
        decided = row["due"] - row["open"]
        supplier_rows.append({
            **{k: v for k, v in row.items() if k != "grades"},
            "kg": round(row["kg"], 3), "value_inr": round(row["value_inr"], 2), "short_kg": round(row["short_kg"], 3),
            "first_pass_percent": _pct(row["first_pass"], row["lots"]),
            "reject_percent": _pct(row["rejected"], row["lots"]),
            "on_time_percent": _pct(row["on_time_in_full"], decided),
            "on_time_measured": decided,
            "rate_per_kg": round(row["value_inr"] / row["rated_kg"], 2) if row["rated_kg"] else None,
            "grades": sorted(({"grade": g, "kg": round(c["kg"], 3), "reels": c["reels"]} for g, c in row["grades"].items()), key=lambda c: -c["kg"]),
            "plants": sorted(set(row["plants"])),
        })
    supplier_rows.sort(key=lambda row: (-(row["kg"] or 0), row["supplier_name"]))
    grade_rows = []
    for row in grades.values():
        grade_rows.append({**row, "suppliers": sorted(row["suppliers"]), "kg": round(row["kg"], 3), "value_inr": round(row["value_inr"], 2),
                           "short_kg": round(row["short_kg"], 3), "first_pass_percent": _pct(row["first_pass"], row["lots"]),
                           "rate_per_kg": round(row["value_inr"] / row["rated_kg"], 2) if row["rated_kg"] else None})
    grade_rows.sort(key=lambda row: -row["kg"])
    months = sorted({month for _, month in rates})
    rate_trend = []
    for month in months:
        point: dict[str, Any] = {"month": month}
        for grade, m in rates:
            if m == month and rates[(grade, m)]["kg"]:
                point[grade] = round(rates[(grade, m)]["value"] / rates[(grade, m)]["kg"], 2)
        rate_trend.append(point)
    reels.sort(key=lambda row: (str(row.get("received_date") or ""), str(row.get("reel_code") or "")), reverse=True)
    grns.sort(key=lambda row: str(row.get("received_date") or ""), reverse=True)
    return {"suppliers": supplier_rows, "grades": grade_rows, "rate_trend": rate_trend, "rate_grades": [row["grade"] for row in grade_rows if row["rated_kg"]],
            "reels": reels, "grns": grns, "no_rate_reels": no_rate_reels, "unknown_supplier_reels": unknown_supplier_reels}


def supplier_summary(merged: dict[str, Any]) -> dict[str, Any]:
    rows = merged["suppliers"]
    total = {k: sum(_f(row.get(k)) for row in rows) for k in SUPPLIER_SUM_KEYS}
    decided = total["due"] - total["open"]
    return {
        "suppliers": len(rows),
        "received_kg": round(total["kg"], 3),
        "received_reels": int(total["reels"]),
        "received_value": round(total["value_inr"], 2),
        "lots_inspected": int(total["lots"]),
        "first_pass_lots": int(total["first_pass"]),
        "first_pass_percent": _pct(total["first_pass"], total["lots"]),
        "rejected_lots": int(total["rejected"]),
        "returned_lots": int(total["returned"]),
        "weighed_lots": int(total["weighed_lots"]),
        "weight_short_kg": round(total["short_kg"], 3),
        "bills_checked": int(total["bills"]),
        "bills_short": int(total["bills_short"]),
        "dated_pos_due": int(total["due"]),
        "dated_pos_decided": int(decided),
        "on_time_in_full": int(total["on_time_in_full"]),
        "on_time_percent": _pct(total["on_time_in_full"], decided),
        "rate_per_kg": round(total["value_inr"] / total["rated_kg"], 2) if total["rated_kg"] else None,
    }


SUPPLIER_PERIOD_KEYS = ("received_kg", "received_reels", "received_value", "lots_inspected", "first_pass_percent", "rejected_lots",
                        "weight_short_kg", "bills_short", "on_time_percent", "rate_per_kg")


def suppliers_report(parts: dict[str, Any], plant_ids: list[str], plant_names: dict[str, str], start: date, end: date,
                     loss_rows: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Build the Suppliers & paper answer from the per-plant feed part (``parts["suppliers"]``)."""
    part = parts.get("suppliers")
    ok = bool(part and part.ok)
    merged = merge_suppliers(dict(part.by_plant) if part else {}, plant_names)
    summary = supplier_summary(merged)
    if not ok:
        summary = {key: None for key in summary}
    error = part.error_text(plant_names) if part and not part.ok else None
    notes: list[dict[str, Any]] = []
    if ok and merged["no_rate_reels"]:
        notes.append({"key": "no_rate", "count": merged["no_rate_reels"], "text": f"{merged['no_rate_reels']:,} reels have no rate, so ₹/kg leaves them out",
                      "href": "/inventory/rm-costing"})
    if ok and merged["unknown_supplier_reels"]:
        notes.append({"key": "no_supplier", "count": merged["unknown_supplier_reels"], "text": f"{merged['unknown_supplier_reels']:,} reels have no supplier on their GRN",
                      "href": "/purchase/receipts"})
    if ok and summary.get("dated_pos_due") == 0:
        notes.append({"key": "no_dated_po", "count": 1, "text": "No dated PO was due in these months, so on time is not measured", "href": "/purchase/open-orders"})
    status = {"ok": ok, "error": error, "ms": part.ms if part else None, "cached": part.cached if part else None}
    return {
        "summary": summary,
        "suppliers": merged["suppliers"] if ok else [],
        "grades": merged["grades"] if ok else [],
        "rate_trend": merged["rate_trend"] if ok else [],
        "rate_grades": merged["rate_grades"] if ok else [],
        "reels": merged["reels"][:3000] if ok else [],
        "reels_total": len(merged["reels"]),
        "grns": merged["grns"][:1000] if ok else [],
        "filters": {"start_date": start.isoformat(), "end_date": end.isoformat()},
        "meta": {
            "calculated_at": datetime.utcnow().isoformat() + "Z",
            "period": {"start_date": start.isoformat(), "end_date": end.isoformat()},
            "plants": [{"plant_id": pid, "plant_name": plant_names.get(pid, pid)} for pid in plant_ids],
            "parts": {key: status for key in ("summary", "suppliers", "grades", "rate_trend", "reels")},
            "data_notes": notes,
            "rules": {
                "first_pass": "A reel or lot passes first time when its first incoming inspection in the period passed; a re-check after a fix never raises it.",
                "rejected": "The latest inspection blocked, rejected or scrapped it, or it was sent back to the supplier.",
                "weight_short": "Bill kg − weighed kg over the bills whose every lot is weighed (20 kg tells the Owner, above 50 kg a debit note is drafted).",
                "on_time": "Dated POs due in the months of the period: at least 98% of the ordered kg accepted by QC by the delivery date + 1 day.",
                "rate": "GRN value ÷ kg of the reels with a rate.",
            },
        },
    }
