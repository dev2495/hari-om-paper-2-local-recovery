"""30 Nov Stream E: the Stock overview summary (plan section 13, decision 13).

One call works out every figure on the Stock page on the server, with grouped SQL (GROUP BY / SUM / COUNT):
no row caps, no per-row calls. The rules live in small pure functions at the top so they unit-test
without a database; ``build_stock_summary`` reads the facts and applies them.

Rules (one definition each):
- On hand: paper reels with status IN_STOCK and weight above 0, plus the ledger balance of bulk items.
  Scrap and stock sent back to the supplier are not on hand.
- Usable = unrestricted stock less active reservations. "Waiting for QC" = QC hold. "On hold" = every other
  state that is still on hand (blocked, released only on a concession, sent for rework, staged).
- Value = qty x resolved unit cost, rupees only. A reel's own cost, else a lot's own cost, else the item
  cost; a cost of 0 or less is NO cost: that stock is listed under ``no_cost`` and left out of the total.
- Low stock: usable below the reorder level, where the reorder level is the ACTIVE stock-alert policy's
  reorder point for that item and plant, else the item's reorder level when above 0. No reorder level:
  never low (counted in ``no_reorder_level_count``). Severity by ``alert_severity`` (at/below safety =
  CRITICAL, else WARNING).
- Use per day = production issues of the last 30 days / 30. Days of cover = usable / use per day
  (none when there was no use).
- Coming in = what is still open on approved / part-received POs, dated by its delivery schedule, else by
  the PO's expected date.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable, Optional, Sequence
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.orm import Session

from .procurement import alert_severity

IST = ZoneInfo("Asia/Kolkata")

SECTIONS = (
    "tiles", "value", "low_stock", "grades", "attention", "flow", "health", "age",
    "other_materials", "racks", "movements", "plants",
    "movers",  # 30 Nov Reports R4: fast and slow movers (services/stock_movers.py)
)

TYPE_KEYS = {
    "RAW_PAPER": "PAPER",
    "ADHESIVE": "ADHESIVE",
    "PARCHMENT": "PARCHMENT",
    "PACKAGING": "PACKAGING",
    "FINISHED_GOOD": "FINISHED_GOODS",
}
TYPE_LABELS = {
    "PAPER": "Paper",
    "ADHESIVE": "Adhesive",
    "PARCHMENT": "Parchment",
    "PACKAGING": "Packaging",
    "FINISHED_GOODS": "Finished goods",
    "OTHER": "Other",
}
TYPE_ORDER = ("PAPER", "PARCHMENT", "ADHESIVE", "PACKAGING", "FINISHED_GOODS", "OTHER")
UNIT_WORDS = {"KG": "kg", "PCS": "pcs", "L": "L"}
AGE_LABELS = ("0–30 days", "31–60", "61–90", "90+")
NOT_ON_HAND = frozenset({"SCRAP", "RETURNED"})
LOW_COVER_DAYS = 10
QC_WAIT_DAYS = 2
STALE_DAYS = 90
DEFAULT_WEIGHT_NOTIFY_KG = 20.0
FAR_FUTURE = date(9000, 1, 1)  # 9999-12-31 is the "no date yet" placeholder on draft POs


# ---------------------------------------------------------------- pure rules (unit-tested, no DB)

def parse_sections(raw: Optional[str]) -> set[str]:
    """``"value,low_stock"`` -> {"value", "low_stock"}; empty or unknown-only -> every section."""
    if not raw:
        return set(SECTIONS)
    wanted = {part.strip().lower() for part in str(raw).split(",") if part.strip()}
    known = wanted & set(SECTIONS)
    return known or set(SECTIONS)


def type_key(item_type: Any) -> str:
    raw = str(getattr(item_type, "value", item_type) or "").strip().upper()
    return TYPE_KEYS.get(raw, "OTHER")


def unit_word(uom: Any) -> str:
    raw = str(getattr(uom, "value", uom) or "").strip().upper()
    return UNIT_WORDS.get(raw, raw.lower() or "units")


def status_bucket(stock_status: Any) -> Optional[str]:
    """Where a stock state counts on the page: usable / qc_pending / hold, or None when not on hand."""
    status = str(stock_status or "").strip().upper() or "UNRESTRICTED"
    if status in NOT_ON_HAND:
        return None
    if status == "UNRESTRICTED":
        return "usable"
    if status == "QC_HOLD":
        return "qc_pending"
    return "hold"


def positive_cost(value: Any) -> Optional[float]:
    """A unit cost counts only when above 0; 0, negative or missing is no cost."""
    try:
        cost = float(value)
    except (TypeError, ValueError):
        return None
    return cost if cost > 0 else None


def resolve_unit_cost(own_cost: Any, item_cost: Any) -> Optional[float]:
    """A reel's or lot's own cost, else the item cost; None when neither is above 0."""
    return positive_cost(own_cost) or positive_cost(item_cost)


def grade_label(material_group: Any, name: Any) -> str:
    group = str(material_group or "").strip()
    return group or str(name or "").strip() or "Paper"


def resolve_reorder(
    policy_reorder: Any,
    policy_safety: Any,
    item_reorder: Any,
    item_safety: Any,
) -> Optional[tuple[float, float, str]]:
    """(reorder level, safety stock, source) by decision 13, or None when the item has no reorder level.

    The ACTIVE stock-alert policy wins when its reorder point is above 0; else the item's reorder level when
    above 0. Safety stock never sits above the reorder level (alert_severity refuses that order)."""
    try:
        reorder = float(policy_reorder) if policy_reorder is not None else 0.0
    except (TypeError, ValueError):
        reorder = 0.0
    if reorder > 0:
        safety = max(0.0, min(float(policy_safety or 0.0), reorder))
        return reorder, safety, "POLICY"
    try:
        reorder = float(item_reorder or 0.0)
    except (TypeError, ValueError):
        reorder = 0.0
    if reorder > 0:
        safety = max(0.0, min(float(item_safety or 0.0), reorder))
        return reorder, safety, "ITEM"
    return None


def low_stock_severity(usable_qty: Any, reorder_level: Optional[float], safety_stock: Optional[float]) -> Optional[str]:
    """CRITICAL / WARNING when usable is below the reorder level, else None. No reorder level: never low."""
    if reorder_level is None or float(reorder_level) <= 0:
        return None
    usable = max(0.0, float(usable_qty or 0.0))
    if usable >= float(reorder_level):
        return None
    return alert_severity(usable, safety_stock_kg=float(safety_stock or 0.0), reorder_point_kg=float(reorder_level)) or "WARNING"


def use_per_day(issued_last_30_days: Any) -> float:
    return max(0.0, float(issued_last_30_days or 0.0)) / 30.0


def cover_days(usable_qty: Any, per_day: Any) -> Optional[float]:
    """Days the usable stock lasts at the last 30 days' use; None when nothing was used."""
    per = float(per_day or 0.0)
    if per <= 0:
        return None
    return round(max(0.0, float(usable_qty or 0.0)) / per, 1)


def age_bucket_index(days_old: Any) -> int:
    days = max(0, int(days_old or 0))
    if days <= 30:
        return 0
    if days <= 60:
        return 1
    if days <= 90:
        return 2
    return 3


def age_bucket(days_old: Any) -> str:
    return AGE_LABELS[age_bucket_index(days_old)]


def split_usable(unrestricted: Any, reserved: Any) -> tuple[float, float]:
    """(usable, reserved) from unrestricted stock and active reservations; reserved never exceeds stock."""
    free = max(0.0, float(unrestricted or 0.0))
    held = max(0.0, min(float(reserved or 0.0), free))
    return free - held, held


def allocate_po_arrivals(
    remaining_qty: Any,
    schedules: Iterable[tuple[Optional[date], Any]],
    expected_date: Optional[date],
) -> list[tuple[Optional[date], float]]:
    """Spread what is still open on a PO line over its delivery schedule (earliest first, capped by what is
    open); whatever the schedule does not cover is due on the PO's expected date (None when undated)."""
    remaining = max(0.0, float(remaining_qty or 0.0))
    arrivals: list[tuple[Optional[date], float]] = []
    for due, open_qty in sorted(((d, q) for d, q in schedules if d is not None), key=lambda row: row[0]):
        if remaining <= 1e-9:
            break
        qty = min(remaining, max(0.0, float(open_qty or 0.0)))
        if qty <= 1e-9:
            continue
        arrivals.append((due if due < FAR_FUTURE else None, qty))
        remaining -= qty
    if remaining > 1e-9:
        undated = expected_date is None or expected_date >= FAR_FUTURE
        arrivals.append((None if undated else expected_date, remaining))
    return arrivals


