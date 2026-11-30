"""30 Nov 2026 Reports R4 (decision 5): "Fast and slow movers" on Stock overview, replacing Inventory intelligence.

Per material in stock or used lately, in its own unit (kg and pcs never added):
- Out in the last 30 days = reels issued to the floor + issues to production (less returns) + finished goods
  dispatched. Use per day = that ÷ 30; days of cover = usable ÷ use per day.
- Moving fast: used in the last 30 days with cover of 90 days or less, the shortest cover first.
- Moving slowly: used, but the stock lasts more than 90 days at that pace.
- Not moving: in stock and nothing went out in 30 days; the last time anything went out (or "never") and the
  ₹ tied up, the largest first.
Grouped SQL, no row caps on the reads (the lists shown are the top of each group, with the counts in full).
"""
from __future__ import annotations

from datetime import date
from typing import Any, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

WINDOW_DAYS = 30
SLOW_COVER_DAYS = 90
LIST_SIZE = 12
TYPE_LABELS = {"PAPER": "Paper", "ADHESIVE": "Adhesive", "PARCHMENT": "Parchment", "PACKAGING": "Packaging", "FINISHED_GOODS": "Finished goods", "OTHER": "Other"}


def _f(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if number == number else 0.0


def classify(on_hand: float, usable: float, out_30d: float) -> tuple[Optional[str], Optional[float], Optional[float]]:
    """(group, use per day, days of cover). Pure (unit-tested)."""
    per_day = max(0.0, out_30d) / WINDOW_DAYS
    if per_day > 0:
        cover = round(max(0.0, usable) / per_day, 1)
        return ("slow" if cover > SLOW_COVER_DAYS else "fast"), round(per_day, 3), cover
    if on_hand > 0.0005:
        return "not_moving", None, None
    return None, None, None


def movers_block(db: Session, items: dict[str, dict[str, Any]], stock: dict[str, dict[str, Any]], plants: list[str], today: date) -> dict[str, Any]:
    params = {"plants": plants, "today": today}
    out_30d: dict[str, float] = {}
    last_out: dict[str, date] = {}
    for item_id, recent, last in db.execute(text("""
        SELECT r.paper_id::text,
               SUM(CASE WHEN ri.issue_date > :today - 30 AND ri.issue_date <= :today THEN
                   CASE WHEN ri.issue_mode = 'FLOOR' THEN ri.issued_weight_kg
                        WHEN ri.consumed_weight_kg > 0 THEN ri.consumed_weight_kg
                        WHEN ri.status = 'CLOSED' THEN GREATEST(ri.issued_weight_kg - ri.remaining_weight_kg, 0) ELSE 0 END
                   ELSE 0 END),
               MAX(ri.issue_date)
        FROM reel_issues ri JOIN paper_reels r ON r.id = ri.reel_id
        WHERE ri.plant_id::text = ANY(:plants) AND ri.issue_date <= :today
        GROUP BY 1"""), params).fetchall():
        out_30d[item_id] = out_30d.get(item_id, 0.0) + _f(recent)
        if last:
            last_out[item_id] = max(last, last_out.get(item_id, last))
    for item_id, recent, last in db.execute(text("""
        SELECT t.item_id::text,
               -SUM(CASE WHEN COALESCE(t.effective_date, t.created_at::date) > :today - 30
                          AND COALESCE(t.effective_date, t.created_at::date) <= :today THEN t.qty_change ELSE 0 END),
               MAX(CASE WHEN t.transaction_type::text IN ('ISSUE_PRODUCTION', 'DISPATCH') THEN COALESCE(t.effective_date, t.created_at::date) END)
        FROM stock_transaction t
        WHERE t.plant_id = ANY(:plants) AND t.transaction_type::text IN ('ISSUE_PRODUCTION', 'PRODUCTION_RETURN', 'DISPATCH')
        GROUP BY 1"""), params).fetchall():
        out_30d[item_id] = out_30d.get(item_id, 0.0) + max(0.0, _f(recent))
        if last:
            last_out[item_id] = max(last, last_out.get(item_id, last))

    groups: dict[str, list[dict[str, Any]]] = {"fast": [], "slow": [], "not_moving": []}
    for item_id in set(stock) | set(out_30d):
        item = items.get(item_id)
        if not item:
            continue
        row = stock.get(item_id) or {}
        on_hand = max(0.0, _f(row.get("on_hand")))
        usable = max(0.0, _f(row.get("usable")))
        out = round(max(0.0, out_30d.get(item_id, 0.0)), 3)
        group, per_day, cover = classify(on_hand, usable, out)
        if group is None:
            continue
        last = last_out.get(item_id)
        groups[group].append({
            "item_id": item_id, "item_code": item.get("item_code"), "name": item.get("name"), "type": item.get("type"),
            "type_label": TYPE_LABELS.get(item.get("type") or "OTHER", "Other"), "unit": item.get("unit"), "plant_id": item.get("plant_id"),
            "on_hand": round(on_hand, 3), "usable": round(usable, 3), "out_30d": out, "per_day": per_day, "cover_days": cover,
            "value_inr": round(_f(row.get("value_inr")), 2), "has_cost": not bool(_f(row.get("no_cost_qty"))),
            "last_out": last.isoformat() if last else None, "days_since_out": (today - last).days if last else None,
        })
    groups["fast"].sort(key=lambda r: (r["cover_days"] if r["cover_days"] is not None else 1e9, -r["out_30d"]))
    groups["slow"].sort(key=lambda r: (-(r["cover_days"] or 0), -r["value_inr"]))
    groups["not_moving"].sort(key=lambda r: (-r["value_inr"], -(r["days_since_out"] if r["days_since_out"] is not None else 10_000)))
    by_unit: dict[str, float] = {}
    for r in groups["not_moving"]:
        by_unit[r["unit"]] = round(by_unit.get(r["unit"], 0.0) + r["on_hand"], 3)
    return {
        "window_days": WINDOW_DAYS,
        "slow_cover_days": SLOW_COVER_DAYS,
        "counts": {key: len(rows) for key, rows in groups.items()},
        "not_moving_value_inr": round(sum(r["value_inr"] for r in groups["not_moving"]), 2),
        "not_moving_by_unit": [{"unit": unit, "qty": qty} for unit, qty in sorted(by_unit.items())],
        "fast": groups["fast"][:LIST_SIZE],
        "slow": groups["slow"][:LIST_SIZE],
        "not_moving": groups["not_moving"][:LIST_SIZE],
    }
