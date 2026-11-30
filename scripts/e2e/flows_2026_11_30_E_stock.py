"""30 Nov Stream E: API-level checks of the Stock overview summary (GET /api/inventory/stock/summary).

A helper module with no guard of its own: ``flows_2026_11_30_E.py`` imports it after its isolation guard
and calls ``check_stock_summary(get, sql, plant_id)``.

- ``get(path, plant)`` returns a ``requests.Response`` from the BFF, with X-Plant-ID = ``plant`` ("ALL" for
  All plants).
- ``sql(db_short_name, query, params)`` runs read-only SQL on ``hariom_nverify_<db_short_name>`` (here
  ``inventorydb``) with psycopg2 ``%s`` parameters and returns a list of tuples.

Every figure is counted again straight from the database by the same rules as the server (plan section 13,
decision 13) and compared. Returns one (name, ok, detail) tuple per check; the caller prints PASS / FAIL.
"""
from __future__ import annotations

import time
from typing import Any, Callable

SUMMARY = "/api/inventory/stock/summary"
DB = "inventorydb"
TOLERANCE_KG = 0.5
MAX_MS = 3000

# Paper on hand: reels in stock with weight, not scrapped or sent back; plus bulk paper on the ledger.
_ON_HAND_REELS = """
    FROM paper_reels r JOIN item_master i ON i.id = r.paper_id
    WHERE r.plant_id::text = %s AND i.type::text = 'RAW_PAPER' AND r.status::text = 'IN_STOCK'
      AND r.current_weight_kg > 0 AND r.stock_status NOT IN ('SCRAP', 'RETURNED')
"""
_BULK_PAPER = """
    FROM stock_transaction t JOIN item_master i ON i.id = t.item_id
    WHERE t.plant_id = %s AND i.type::text = 'RAW_PAPER' AND i.tracking_mode::text <> 'REEL'
      AND t.stock_status NOT IN ('SCRAP', 'RETURNED')
"""