def week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


def week_label(start: date) -> str:
    end = start + timedelta(days=6)
    if start.month == end.month:
        return f"{start.day}–{end.day} {end.strftime('%b')}"
    return f"{start.day} {start.strftime('%b')}–{end.day} {end.strftime('%b')}"


def coming_in_window(arrivals: Iterable[dict[str, Any]], today: date, days: int = 7) -> dict[str, Any]:
    """The coming-in tile from dated arrivals ({po_id, due, qty}): due within ``days`` (overdue included,
    it is still expected), how many POs, and how many of them / how much is overdue."""
    horizon = today + timedelta(days=days)
    kg = overdue_kg = 0.0
    pos: set[str] = set()
    overdue_pos: set[str] = set()
    for row in arrivals:
        due = row.get("due")
        if due is None or due > horizon:
            continue
        kg += float(row.get("qty") or 0.0)
        pos.add(str(row.get("po_id")))
        if due < today:
            overdue_kg += float(row.get("qty") or 0.0)
            overdue_pos.add(str(row.get("po_id")))
    return {"kg": round(kg, 2), "dated_pos": len(pos), "overdue_pos": len(overdue_pos), "overdue_kg": round(overdue_kg, 2)}


def add_up_tiles(per_plant: Sequence[dict[str, Any]], grade_names: Optional[set[str]] = None) -> dict[str, Any]:
    """All plants: kg, ₹ and counts add up; cover is worked out again from the added usable and use (never
    added); grades are counted once by name when ``grade_names`` is given."""
    def total(path: tuple[str, str]) -> float:
        return sum(float((tile.get(path[0]) or {}).get(path[1]) or 0.0) for tile in per_plant)

    usable = total(("usable_now", "kg"))
    per_day = total(("paper_cover", "use_per_day_kg"))
    return {
        "value": {
            "total_inr": round(total(("value", "total_inr")), 2),
            "items_counted": int(total(("value", "items_counted"))),
            "items_in_stock": int(total(("value", "items_in_stock"))),
            "no_cost_count": int(total(("value", "no_cost_count"))),
        },
        "paper_on_hand": {
            "kg": round(total(("paper_on_hand", "kg")), 2),
            "reels": int(total(("paper_on_hand", "reels"))),
            "coils": int(total(("paper_on_hand", "coils"))),
            "grades": len(grade_names) if grade_names is not None else int(total(("paper_on_hand", "grades"))),
        },
        "usable_now": {
            "kg": round(usable, 2),
            "reserved_kg": round(total(("usable_now", "reserved_kg")), 2),
            "qc_pending_kg": round(total(("usable_now", "qc_pending_kg")), 2),
            "hold_kg": round(total(("usable_now", "hold_kg")), 2),
        },
        "qc_or_held": {
            "kg": round(total(("qc_or_held", "kg")), 2),
            "waiting_kg": round(total(("qc_or_held", "waiting_kg")), 2),
            "held_kg": round(total(("qc_or_held", "held_kg")), 2),
            "reels_waiting_over_2_days": int(total(("qc_or_held", "reels_waiting_over_2_days"))),
        },
        "coming_in_7_days": {
            "kg": round(total(("coming_in_7_days", "kg")), 2),
            "dated_pos": int(total(("coming_in_7_days", "dated_pos"))),
            "overdue_pos": int(total(("coming_in_7_days", "overdue_pos"))),
            "overdue_kg": round(total(("coming_in_7_days", "overdue_kg")), 2),
        },
        "paper_cover": {
            "days": cover_days(usable, per_day),
            "use_per_day_kg": round(per_day, 2),
            "grades_under_10_days": int(total(("paper_cover", "grades_under_10_days"))),
        },
    }


# ---------------------------------------------------------------- reading the facts (grouped SQL)

def _rows(db: Session, sql: str, params: dict[str, Any]) -> list[Any]:
    return list(db.execute(text(sql), params).all())


def _f(value: Any) -> float:
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _day(value: Any) -> Optional[date]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _iso_utc(value: Any) -> Optional[str]:
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


_AGE_SQL = "CASE WHEN ({d}) >= :today - 30 THEN 0 WHEN ({d}) >= :today - 60 THEN 1 WHEN ({d}) >= :today - 90 THEN 2 ELSE 3 END"
_BATCH_DAY = (
    "CASE WHEN (b.inward_metadata->>'received_date') ~ '^\\d{4}-\\d{2}-\\d{2}$' "
    "THEN (b.inward_metadata->>'received_date')::date ELSE b.created_at::date END"
)
_REEL_ISSUE_KG = (
    "CASE WHEN ri.issue_mode = 'FLOOR' THEN ri.issued_weight_kg "
    "WHEN ri.consumed_weight_kg > 0 THEN ri.consumed_weight_kg "
    "WHEN ri.status = 'CLOSED' THEN GREATEST(ri.issued_weight_kg - ri.remaining_weight_kg, 0) ELSE 0 END"
)


