"""Reports from the owning services' summaries (30 Nov 2026, Stream E: real numbers).

What changed from the old snapshot (one call per job card, per order and per order timeline, lists cut at
100 or 500, errors read as 0):
- Each figure comes from the service that owns it, counted by its database with no cut-off
  (production ``/analytics-feed/production``, sales ``/analytics-feed/sales``, stock ``/stock/summary``).
- Parts are fetched side by side and cached for two minutes (``src.feeds``).
- A part that fails is named in ``meta.parts`` with its reason and its figures are ``None`` (never 0).
- Period figures (OTIF, closed orders, lead time, dispatch, output, inspections) follow the dates asked for.
- Stock value is ₹ only, split by type, with items that have no cost listed instead of counted as ₹0.
- Low stock is below the reorder level by the stock-alert rules; no reorder level is never low.
- Machine use = run hours logged ÷ available shift hours of that machine (one definition everywhere).
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any, Iterable, Optional

from concurrent.futures import ThreadPoolExecutor

from src.feeds import PART_TIMEOUT_SECONDS, Part, fetch_parts, fetch_plants
from src import floor_report  # 30 Nov Reports R3 (Floor)
from src.utils import scope_plant_ids

SHIFT_HOURS_PER_DAY = 24.0  # two 12-hour shifts (A 08:00–20:00, B 20:00–08:00)
FLOOR_STAGE_WORDS = {"SLITTING": "Slitting", "WINDER": "Winding", "OVEN": "Oven", "PROCESS": "Process", "PACKING": "Packing"}
STAGE_KEYS = ("slitting_qty", "winder_qty", "oven_qty", "process_qty", "packing_qty")

REPORT_PARTS: dict[str, list[str]] = {
    "production": ["prod", "machines"],
    "sales": ["sales", "customers"],
    "quality": ["prod"],
    "dispatch": ["sales", "ready"],
    "inventory": ["stock", "ready"],
    "plants": ["prod", "sales", "stock", "ready"],
    "exceptions": ["prod", "sales", "customers", "stock", "flagged"],
    "variance": ["close", "prod"],
    "owner_pack": ["prod", "sales", "stock", "ready", "flagged", "machines", "customers", "close"],
}


# ── small helpers ───────────────────────────────────────────────────────────────────────────


def parse_day(value: Optional[str], fallback: date) -> date:
    if not value:
        return fallback
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return fallback


def normalize_granularity(value: Optional[str]) -> str:
    normalized = str(value or "day").strip().lower()
    return normalized if normalized in {"day", "week", "month"} else "day"


def bucket_key(day_value: date, granularity: str) -> str:
    if granularity == "week":
        return (day_value - timedelta(days=day_value.weekday())).isoformat()
    if granularity == "month":
        return f"{day_value.year:04d}-{day_value.month:02d}"
    return day_value.isoformat()


def bucket_labels(start: date, end: date, granularity: str) -> list[str]:
    labels: list[str] = []
    cursor = start
    while cursor <= end:
        label = bucket_key(cursor, granularity)
        if not labels or labels[-1] != label:
            labels.append(label)
        cursor += timedelta(days=1)
    return labels


def bucketise(rows: Iterable[dict[str, Any]], start: date, end: date, granularity: str, keys: Iterable[str]) -> list[dict[str, Any]]:
    """Daily rows ({date, key: n}) summed into the chosen buckets, every bucket present."""
    keys = list(keys)
    series = {label: {"bucket": label, **{key: 0 for key in keys}} for label in bucket_labels(start, end, granularity)}
    for row in rows:
        try:
            day = date.fromisoformat(str(row.get("date"))[:10])
        except ValueError:
            continue
        if day < start or day > end:
            continue
        bucket = series.get(bucket_key(day, granularity))
        if bucket is None:
            continue
        for key in keys:
            value = row.get(key)
            if isinstance(value, (int, float)):
                bucket[key] = round(bucket[key] + value, 2)
    return list(series.values())


def pct(part: float, whole: float, digits: int = 1) -> Optional[float]:
    return round(part * 100.0 / whole, digits) if whole else None


def _sum(values: Iterable[Any]) -> float:
    """Sum keeping whole numbers whole (counts stay 23, not 23.0)."""
    items = [value for value in values if isinstance(value, (int, float)) and not isinstance(value, bool)]
    if all(isinstance(value, int) for value in items):
        return sum(items)
    return round(sum(float(value) for value in items), 2)


def available_hours(start: date, end: date, today: date) -> float:
    """Shift hours a machine was available in the period (days up to today × 24 h of two shifts)."""
    last = min(end, today)
    if last < start:
        return 0.0
    return ((last - start).days + 1) * SHIFT_HOURS_PER_DAY


def machine_use_rows(machines_by_plant: dict[str, list[dict[str, Any]]], floor_by_plant: dict[str, dict[str, Any]], start: date, end: date, today: date) -> list[dict[str, Any]]:
    """Machine use = run hours logged ÷ available shift hours of that machine. Pure (unit-tested)."""
    hours = available_hours(start, end, today)
    rows: list[dict[str, Any]] = []
    for plant_id, floor in floor_by_plant.items():
        logged = {str(row.get("machine_id")): row for row in (floor or {}).get("machines") or []}
        known = set()
        for machine in machines_by_plant.get(plant_id) or []:
            machine_id = str(machine.get("id") or "")
            if not machine_id or machine.get("is_active") is False or machine.get("active") is False:
                continue
            known.add(machine_id)
            row = logged.get(machine_id) or {}
            run_hours = float(row.get("run_hours") or 0.0)
            rows.append({
                "machine_id": machine_id, "machine_code": machine.get("code") or machine_id[:8], "machine_name": machine.get("name") or machine.get("code"),
                "plant_id": plant_id, "stage": row.get("stage") or str(machine.get("department") or "").upper(), "department": machine.get("department"),
                "run_hours": round(run_hours, 2), "available_hours": hours, "utilization_percent": pct(run_hours, hours) if hours else None,
                "runs": int(row.get("runs") or 0), "untimed_runs": int(row.get("untimed_runs") or 0), "good": int(row.get("good") or 0),
                "made": int(row.get("made") or 0), "rejected": int(row.get("rejected") or 0), "unit": row.get("unit"),
            })
        for machine_id, row in logged.items():
            if machine_id in known:
                continue
            run_hours = float(row.get("run_hours") or 0.0)
            rows.append({
                "machine_id": machine_id, "machine_code": machine_id[:8], "machine_name": "Machine not in Masters", "plant_id": plant_id,
                "stage": row.get("stage"), "department": None, "run_hours": round(run_hours, 2), "available_hours": hours,
                "utilization_percent": pct(run_hours, hours) if hours else None, "runs": int(row.get("runs") or 0),
                "untimed_runs": int(row.get("untimed_runs") or 0), "good": int(row.get("good") or 0), "made": int(row.get("made") or 0),
                "rejected": int(row.get("rejected") or 0), "unit": row.get("unit"),
            })
    rows.sort(key=lambda row: (-(row["utilization_percent"] or 0), -row["runs"], str(row["machine_code"])))
    return rows


def overall_machine_use(rows: list[dict[str, Any]]) -> Optional[float]:
    available = sum(float(row.get("available_hours") or 0) for row in rows)
    logged = sum(float(row.get("run_hours") or 0) for row in rows)
    return pct(logged, available) if available else None


class Ctx:
    """The parts of one report request and what it needs to describe them."""

    def __init__(self, parts: dict[str, Part], plant_ids: list[str], plants: list[dict[str, Any]], start: date, end: date, granularity: str,
                 plant_scope: dict, today: date):
        self.parts = parts
        self.plant_ids = plant_ids
        self.plants = plants
        self.plant_names = {str(p.get("id")): str(p.get("name") or p.get("code") or p.get("id")) for p in plants}
        self.start, self.end, self.granularity, self.today = start, end, granularity, today
        self.plant_scope = plant_scope
        self.calculated_at = datetime.utcnow().isoformat() + "Z"

    def ok(self, name: str) -> bool:
        part = self.parts.get(name)
        return bool(part and part.ok)

    def data(self, name: str) -> dict[str, Any]:
        part = self.parts.get(name)
        return dict(part.by_plant) if part else {}

    def section(self, name: str, key: str) -> dict[str, Any]:
        """One section of a per-plant feed (prod.cards, prod.floor...). Missing when that section failed."""
        out = {}
        for plant_id, payload in self.data(name).items():
            if isinstance(payload, dict) and isinstance(payload.get(key), (dict, list)):
                out[plant_id] = payload[key]
        return out

    def section_ok(self, name: str, key: str) -> bool:
        if not self.ok(name):
            return False
        for payload in self.data(name).values():
            parts = (payload or {}).get("parts") or {}
            if key in parts and not parts[key].get("ok"):
                return False
            if payload.get(key) is None:
                return False
        return True

    def section_error(self, name: str, key: str) -> Optional[str]:
        part = self.parts.get(name)
        if part is None:
            return None
        if not part.ok:
            return part.error_text(self.plant_names)
        for plant_id, payload in part.by_plant.items():
            info = ((payload or {}).get("parts") or {}).get(key)
            if info and not info.get("ok"):
                return info.get("error") or "Could not load."
            if isinstance(payload, dict) and payload.get(key) is None:
                return "The service did not send this part (it may need restarting after an update)."
        return None

    def part_status(self, keys: dict[str, tuple[str, Optional[str]]]) -> dict[str, Any]:
        out = {}
        for label, (name, section) in keys.items():
            part = self.parts.get(name)
            error = self.section_error(name, section) if section else (part.error_text(self.plant_names) if part and not part.ok else None)
            out[label] = {"ok": error is None, "error": error, "ms": part.ms if part else None, "cached": part.cached if part else None}
        return out

    def meta(self, keys: dict[str, tuple[str, Optional[str]]], notes: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "calculated_at": self.calculated_at,
            "period": {"start_date": self.start.isoformat(), "end_date": self.end.isoformat(), "granularity": self.granularity},
            "plant_scope": "ALL" if self.plant_scope.get("scope_all") else self.plant_scope.get("selected_plant_id"),
            "plants": [{"plant_id": pid, "plant_name": self.plant_names.get(pid, pid)} for pid in self.plant_ids],
            "parts": self.part_status(keys),
            "data_notes": [note for note in notes if note],
        }

    def filters(self) -> dict[str, Any]:
        return {"start_date": self.start.isoformat(), "end_date": self.end.isoformat(), "granularity": self.granularity,
                "plant_scope": "ALL" if self.plant_scope.get("scope_all") else self.plant_scope.get("selected_plant_id")}

    def stamp(self, report: dict[str, Any]) -> dict[str, Any]:
        report["filters"] = self.filters()
        report["available_range"] = {"start_date": self.start.isoformat(), "end_date": self.end.isoformat()}
        return report


def _note(count: Any, one: str, many: str, href: Optional[str] = None, key: Optional[str] = None) -> Optional[dict[str, Any]]:
    try:
        value = int(count or 0)
    except (TypeError, ValueError):
        return None
    if value <= 0:
        return None
    text = (one if value == 1 else many).replace("{n}", f"{value:,}")
    return {"key": key or one, "count": value, "text": text, "href": href}


def _customer_names(ctx: Ctx) -> dict[str, str]:
    names: dict[str, str] = {}
    for rows in ctx.data("customers").values():
        for row in rows if isinstance(rows, list) else []:
            if isinstance(row, dict) and row.get("id"):
                names[str(row["id"])] = str(row.get("name") or row.get("customer_code") or "")
    return names


# ── production ──────────────────────────────────────────────────────────────────────────────


def production_report(ctx: Ctx) -> dict[str, Any]:
    cards = ctx.section("prod", "cards")
    floor = ctx.section("prod", "floor")
    adherence = ctx.section("prod", "adherence")
    cards_ok, floor_ok, adherence_ok = ctx.section_ok("prod", "cards"), ctx.section_ok("prod", "floor"), ctx.section_ok("prod", "adherence")
    machines_ok = ctx.ok("machines") and floor_ok
    machine_rows = machine_use_rows(ctx.data("machines"), floor, ctx.start, ctx.end, ctx.today) if machines_ok else []

    pipeline: dict[str, int] = defaultdict(int)
    blocked_rows: list[dict[str, Any]] = []
    for plant_id, block in cards.items():
        for row in block.get("stage_pipeline") or []:
            pipeline[str(row.get("stage_type"))] += int(row.get("count") or 0)
        blocked_rows.extend(block.get("blocked_rows") or [])
    daily: list[dict[str, Any]] = [row for block in floor.values() for row in block.get("series") or []]
    counted = defaultdict(int)
    for block in adherence.values():
        for key in ("done", "partly", "moved", "not_run", "slots"):
            counted[key] += int(block.get(key) or 0)
    finished = counted["done"] + counted["partly"] + counted["moved"] + counted["not_run"]
    untimed = sum(int(block.get("untimed_runs") or 0) for block in floor.values())
    runs = sum(int(block.get("runs") or 0) for block in floor.values())

    report = {
        "summary": {
            "active_job_cards": sum(int(b.get("active_job_cards") or 0) for b in cards.values()) if cards_ok else None,
            "blocked_jobs": len(blocked_rows) if cards_ok else None,
            "schedule_adherence_percent": pct(counted["done"], finished) if adherence_ok else None,
            "planned_slots": counted["slots"] if adherence_ok else None,
            "avg_machine_utilization_percent": overall_machine_use(machine_rows) if machines_ok else None,
            "run_hours": _sum(row["run_hours"] for row in machine_rows) if machines_ok else None,
            "available_hours": _sum(row["available_hours"] for row in machine_rows) if machines_ok else None,
            "runs": runs if floor_ok else None,
            "untimed_runs": untimed if floor_ok else None,
            "packed_qty": _sum(row.get("packing_qty") for row in daily) if floor_ok else None,
        },
        "series": bucketise(daily, ctx.start, ctx.end, ctx.granularity, STAGE_KEYS) if floor_ok else [],
        "machine_utilization": machine_rows,
        "stage_pipeline": [{"stage_type": key, "count": value} for key, value in sorted(pipeline.items())],
        "blocked_rows": blocked_rows,
        "operators": [row for block in floor.values() for row in block.get("operators") or []],
        "rejects": [row for block in floor.values() for row in block.get("rejects") or []],
        "stage_days": _merge_stage_days(floor.values()),
    }
    # 30 Nov Reports R3 (Floor): each stage in its own unit, the plan per stage and machine use's honest state.
    plan_rows = [row for block in adherence.values() for row in block.get("plan_by_day") or []]
    floor_report.extend_production(report, daily, plan_rows, floor_ok, adherence_ok, bucketise, ctx.start, ctx.end, ctx.granularity)
    # end 30 Nov Reports R3
    report["meta"] = ctx.meta(
        {"active_job_cards": ("prod", "cards"), "blocked_jobs": ("prod", "cards"), "schedule_adherence_percent": ("prod", "adherence"),
         "avg_machine_utilization_percent": ("machines", None) if not ctx.ok("machines") else ("prod", "floor"),
         "series": ("prod", "floor"), "packed_qty": ("prod", "floor")},
        [_note(untimed, "1 floor run has no start or end time (left out of machine use)", "{n} floor runs have no start or end time (left out of machine use)", "/production/job-cards", "untimed_runs") if floor_ok else None,
         _note(sum(int(b.get("runs_without_machine") or 0) for b in floor.values()), "1 run has no machine", "{n} runs have no machine", None, "runs_without_machine") if floor_ok else None],
    )
    return ctx.stamp(report)


def _merge_stage_days(blocks: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    totals: dict[str, list[float]] = defaultdict(lambda: [0.0, 0])
    labels: dict[str, str] = {}
    for block in blocks:
        for row in block.get("stage_days") or []:
            stage = row["stage"]
            totals[stage][0] += float(row["avg_days"]) * int(row["samples"])
            totals[stage][1] += int(row["samples"])
            labels[stage] = row.get("label") or stage
    out = []
    for stage in FLOOR_STAGE_WORDS:
        total, samples = totals.get(stage, [0.0, 0])
        if samples:
            out.append({"stage": stage, "label": labels.get(stage, stage), "avg_days": round(total / samples, 2), "samples": samples})
    return out


# ── sales and dispatch ──────────────────────────────────────────────────────────────────────


R2_SALES_KEYS = ("booked_orders", "booked_value", "booked_qty", "late_value", "closed_without_due")


def nearest_rank(values: list[float], p: float) -> Optional[float]:
    """p50: half the orders took this many days or fewer; p90: the slowest tenth took more (30 Nov Reports R2)."""
    if not values:
        return None
    ordered = sorted(float(value) for value in values)
    rank = max(1, -(-len(ordered) * p // 100))
    return ordered[int(rank) - 1]


def _sales_totals(ctx: Ctx) -> dict[str, Any]:
    feeds = ctx.data("sales")
    summary_keys = ("orders", "open_orders", "backlog_orders", "approval_queue", "orders_created", "closed_orders", "otif_measured", "otif_orders",
                    "on_time_orders", "delayed_orders", "dispatch_qty", "dispatch_value", "open_value", "open_without_rate", "open_without_due")
    totals = {key: _sum((feed.get("summary") or {}).get(key) for feed in feeds.values()) for key in summary_keys}

    def weighted(key: str, weight: str) -> Optional[float]:
        pairs = [((feed.get("summary") or {}).get(key), (feed.get("summary") or {}).get(weight)) for feed in feeds.values()]
        pairs = [(float(value), float(count or 0)) for value, count in pairs if value is not None and count]
        total = sum(count for _, count in pairs)
        return round(sum(value * count for value, count in pairs) / total, 2) if total else None

    # 30 Nov Reports R2: booked ₹/pcs, late ₹, closed with no due date, and the lead-time spread (p50 / p90 over
    # every plant's closed orders). None (not 0) when the sales service does not send them yet.
    for key in R2_SALES_KEYS:
        sent = [(feed.get("summary") or {}).get(key) for feed in feeds.values() if key in (feed.get("summary") or {})]
        totals[key] = _sum(sent) if sent else None
    leads = [row.get("lead_days") for feed in feeds.values() for row in feed.get("closed_rows") or [] if isinstance(row.get("lead_days"), (int, float))]
    has_leads = any("lead_days" in row for feed in feeds.values() for row in feed.get("closed_rows") or [])
    totals["order_to_dispatch_p50_days"] = nearest_rank(leads, 50) if has_leads else None
    totals["order_to_dispatch_p90_days"] = nearest_rank(leads, 90) if has_leads else None
    totals["otif_percent"] = pct(totals["otif_orders"], totals["otif_measured"], 2)
    totals["order_to_dispatch_days"] = weighted("order_to_dispatch_days", "closed_orders")
    totals["release_to_dispatch_days"] = weighted("release_to_dispatch_days", "closed_orders")
    totals["order_to_release_days"] = weighted("order_to_release_days", "closed_orders")
    return totals


def sales_report(ctx: Ctx) -> dict[str, Any]:
    ok = ctx.ok("sales")
    totals = _sales_totals(ctx) if ok else {}
    names = _customer_names(ctx)
    delayed = []
    daily = []
    for plant_id, feed in ctx.data("sales").items():
        daily.extend(feed.get("series") or [])
        for row in feed.get("delayed_rows") or []:
            delayed.append({**row, "customer_name": names.get(str(row.get("customer_id")), "—")})
    delayed.sort(key=lambda row: row.get("due_date") or "")
    keys = ("orders_created", "orders_closed", "dispatch_qty", "dispatch_value", "booked_value", "booked_qty")
    summary = {key: (totals.get(key) if ok else None) for key in
               ("backlog_orders", "closed_orders", "otif_percent", "otif_measured", "order_to_dispatch_days", "release_to_dispatch_days",
                "order_to_release_days", "delayed_orders", "dispatch_qty", "orders_created", "open_orders", "approval_queue", "open_value",
                "dispatch_value")
               # 30 Nov Reports R2 (added)
               + ("otif_orders", "on_time_orders", "booked_orders", "booked_value", "booked_qty", "late_value", "closed_without_due",
                  "order_to_dispatch_p50_days", "order_to_dispatch_p90_days")}
    report = {"summary": summary, "series": bucketise(daily, ctx.start, ctx.end, ctx.granularity, keys) if ok else [], "delayed_rows": delayed}
    report["meta"] = ctx.meta(
        {key: ("sales", None) for key in summary} | {"series": ("sales", None)},
        [_note(totals.get("open_without_rate"), "1 open order has no rate", "{n} open orders have no rate", "/sales-orders", "no_rate") if ok else None,
         _note(totals.get("open_without_due"), "1 open order has no due date", "{n} open orders have no due date", "/sales-orders", "no_due") if ok else None,
         _note(totals.get("closed_without_due"), "1 closed order had no due date (left out of on time)", "{n} closed orders had no due date (left out of on time)",
               "/sales-orders", "closed_no_due") if ok else None,
         {"key": "customers", "text": "Customer names could not be loaded", "count": 1} if ok and not ctx.ok("customers") else None],
    )
    return ctx.stamp(report)


def ready_at_gate(row: dict[str, Any]) -> bool:
    """A card on the dispatch register that still has pieces to ship (fully shipped cards are history)."""
    if row.get("remaining_qty") is not None:
        try:
            return float(row.get("remaining_qty") or 0.0) > 0.0001
        except (TypeError, ValueError):
            pass
    return str(row.get("dispatch_status") or "").upper() != "SEALED"


def sealed_challans_in_window(ready_jobs: list[dict[str, Any]], start: date, end: date) -> int:
    """Sealed challans in the date range: a card can ship in several challans, so count each one."""
    seen: set[str] = set()
    for row in ready_jobs:
        for shipment in row.get("shipments") or []:
            key = str(shipment.get("id") or "")
            day = parse_day(str(shipment.get("created_at") or "")[:10], date.min)
            if key and key not in seen and start <= day <= end:
                seen.add(key)
    return len(seen)


READY_FIELDS = ("id", "job_card_no", "plant_id", "customer_name", "sales_order_no", "customer_po", "size_label", "colour", "due_date", "priority",
                "packed_qty", "dispatched_qty", "remaining_qty", "dispatch_status", "handoff_state")


def _ready_rows(ctx: Ctx) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for plant_id, payload in ctx.data("ready").items():
        for row in payload if isinstance(payload, list) else []:
            rows.append({**row, "plant_id": row.get("plant_id") or plant_id})
    return rows


def _days_past_due(row: dict[str, Any], today: date) -> int:
    due = parse_day(str(row.get("due_date") or "")[:10], today) if row.get("due_date") else None
    return max(0, (today - due).days) if due else 0


def dispatch_report(ctx: Ctx) -> dict[str, Any]:
    sales_ok, ready_ok = ctx.ok("sales"), ctx.ok("ready")
    totals = _sales_totals(ctx) if sales_ok else {}
    ready = _ready_rows(ctx)
    at_gate = [row for row in ready if ready_at_gate(row)]
    daily = [row for feed in ctx.data("sales").values() for row in feed.get("series") or []]
    report = {
        "summary": {
            "dispatch_qty": totals.get("dispatch_qty") if sales_ok else None,
            "dispatch_value": totals.get("dispatch_value") if sales_ok else None,
            "closed_orders": totals.get("closed_orders") if sales_ok else None,
            "ready_job_count": len(at_gate) if ready_ok else None,
            "sealed_dispatches": sealed_challans_in_window(ready, ctx.start, ctx.end) if ready_ok else None,
            # 30 Nov Reports R2 (added): on time against the due date (orders closed in the period), and what waits at the gate.
            "otif_percent": totals.get("otif_percent") if sales_ok else None,
            "otif_measured": totals.get("otif_measured") if sales_ok else None,
            "otif_orders": totals.get("otif_orders") if sales_ok else None,
            "on_time_orders": totals.get("on_time_orders") if sales_ok else None,
            "waiting_qty": _sum(float(row.get("remaining_qty") or 0) for row in at_gate) if ready_ok else None,
            "late_at_gate": sum(1 for row in at_gate if _days_past_due(row, ctx.today) > 0) if ready_ok else None,
            "oldest_late_days": max((_days_past_due(row, ctx.today) for row in at_gate), default=0) if ready_ok else None,
        },
        "series": bucketise(daily, ctx.start, ctx.end, ctx.granularity, ("orders_closed", "dispatch_qty", "dispatch_value")) if sales_ok else [],
        "ready_jobs": [{key: row.get(key) for key in READY_FIELDS} for row in at_gate],
    }
    report["meta"] = ctx.meta({"dispatch_qty": ("sales", None), "dispatch_value": ("sales", None), "closed_orders": ("sales", None), "ready_job_count": ("ready", None),
                               "sealed_dispatches": ("ready", None), "series": ("sales", None),
                               "otif_percent": ("sales", None), "waiting_qty": ("ready", None), "late_at_gate": ("ready", None)},
                              [_note(totals.get("closed_without_due"), "1 closed order had no due date (left out of on time)",
                                     "{n} closed orders had no due date (left out of on time)", "/sales-orders", "closed_no_due") if sales_ok else None])
    return ctx.stamp(report)


# ── quality ─────────────────────────────────────────────────────────────────────────────────


def quality_report(ctx: Ctx) -> dict[str, Any]:
    ok = ctx.section_ok("prod", "quality")
    blocks = ctx.section("prod", "quality")
    passed = sum(int(b.get("passed") or 0) for b in blocks.values())
    failed = sum(int(b.get("failed") or 0) for b in blocks.values())
    checked = sum(int(b.get("checked") or 0) for b in blocks.values())
    pending = sum(int(b.get("pending_or_record_only") or 0) for b in blocks.values())
    holds = [row for b in blocks.values() for row in b.get("hold_rows") or []]
    fail_by_stage: dict[str, int] = defaultdict(int)
    for b in blocks.values():
        for row in b.get("fail_by_stage") or []:
            fail_by_stage[row["stage_type"]] += int(row.get("count") or 0)
    daily = [row for b in blocks.values() for row in b.get("series") or []]
    rate = pct(passed, passed + failed, 2)
    report = {
        "summary": {
            "checked": checked if ok else None, "passed": passed if ok else None, "failed": failed if ok else None,
            "pending_or_record_only": pending if ok else None, "measured": passed + failed if ok else None,
            "compliance_percent": rate if ok else None, "pass_rate": rate if ok else None,
            "has_inspection_data": (checked > 0) if ok else None, "active_holds": len(holds) if ok else None,
        },
        "series": bucketise(daily, ctx.start, ctx.end, ctx.granularity, ("checked", "passed", "failed", "pending")) if ok else [],
        "hold_rows": holds,
        "fail_by_stage": [{"stage_type": stage, "count": count} for stage, count in sorted(fail_by_stage.items(), key=lambda item: -item[1])],
    }
    report["meta"] = ctx.meta({key: ("prod", "quality") for key in ("checked", "pass_rate", "failed", "active_holds", "series")}, [])
    return ctx.stamp(report)


# ── stock ───────────────────────────────────────────────────────────────────────────────────


def _stock_value(feeds: dict[str, dict[str, Any]]) -> dict[str, Any]:
    by_type: dict[str, dict[str, Any]] = {}
    no_cost: list[dict[str, Any]] = []
    for plant_id, feed in feeds.items():
        value = feed.get("value") or {}
        for row in value.get("by_type") or []:
            bucket = by_type.setdefault(row["type"], {"type": row["type"], "label": row.get("label") or row["type"].title(), "value_inr": 0.0, "items": 0, "no_cost_items": 0})
            bucket["value_inr"] = round(bucket["value_inr"] + float(row.get("value_inr") or 0), 2)
            bucket["items"] += int(row.get("items") or 0)
            bucket["no_cost_items"] += int(row.get("no_cost_items") or 0)
        for row in (value.get("no_cost") or {}).get("items") or []:
            no_cost.append({**row, "plant_id": row.get("plant_id") or plant_id})
    return {
        "total_inr": _sum((feed.get("value") or {}).get("total_inr") for feed in feeds.values()),
        "by_type": sorted(by_type.values(), key=lambda row: -row["value_inr"]),
        "no_cost_count": sum(int(((feed.get("value") or {}).get("no_cost") or {}).get("count") or 0) for feed in feeds.values()),
        "no_cost_items": no_cost,
    }


def _low_stock(feeds: dict[str, dict[str, Any]]) -> dict[str, Any]:
    rows = []
    for plant_id, feed in feeds.items():
        for row in (feed.get("low_stock") or {}).get("rows") or []:
            rows.append({**row, "id": row.get("item_id"), "available_qty": row.get("usable_qty"), "plant_id": row.get("plant_id") or plant_id})
    rows.sort(key=lambda row: (row.get("severity") != "CRITICAL", str(row.get("name") or "")))
    return {
        "count": sum(int((feed.get("low_stock") or {}).get("count") or 0) for feed in feeds.values()),
        "critical": sum(int((feed.get("low_stock") or {}).get("critical") or 0) for feed in feeds.values()),
        "no_reorder_level_count": sum(int((feed.get("low_stock") or {}).get("no_reorder_level_count") or 0) for feed in feeds.values()),
        "rows": rows,
    }


def stock_notes(ctx: Ctx) -> list[Optional[dict[str, Any]]]:
    if not ctx.ok("stock"):
        return []
    feeds = ctx.data("stock")
    value, low = _stock_value(feeds), _low_stock(feeds)
    return [_note(value["no_cost_count"], "1 item has no cost (not in the stock value)", "{n} items have no cost (not in the stock value)", "/inventory/rm-costing", "no_cost"),
            _note(low["no_reorder_level_count"], "1 item has no reorder level (never shown as low)", "{n} items have no reorder level (never shown as low)",
                  "/inventory/stock-alert-policies", "no_reorder_level")]


def inventory_report(ctx: Ctx) -> dict[str, Any]:
    ok, ready_ok = ctx.ok("stock"), ctx.ok("ready")
    feeds = ctx.data("stock")
    value, low = _stock_value(feeds), _low_stock(feeds)
    health = defaultdict(float)
    age: dict[str, dict[str, Any]] = {}
    racks: list[dict[str, Any]] = []
    paper_kg = reels = 0.0
    for plant_id, feed in feeds.items():
        for key, amount in (feed.get("health") or {}).items():
            if isinstance(amount, (int, float)):
                health[key] += float(amount)
        for row in feed.get("age") or []:
            bucket = age.setdefault(row["bucket"], {"bucket": row["bucket"], "kg": 0.0, "value_inr": 0.0})
            bucket["kg"] = round(bucket["kg"] + float(row.get("kg") or 0), 2)
            bucket["value_inr"] = round(bucket["value_inr"] + float(row.get("value_inr") or 0), 2)
        racks.extend({**row, "plant_id": row.get("plant_id") or plant_id} for row in feed.get("racks") or [])
        paper = (feed.get("tiles") or {}).get("paper_on_hand") or {}
        paper_kg += float(paper.get("kg") or 0)
        reels += float(paper.get("reels") or 0)
    ready_count = len([row for row in _ready_rows(ctx) if ready_at_gate(row)])
    occupied = sum(1 for row in racks if float(row.get("kg") or 0) > 0 or int(row.get("pcs") or 0) > 0 or int(row.get("reels") or 0) > 0)
    summary = {
        "total_value": value["total_inr"] if ok else None,
        "value_by_type": value["by_type"] if ok else [],
        "no_cost_count": value["no_cost_count"] if ok else None,
        "low_stock_count": low["count"] if ok else None,
        "low_stock_critical": low["critical"] if ok else None,
        "no_reorder_level_count": low["no_reorder_level_count"] if ok else None,
        "usable_kg": round(health.get("usable_kg", 0.0), 2) if ok else None,
        "reserved_kg": round(health.get("reserved_kg", 0.0), 2) if ok else None,
        "qc_hold_qty": round(health.get("qc_pending_kg", 0.0), 2) if ok else None,
        "blocked_qty": round(health.get("hold_kg", 0.0), 2) if ok else None,
        "paper_kg": round(paper_kg, 2) if ok else None,
        "paper_reels": int(reels) if ok else None,
        "dispatch_ready_job_count": ready_count if ready_ok else None,
        "occupied_locations": occupied if ok else None,
        "total_locations": len(racks) if ok else None,
    }
    status_mix = [{"stock_status": label, "weight_kg": round(health.get(key, 0.0), 2)} for key, label in
                  (("usable_kg", "Usable"), ("reserved_kg", "Reserved"), ("qc_pending_kg", "Waiting for QC"), ("hold_kg", "On hold"))] if ok else []
    report = {
        "summary": summary, "status_mix": status_mix, "aging_buckets": list(age.values()), "locations": racks,
        "value_by_type": value["by_type"], "no_cost_items": value["no_cost_items"],
        "risk_items": {"low_stock": low["rows"]},
    }
    report["meta"] = ctx.meta({key: ("stock", None) for key in summary if key != "dispatch_ready_job_count"} | {"dispatch_ready_job_count": ("ready", None)}, stock_notes(ctx))
    return ctx.stamp(report)


# ── plants, exceptions ──────────────────────────────────────────────────────────────────────


def plant_compare(ctx: Ctx) -> dict[str, Any]:
    cards = ctx.section("prod", "cards")
    rows = []
    for plant_id in ctx.plant_ids:
        plant = next((p for p in ctx.plants if str(p.get("id")) == plant_id), {})
        sales = (ctx.data("sales").get(plant_id) or {}).get("summary") or {}
        stock = ctx.data("stock").get(plant_id) or {}
        ready = [row for row in (ctx.data("ready").get(plant_id) or []) if isinstance(row, dict) and ready_at_gate(row)]
        card_block = cards.get(plant_id) or {}
        health = stock.get("health") or {}
        stock_ok = plant_id in ctx.data("stock")
        rows.append({
            "plant_id": plant_id, "plant_code": plant.get("code") or plant_id[-4:], "plant_name": plant.get("name") or ctx.plant_names.get(plant_id, plant_id),
            "job_cards": card_block.get("active_job_cards") if card_block else None,
            "blocked_jobs": card_block.get("blocked_count") if card_block else None,
            "inventory_value": (stock.get("value") or {}).get("total_inr") if stock_ok else None,
            "no_cost_count": ((stock.get("value") or {}).get("no_cost") or {}).get("count") if stock_ok else None,
            "blocked_qty": health.get("hold_kg") if stock_ok else None,
            "qc_pending_kg": health.get("qc_pending_kg") if stock_ok else None,
            "low_stock": (stock.get("low_stock") or {}).get("count") if stock_ok else None,
            "ready_job_count": len(ready) if plant_id in ctx.data("ready") else None,
            "delayed_orders": sales.get("delayed_orders") if sales else None,
            "otif_percent": sales.get("otif_percent") if sales else None,
            "dispatch_qty": sales.get("dispatch_qty") if sales else None,
        })
    rows.sort(key=lambda row: str(row["plant_code"]))
    report = {"rows": rows}
    report["meta"] = ctx.meta({"job_cards": ("prod", "cards"), "inventory_value": ("stock", None), "ready_job_count": ("ready", None),
                               "delayed_orders": ("sales", None)}, stock_notes(ctx))
    return ctx.stamp(report)


FLOOR_FLAG_LABELS = {
    "UNSCHEDULED": "Before planning", "MACHINE_CHANGED": "Other machine", "MATERIAL_PREP_PENDING": "Before slitting record",
    "QC_NOT_RECORDED": "Moisture not recorded", "COUNT_GAP": "Process count gap", "QC_OUT_OF_BAND": "Final QC out of band",
    "TIME_REVERSED": "End time before start",
}
FLAG_FIELDS = ("reason", "job_card_no", "customer", "stage", "entry_no", "business_date", "shift_code", "operator_name", "produced", "accepted",
               "entered_by", "entered_at", "job_card_id", "plant_id")


def exception_report(ctx: Ctx, sales: dict[str, Any], production: dict[str, Any], quality: dict[str, Any], inventory: dict[str, Any]) -> dict[str, Any]:
    flagged = [{**row, "plant_id": row.get("plant_id") or plant_id} for plant_id, rows in ctx.data("flagged").items() for row in (rows if isinstance(rows, list) else [])]
    flagged_ok = ctx.ok("flagged")
    report = {
        "summary": {
            "delayed_orders": sales["summary"].get("delayed_orders"),
            "low_stock_items": inventory["summary"].get("low_stock_count"),
            "blocked_jobs": production["summary"].get("blocked_jobs"),
            "active_qc_holds": quality["summary"].get("active_holds"),
            "floor_entries_to_review": len(flagged) if flagged_ok else None,
        },
        "unscheduled_entries": [{"check": FLOOR_FLAG_LABELS.get(str(row.get("flag") or ""), "Review"), **{k: row.get(k) for k in FLAG_FIELDS}} for row in flagged],
        "delayed_orders": sales.get("delayed_rows") or [],
        "low_stock": inventory.get("risk_items", {}).get("low_stock") or [],
        "blocked_jobs": production.get("blocked_rows") or [],
        "active_holds": quality.get("hold_rows") or [],
    }
    report["meta"] = ctx.meta({"delayed_orders": ("sales", None), "low_stock_items": ("stock", None), "blocked_jobs": ("prod", "cards"),
                               "active_qc_holds": ("prod", "quality"), "floor_entries_to_review": ("flagged", None)},
                              stock_notes(ctx) + [_note(len(flagged) if len(flagged) >= 200 else 0, "", "The floor list shows the newest {n} entries", "/reports/exceptions", "flag_cap")])
    return ctx.stamp(report)


# ── variance (month-end close) ──────────────────────────────────────────────────────────────


def variance_report(ctx: Ctx) -> dict[str, Any]:
    """The month-end close figures of the period's last month: theoretical use, issued (ledger) and the
    actual use entered at month end, plus rejections from the floor log."""
    ok = ctx.ok("close")
    closes = ctx.data("close")
    keys = ("total_theoretical_consumption_kg", "total_ledger_issued_kg", "total_actual_month_end_consumption_kg", "total_actual_consumption_kg",
            "total_variance_kg", "total_theoretical_cost", "total_actual_cost", "total_variance_cost", "rows_over_tolerance", "rows_needing_explanation")
    totals = {key: _sum(close.get(key) for close in closes.values()) for key in keys}
    items = []
    for plant_id, close in closes.items():
        for row in close.get("rows") or []:
            items.append({"plant_id": plant_id, "item_code": row.get("item_code"), "name": row.get("item_name"), "uom": row.get("item_uom"),
                          "theoretical": row.get("theoretical_consumption_kg"), "ledger": row.get("ledger_issued_kg"),
                          "actual": row.get("actual_month_end_consumption_kg"), "variance_kg": row.get("variance_kg"), "variance_cost": row.get("variance_cost"),
                          "over_tolerance": row.get("over_tolerance"), "needs_explanation": row.get("needs_explanation")})
    items.sort(key=lambda row: -abs(float(row.get("variance_kg") or 0)))
    theoretical = totals["total_theoretical_consumption_kg"]
    ledger = totals["total_ledger_issued_kg"]
    actual = totals["total_actual_month_end_consumption_kg"]
    actual_entered = actual > 0
    month = f"{ctx.end.year:04d}-{ctx.end.month:02d}"
    rejects = [row for block in ctx.section("prod", "floor").values() for row in block.get("rejects") or []]
    summary = {
        "month": month,
        "theoretical_kg": theoretical if ok else None,
        "ledger_kg": ledger if ok else None,
        "actual_kg": actual if ok and actual_entered else None,
        "actual_entered": actual_entered if ok else None,
        "variance_kg": totals["total_variance_kg"] if ok and actual_entered else None,
        "variance_percent": pct(actual - theoretical, theoretical, 2) if ok and actual_entered and theoretical else None,
        "variance_value": totals["total_variance_cost"] if ok and actual_entered else None,
        "rows_over_tolerance": int(totals["rows_over_tolerance"]) if ok else None,
        "issued_vs_theory_kg": round(ledger - theoretical, 2) if ok else None,
        "count_vs_issued_kg": round(actual - ledger, 2) if ok and actual_entered else None,
    }
    report = {"summary": summary, "items": items, "rejects": rejects}
    report["meta"] = ctx.meta({key: ("close", None) for key in summary} | {"rejects": ("prod", "floor")},
                              [{"key": "actual_missing", "count": 1, "text": f"Month-end actual use is not entered for {datetime(ctx.end.year, ctx.end.month, 1):%b %Y} yet",
                                "href": "/production/reconciliation"} if ok and not actual_entered else None])
    report = _r4_material_status(ctx, report, ok)  # 30 Nov Reports R4: counted / status / reasons per material
    return ctx.stamp(report)


# ── 30 Nov Reports R4: Material check (server addition 1, plan section 12) ─────────────────────
# The variance answer also reads the month-end close page (who is counted, general codes, usage limits) and the
# slitting cards of the month, to say per material: Counted / Count needed / provisional gap, and why recipe and
# issue differ. The rules are in src/material_reports.py.
REPORT_PARTS["variance"] = REPORT_PARTS["variance"] + ["month_end", "slitting"]
REPORT_PARTS["owner_pack"] = REPORT_PARTS["owner_pack"] + ["month_end", "slitting"]


def _r4_material_status(ctx: Ctx, report: dict[str, Any], close_ok: bool) -> dict[str, Any]:
    from src.material_reports import enrich_variance

    month_end_part = ctx.parts.get("month_end")
    month_end_error = month_end_part.error_text(ctx.plant_names) if month_end_part is not None and not month_end_part.ok else None
    if month_end_part is None:
        month_end_error = None
    return enrich_variance(report, ctx.data("close"), ctx.data("month_end"), bool(month_end_part and month_end_part.ok), month_end_error,
                           ctx.data("slitting"), ctx.plant_names, date(ctx.end.year, ctx.end.month, 1), close_ok)


# ── previous-period compare (30 Nov 2026 Reports R0, server addition 4) ─────────────────────────
#
# Every period report can answer ``compare=previous``: the same headline figures for the period before, of
# the same length, so a tile can say "▲ 12% vs Oct". Right-now figures (order book, stock, holds, cards at a
# stage) have no "before" and are listed in ``now_keys`` instead. The period before is built from the same
# parts (cached two minutes per sign-in), on its own worker, side by side with the period itself.

# Runs the period-before builds (each of which fans its parts out on the feeds pool; never the same pool, so
# a full pool cannot wait on itself).
_COMPARE_POOL = ThreadPoolExecutor(max_workers=6, thread_name_prefix="analytics-compare")

COMPARE_MODES = ("previous", "none")

# Per report: the summary keys that belong to the period (compared) and those that stand as of now.
PERIOD_KEYS: dict[str, tuple[str, ...]] = {
    "production": ("schedule_adherence_percent", "planned_slots", "avg_machine_utilization_percent", "run_hours", "available_hours", "runs",
                   "untimed_runs", "packed_qty"),
    "sales": ("closed_orders", "otif_percent", "otif_measured", "order_to_dispatch_days", "release_to_dispatch_days", "order_to_release_days",
              "dispatch_qty", "dispatch_value", "orders_created",
              # 30 Nov Reports R2
              "otif_orders", "on_time_orders", "booked_orders", "booked_value", "booked_qty", "closed_without_due", "order_to_dispatch_p50_days",
              "order_to_dispatch_p90_days"),
    "quality": ("checked", "passed", "failed", "pending_or_record_only", "measured", "compliance_percent", "pass_rate"),
    "dispatch": ("dispatch_qty", "dispatch_value", "closed_orders", "sealed_dispatches", "otif_percent", "otif_measured", "otif_orders", "on_time_orders"),
    "variance": ("theoretical_kg", "ledger_kg", "actual_kg", "variance_kg", "variance_percent", "variance_value", "issued_vs_theory_kg",
                 "count_vs_issued_kg"),
}
# 30 Nov Reports R3 (Floor): the stage outputs, reject % and plan of the Production report are period figures too.
PERIOD_KEYS["production"] = PERIOD_KEYS["production"] + floor_report.FLOOR_PERIOD_KEYS
OWNER_HEADLINE_PERIOD_KEYS = ("dispatch_qty", "dispatch_value", "otif_percent", "adherence_percent", "machine_use_percent")
# 30 Nov 2026 Reports R1: the owner pack headline's new period figures are compared too (right-now ones are not).
R1_HEADLINE_PERIOD_KEYS = ("packed_qty", "orders_created", "closed_orders", "order_to_dispatch_days", "sealed_dispatches", "qc_pass_percent", "qc_checked",
                           "qc_failed", "runs", "untimed_runs", "timed_runs")
OWNER_HEADLINE_PERIOD_KEYS = OWNER_HEADLINE_PERIOD_KEYS + R1_HEADLINE_PERIOD_KEYS
PLANT_ROW_PERIOD_KEYS = ("otif_percent", "dispatch_qty")
# Reports whose figures are all "now" (stock, exceptions) say so without building a period before.
COMPARE_KINDS = ("production", "sales", "quality", "dispatch", "variance", "plants", "owner_pack", "inventory", "exceptions")
NOW_ONLY_KINDS = ("inventory", "exceptions")
OWNER_SECTIONS = ("production", "sales", "quality", "dispatch", "variance")


def normalize_compare(value: Optional[str]) -> str:
    text = str(value or "none").strip().lower()
    return text if text in COMPARE_MODES else "none"


def _month_index(day: date) -> int:
    return day.year * 12 + day.month - 1


def _add_months(day: date, months: int) -> date:
    import calendar

    index = _month_index(day) + months
    year, month = divmod(index, 12)
    month += 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def _is_month_end(day: date) -> bool:
    return (day + timedelta(days=1)).day == 1


def previous_period(start: date, end: date) -> tuple[date, date]:
    """The period a report compares with (the web's previousPeriod() in components/reports/frame/period.ts):
    a period that starts on the 1st → the same number of months before (a whole month → the whole month
    before, 1–15 Dec → 1–15 Nov); any other period → the same number of days immediately before."""
    if start.day == 1:
        months = _month_index(end) - _month_index(start) + 1
        prev_start = _add_months(start, -months)
        prev_end = start - timedelta(days=1) if _is_month_end(end) else _add_months(end, -months)
        return prev_start, max(prev_start, prev_end)
    length = (end - start).days + 1
    prev_end = start - timedelta(days=1)
    return prev_end - timedelta(days=length - 1), prev_end


def _number(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None  # NaN is not a number here


def change_of(current: Any, previous: Any, key: str) -> Optional[dict[str, Any]]:
    """{previous, current, delta, delta_percent, kind}: percentages change in points (kind "points"), other
    figures by their relative change. None when either side was not measured; delta_percent is None when the
    period before was 0 (a % of nothing means nothing)."""
    now, before = _number(current), _number(previous)
    if now is None or before is None:
        return None
    points = key.endswith("_percent") or key in ("pass_rate", "otif")
    delta = round(now - before, 2)
    relative = round((now - before) / abs(before) * 100, 1) if before else None
    return {"previous": before, "current": now, "delta": delta, "delta_percent": relative, "kind": "points" if points else "relative"}


def compare_block(current: dict[str, Any], previous: Optional[dict[str, Any]], period_keys: Iterable[str], previous_range: tuple[date, date],
                  error: Optional[str] = None) -> dict[str, Any]:
    keys = [key for key in period_keys if key in current]
    before = {key: (previous or {}).get(key) for key in keys} if previous is not None else {key: None for key in keys}
    return {
        "mode": "previous",
        "period": {"start_date": previous_range[0].isoformat(), "end_date": previous_range[1].isoformat()},
        "ok": error is None and previous is not None,
        "error": error,
        "summary": before,
        "change": {key: change for key in keys if (change := change_of(current.get(key), before.get(key), key)) is not None},
        "now_keys": [key for key in current if key not in keys],
    }


def _previous_error(previous_report: Optional[dict[str, Any]], keys: Iterable[str]) -> Optional[str]:
    """The reason a compared figure is missing: a part of the period before that failed."""
    parts = ((previous_report or {}).get("meta") or {}).get("parts") or {}
    for key in keys:
        status = parts.get(key) or {}
        if status and not status.get("ok") and status.get("error"):
            return f"The period before: {status['error']}"
    return None


def attach_compare(kind: str, report: dict[str, Any], previous: Optional[dict[str, Any]], previous_range: tuple[date, date],
                   error: Optional[str] = None) -> dict[str, Any]:
    """Adds ``compare`` to a built report (and to each section of the owner pack). Existing fields untouched."""
    if kind == "owner_pack":
        for section in OWNER_SECTIONS:
            current = report.get(section) or {}
            prev_section = (previous or {}).get(section) if previous is not None else None
            current["compare"] = compare_block(current.get("summary") or {}, (prev_section or {}).get("summary") if prev_section is not None else None,
                                               PERIOD_KEYS[section], previous_range, error or _previous_error(prev_section, PERIOD_KEYS[section]))
        headline = report.get("headline") or {}
        block = compare_block(headline, (previous or {}).get("headline") if previous is not None else None, OWNER_HEADLINE_PERIOD_KEYS, previous_range, error)
        block["sections"] = {section: (report.get(section) or {}).get("compare") for section in OWNER_SECTIONS}
        report["compare"] = block
        return report
    if kind == "plants":
        before_rows = {row.get("plant_id"): row for row in ((previous or {}).get("rows") or [])}
        report["compare"] = {
            "mode": "previous",
            "period": {"start_date": previous_range[0].isoformat(), "end_date": previous_range[1].isoformat()},
            "ok": error is None and previous is not None,
            "error": error,
            "rows": {row.get("plant_id"): compare_block(row, before_rows.get(row.get("plant_id")) if previous is not None else None, PLANT_ROW_PERIOD_KEYS,
                                                        previous_range, error) for row in report.get("rows") or []},
        }
        return report
    summary = report.get("summary") or {}
    report["compare"] = compare_block(summary, (previous or {}).get("summary") if previous is not None else None, PERIOD_KEYS.get(kind, ()), previous_range,
                                      error or _previous_error(previous, PERIOD_KEYS.get(kind, ())))
    return report


def now_only_compare(report: dict[str, Any]) -> dict[str, Any]:
    report["compare"] = {"mode": "previous", "period": None, "ok": True, "error": None, "summary": {}, "change": {},
                         "now_keys": list((report.get("summary") or {}).keys()), "note": "These figures stand as of now; there is no period before."}
    return report


# ── the whole set ───────────────────────────────────────────────────────────────────────────


def resolve_period(start_date: Optional[str], end_date: Optional[str], today: date) -> tuple[date, date]:
    end = parse_day(end_date, today)
    start = parse_day(start_date, end - timedelta(days=29))
    if start > end:
        start, end = end, start
    return start, end


def build_context(token: str, plant_scope: dict, start_date: Optional[str], end_date: Optional[str], granularity: Optional[str], parts: list[str],
                  cache_scope: str, today: Optional[date] = None, defer: bool = False) -> Any:
    """The parts of one request. ``defer=True`` returns a _DeferredCtx whose fetch runs when resolved (on the
    compare worker, so the period before is fetched side by side with the period itself)."""
    from src.date_utils import plant_today

    today = today or plant_today()
    if defer:
        return _DeferredCtx(token, plant_scope, start_date, end_date, granularity, parts, cache_scope, today)
    start, end = resolve_period(start_date, end_date, today)
    plant_ids = scope_plant_ids(plant_scope)
    fetched = fetch_parts(parts, token, plant_ids, start, end, cache_scope)
    plants = fetch_plants(token, cache_scope)
    return Ctx(fetched, plant_ids, [p for p in plants if str(p.get("id")) in plant_ids], start, end, normalize_granularity(granularity), plant_scope, today)


class _DeferredCtx:
    def __init__(self, *args: Any):
        self.args = args

    def resolve(self) -> Ctx:
        token, plant_scope, start_date, end_date, granularity, parts, cache_scope, today = self.args
        return build_context(token, plant_scope, start_date, end_date, granularity, parts, cache_scope, today=today)


def build_report(kind: str, token: str, plant_scope: dict, start_date: Optional[str], end_date: Optional[str], granularity: Optional[str],
                 cache_scope: str = "", compare: Optional[str] = None, today: Optional[date] = None) -> dict[str, Any]:
    """One report. ``compare="previous"`` adds a ``compare`` block: the same headline figures for the period
    before, same length (see previous_period), built side by side with the period itself from the same
    2-minute cached parts. Every existing field stays as it was."""
    from src.date_utils import plant_today

    today = today or plant_today()
    mode = normalize_compare(compare)
    wants_compare = mode == "previous" and kind in COMPARE_KINDS and kind not in NOW_ONLY_KINDS
    previous_future = None
    previous_range: Optional[tuple[date, date]] = None
    if wants_compare:
        start, end = resolve_period(start_date, end_date, today)
        previous_range = previous_period(start, end)
        previous_future = _COMPARE_POOL.submit(
            _build_kind, kind, build_context(token, plant_scope, previous_range[0].isoformat(), previous_range[1].isoformat(), granularity,
                                             REPORT_PARTS[kind], cache_scope, today=today, defer=True))
    ctx = build_context(token, plant_scope, start_date, end_date, granularity, REPORT_PARTS[kind], cache_scope, today=today)
    report = _build_kind(kind, ctx)
    if previous_future is not None and previous_range is not None:
        try:
            previous = previous_future.result(timeout=PART_TIMEOUT_SECONDS + 15)
            error = None
        except Exception as exc:  # the period itself still answers; the compare says why it is missing
            previous, error = None, f"The period before could not be worked out ({type(exc).__name__})."
        attach_compare(kind, report, previous, previous_range, error)
    elif mode == "previous" and kind in NOW_ONLY_KINDS:
        now_only_compare(report)
    return report


def _build_kind(kind: str, ctx: "Ctx") -> dict[str, Any]:
    if isinstance(ctx, _DeferredCtx):
        ctx = ctx.resolve()
    if kind == "production":
        return production_report(ctx)
    if kind == "sales":
        return sales_report(ctx)
    if kind == "quality":
        return quality_report(ctx)
    if kind == "dispatch":
        return dispatch_report(ctx)
    if kind == "inventory":
        return inventory_report(ctx)
    if kind == "plants":
        return plant_compare(ctx)
    if kind == "variance":
        return variance_report(ctx)
    if kind == "exceptions":
        return exception_report(ctx, sales_report(ctx), production_report(ctx), quality_report(ctx), inventory_report(ctx))
    return owner_pack(ctx)


def owner_pack(ctx: Ctx) -> dict[str, Any]:
    production, sales, quality = production_report(ctx), sales_report(ctx), quality_report(ctx)
    dispatch, inventory, variance = dispatch_report(ctx), inventory_report(ctx), variance_report(ctx)
    plants = plant_compare(ctx)
    exceptions = exception_report(ctx, sales, production, quality, inventory)
    headline = {
        "active_job_cards": production["summary"]["active_job_cards"],
        "backlog_orders": sales["summary"]["backlog_orders"],
        "dispatch_qty": dispatch["summary"]["dispatch_qty"],
        "dispatch_value": dispatch["summary"]["dispatch_value"],
        "inventory_value": inventory["summary"]["total_value"],
        "otif_percent": sales["summary"]["otif_percent"],
        "blocked_jobs": production["summary"]["blocked_jobs"],
        "low_stock_items": inventory["summary"]["low_stock_count"],
        "active_qc_holds": quality["summary"]["active_holds"],
        "adherence_percent": production["summary"]["schedule_adherence_percent"],
        "machine_use_percent": production["summary"]["avg_machine_utilization_percent"],
    }
    notes: list[dict[str, Any]] = []
    seen = set()
    for report in (inventory, sales, production, variance):
        for note in report["meta"]["data_notes"]:
            if note["key"] not in seen:
                seen.add(note["key"])
                notes.append(note)
    parts = {}
    for name, report in (("production", production), ("sales", sales), ("quality", quality), ("dispatch", dispatch), ("inventory", inventory),
                         ("variance", variance), ("exceptions", exceptions)):
        for key, status in report["meta"]["parts"].items():
            parts[f"{name}.{key}"] = status
    pack = {
        "filters": ctx.filters(),
        "available_range": {"start_date": ctx.start.isoformat(), "end_date": ctx.end.isoformat()},
        "headline": headline,
        "production": production, "sales": sales, "quality": quality, "dispatch": dispatch, "inventory": inventory,
        "plant_compare": plants["rows"], "exceptions": exceptions,
        "reconciliation": {"summary": {**variance["summary"], "theoretical_kg": variance["summary"]["theoretical_kg"]}, "items": variance["items"]},
        "variance": variance,
    }
    pack["meta"] = {**ctx.meta({}, notes), "parts": parts}
    # 30 Nov 2026 Reports R1: the headline in full (new keys only), why a headline figure is missing, and the
    # "needs your decision" list (the screen, the PDF and the emailed pack read the same list).
    headline.update(owner_headline_extra(production, sales, quality, dispatch, exceptions))
    pack["headline_reasons"] = headline_reasons(headline, pack["meta"]["parts"])
    pack["needs_decision"] = needs_decision(ctx, sales, production, quality, inventory, variance, exceptions)
    return pack


# ── 30 Nov 2026 Reports R1: the owner pack's headline in full, why a figure is missing, needs-your-decision ─
#
# New keys only (nothing removed or changed). The screen, the printable pack, the PDF and the emailed pack all
# read these, so the four always agree. Machine use is "not measured" (decision 10) while no floor run in the
# period has a start and end time: the 0% the old pack showed was not a measurement.

HEADLINE_PARTS = {
    "active_job_cards": "production.active_job_cards", "backlog_orders": "sales.backlog_orders", "dispatch_qty": "dispatch.dispatch_qty",
    "dispatch_value": "dispatch.dispatch_value", "inventory_value": "inventory.total_value", "otif_percent": "sales.otif_percent",
    "blocked_jobs": "production.blocked_jobs", "low_stock_items": "inventory.low_stock_count", "active_qc_holds": "quality.active_holds",
    "adherence_percent": "production.schedule_adherence_percent", "machine_use_percent": "production.avg_machine_utilization_percent",
    "machine_use_measured": "production.avg_machine_utilization_percent", "packed_qty": "production.packed_qty", "runs": "production.series",
    "untimed_runs": "production.series", "timed_runs": "production.series", "orders_created": "sales.orders_created",
    "closed_orders": "sales.closed_orders", "order_to_dispatch_days": "sales.order_to_dispatch_days", "open_value": "sales.open_value",
    "open_orders": "sales.open_orders", "approval_queue": "sales.approval_queue", "delayed_orders": "sales.delayed_orders",
    "sealed_dispatches": "dispatch.sealed_dispatches", "ready_job_count": "dispatch.ready_job_count", "qc_pass_percent": "quality.pass_rate",
    "qc_checked": "quality.checked", "qc_failed": "quality.failed", "floor_entries_to_review": "exceptions.floor_entries_to_review",
}

# Why a measured-nothing figure is empty (its part loaded, there was simply nothing to measure).
EMPTY_REASONS = {
    "otif_percent": "No order with a due date closed in this period",
    "order_to_dispatch_days": "No order closed in this period",
    "adherence_percent": "No planned machine slot finished in this period",
    "qc_pass_percent": "No inspection passed or failed in this period",
    "machine_use_percent": "No active machine in this plant",
}


def _en_in(value: Any, digits: int = 0) -> str:
    """1234567 → "12,34,567" (Indian grouping), for the words of the needs-your-decision lines."""
    number = _number(value)
    if number is None:
        return "—"
    negative = number < 0
    text = f"{abs(number):.{digits}f}"
    whole, _, frac = text.partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups + [tail])
    return f"{'-' if negative else ''}{whole}{'.' + frac if frac and digits else ''}"


def _day_words(value: Any) -> str:
    """"2026-11-24" → "24 Nov"."""
    day = parse_day(str(value or "")[:10], date.min)
    return "—" if day == date.min else f"{day.day} {day:%b}"


def _plural(count: int, one: str, many: str) -> str:
    return f"{_en_in(count)} {one if count == 1 else many}"


def owner_headline_extra(production: dict[str, Any], sales: dict[str, Any], quality: dict[str, Any], dispatch: dict[str, Any],
                         exceptions: dict[str, Any]) -> dict[str, Any]:
    """Every figure the owner pack screen shows, in one place (period figures are compared, see R1_HEADLINE_PERIOD_KEYS)."""
    p, s, q = production.get("summary") or {}, sales.get("summary") or {}, quality.get("summary") or {}
    d, e = dispatch.get("summary") or {}, exceptions.get("summary") or {}
    runs, untimed = p.get("runs"), p.get("untimed_runs")
    timed = int(runs) - int(untimed) if runs is not None and untimed is not None else None
    use = p.get("avg_machine_utilization_percent")
    measured = None if timed is None or use is None else timed > 0
    return {
        "packed_qty": p.get("packed_qty"), "runs": runs, "untimed_runs": untimed, "timed_runs": timed, "machine_use_measured": measured,
        "orders_created": s.get("orders_created"), "closed_orders": s.get("closed_orders"), "order_to_dispatch_days": s.get("order_to_dispatch_days"),
        "open_value": s.get("open_value"), "open_orders": s.get("open_orders"), "approval_queue": s.get("approval_queue"),
        "delayed_orders": s.get("delayed_orders"), "sealed_dispatches": d.get("sealed_dispatches"), "ready_job_count": d.get("ready_job_count"),
        "qc_pass_percent": q.get("pass_rate"), "qc_checked": q.get("checked"), "qc_failed": q.get("failed"),
        "floor_entries_to_review": e.get("floor_entries_to_review"),
    }


def headline_reasons(headline: dict[str, Any], parts: dict[str, Any]) -> dict[str, str]:
    """For every headline figure that is empty (or not a measurement), why: the part that failed, or nothing to
    measure. A figure with a reason is shown as "Couldn't load" / "Not measured", never as 0."""
    reasons: dict[str, str] = {}
    for key, value in headline.items():
        status = parts.get(HEADLINE_PARTS.get(key, "")) or {}
        if status and status.get("ok") is False:
            reasons[key] = f"Couldn't load: {status.get('error') or 'the service did not answer'}"
        elif value is None:
            reasons[key] = EMPTY_REASONS.get(key, "Nothing to measure in this period")
    if headline.get("machine_use_measured") is False and "machine_use_percent" not in reasons:
        runs, untimed = int(headline.get("runs") or 0), int(headline.get("untimed_runs") or 0)
        reasons["machine_use_percent"] = (
            "No floor run was logged in this period" if runs == 0
            else f"{_en_in(untimed)} of {_en_in(runs)} floor runs have no start or end time"
        )
        reasons.setdefault("machine_use_measured", reasons["machine_use_percent"])
    return reasons


def needs_decision(ctx: Ctx, sales: dict[str, Any], production: dict[str, Any], quality: dict[str, Any], inventory: dict[str, Any],
                   variance: dict[str, Any], exceptions: dict[str, Any], limit: int = 7) -> list[dict[str, Any]]:
    """What needs the owner or the plant head, most urgent first (the top of the Exceptions page). Each line names
    who acts and opens its list."""
    items: list[dict[str, Any]] = []
    delayed = sales.get("delayed_rows") or []
    if delayed:
        oldest = delayed[0]
        items.append({"kind": "late_orders", "tone": "alert", "count": len(delayed), "oldest": oldest.get("due_date"),
                      "title": f"{_plural(len(delayed), 'order is', 'orders are')} late",
                      "detail": f"Oldest due {_day_words(oldest.get('due_date'))} · {oldest.get('order_no') or 'order'} · {oldest.get('customer_name') or 'customer'}",
                      "who": "Sales and plant head", "href": "/reports/exceptions?kind=late", "action": "Late orders"})
    blocked = production.get("blocked_rows") or []
    if blocked:
        first = blocked[0]
        stage = FLOOR_STAGE_WORDS.get(str(first.get("current_stage") or "").upper(), str(first.get("current_stage") or "").title() or "its stage")
        items.append({"kind": "stopped_cards", "tone": "alert", "count": len(blocked), "oldest": None,
                      "title": f"{_plural(len(blocked), 'job card is', 'job cards are')} stopped",
                      "detail": f"{first.get('job_card_no') or 'Card'} at {stage} · {first.get('reason') or 'needs a decision'}",
                      "who": "Plant head", "href": "/reports/exceptions?kind=stopped", "action": "Stopped cards"})
    holds = quality.get("hold_rows") or []
    if holds:
        first = holds[0]
        items.append({"kind": "qc_holds", "tone": "warn", "count": len(holds), "oldest": None,
                      "title": f"{_plural(len(holds), 'QC hold waits', 'QC holds wait')} for a decision",
                      "detail": f"{first.get('job_card_no') or 'Card'} · {first.get('reason') or first.get('hold_reason') or 'quality hold'}",
                      "who": "QC and plant head", "href": "/reports/exceptions?kind=held", "action": "Holds"})
    approvals = int((sales.get("summary") or {}).get("approval_queue") or 0)
    if approvals:
        items.append({"kind": "approvals", "tone": "warn", "count": approvals, "oldest": None,
                      "title": f"{_plural(approvals, 'sales order waits', 'sales orders wait')} for approval",
                      "detail": "Approve to release it to planning" if approvals == 1 else "Approve to release them to planning",
                      "who": "Owner or sales approver", "href": "/sales-orders?status=draft", "action": "Approve"})
    low = (inventory.get("risk_items") or {}).get("low_stock") or []
    if low:
        first = low[0]
        unit = str(first.get("unit") or "").lower()
        items.append({"kind": "low_stock", "tone": "alert" if first.get("severity") == "CRITICAL" else "warn", "count": len(low), "oldest": None,
                      "title": f"{_plural(len(low), 'material is', 'materials are')} below the reorder level",
                      "detail": f"{first.get('name') or first.get('item_code') or 'Material'}: {_en_in(first.get('usable_qty') if first.get('usable_qty') is not None else first.get('available_qty'))} {unit} usable, reorder at {_en_in(first.get('reorder_level'))} {unit}".replace("  ", " "),
                      "who": "Store and purchase", "href": "/reports/exceptions?kind=short", "action": "Low stock"})
    v = variance.get("summary") or {}
    # 30 Nov Reports R4: one counted test item no longer closes the month; every material in use must be counted.
    not_closed = v.get("all_counted") is False if v.get("all_counted") is not None else v.get("actual_entered") is False
    if not_closed and (_number(v.get("ledger_kg")) or 0) > 0:
        month = parse_day(f"{v.get('month')}-01", ctx.end)
        items.append({"kind": "month_open", "tone": "warn", "count": 1, "oldest": None,
                      "title": f"{month:%B} is not closed yet",
                      "detail": f"{_en_in(v.get('ledger_kg'))} kg issued; actual use not counted, so the material check is not final",
                      "who": "Store and plant head", "href": "/production/reconciliation", "action": "Month-end close"})
    flagged = exceptions.get("unscheduled_entries") or []
    if flagged:
        first = flagged[0]
        items.append({"kind": "floor_review", "tone": "warn", "count": len(flagged), "oldest": first.get("business_date"),
                      "title": f"{_plural(len(flagged), 'floor entry waits', 'floor entries wait')} for review",
                      "detail": f"{first.get('check') or 'Review'} · {first.get('job_card_no') or 'card'} · {_day_words(first.get('business_date'))}",
                      "who": "Plant head", "href": "/reports/exceptions?kind=review", "action": "Review"})
    return items[:limit]