def _f(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _close(a: Any, b: Any, tol: float = TOLERANCE_KG) -> bool:
    return abs(_f(a) - _f(b)) <= tol


def _grade_sql() -> str:
    return "COALESCE(NULLIF(TRIM(i.material_group), ''), NULLIF(TRIM(i.name), ''), 'Paper')"


def check_stock_summary(get: Callable[[str, str], Any], sql: Callable[[str, str, Any], list], plant_id: str) -> list[tuple[str, bool, str]]:
    results: list[tuple[str, bool, str]] = []

    def add(name: str, ok: bool, detail: str) -> None:
        results.append((f"stock summary: {name}", bool(ok), detail))

    started = time.perf_counter()
    response = get(SUMMARY, plant_id)
    ms = (time.perf_counter() - started) * 1000
    if getattr(response, "status_code", 0) != 200:
        add("answers for the plant", False, f"HTTP {getattr(response, 'status_code', '?')}: {getattr(response, 'text', '')[:200]}")
        return results
    body = response.json()
    add("answers within 3 s", ms <= MAX_MS, f"{ms:.0f} ms (limit {MAX_MS} ms)")
    tiles = body.get("tiles") or {}
    have = all(key in body for key in ("tiles", "value", "low_stock", "grades", "attention", "flow_weeks", "health", "age", "other_materials", "racks", "movements"))
    add("has every block", have, ", ".join(sorted(body)))

    # 1. Paper kg by grade = DB sums.
    db_grades: dict[str, float] = {}
    for grade, kg in sql(DB, f"SELECT {_grade_sql()}, SUM(r.current_weight_kg) {_ON_HAND_REELS} GROUP BY 1", (plant_id,)):
        db_grades[grade] = db_grades.get(grade, 0.0) + _f(kg)
    for grade, kg in sql(DB, f"SELECT {_grade_sql()}, SUM(t.qty_change) {_BULK_PAPER} GROUP BY 1", (plant_id,)):
        if _f(kg) > 0.0005:
            db_grades[grade] = db_grades.get(grade, 0.0) + _f(kg)
    api_grades = {row["grade"]: _f(row["on_hand_kg"]) for row in body.get("grades") or [] if _f(row.get("on_hand_kg")) > 0}
    db_grades = {k: v for k, v in db_grades.items() if v > 0.0005}
    wrong = [f"{g}: api {api_grades.get(g, 0):.1f} vs db {db_grades.get(g, 0):.1f}" for g in sorted(set(db_grades) | set(api_grades)) if not _close(api_grades.get(g, 0), db_grades.get(g, 0))]
    add("paper kg by grade = database", not wrong, "; ".join(wrong) or f"{len(db_grades)} grades, {sum(db_grades.values()):,.0f} kg")
    total_kg = sum(db_grades.values())
    add("paper on hand kg = database", _close(tiles.get("paper_on_hand", {}).get("kg"), total_kg), f"api {_f(tiles.get('paper_on_hand', {}).get('kg')):,.1f} vs db {total_kg:,.1f}")

    # 2. Reel count = DB count, no cap.
    reels, coils = sql(DB, f"SELECT COUNT(*) FILTER (WHERE COALESCE(r.physical_form, 'REEL') <> 'COIL'), COUNT(*) FILTER (WHERE r.physical_form = 'COIL') {_ON_HAND_REELS}", (plant_id,))[0]
    poh = tiles.get("paper_on_hand", {})
    add("reel and coil count = database (no cap)", int(poh.get("reels", -1)) == int(reels) and int(poh.get("coils", -1)) == int(coils),
        f"api {poh.get('reels')} reels + {poh.get('coils')} coils vs db {reels} + {coils}")

    # 3. QC pending / held kg = DB sums.
    q_reel = sql(DB, f"SELECT COALESCE(SUM(r.current_weight_kg) FILTER (WHERE r.stock_status = 'QC_HOLD'), 0), COALESCE(SUM(r.current_weight_kg) FILTER (WHERE r.stock_status NOT IN ('QC_HOLD', 'UNRESTRICTED')), 0) {_ON_HAND_REELS}", (plant_id,))[0]
    q_bulk = sql(DB, f"SELECT COALESCE(SUM(t.qty_change) FILTER (WHERE t.stock_status = 'QC_HOLD'), 0), COALESCE(SUM(t.qty_change) FILTER (WHERE t.stock_status NOT IN ('QC_HOLD', 'UNRESTRICTED')), 0) {_BULK_PAPER}", (plant_id,))[0]
    qc_db, held_db = _f(q_reel[0]) + _f(q_bulk[0]), _f(q_reel[1]) + _f(q_bulk[1])
    qh = tiles.get("qc_or_held", {})
    add("QC pending and held kg = database", _close(qh.get("waiting_kg"), qc_db) and _close(qh.get("held_kg"), held_db),
        f"api waiting {_f(qh.get('waiting_kg')):,.1f} / held {_f(qh.get('held_kg')):,.1f} vs db {qc_db:,.1f} / {held_db:,.1f}")

    # 4. No-cost count = stocked items with stock that has no cost (reel/lot own cost, else item cost > 0).
    no_cost_reel_items = {row[0] for row in sql(DB, """
        SELECT DISTINCT r.paper_id::text FROM paper_reels r JOIN item_master i ON i.id = r.paper_id
        WHERE r.plant_id::text = %s AND r.status::text = 'IN_STOCK' AND r.current_weight_kg > 0
          AND r.stock_status NOT IN ('SCRAP', 'RETURNED')
          AND NOT COALESCE(r.unit_cost, 0) > 0 AND NOT COALESCE(i.unit_cost, 0) > 0""", (plant_id,))}
    no_cost_bulk_items = {row[0] for row in sql(DB, """
        WITH bal AS (
            SELECT t.item_id, SUM(t.qty_change) AS qty FROM stock_transaction t
            WHERE t.plant_id = %s AND t.stock_status NOT IN ('SCRAP', 'RETURNED') GROUP BY t.item_id
        ), costed AS (
            SELECT b.item_id, SUM(x.qty) AS qty FROM stock_batch b
            JOIN (SELECT batch_id, SUM(qty_change) AS qty FROM stock_transaction WHERE plant_id = %s AND batch_id IS NOT NULL GROUP BY batch_id) x
              ON x.batch_id = b.id
            WHERE b.plant_id = %s AND b.unit_cost > 0 AND x.qty > 0.0005 AND b.stock_status NOT IN ('SCRAP', 'RETURNED')
            GROUP BY b.item_id
        )
        SELECT i.id::text FROM item_master i JOIN bal ON bal.item_id = i.id LEFT JOIN costed c ON c.item_id = i.id
        WHERE i.plant_id = %s AND i.tracking_mode::text <> 'REEL' AND bal.qty > 0.0005
          AND NOT COALESCE(i.unit_cost, 0) > 0 AND bal.qty - LEAST(COALESCE(c.qty, 0), bal.qty) > 0.0005""", (plant_id, plant_id, plant_id, plant_id))}
    db_no_cost = no_cost_reel_items | no_cost_bulk_items
    api_no_cost = {row["item_id"] for row in (body.get("value") or {}).get("no_cost", {}).get("items", [])}
    add("no-cost items = database", api_no_cost == db_no_cost and int(tiles.get("value", {}).get("no_cost_count", -1)) == len(db_no_cost),
        f"api {len(api_no_cost)} vs db {len(db_no_cost)}" + (f"; only api {sorted(api_no_cost - db_no_cost)}; only db {sorted(db_no_cost - api_no_cost)}" if api_no_cost != db_no_cost else ""))
    value_ok = (body.get("value") or {}).get("total_inr") == tiles.get("value", {}).get("total_inr")
    add("value tile = value block total (no-cost stock not counted as ₹0)", value_ok, f"₹{_f(tiles.get('value', {}).get('total_inr')):,.2f}")

    # 5. Low stock = usable below the reorder level (ACTIVE policy reorder point > 0, else item reorder level > 0).
    expected_low: dict[str, tuple[float, float]] = {}
    no_level: set[str] = set()
    for item_id, reorder, usable in sql(DB, """
        WITH pol AS (
            SELECT DISTINCT ON (item_id) item_id, reorder_point_kg FROM stock_alert_policies
            WHERE plant_id = %s AND status = 'ACTIVE' AND item_id IS NOT NULL ORDER BY item_id, version DESC
        ), reel_free AS (
            SELECT r.paper_id AS item_id, SUM(r.current_weight_kg) AS qty FROM paper_reels r
            WHERE r.plant_id::text = %s AND r.status::text = 'IN_STOCK' AND r.current_weight_kg > 0 AND r.stock_status = 'UNRESTRICTED'
            GROUP BY 1
        ), led_free AS (
            SELECT t.item_id, SUM(t.qty_change) AS qty FROM stock_transaction t
            WHERE t.plant_id = %s AND t.stock_status = 'UNRESTRICTED' GROUP BY 1
        ), res AS (
            SELECT item_id, SUM(reserved_qty - consumed_qty) AS qty FROM reservations
            WHERE plant_id = %s AND status::text = 'ACTIVE' GROUP BY 1
        )
        SELECT i.id::text,
               CASE WHEN COALESCE(p.reorder_point_kg, 0) > 0 THEN p.reorder_point_kg::float
                    WHEN i.reorder_level > 0 THEN i.reorder_level ELSE NULL END,
               GREATEST(
                   GREATEST(CASE WHEN i.tracking_mode::text = 'REEL' THEN COALESCE(rf.qty, 0) ELSE COALESCE(lf.qty, 0) END, 0)
                   - LEAST(GREATEST(COALESCE(res.qty, 0), 0), GREATEST(CASE WHEN i.tracking_mode::text = 'REEL' THEN COALESCE(rf.qty, 0) ELSE COALESCE(lf.qty, 0) END, 0)),
                   0)
        FROM item_master i
        LEFT JOIN pol p ON p.item_id = i.id
        LEFT JOIN reel_free rf ON rf.item_id = i.id
        LEFT JOIN led_free lf ON lf.item_id = i.id
        LEFT JOIN res ON res.item_id = i.id
        WHERE i.plant_id = %s AND COALESCE(i.active::text, 'true') <> 'false' AND i.type::text <> 'TOOL'""",
                                       (plant_id, plant_id, plant_id, plant_id, plant_id)):
        if reorder is None:
            no_level.add(item_id)
        elif _f(usable) < _f(reorder):
            expected_low[item_id] = (_f(usable), _f(reorder))
    low = body.get("low_stock") or {}
    api_low = {row["item_id"]: row for row in low.get("rows", [])}
    leaked = sorted(set(api_low) & no_level)
    add("low-stock list = items below their reorder level", set(api_low) == set(expected_low) and int(low.get("count", -1)) == len(expected_low),
        f"api {len(api_low)} vs db {len(expected_low)}" + (f"; only api {sorted(set(api_low) - set(expected_low))}; only db {sorted(set(expected_low) - set(api_low))}" if set(api_low) != set(expected_low) else ""))
    add("an item without a reorder level is never low", not leaked and int(low.get("no_reorder_level_count", -1)) == len(no_level),
        f"{len(no_level)} items without a level" + (f"; listed anyway: {leaked}" if leaked else ""))
    bad_sev = [row["item_id"] for row in api_low.values() if row.get("severity") not in ("CRITICAL", "WARNING") or _f(row.get("usable_qty")) >= _f(row.get("reorder_level"))]
    add("low-stock rows carry a severity and sit below reorder", not bad_sev, f"{len(api_low)} rows" + (f"; wrong: {bad_sev}" if bad_sev else ""))

    # 6. All plants totals = sum of the per-plant totals.
    started = time.perf_counter()
    all_resp = get(SUMMARY, "ALL")
    all_ms = (time.perf_counter() - started) * 1000
    if getattr(all_resp, "status_code", 0) != 200:
        add("All plants answers", False, f"HTTP {getattr(all_resp, 'status_code', '?')}: {getattr(all_resp, 'text', '')[:200]}")
        return results
    all_body = all_resp.json()
    add("All plants answers within 3 s", all_ms <= MAX_MS, f"{all_ms:.0f} ms")
    per_plant = all_body.get("plants") or []
    total = all_body.get("tiles") or {}
    sums_wrong = []
    for block, key in (("value", "total_inr"), ("value", "no_cost_count"), ("paper_on_hand", "kg"), ("paper_on_hand", "reels"),
                       ("paper_on_hand", "coils"), ("usable_now", "kg"), ("qc_or_held", "kg"), ("coming_in_7_days", "kg"),
                       ("coming_in_7_days", "overdue_pos")):
        added = sum(_f((row.get("tiles") or {}).get(block, {}).get(key)) for row in per_plant)
        if not _close(added, (total.get(block) or {}).get(key), 0.05):
            sums_wrong.append(f"{block}.{key}: total {_f((total.get(block) or {}).get(key)):,.2f} vs plants {added:,.2f}")
    add("All plants totals = sum of the plants", bool(per_plant) and not sums_wrong, "; ".join(sums_wrong) or f"{len(per_plant)} plants add up")
    mine = next((row for row in per_plant if str(row.get("plant_id")) == str(plant_id)), None)
    add("the plant's row in All plants = its own summary", mine is not None and _close((mine.get("tiles") or {}).get("paper_on_hand", {}).get("kg"), poh.get("kg")),
        f"{'found' if mine else 'missing'}: {_f(((mine or {}).get('tiles') or {}).get('paper_on_hand', {}).get('kg')):,.1f} vs {_f(poh.get('kg')):,.1f} kg")

    # 7. sections=value,low_stock (what analytics asks per plant) gives just those blocks, with the same numbers.
    part = get(f"{SUMMARY}?sections=value,low_stock", plant_id)
    if getattr(part, "status_code", 0) == 200:
        pb = part.json()
        ok = "value" in pb and "low_stock" in pb and "grades" not in pb and pb["value"]["total_inr"] == body["value"]["total_inr"] and pb["low_stock"]["count"] == low.get("count")
        add("sections=value,low_stock answers only those blocks", ok, ", ".join(sorted(pb)))
    else:
        add("sections=value,low_stock answers only those blocks", False, f"HTTP {getattr(part, 'status_code', '?')}")
    return results