class _Facts:
    """Everything the summary needs, read once in a few grouped queries."""

    def __init__(self, db: Session, plants: list[str], today: date, now_utc: datetime, sections: set[str]):
        self.plants = plants
        self.today = today
        p = {"plants": plants, "today": today}
        cut_qc = (now_utc - timedelta(days=QC_WAIT_DAYS)).replace(tzinfo=None)
        cut_stale = (now_utc - timedelta(days=STALE_DAYS)).replace(tzinfo=None)

        self.items: dict[str, dict[str, Any]] = {}
        for row in _rows(db, """
            SELECT id::text, plant_id, item_code, name, type::text, tracking_mode::text, uom::text,
                   unit_cost, reorder_level, safety_stock, material_group, COALESCE(active::text, 'true')
            FROM item_master WHERE plant_id = ANY(:plants)""", p):
            self.items[row[0]] = {
                "item_id": row[0], "plant_id": row[1], "item_code": row[2], "name": row[3],
                "item_type": row[4], "type": type_key(row[4]), "tracking": row[5], "uom": row[6],
                "unit": unit_word(row[6]), "unit_cost": positive_cost(row[7]),
                "reorder_level": _f(row[8]), "safety_stock": _f(row[9]),
                "grade": grade_label(row[10], row[3]), "active": row[11] != "false",
            }

        # Paper / parchment reels on hand, grouped; FILTER columns carry the attention counts.
        self.reel_cells: list[dict[str, Any]] = []
        for row in _rows(db, f"""
            SELECT r.plant_id::text, r.paper_id::text, r.stock_status, r.physical_form, r.gsm, r.bf,
                   {_AGE_SQL.format(d='r.inward_date')} AS age_b,
                   COUNT(*), SUM(r.current_weight_kg),
                   SUM(CASE WHEN r.unit_cost > 0 THEN r.current_weight_kg ELSE 0 END),
                   SUM(CASE WHEN r.unit_cost > 0 THEN r.current_weight_kg * r.unit_cost ELSE 0 END),
                   COUNT(*) FILTER (WHERE NOT COALESCE(r.unit_cost, 0) > 0),
                   COUNT(*) FILTER (WHERE r.location_id IS NULL),
                   SUM(CASE WHEN r.location_id IS NULL THEN r.current_weight_kg ELSE 0 END),
                   COUNT(*) FILTER (WHERE r.stock_status = 'QC_HOLD' AND r.created_at < :cut_qc),
                   SUM(CASE WHEN r.stock_status = 'QC_HOLD' AND r.created_at < :cut_qc THEN r.current_weight_kg ELSE 0 END),
                   COUNT(*) FILTER (WHERE r.inward_date < :today - {STALE_DAYS} AND (m.last_move IS NULL OR m.last_move < :cut_stale)),
                   SUM(CASE WHEN r.inward_date < :today - {STALE_DAYS} AND (m.last_move IS NULL OR m.last_move < :cut_stale) THEN r.current_weight_kg ELSE 0 END),
                   SUM(CASE WHEN r.inward_date < :today - {STALE_DAYS} AND (m.last_move IS NULL OR m.last_move < :cut_stale) AND r.unit_cost > 0 THEN r.current_weight_kg * r.unit_cost ELSE 0 END),
                   SUM(CASE WHEN r.inward_date < :today - {STALE_DAYS} AND (m.last_move IS NULL OR m.last_move < :cut_stale) AND NOT COALESCE(r.unit_cost, 0) > 0 THEN r.current_weight_kg ELSE 0 END)
            FROM paper_reels r
            LEFT JOIN (
                SELECT e.reel_id, MAX(e.timestamp) AS last_move FROM reel_scan_events e
                WHERE e.event_type = 'MOVE_SCAN' AND e.plant_id::text = ANY(:plants) GROUP BY e.reel_id
            ) m ON m.reel_id = r.id
            WHERE r.plant_id::text = ANY(:plants) AND r.status = 'IN_STOCK' AND r.current_weight_kg > 0
              AND r.stock_status NOT IN ('SCRAP', 'RETURNED')
            GROUP BY 1, 2, 3, 4, 5, 6, 7""", {**p, "cut_qc": cut_qc, "cut_stale": cut_stale}):
            self.reel_cells.append({
                "plant_id": row[0], "item_id": row[1], "status": row[2], "form": str(row[3] or "REEL").upper(),
                "gsm": row[4], "bf": row[5], "age_b": int(row[6]), "count": int(row[7]), "kg": _f(row[8]),
                "own_kg": _f(row[9]), "own_value": _f(row[10]), "no_own_cost": int(row[11]),
                "noloc_count": int(row[12]), "noloc_kg": _f(row[13]),
                "qc_old_count": int(row[14]), "qc_old_kg": _f(row[15]),
                "stale_count": int(row[16]), "stale_kg": _f(row[17]), "stale_own_value": _f(row[18]),
                "stale_no_own_kg": _f(row[19]),
            })

        # Bulk items: ledger balance by state (the same source as get_usable_item_qty).
        self.ledger: dict[tuple[str, str], dict[str, float]] = {}
        for row in _rows(db, """
            SELECT t.plant_id, t.item_id::text, t.stock_status, SUM(t.qty_change)
            FROM stock_transaction t JOIN item_master i ON i.id = t.item_id
            WHERE t.plant_id = ANY(:plants) AND i.tracking_mode::text <> 'REEL'
            GROUP BY 1, 2, 3""", p):
            self.ledger.setdefault((row[0], row[1]), {})[str(row[2] or "UNRESTRICTED").upper()] = _f(row[3])

        # Bulk lots with stock, grouped by item, rack, state, age and whether the lot has its own cost.
        self.batch_cells: list[dict[str, Any]] = []
        for row in _rows(db, f"""
            SELECT b.plant_id, b.item_id::text, b.location_id::text, b.stock_status,
                   {_AGE_SQL.format(d=_BATCH_DAY)} AS age_b, (b.unit_cost > 0) AS has_cost,
                   COUNT(*), SUM(bal.qty), SUM(CASE WHEN b.unit_cost > 0 THEN bal.qty * b.unit_cost ELSE 0 END)
            FROM stock_batch b
            JOIN (
                SELECT batch_id, SUM(qty_change) AS qty FROM stock_transaction
                WHERE plant_id = ANY(:plants) AND batch_id IS NOT NULL GROUP BY batch_id
            ) bal ON bal.batch_id = b.id
            JOIN item_master i ON i.id = b.item_id
            WHERE b.plant_id = ANY(:plants) AND bal.qty > 0.0005 AND i.tracking_mode::text <> 'REEL'
              AND b.stock_status NOT IN ('SCRAP', 'RETURNED')
            GROUP BY 1, 2, 3, 4, 5, 6""", p):
            self.batch_cells.append({
                "plant_id": row[0], "item_id": row[1], "location_id": row[2], "status": row[3],
                "age_b": int(row[4]), "has_cost": bool(row[5]), "count": int(row[6]), "qty": _f(row[7]),
                "own_value": _f(row[8]),
            })

        self.reserved: dict[tuple[str, str], float] = {}
        for row in _rows(db, """
            SELECT plant_id, item_id::text, SUM(reserved_qty - consumed_qty) FROM reservations
            WHERE plant_id = ANY(:plants) AND status::text = 'ACTIVE' GROUP BY 1, 2""", p):
            self.reserved[(row[0], row[1])] = max(0.0, _f(row[2]))

        self.policies: dict[tuple[str, str], tuple[float, float]] = {}
        for row in _rows(db, """
            SELECT DISTINCT ON (plant_id, item_id) plant_id, item_id::text, reorder_point_kg, safety_stock_kg
            FROM stock_alert_policies
            WHERE plant_id = ANY(:plants) AND status = 'ACTIVE' AND item_id IS NOT NULL
            ORDER BY plant_id, item_id, version DESC""", p):
            self.policies[(row[0], row[1])] = (_f(row[2]), _f(row[3]))

        need_use = bool(sections & {"tiles", "grades", "attention", "other_materials", "plants"})
        self.issued_30d: dict[tuple[str, str], float] = {}
        if need_use:
            for row in _rows(db, f"""
                SELECT ri.plant_id::text, r.paper_id::text, SUM({_REEL_ISSUE_KG})
                FROM reel_issues ri JOIN paper_reels r ON r.id = ri.reel_id
                WHERE ri.plant_id::text = ANY(:plants) AND ri.issue_date > :today - 30 AND ri.issue_date <= :today
                GROUP BY 1, 2""", p):
                key = (row[0], row[1])
                self.issued_30d[key] = self.issued_30d.get(key, 0.0) + _f(row[2])
            for row in _rows(db, """
                SELECT t.plant_id, t.item_id::text, -SUM(t.qty_change)
                FROM stock_transaction t
                WHERE t.plant_id = ANY(:plants) AND t.transaction_type::text IN ('ISSUE_PRODUCTION', 'PRODUCTION_RETURN')
                  AND COALESCE(t.effective_date, t.created_at::date) > :today - 30
                  AND COALESCE(t.effective_date, t.created_at::date) <= :today
                GROUP BY 1, 2""", p):
                key = (row[0], row[1])
                self.issued_30d[key] = self.issued_30d.get(key, 0.0) + max(0.0, _f(row[2]))

        need_po = bool(sections & {"tiles", "attention", "flow", "plants", "grades"})
        self.arrivals: list[dict[str, Any]] = []
        if need_po:
            open_lines = _rows(db, """
                SELECT o.plant_id, o.id::text, o.po_no, o.expected_date, l.id::text, l.item_id::text,
                       l.qty_ordered - l.qty_received - COALESCE(l.qty_short_closed, 0)
                FROM purchase_order_lines l JOIN purchase_orders o ON o.id = l.purchase_order_id
                WHERE o.plant_id = ANY(:plants) AND o.status IN ('APPROVED', 'PARTIALLY_RECEIVED')
                  AND l.line_status IN ('OPEN', 'PARTIAL')
                  AND l.qty_ordered - l.qty_received - COALESCE(l.qty_short_closed, 0) > 0.0005""", p)
            schedules: dict[str, list[tuple[Optional[date], float]]] = {}
            for row in _rows(db, """
                SELECT s.purchase_order_line_id::text, s.current_expected_date,
                       s.scheduled_qty - COALESCE(s.cancelled_qty, 0) - COALESCE(a.alloc, 0)
                FROM purchase_line_schedules s
                JOIN purchase_order_lines l ON l.id = s.purchase_order_line_id
                JOIN purchase_orders o ON o.id = l.purchase_order_id
                LEFT JOIN (SELECT schedule_id, SUM(allocated_qty) AS alloc FROM receipt_schedule_allocations GROUP BY schedule_id) a
                       ON a.schedule_id = s.id
                WHERE o.plant_id = ANY(:plants) AND o.status IN ('APPROVED', 'PARTIALLY_RECEIVED')
                  AND l.line_status IN ('OPEN', 'PARTIAL') AND s.confirmation_status <> 'CANCELLED'""", p):
                schedules.setdefault(row[0], []).append((_day(row[1]), _f(row[2])))
            for plant_id, po_id, po_no, expected, line_id, item_id, remaining in open_lines:
                for due, qty in allocate_po_arrivals(remaining, schedules.get(line_id, []), _day(expected)):
                    self.arrivals.append({"plant_id": plant_id, "po_id": po_id, "po_no": po_no, "item_id": item_id, "due": due, "qty": qty})

        self.light_reels: list[tuple[str, str, float]] = []
        self.qc_old_grns: list[str] = []
        if sections & {"attention"}:
            for row in _rows(db, """
                SELECT r.plant_id::text, r.reel_code, r.inward_weight_kg - r.actual_qty
                FROM paper_reels r
                LEFT JOIN plant_settings ps ON ps.plant_id = r.plant_id::text
                WHERE r.plant_id::text = ANY(:plants) AND r.status = 'IN_STOCK' AND r.current_weight_kg > 0
                  AND r.actual_qty IS NOT NULL
                  AND r.inward_weight_kg - r.actual_qty >= COALESCE(ps.weight_short_notify_kg, :notify)
                ORDER BY r.inward_weight_kg - r.actual_qty DESC""", {**p, "notify": DEFAULT_WEIGHT_NOTIFY_KG}):
                self.light_reels.append((row[0], row[1], _f(row[2])))
            self.qc_old_grns = [row[0] for row in _rows(db, """
                SELECT pr.grn_no FROM paper_reels r
                JOIN purchase_receipt_lines l ON l.id = r.purchase_receipt_line_id
                JOIN purchase_receipts pr ON pr.id = l.receipt_id
                WHERE r.plant_id::text = ANY(:plants) AND r.status = 'IN_STOCK' AND r.current_weight_kg > 0
                  AND r.stock_status = 'QC_HOLD' AND r.created_at < :cut_qc
                GROUP BY pr.grn_no ORDER BY MIN(r.created_at) LIMIT 4""", {**p, "cut_qc": cut_qc})]

    # -------- per-item stock, the base of value / low stock / grades / other materials

    def item_stock(self, plant_filter: Optional[str] = None) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}

        def cell(item_id: str, plant_id: str) -> dict[str, Any]:
            return out.setdefault(item_id, {
                "item_id": item_id, "plant_id": plant_id,
                "raw_usable": 0.0, "qc_pending": 0.0, "hold": 0.0, "on_hand": 0.0,
                "reels": 0, "coils": 0, "own_qty": 0.0, "own_value": 0.0, "no_own_cost_reels": 0,
                "states": {},
            })

        for c in self.reel_cells:
            if plant_filter and c["plant_id"] != plant_filter:
                continue
            bucket = status_bucket(c["status"])
            if bucket is None:
                continue
            row = cell(c["item_id"], c["plant_id"])
            row["raw_usable" if bucket == "usable" else bucket] += c["kg"]
            row["on_hand"] += c["kg"]
            row["coils" if c["form"] == "COIL" else "reels"] += c["count"]
            row["own_qty"] += c["own_kg"]
            row["own_value"] += c["own_value"]
            row["no_own_cost_reels"] += c["no_own_cost"]
            row["states"][str(c["status"]).upper()] = row["states"].get(str(c["status"]).upper(), 0.0) + c["kg"]
        for (plant_id, item_id), states in self.ledger.items():
            if plant_filter and plant_id != plant_filter:
                continue
            item = self.items.get(item_id)
            if item is None or item["tracking"] == "REEL":
                continue
            for status, qty in states.items():
                bucket = status_bucket(status)
                if bucket is None:
                    continue
                row = cell(item_id, plant_id)
                row["raw_usable" if bucket == "usable" else bucket] += qty
                row["on_hand"] += qty
                row["states"][status] = row["states"].get(status, 0.0) + qty
        for c in self.batch_cells:
            if plant_filter and c["plant_id"] != plant_filter:
                continue
            if c["has_cost"] and c["item_id"] in out:
                out[c["item_id"]]["own_qty"] += c["qty"]
                out[c["item_id"]]["own_value"] += c["own_value"]
        for item_id, row in out.items():
            item = self.items.get(item_id) or {}
            reserved = self.reserved.get((row["plant_id"], item_id), 0.0)
            row["usable"], row["reserved"] = split_usable(row["raw_usable"], reserved)
            # Value: own-cost stock at its own cost (never more than is on hand), the rest at the item cost.
            on_hand = max(0.0, row["on_hand"])
            own_qty = min(row["own_qty"], on_hand)
            own_value = row["own_value"] * (own_qty / row["own_qty"]) if row["own_qty"] > 0 else 0.0
            rest = max(0.0, on_hand - own_qty)
            item_cost = item.get("unit_cost")
            if item_cost:
                row["value_inr"] = own_value + rest * item_cost
                row["no_cost_qty"] = 0.0
                row["no_cost_reels"] = 0
            else:
                row["value_inr"] = own_value
                row["no_cost_qty"] = rest
                row["no_cost_reels"] = row["no_own_cost_reels"] if item.get("tracking") == "REEL" else 0
            row["per_day"] = use_per_day(self.issued_30d.get((row["plant_id"], item_id), 0.0))
        return out


# ---------------------------------------------------------------- the blocks

def _value_block(facts: _Facts, stock: dict[str, dict[str, Any]]) -> dict[str, Any]:
    by_type: dict[str, dict[str, Any]] = {key: {"type": key, "label": TYPE_LABELS[key], "value_inr": 0.0, "items": 0, "no_cost_items": 0} for key in TYPE_ORDER}
    no_cost_items: list[dict[str, Any]] = []
    counted = in_stock = no_cost_reels = 0
    total = 0.0
    for item_id, row in stock.items():
        if row["on_hand"] <= 0.0005:
            continue
        item = facts.items.get(item_id) or {"type": "OTHER", "item_code": None, "name": "Unknown item", "uom": "KG", "unit": "kg"}
        bucket = by_type[item["type"]]
        bucket["items"] += 1
        in_stock += 1
        if row["value_inr"] > 0:
            counted += 1
            bucket["value_inr"] += row["value_inr"]
            total += row["value_inr"]
        if row["no_cost_qty"] > 0.0005:
            bucket["no_cost_items"] += 1
            no_cost_reels += row["no_cost_reels"]
            no_cost_items.append({
                "item_id": item_id, "item_code": item.get("item_code"), "name": item.get("name"),
                "type": item["type"], "qty": round(row["no_cost_qty"], 2), "uom": item.get("uom"),
                "unit": item.get("unit"), "reels": row["no_cost_reels"], "plant_id": row["plant_id"],
            })
    no_cost_items.sort(key=lambda r: (TYPE_ORDER.index(r["type"]), str(r["name"] or "")))
    return {
        "total_inr": round(total, 2),
        "items_counted": counted,
        "items_in_stock": in_stock,
        "by_type": [{**row, "value_inr": round(row["value_inr"], 2)} for row in by_type.values() if row["items"] or row["value_inr"]],
        "no_cost": {"count": len(no_cost_items), "reels": no_cost_reels, "items": no_cost_items},
    }


def _low_stock_block(facts: _Facts, stock: dict[str, dict[str, Any]], plant_filter: Optional[str] = None) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    no_level = 0
    for item_id, item in facts.items.items():
        if plant_filter and item["plant_id"] != plant_filter:
            continue
        if not item["active"] or item["item_type"] == "TOOL":
            continue
        policy = facts.policies.get((item["plant_id"], item_id))
        level = resolve_reorder(policy[0] if policy else None, policy[1] if policy else None, item["reorder_level"], item["safety_stock"])
        if level is None:
            no_level += 1
            continue
        reorder, safety, source = level
        usable = (stock.get(item_id) or {}).get("usable", 0.0)
        severity = low_stock_severity(usable, reorder, safety)
        if severity is None:
            continue
        rows.append({
            "item_id": item_id, "item_code": item["item_code"], "name": item["name"], "type": item["type"],
            "uom": item["uom"], "unit": item["unit"], "usable_qty": round(usable, 2), "reorder_level": round(reorder, 2),
            "safety_stock": round(safety, 2), "severity": severity, "source": source, "plant_id": item["plant_id"],
        })
    rows.sort(key=lambda r: (0 if r["severity"] == "CRITICAL" else 1, r["usable_qty"] / r["reorder_level"] if r["reorder_level"] else 0, str(r["name"])))
    return {
        "count": len(rows),
        "critical": sum(1 for r in rows if r["severity"] == "CRITICAL"),
        "warning": sum(1 for r in rows if r["severity"] == "WARNING"),
        "no_reorder_level_count": no_level,
        "rows": rows,
    }


def _grades_block(facts: _Facts, stock: dict[str, dict[str, Any]], plant_filter: Optional[str] = None) -> list[dict[str, Any]]:
    grades: dict[str, dict[str, Any]] = {}
    gsm_seen: dict[str, set] = {}
    bf_seen: dict[str, set] = {}
    for item_id, item in facts.items.items():
        if item["type"] != "PAPER" or (plant_filter and item["plant_id"] != plant_filter):
            continue
        row = stock.get(item_id)
        policy = facts.policies.get((item["plant_id"], item_id))
        level = resolve_reorder(policy[0] if policy else None, policy[1] if policy else None, item["reorder_level"], item["safety_stock"])
        if row is None or row["on_hand"] <= 0.0005:
            if not level:
                continue  # a grade with nothing in stock and no reorder level has nothing to say
        g = grades.setdefault(item["grade"], {
            "grade": item["grade"], "gsm": None, "bf": None, "usable_kg": 0.0, "reserved_kg": 0.0,
            "qc_pending_kg": 0.0, "hold_kg": 0.0, "on_hand_kg": 0.0, "reorder_level_kg": None,
            "reels": 0, "coils": 0, "use_per_day_kg": 0.0, "cover_days": None, "below_reorder": False,
            "item_ids": [],
        })
        g["item_ids"].append(item_id)
        if level:
            g["reorder_level_kg"] = (g["reorder_level_kg"] or 0.0) + level[0]
        if row:
            g["usable_kg"] += row["usable"]
            g["reserved_kg"] += row["reserved"]
            g["qc_pending_kg"] += row["qc_pending"]
            g["hold_kg"] += row["hold"]
            g["on_hand_kg"] += row["on_hand"]
            g["reels"] += row["reels"]
            g["coils"] += row["coils"]
        g["use_per_day_kg"] += use_per_day(facts.issued_30d.get((item["plant_id"], item_id), 0.0))
    for c in facts.reel_cells:
        item = facts.items.get(c["item_id"])
        if not item or item["type"] != "PAPER" or (plant_filter and c["plant_id"] != plant_filter):
            continue
        if c["gsm"] is not None:
            gsm_seen.setdefault(item["grade"], set()).add(float(c["gsm"]))
        if c["bf"] is not None:
            bf_seen.setdefault(item["grade"], set()).add(float(c["bf"]))
    out = []
    for name, g in grades.items():
        gsm = gsm_seen.get(name) or set()
        bf = bf_seen.get(name) or set()
        g["gsm"] = next(iter(gsm)) if len(gsm) == 1 else None
        g["bf"] = next(iter(bf)) if len(bf) == 1 else None
        g["cover_days"] = cover_days(g["usable_kg"], g["use_per_day_kg"])
        g["below_reorder"] = bool(g["reorder_level_kg"] and g["usable_kg"] < g["reorder_level_kg"])
        for key in ("usable_kg", "reserved_kg", "qc_pending_kg", "hold_kg", "on_hand_kg", "use_per_day_kg"):
            g[key] = round(g[key], 2)
        if g["reorder_level_kg"] is not None:
            g["reorder_level_kg"] = round(g["reorder_level_kg"], 2)
        out.append(g)
    out.sort(key=lambda g: (-g["on_hand_kg"], g["grade"]))
    return out


def _tiles_for(facts: _Facts, stock: dict[str, dict[str, Any]], value: dict[str, Any], grades: list[dict[str, Any]], plant_filter: Optional[str] = None) -> dict[str, Any]:
    paper = [row for item_id, row in stock.items() if (facts.items.get(item_id) or {}).get("type") == "PAPER"]
    usable = sum((r["usable"] for r in paper), 0.0)
    reserved = sum((r["reserved"] for r in paper), 0.0)
    qc = sum((r["qc_pending"] for r in paper), 0.0)
    hold = sum((r["hold"] for r in paper), 0.0)
    per_day = 0.0 + sum(use_per_day(v) for (plant_id, item_id), v in facts.issued_30d.items()
                  if (facts.items.get(item_id) or {}).get("type") == "PAPER" and (not plant_filter or plant_id == plant_filter))
    qc_old = sum(c["qc_old_count"] for c in facts.reel_cells
                 if (facts.items.get(c["item_id"]) or {}).get("type") == "PAPER" and (not plant_filter or c["plant_id"] == plant_filter))
    paper_arrivals = [a for a in facts.arrivals if (facts.items.get(a["item_id"]) or {}).get("type") == "PAPER" and (not plant_filter or a["plant_id"] == plant_filter)]
    return {
        "value": {
            "total_inr": value["total_inr"], "items_counted": value["items_counted"],
            "items_in_stock": value["items_in_stock"], "no_cost_count": value["no_cost"]["count"],
        },
        "paper_on_hand": {
            "kg": round(sum((r["on_hand"] for r in paper), 0.0), 2),
            "reels": sum(r["reels"] for r in paper),
            "coils": sum(r["coils"] for r in paper),
            "grades": sum(1 for g in grades if g["on_hand_kg"] > 0),
        },
        "usable_now": {"kg": round(usable, 2), "reserved_kg": round(reserved, 2), "qc_pending_kg": round(qc, 2), "hold_kg": round(hold, 2)},
        "qc_or_held": {"kg": round(qc + hold, 2), "waiting_kg": round(qc, 2), "held_kg": round(hold, 2), "reels_waiting_over_2_days": qc_old},
        "coming_in_7_days": coming_in_window(paper_arrivals, facts.today),
        "paper_cover": {
            "days": cover_days(usable, per_day),
            "use_per_day_kg": round(per_day, 2),
            "grades_under_10_days": sum(1 for g in grades if g["cover_days"] is not None and g["cover_days"] < LOW_COVER_DAYS),
        },
    }


def _next_po(facts: _Facts, item_ids: Iterable[str]) -> Optional[dict[str, Any]]:
    wanted = set(item_ids)
    rows = [a for a in facts.arrivals if a["item_id"] in wanted and a["due"] is not None]
    if not rows:
        return None
    first = min(rows, key=lambda a: a["due"])
    qty = sum(a["qty"] for a in rows if a["po_id"] == first["po_id"] and a["due"] == first["due"])
    return {"po_id": first["po_id"], "po_no": first["po_no"], "due": first["due"], "qty": qty}


def _fmt(n: float) -> str:
    """en-IN grouping for words on the server (1,50,000)."""
    value = int(round(abs(float(n or 0))))
    digits = str(value)
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        digits = ",".join(parts + [tail])
    return ("-" if n < 0 and value else "") + digits


def _day_words(day: date) -> str:
    return f"{day.day} {day.strftime('%b')}"


def _po_words(nxt: Optional[dict[str, Any]], unit: str, today: date) -> str:
    if not nxt:
        return "nothing booked"
    when = f"overdue since {_day_words(nxt['due'])}" if nxt["due"] < today else f"due {_day_words(nxt['due'])}"
    return f"{_fmt(nxt['qty'])} {unit} {when} (PO {nxt['po_no']})"


def _inr_words(value: float) -> str:
    if value >= 1_00_000:
        return f"₹{value / 1_00_000:.1f} lakh"
    return f"₹{_fmt(value)}"


def _one_type(facts: _Facts, cells: Iterable[dict[str, Any]]) -> Optional[str]:
    """The material type of these reels when they are all one type (paper or parchment), else None."""
    kinds = {(facts.items.get(c["item_id"]) or {}).get("type") for c in cells}
    return next(iter(kinds)) if len(kinds) == 1 else None


def _attention_block(facts: _Facts, stock: dict[str, dict[str, Any]], value: dict[str, Any], low: dict[str, Any], grades: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    # Below reorder (every type), with cover and the next booked PO.
    for row in low["rows"][:6]:
        item_stock = stock.get(row["item_id"]) or {}
        cover = cover_days(row["usable_qty"], item_stock.get("per_day", 0.0))
        nxt = _next_po(facts, [row["item_id"]])
        bits = [f"{_fmt(row['usable_qty'])} of {_fmt(row['reorder_level'])} {row['unit']} usable"]
        if cover is not None:
            bits.append(f"{_fmt(cover)} days of cover")
        bits.append(_po_words(nxt, row["unit"], facts.today))
        out.append({
            "key": f"below_reorder:{row['item_id']}", "type": row["type"], "severity": "critical" if row["severity"] == "CRITICAL" else "warning",
            "title": f"{row['name']} is below reorder", "detail": " · ".join(bits),
            "href": f"/purchase/{nxt['po_id']}" if nxt else "/purchase/scheduler",
            "action": "Open PO" if nxt else "Plan a PO", "count": 1,
        })
    if low["count"] > 6:
        out.append({"key": "below_reorder:more", "type": None, "severity": "warning", "title": f"{low['count'] - 6} more items are below reorder",
                    "detail": "See every item below its reorder level.", "href": "/inventory/stock-alerts", "action": "Stock alerts", "count": low["count"] - 6})
    # Paper grades with under 10 days of cover that are not already listed as below reorder.
    for g in grades:
        if g["cover_days"] is None or g["cover_days"] >= LOW_COVER_DAYS or g["below_reorder"]:
            continue
        nxt = _next_po(facts, g["item_ids"])
        held = g["qc_pending_kg"] + g["hold_kg"]
        bits = [f"{_fmt(g['usable_kg'])} kg usable" + (f" ({_fmt(held)} waiting or on hold)" if held > 0 else "")]
        bits.append(_po_words(nxt, "kg", facts.today))
        out.append({
            "key": f"low_cover:{g['grade']}", "type": "PAPER", "severity": "critical", "title": f"{g['grade']}: {_fmt(g['cover_days'])} days of cover",
            "detail": " · ".join(bits), "href": f"/purchase/{nxt['po_id']}" if nxt else "/purchase/scheduler",
            "action": "Open PO" if nxt else "Plan a PO", "count": 1,
        })
    qc_cells = [c for c in facts.reel_cells if c["qc_old_count"]]
    qc_count = sum(c["qc_old_count"] for c in qc_cells)
    if qc_count:
        kg = sum(c["qc_old_kg"] for c in qc_cells)
        qc_type = _one_type(facts, qc_cells)
        grn = (" · GRN " + ", ".join(facts.qc_old_grns)) if facts.qc_old_grns else ""
        out.append({"key": "qc_waiting", "type": qc_type, "severity": "warning", "title": f"{_fmt(qc_count)} {'reel' if qc_count == 1 else 'reels'} waiting for QC over {QC_WAIT_DAYS} days",
                    "detail": f"{_fmt(kg)} kg{grn}", "href": "/quality/incoming", "action": "Incoming QC", "count": qc_count})
    stale = [c for c in facts.reel_cells if c["stale_count"]]
    stale_count = sum(c["stale_count"] for c in stale)
    if stale_count:
        kg = sum(c["stale_kg"] for c in stale)
        stale_type = _one_type(facts, stale)
        worth = 0.0
        by_grade: dict[str, int] = {}
        for c in stale:
            item = facts.items.get(c["item_id"]) or {}
            worth += c["stale_own_value"] + (c["stale_no_own_kg"] * item["unit_cost"] if item.get("unit_cost") else 0.0)
            by_grade[item.get("grade") or "Paper"] = by_grade.get(item.get("grade") or "Paper", 0) + c["stale_count"]
        top = ", ".join(f"{name} ×{n}" for name, n in sorted(by_grade.items(), key=lambda kv: -kv[1])[:3])
        out.append({"key": "not_moved_90", "type": stale_type, "severity": "warning", "title": f"{_fmt(stale_count)} {'reel' if stale_count == 1 else 'reels'} not moved in {STALE_DAYS}+ days",
                    "detail": " · ".join(x for x in [f"{_fmt(kg)} kg", _inr_words(worth) if worth > 0 else None, top] if x),
                    "href": "/reports/inventory", "action": "See reels", "count": stale_count})
    noloc_reels = sum(c["noloc_count"] for c in facts.reel_cells)
    noloc_reel_kg = sum(c["noloc_kg"] for c in facts.reel_cells)
    noloc_lots = sum(c["count"] for c in facts.batch_cells if not c["location_id"])
    noloc_by_unit: dict[str, float] = {"kg": noloc_reel_kg}
    for c in facts.batch_cells:
        if not c["location_id"]:
            unit = (facts.items.get(c["item_id"]) or {}).get("unit") or "units"
            noloc_by_unit[unit] = noloc_by_unit.get(unit, 0.0) + c["qty"]
    if noloc_reels or noloc_lots:
        n = noloc_reels + noloc_lots
        amounts = " and ".join(f"{_fmt(qty)} {unit}" for unit, qty in noloc_by_unit.items() if qty > 0.0005) or "Stock"
        out.append({"key": "no_rack", "type": None, "severity": "info", "title": f"{_fmt(n)} {'lot has' if n == 1 else 'lots have'} no rack",
                    "detail": f"{amounts} without a location", "href": "/inventory/locations", "action": "Put away", "count": n})
    if value["no_cost"]["count"]:
        names = [str(r["name"]) for r in value["no_cost"]["items"][:3]]
        more = value["no_cost"]["count"] - len(names)
        n = value["no_cost"]["count"]
        out.append({"key": "no_cost", "type": None, "severity": "warning", "title": f"{_fmt(n)} {'item has' if n == 1 else 'items have'} no cost",
                    "detail": ", ".join(names) + (f" and {more} more" if more > 0 else "") + "; left out of the stock value",
                    "href": "/inventory/rm-costing", "action": "RM costing", "count": n})
    if facts.light_reels:
        n = len(facts.light_reels)
        codes = ", ".join(code for _, code, _ in facts.light_reels[:3]) + (f" and {n - 3} more" if n > 3 else "")
        out.append({"key": "lighter_than_bill", "type": "PAPER", "severity": "critical", "title": f"{_fmt(n)} {'reel weighs' if n == 1 else 'reels weigh'} less than the bill",
                    "detail": f"{codes} · {_fmt(sum(short for _, _, short in facts.light_reels))} kg short in all", "href": "/purchase/discrepancies",
                    "action": "Review", "count": n})
    return out


def _health_block(tiles: dict[str, Any]) -> dict[str, Any]:
    u = tiles["usable_now"]
    return {"usable_kg": u["kg"], "reserved_kg": u["reserved_kg"], "qc_pending_kg": u["qc_pending_kg"], "hold_kg": u["hold_kg"]}


def _age_block(facts: _Facts) -> list[dict[str, Any]]:
    kg = [0.0] * 4
    worth = [0.0] * 4
    for c in facts.reel_cells:
        item = facts.items.get(c["item_id"]) or {}
        if item.get("type") != "PAPER" or status_bucket(c["status"]) is None:
            continue
        kg[c["age_b"]] += c["kg"]
        worth[c["age_b"]] += c["own_value"] + ((c["kg"] - c["own_kg"]) * item["unit_cost"] if item.get("unit_cost") else 0.0)
    for c in facts.batch_cells:
        item = facts.items.get(c["item_id"]) or {}
        if item.get("type") != "PAPER":
            continue
        kg[c["age_b"]] += c["qty"]
        worth[c["age_b"]] += c["own_value"] if c["has_cost"] else (c["qty"] * item["unit_cost"] if item.get("unit_cost") else 0.0)
    return [{"bucket": AGE_LABELS[i], "kg": round(kg[i], 2), "value_inr": round(worth[i], 2)} for i in range(4)]


def _flow_block(db: Session, facts: _Facts) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    this_week = week_start(facts.today)
    first = this_week - timedelta(days=28)
    weeks = [first + timedelta(days=7 * i) for i in range(5)]
    received = {w: 0.0 for w in weeks}
    issued = {w: 0.0 for w in weeks}
    p = {"plants": facts.plants, "from": first, "today": facts.today}
    for wk, kg in _rows(db, """
        SELECT date_trunc('week', r.inward_date)::date, SUM(r.inward_weight_kg)
        FROM paper_reels r JOIN item_master i ON i.id = r.paper_id
        WHERE r.plant_id::text = ANY(:plants) AND i.type::text = 'RAW_PAPER' AND r.purchase_receipt_line_id IS NOT NULL
          AND r.inward_date >= :from AND r.inward_date <= :today
        GROUP BY 1""", p):
        if _day(wk) in received:
            received[_day(wk)] += _f(kg)
    for wk, kg in _rows(db, f"""
        SELECT date_trunc('week', ri.issue_date)::date, SUM({_REEL_ISSUE_KG})
        FROM reel_issues ri JOIN paper_reels r ON r.id = ri.reel_id JOIN item_master i ON i.id = r.paper_id
        WHERE ri.plant_id::text = ANY(:plants) AND i.type::text = 'RAW_PAPER' AND ri.issue_date >= :from AND ri.issue_date <= :today
        GROUP BY 1""", p):
        if _day(wk) in issued:
            issued[_day(wk)] += _f(kg)
    for wk, kind, qty in _rows(db, """
        SELECT date_trunc('week', COALESCE(t.effective_date, t.created_at::date))::date, t.transaction_type::text, SUM(t.qty_change)
        FROM stock_transaction t JOIN item_master i ON i.id = t.item_id
        WHERE t.plant_id = ANY(:plants) AND i.type::text = 'RAW_PAPER'
          AND t.transaction_type::text IN ('INWARD', 'ISSUE_PRODUCTION', 'PRODUCTION_RETURN')
          AND COALESCE(t.effective_date, t.created_at::date) >= :from AND COALESCE(t.effective_date, t.created_at::date) <= :today
        GROUP BY 1, 2""", p):
        w = _day(wk)
        if w not in received:
            continue
        if kind == "INWARD":
            received[w] += _f(qty)
        else:
            issued[w] -= _f(qty)
    flow = [{
        "week_start": w.isoformat(), "label": "This week so far" if w == this_week else week_label(w),
        "received_kg": round(received[w], 2), "issued_kg": round(max(0.0, issued[w]), 2),
    } for w in weeks]
    next_week = this_week + timedelta(days=7)
    paper = [a for a in facts.arrivals if (facts.items.get(a["item_id"]) or {}).get("type") == "PAPER" and a["due"] is not None]
    expected = [
        {"label": "This week", "kg": round(sum((a["qty"] for a in paper if a["due"] < next_week), 0.0), 2),
         "overdue_kg": round(sum((a["qty"] for a in paper if a["due"] < facts.today), 0.0), 2)},
        {"label": "Next week", "kg": round(sum((a["qty"] for a in paper if next_week <= a["due"] < next_week + timedelta(days=7)), 0.0), 2), "overdue_kg": 0.0},
    ]
    return flow, expected


def _other_materials_block(facts: _Facts, stock: dict[str, dict[str, Any]], low: dict[str, Any]) -> list[dict[str, Any]]:
    low_ids = {r["item_id"] for r in low["rows"]}
    cards: dict[str, dict[str, Any]] = {}
    for item_id, row in stock.items():
        item = facts.items.get(item_id)
        if not item or item["type"] == "PAPER" or row["on_hand"] <= 0.0005:
            continue
        card = cards.setdefault(item["type"], {"type": item["type"], "label": TYPE_LABELS[item["type"]], "units": set(), "lines": [], "rolls": 0, "facts": {}})
        card["units"].add(item["unit"])
        card["rolls"] += row["reels"] + row["coils"]
        card["lines"].append({
            "item_id": item_id, "name": item["name"], "qty": round(row["on_hand"], 2), "usable_qty": round(row["usable"], 2),
            "unit": item["unit"], "cover_days": cover_days(row["usable"], row["per_day"]), "low": item_id in low_ids,
        })
        if item["type"] == "FINISHED_GOODS":
            facts_row = card["facts"]
            states = row["states"]
            facts_row.setdefault(item["unit"], {"ready": 0.0, "final_qc": 0.0, "staged": 0.0})
            facts_row[item["unit"]]["ready"] += row["usable"]
            facts_row[item["unit"]]["final_qc"] += states.get("QC_HOLD", 0.0)
            facts_row[item["unit"]]["staged"] += states.get("DISPATCH_STAGING", 0.0)
    out = []
    for key in TYPE_ORDER:
        card = cards.get(key)
        if not card:
            continue
        units = sorted(card["units"])
        lines = sorted(card["lines"], key=lambda r: (not r["low"], -(r["qty"] or 0)))
        notes: list[dict[str, Any]] = []
        if key == "PARCHMENT" and card["rolls"]:
            notes.append({"label": "Rolls in stock", "value": card["rolls"], "unit": "rolls"})
        if key == "FINISHED_GOODS":
            for unit, f in card["facts"].items():
                notes.append({"label": "Ready to dispatch", "value": round(f["ready"], 2), "unit": unit})
                if f["final_qc"] > 0:
                    notes.append({"label": "Waiting for final QC", "value": round(f["final_qc"], 2), "unit": unit})
                if f["staged"] > 0:
                    notes.append({"label": "Staged for dispatch", "value": round(f["staged"], 2), "unit": unit})
        out.append({
            "type": key, "label": card["label"],
            "unit": units[0] if len(units) == 1 else None,
            "units": units,
            # One unit only: kg and pcs are never added together.
            "total_qty": round(sum(line["qty"] for line in lines), 2) if len(units) == 1 else None,
            "totals_by_unit": [{"unit": u, "qty": round(sum(line["qty"] for line in lines if line["unit"] == u), 2)} for u in units],
            "low_count": sum(1 for line in lines if line["low"]),
            "line_count": len(lines),
            "notes": notes,
            "lines": lines[:8],
        })
    return out


def _racks_block(db: Session, facts: _Facts) -> list[dict[str, Any]]:
    locations = _rows(db, """
        SELECT id::text, plant_id, code, name, purpose FROM inventory_locations
        WHERE plant_id = ANY(:plants) AND COALESCE(active::text, 'true') = 'true'
        ORDER BY plant_id, code""", {"plants": facts.plants})
    reel_load = {row[0]: (int(row[1]), _f(row[2])) for row in _rows(db, """
        SELECT r.location_id::text, COUNT(*), SUM(r.current_weight_kg) FROM paper_reels r
        WHERE r.plant_id::text = ANY(:plants) AND r.status = 'IN_STOCK' AND r.current_weight_kg > 0
          AND r.stock_status NOT IN ('SCRAP', 'RETURNED') AND r.location_id IS NOT NULL
        GROUP BY 1""", {"plants": facts.plants})}
    lot_load: dict[str, dict[str, float]] = {}
    for c in facts.batch_cells:
        if not c["location_id"]:
            continue
        item = facts.items.get(c["item_id"]) or {}
        slot = lot_load.setdefault(c["location_id"], {"lots": 0, "kg": 0.0, "pcs": 0.0})
        slot["lots"] += c["count"]
        if item.get("uom") == "KG":
            slot["kg"] += c["qty"]
        elif item.get("uom") == "PCS":
            slot["pcs"] += c["qty"]
    rows = []
    for loc_id, plant_id, code, name, purpose in locations:
        reels, reel_kg = reel_load.get(loc_id, (0, 0.0))
        lots = lot_load.get(loc_id, {"lots": 0, "kg": 0.0, "pcs": 0.0})
        rows.append({
            "location_id": loc_id, "plant_id": plant_id, "code": code, "name": name, "purpose": purpose,
            # No rack has a usual load set in the masters yet, so "how full" cannot be worked out: null.
            "fill_percent": None,
            "kg": round(reel_kg + lots["kg"], 2), "pcs": round(lots["pcs"], 2), "reels": reels, "lots": int(lots["lots"]),
        })
    heaviest = max((r["kg"] for r in rows), default=0.0)
    for r in rows:
        r["share_of_fullest_percent"] = round(r["kg"] / heaviest * 100, 1) if heaviest > 0 else 0.0
    return rows


_MOVE_WORD = {
    "INWARD": "Received", "ISSUE_PRODUCTION": "Issued to floor", "PRODUCTION_RETURN": "Returned from floor",
    "FG_INWARD": "Packed · finished goods in", "DISPATCH": "Dispatched", "MOVE": "Moved", "OPENING": "Opening stock",
    "ADJUSTMENT": "Correction",
}
_SECTION_WORD = {"SLITTING_SECTION": "slitting", "WINDER_SECTION": "winders"}


def _movements_block(db: Session, facts: _Facts) -> list[dict[str, Any]]:
    p = {"plants": facts.plants}
    moves: list[dict[str, Any]] = []
    for at, kind, item_id, qty, grn, job, dispatch, voucher, doc, box, receipt_id in _rows(db, """
        SELECT t.created_at, t.transaction_type::text, t.item_id::text, t.qty_change,
               t.movement_metadata->>'grn_no', t.movement_metadata->>'job_card_no', t.movement_metadata->>'dispatch_ref',
               t.movement_metadata->>'voucher_no', t.movement_metadata->>'document_no', t.movement_metadata->>'box_code',
               t.movement_metadata->>'receipt_id'
        FROM stock_transaction t WHERE t.plant_id = ANY(:plants)
        ORDER BY t.created_at DESC LIMIT 20""", p):
        item = facts.items.get(item_id) or {}
        document = None
        href = f"/inventory/ledger?item_id={item_id}"
        if grn:
            document = f"GRN {grn}"
            if receipt_id:
                href = f"/purchase/receipts/{receipt_id}"
        elif job:
            document = f"Job card {job}"
        elif dispatch:
            document = f"Dispatch {dispatch}"
        elif voucher or doc:
            document = str(voucher or doc)
        elif box:
            document = f"Box {box}"
        moves.append({
            "at": _iso_utc(at), "_sort": at, "kind": kind, "what": f"{_MOVE_WORD.get(kind, kind.replace('_', ' ').capitalize())} · {item.get('name') or 'item'}",
            "item": item.get("name"), "item_id": item_id, "type": item.get("type", "OTHER"), "qty": round(_f(qty), 2),
            "unit": item.get("unit") or "", "document": document, "href": href,
        })
    for at, item_id, kg, reels, grn, receipt_id in _rows(db, """
        SELECT MIN(r.created_at), r.paper_id::text, SUM(r.inward_weight_kg), COUNT(*), MIN(pr.grn_no), MIN(pr.id::text)
        FROM paper_reels r
        LEFT JOIN purchase_receipt_lines l ON l.id = r.purchase_receipt_line_id
        LEFT JOIN purchase_receipts pr ON pr.id = l.receipt_id
        WHERE r.plant_id::text = ANY(:plants)
        GROUP BY COALESCE(r.purchase_receipt_line_id::text, r.paper_id::text || r.inward_date::text), r.paper_id
        ORDER BY MIN(r.created_at) DESC LIMIT 20""", p):
        item = facts.items.get(item_id) or {}
        moves.append({
            "at": _iso_utc(at), "_sort": at, "kind": "REEL_INWARD",
            "what": f"Received · {item.get('name') or 'paper'} · {_fmt(reels)} {'reel' if int(reels) == 1 else 'reels'}",
            "item": item.get("name"), "item_id": item_id, "type": item.get("type", "PAPER"), "qty": round(_f(kg), 2), "unit": "kg",
            "document": f"GRN {grn}" if grn else "Opening stock",
            "href": f"/purchase/receipts/{receipt_id}" if receipt_id else f"/inventory/ledger?item_id={item_id}",
        })
    for at, item_id, kg, reels, section, first_code in _rows(db, f"""
        SELECT MAX(ri.created_at), MIN(r.paper_id::text), SUM({_REEL_ISSUE_KG}), COUNT(*),
               MIN(ri.issue_section), MIN(r.reel_code)
        FROM reel_issues ri JOIN paper_reels r ON r.id = ri.reel_id
        WHERE ri.plant_id::text = ANY(:plants)
        GROUP BY COALESCE(ri.request_id, ri.id)
        ORDER BY MAX(ri.created_at) DESC LIMIT 20""", p):
        item = facts.items.get(item_id) or {}
        where = _SECTION_WORD.get(str(section or "").upper(), "the floor")
        moves.append({
            "at": _iso_utc(at), "_sort": at, "kind": "REEL_ISSUE",
            "what": f"Issued to {where} · {item.get('name') or 'paper'}",
            "item": item.get("name"), "item_id": item_id, "type": item.get("type", "PAPER"),
            "qty": -round(_f(kg), 2) if _f(kg) > 0 else 0.0, "unit": "kg",
            "document": f"{first_code}" + (f" + {int(reels) - 1} more" if int(reels) > 1 else ""),
            "href": "/inventory/issue-history",
        })
    moves.sort(key=lambda m: m["_sort"] or datetime.min, reverse=True)
    for m in moves:
        m.pop("_sort", None)
    return moves[:20]


# ---------------------------------------------------------------- the call

def build_stock_summary(
    db: Session,
    plants: list[str],
    *,
    scope_all: bool,
    sections: Optional[set[str]] = None,
    now_utc: Optional[datetime] = None,
) -> dict[str, Any]:
    wanted = set(sections or SECTIONS)
    now = now_utc or datetime.now(timezone.utc)
    today = now.astimezone(IST).date()
    facts = _Facts(db, plants, today, now, wanted)
    stock = facts.item_stock()

    out: dict[str, Any] = {
        "calculated_at": now.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        "plant_scope": "ALL" if scope_all else plants[0],
        "plant_ids": plants,
        "today": today.isoformat(),
        "sections": sorted(wanted),
    }
    value = _value_block(facts, stock)
    low = _low_stock_block(facts, stock)
    if "value" in wanted:
        out["value"] = value
    if "low_stock" in wanted:
        out["low_stock"] = low
    needs_grades = bool(wanted & {"grades", "tiles", "attention", "plants"})
    grades = _grades_block(facts, stock) if needs_grades else []
    tiles = _tiles_for(facts, stock, value, grades) if wanted & {"tiles", "health", "plants"} else None
    if "grades" in wanted:
        out["grades"] = grades
    if "tiles" in wanted and tiles is not None:
        out["tiles"] = tiles
    if "attention" in wanted:
        out["attention"] = _attention_block(facts, stock, value, low, grades)
    if "flow" in wanted:
        out["flow_weeks"], out["expected"] = _flow_block(db, facts)
    if "health" in wanted and tiles is not None:
        out["health"] = _health_block(tiles)
    if "age" in wanted:
        out["age"] = _age_block(facts)
    if "other_materials" in wanted:
        out["other_materials"] = _other_materials_block(facts, stock, low)
    if "racks" in wanted:
        out["racks"] = _racks_block(db, facts)
    if "movements" in wanted:
        out["movements"] = _movements_block(db, facts)
    if "movers" in wanted:  # 30 Nov Reports R4 (decision 5): Inventory intelligence's movers, on Stock overview
        from .stock_movers import movers_block

        out["movers"] = movers_block(db, facts.items, stock, plants, today)
    if scope_all and "plants" in wanted:
        per_plant = []
        for plant_id in plants:
            p_stock = facts.item_stock(plant_id)
            p_value = _value_block(facts, p_stock)
            p_grades = _grades_block(facts, p_stock, plant_id)
            p_low = _low_stock_block(facts, p_stock, plant_id)
            per_plant.append({
                "plant_id": plant_id,
                "tiles": _tiles_for(facts, p_stock, p_value, p_grades, plant_id),
                "low_stock_count": p_low["count"],
                "no_reorder_level_count": p_low["no_reorder_level_count"],
            })
        out["plants"] = per_plant
        if "tiles" in wanted:
            # The All-plants tiles are the per-plant tiles added up, so the plant column always adds to the
            # total; grades are counted once by name (the merged grade table) and cover is worked out again.
            merged = add_up_tiles([row["tiles"] for row in per_plant], {g["grade"] for g in grades if g["on_hand_kg"] > 0})
            merged["paper_cover"]["grades_under_10_days"] = tiles["paper_cover"]["grades_under_10_days"] if tiles else 0
            out["tiles"] = merged
    return out
