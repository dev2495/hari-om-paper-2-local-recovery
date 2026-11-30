"""Customer 360 on the report-builder pattern (30 Nov 2026 Reports R2, server additions 2 and 3).

What changed from the old /deep/customer-360 (500 orders read one list at a time, 50 customers kept, 0% on
time when nothing closed, no meta):
- The figures come from the sales service's per-customer feed (``/analytics-feed/customers``), counted by its
  database with no cap, every customer who has ordered in the plant.
- Parts (sales figures, customer names, complaints, freight, card stages) are fetched side by side per plant,
  each answer cached for two minutes (``src.feeds``); a part that fails is named in ``meta.parts`` with its
  reason and its figures are None, never 0.
- On time (in full) is None, not 0%, when nothing closed with a due date in the period.
- ``compare=previous`` (default) adds the period before, same length (``report_builder.previous_period``).
- The default period is the last 3 months (decision 2).
- ``customer_id=`` answers one customer's page: month by month, open order lines with their stage, dispatches,
  sizes bought, complaints, closures and freight ₹/kg.

The risk rule is the one the page had (decision 7), now said in words:
  At risk = 3 or more orders late now, or 1 late with on time under 75%;
  Watch   = 1 order late now, or on time under 90%;
  On track otherwise. A customer with nothing closed is judged on late orders only.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from typing import Any, Optional

from src.config import INVENTORY_SERVICE_URL, MASTER_DATA_SERVICE_URL, PRODUCTION_SERVICE_URL, SALES_SERVICE_URL
from src.feeds import _POOL, PART_TIMEOUT_SECONDS, Part, PartResult, fetch_part, fetch_plants
from src.report_builder import Ctx, _note, compare_block, normalize_compare, parse_day, previous_period
from src.utils import scope_plant_ids

# The period before is built on its own worker (it fans out on the feeds pool; never the same pool).
_C360_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="analytics-c360")

OTIF_TARGET = 95.0
QUIET_DAYS = 60
STAGE_WORDS = {"SLITTING": "Slitting", "WINDER": "Winding", "OVEN": "Oven", "PROCESS": "Process", "PACKING": "Packing", "DISPATCH": "At the gate",
               "DONE": "Done"}
RISK_WORDS = {"critical": "At risk", "watch": "Watch", "ok": "On track"}
# Figures of the period (compared with the period before); the rest stand as of now.
PERIOD_KEYS = ("dispatched_value", "dispatched_qty", "booked_value", "booked_qty", "customers_served", "otif_percent", "otif_measured", "otif_orders",
               "order_to_dispatch_days", "top3_share")
ONE_PERIOD_KEYS = ("dispatched_value", "dispatched_qty", "booked_value", "otif_percent", "order_to_dispatch_days", "average_rate")


# ── rules (pure, unit-tested) ─────────────────────────────────────────────────────────────────────


def default_period(start_date: Optional[str], end_date: Optional[str], today: date) -> tuple[date, date]:
    """Last 3 months by default: the 1st of the month two months back to today (1 Sep – 30 Nov)."""
    end = parse_day(end_date, today)
    if start_date:
        start = parse_day(start_date, end)
    else:
        index = end.year * 12 + end.month - 1 - 2
        start = date(index // 12, index % 12 + 1, 1)
    if start > end:
        start, end = end, start
    return start, end


def risk_of(delayed: int, otif: Optional[float]) -> tuple[str, str]:
    """(risk, reason in words). Decision 7, as the page had it; on time None (nothing closed) is not a fault."""
    delayed = int(delayed or 0)
    late_words = f"{delayed} order{'' if delayed == 1 else 's'} late now"
    if delayed >= 3:
        return "critical", late_words
    if delayed >= 1 and otif is not None and otif < 75.0:
        return "critical", f"{late_words} and on time {otif:g}% (under 75%)"
    if delayed >= 1:
        return "watch", late_words
    if otif is not None and otif < 90.0:
        return "watch", f"On time {otif:g}% (under 90%)"
    return "ok", "Nothing late" if otif is None else f"On time {otif:g}%, nothing late"


def _city(master: dict[str, Any]) -> Optional[str]:
    return master.get("billing_city") or master.get("shipping_city") or None


def shape_rows(feed_rows: list[dict[str, Any]], masters: dict[str, dict[str, Any]], start: date, end: date, today: date) -> list[dict[str, Any]]:
    """The list rows: names, city, risk, share of dispatch, chips. Every old field kept."""
    total_dispatch = sum(float(row.get("dispatched_value") or 0) for row in feed_rows)
    quiet_before = today - timedelta(days=QUIET_DAYS)
    rows = []
    for row in feed_rows:
        master = masters.get(str(row.get("customer_id"))) or {}
        otif = row.get("otif_percent")
        risk, reason = risk_of(row.get("orders_delayed") or 0, otif)
        last_order = parse_day(row.get("last_order_day"), date.min) if row.get("last_order_day") else None
        first_order = parse_day(row.get("first_order_day"), date.min) if row.get("first_order_day") else None
        dispatched_value = float(row.get("dispatched_value") or 0)
        rows.append({
            **{key: value for key, value in row.items() if key != "lead_days"},
            # the old fields, same meaning
            "customer_name": master.get("name") or "Customer not in Masters",
            "orders_closed": row.get("closed_orders") or 0,
            "on_time_count": row.get("otif_orders") or 0,
            "completed_count": row.get("otif_measured") or 0,
            "last_dispatch_at": row.get("last_dispatch_day"),
            "otif_percent": otif,
            "risk": risk,
            # new
            "risk_label": RISK_WORDS[risk], "risk_reason": reason,
            "customer_code": master.get("customer_code"), "city": _city(master), "state": master.get("billing_state") or master.get("shipping_state"),
            "in_masters": bool(master),
            "share_percent": round(dispatched_value * 100.0 / total_dispatch, 1) if total_dispatch else None,
            "late_now": int(row.get("orders_delayed") or 0) > 0,
            "quiet": last_order is None or last_order < quiet_before,
            "new": bool(first_order and start <= first_order <= end),
            "spark": [m.get("dispatched_value") for m in row.get("months") or []],
        })
    rows.sort(key=lambda r: (-float(r.get("dispatched_value") or 0), -float(r.get("open_value") or 0), str(r.get("customer_name"))))
    return rows


def _weighted_lead(rows: list[dict[str, Any]]) -> Optional[float]:
    count = sum(int(r.get("lead_days_count") or 0) for r in rows)
    return round(sum(float(r.get("lead_days_sum") or 0) for r in rows) / count, 1) if count else None


def summarise(rows: list[dict[str, Any]], feed_rows: list[dict[str, Any]]) -> dict[str, Any]:
    dispatched = round(sum(float(r.get("dispatched_value") or 0) for r in rows), 2)
    measured = sum(int(r.get("otif_measured") or 0) for r in rows)
    good = sum(int(r.get("otif_orders") or 0) for r in rows)
    ranked = sorted(rows, key=lambda r: -float(r.get("dispatched_value") or 0))
    top3 = sum(float(r.get("dispatched_value") or 0) for r in ranked[:3])
    leads = sorted(lead for r in feed_rows for lead in (r.get("lead_days") or []))
    slowest = max((r for r in rows if r.get("order_to_dispatch_days") is not None), key=lambda r: r["order_to_dispatch_days"], default=None)
    return {
        # the old summary keys
        "active_customers": sum(1 for r in rows if int(r.get("orders_open") or 0) > 0),
        "at_risk_customers": sum(1 for r in rows if r["risk"] in {"watch", "critical"}),
        "total_open_value": round(sum(float(r.get("open_value") or 0) for r in rows), 2),
        "total_dispatched_value": dispatched,
        # new
        "customers": len(rows),
        "customers_served": sum(1 for r in rows if float(r.get("dispatched_qty") or 0) > 0),
        "open_customers": sum(1 for r in rows if int(r.get("orders_open") or 0) > 0),
        "critical_customers": sum(1 for r in rows if r["risk"] == "critical"),
        "watch_customers": sum(1 for r in rows if r["risk"] == "watch"),
        "dispatched_value": dispatched,
        "dispatched_qty": round(sum(float(r.get("dispatched_qty") or 0) for r in rows), 2),
        "booked_value": round(sum(float(r.get("booked_value") or 0) for r in rows), 2),
        "booked_qty": round(sum(float(r.get("booked_qty") or 0) for r in rows), 2),
        "open_value": round(sum(float(r.get("open_value") or 0) for r in rows), 2),
        "open_orders": sum(int(r.get("orders_open") or 0) for r in rows),
        "otif_measured": measured, "otif_orders": good,
        "otif_percent": round(good * 100.0 / measured, 1) if measured else None,
        "otif_target": OTIF_TARGET,
        "order_to_dispatch_days": _weighted_lead(rows),
        "order_to_dispatch_p90_days": _nearest(leads, 90),
        "slowest_customer": slowest.get("customer_name") if slowest else None,
        "late_orders": sum(int(r.get("orders_delayed") or 0) for r in rows),
        "late_value": round(sum(float(r.get("late_value") or 0) for r in rows), 2),
        "late_customers": sum(1 for r in rows if r["late_now"]),
        "top3_share": round(top3 * 100.0 / dispatched, 1) if dispatched else None,
        "top_customer_name": ranked[0]["customer_name"] if ranked and dispatched else None,
        "top_customer_share": ranked[0].get("share_percent") if ranked and dispatched else None,
        "chips": {"all": len(rows), "late_now": sum(1 for r in rows if r["late_now"]), "at_risk": sum(1 for r in rows if r["risk"] == "critical"),
                  "quiet": sum(1 for r in rows if r["quiet"]), "new": sum(1 for r in rows if r["new"])},
    }


def _nearest(values: list[float], p: float) -> Optional[float]:
    if not values:
        return None
    rank = max(1, -(-len(values) * p // 100))
    return float(sorted(values)[int(rank) - 1])


def notes_of(rows: list[dict[str, Any]], names_ok: bool) -> list[Optional[dict[str, Any]]]:
    return [
        _note(sum(int(r.get("open_without_rate") or 0) for r in rows), "1 open order has no rate (not in ₹ totals)", "{n} open orders have no rate (not in ₹ totals)",
              "/sales-orders", "no_rate"),
        _note(sum(int(r.get("closed_without_due") or 0) for r in rows), "1 closed order had no due date (left out of on time)",
              "{n} closed orders had no due date (left out of on time)", "/sales-orders", "closed_no_due"),
        _note(sum(1 for r in rows if r["in_masters"] and not r.get("city")), "1 customer has no city", "{n} customers have no city", "/masters/customers", "no_city")
        if names_ok else None,
        _note(sum(1 for r in rows if not r["in_masters"]), "1 customer is not in Masters", "{n} customers are not in Masters", "/masters/customers", "not_in_masters")
        if names_ok else None,
        {"key": "customers", "text": "Customer names could not be loaded", "count": 1} if not names_ok else None,
    ]


def stage_words(cards: list[dict[str, Any]], status: str) -> str:
    """Where an open line stands: the stages its live cards are at, else what the order waits for."""
    live = [c for c in cards if str(c.get("status") or "").upper() not in {"COMPLETED", "CANCELLED"}]
    stages = list(dict.fromkeys(STAGE_WORDS.get(str(c.get("current_stage") or "").upper(), str(c.get("current_stage") or "").title()) for c in live))
    if stages:
        return " · ".join(stage for stage in stages if stage)
    if cards:
        return "Cards done"
    return {"approved": "Not released", "draft": "Draft", "submitted": "Waiting for approval"}.get(status, "Not on a card yet")


# ── fetching ──────────────────────────────────────────────────────────────────────────────────────


def fetch_specs(specs: dict[str, tuple[str, dict[str, Any]]], token: str, plant_ids: list[str], cache_scope: str) -> dict[str, Part]:
    """Like feeds.fetch_parts, for this report's own URLs: every (part, plant) call side by side."""
    jobs = []
    for name, (url, params) in specs.items():
        for plant_id in plant_ids:
            jobs.append((name, plant_id, _POOL.submit(fetch_part, url, token, params=params, plant_id=plant_id, cache_scope=cache_scope)))
    parts = {name: Part(name=name) for name in specs}
    for name, plant_id, future in jobs:
        try:
            result = future.result(timeout=PART_TIMEOUT_SECONDS + 5)
        except Exception:
            result = PartResult(ok=False, status=504, error="The answer took too long.")
        part = parts[name]
        part.ms = max(part.ms, result.ms)
        part.cached = part.cached and result.cached
        if result.ok:
            part.by_plant[plant_id] = result.data
        else:
            part.errors[plant_id] = result.error or "Could not load."
    return parts


def _period_params(start: date, end: date) -> dict[str, str]:
    return {"date_from": start.isoformat(), "date_to": end.isoformat()}


def _masters(ctx: Ctx) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for rows in ctx.data("customers").values():
        for row in rows if isinstance(rows, list) else []:
            if isinstance(row, dict) and row.get("id"):
                out[str(row["id"])] = row
    return out


def _feed_rows(ctx: Ctx, name: str = "cust") -> list[dict[str, Any]]:
    rows = []
    for plant_id, payload in ctx.data(name).items():
        for row in (payload or {}).get("rows") or []:
            rows.append({**row, "plant_id": str(row.get("plant_id") or plant_id).lower()})
    return rows


def _context(token: str, plant_scope: dict, specs: dict[str, tuple[str, dict[str, Any]]], start: date, end: date, cache_scope: str, today: date) -> Ctx:
    plant_ids = scope_plant_ids(plant_scope)
    parts = fetch_specs(specs, token, plant_ids, cache_scope)
    plants = fetch_plants(token, cache_scope)
    return Ctx(parts, plant_ids, [p for p in plants if str(p.get("id")) in plant_ids], start, end, "month", plant_scope, today)


def _list_specs(start: date, end: date) -> dict[str, tuple[str, dict[str, Any]]]:
    return {"cust": (f"{SALES_SERVICE_URL}/analytics-feed/customers", _period_params(start, end)),
            "customers": (f"{MASTER_DATA_SERVICE_URL}/master/customers/", {})}


def _list_summary(token: str, plant_scope: dict, start: date, end: date, cache_scope: str, today: date) -> dict[str, Any]:
    """The period before: its summary only (same rules)."""
    ctx = _context(token, plant_scope, _list_specs(start, end), start, end, cache_scope, today)
    if not ctx.ok("cust"):
        return {"ok": False, "error": ctx.parts["cust"].error_text(ctx.plant_names), "summary": None}
    feed = _feed_rows(ctx)
    return {"ok": True, "error": None, "summary": summarise(shape_rows(feed, _masters(ctx), start, end, today), feed)}


def _with_compare(report: dict[str, Any], keys: tuple[str, ...], previous_range: tuple[date, date], future: Any, pick) -> dict[str, Any]:
    try:
        previous = future.result(timeout=PART_TIMEOUT_SECONDS + 15)
    except Exception as exc:  # the period itself still answers
        previous = {"ok": False, "error": f"The period before could not be worked out ({type(exc).__name__}).", "summary": None}
    summary = pick(previous) if previous.get("ok") else None
    report["compare"] = compare_block(report.get("summary") or {}, summary, keys, previous_range,
                                      None if previous.get("ok") else f"The period before: {previous.get('error') or 'could not be loaded.'}")
    return report


# ── the report ────────────────────────────────────────────────────────────────────────────────────


def customer_360_report(token: str, plant_scope: dict, start_date: Optional[str], end_date: Optional[str], cache_scope: str,
                        compare: Optional[str] = "previous", customer_id: Optional[str] = None, today: Optional[date] = None) -> dict[str, Any]:
    from src.date_utils import plant_today

    today = today or plant_today()
    start, end = default_period(start_date, end_date, today)
    if customer_id:
        return customer_page(token, plant_scope, start, end, cache_scope, compare, customer_id, today)
    wants_compare = normalize_compare(compare) == "previous"
    previous_range = previous_period(start, end)
    future = _C360_POOL.submit(_list_summary, token, plant_scope, previous_range[0], previous_range[1], cache_scope, today) if wants_compare else None

    ctx = _context(token, plant_scope, _list_specs(start, end), start, end, cache_scope, today)
    ok, names_ok = ctx.ok("cust"), ctx.ok("customers")
    feed = _feed_rows(ctx) if ok else []
    rows = shape_rows(feed, _masters(ctx), start, end, today) if ok else []
    summary = summarise(rows, feed) if ok else {key: None for key in summarise([], []).keys()}
    report: dict[str, Any] = {
        "available_range": {"start_date": start.isoformat(), "end_date": end.isoformat()},
        "months": next((payload.get("months") for payload in ctx.data("cust").values() if isinstance(payload, dict) and payload.get("months")), []),
        "summary": summary,
        "rows": rows,
    }
    report["meta"] = ctx.meta({"rows": ("cust", None), "summary": ("cust", None), "names": ("customers", None)},
                              notes_of(rows, names_ok) if ok else [])
    if future is not None:
        _with_compare(report, PERIOD_KEYS, previous_range, future, lambda previous: previous.get("summary"))
    return report


def _one_specs(customer_id: str, start: date, end: date) -> dict[str, tuple[str, dict[str, Any]]]:
    return {"one": (f"{SALES_SERVICE_URL}/analytics-feed/customers/{customer_id}", _period_params(start, end))}


def _one_summary(token: str, plant_scope: dict, customer_id: str, start: date, end: date, cache_scope: str, today: date) -> dict[str, Any]:
    ctx = _context(token, plant_scope, _one_specs(customer_id, start, end), start, end, cache_scope, today)
    if not ctx.ok("one"):
        return {"ok": False, "error": ctx.parts["one"].error_text(ctx.plant_names), "summary": None}
    rows = _feed_rows(ctx, "one")
    return {"ok": True, "error": None, "summary": _one_figures(rows)}


def _one_figures(rows: list[dict[str, Any]]) -> dict[str, Any]:
    qty = sum(float(r.get("dispatched_qty") or 0) for r in rows)
    value = sum(float(r.get("dispatched_value") or 0) for r in rows)
    measured = sum(int(r.get("otif_measured") or 0) for r in rows)
    good = sum(int(r.get("otif_orders") or 0) for r in rows)
    return {
        "dispatched_value": round(value, 2), "dispatched_qty": round(qty, 2),
        "booked_value": round(sum(float(r.get("booked_value") or 0) for r in rows), 2),
        "booked_qty": round(sum(float(r.get("booked_qty") or 0) for r in rows), 2),
        "open_value": round(sum(float(r.get("open_value") or 0) for r in rows), 2),
        "open_qty": round(sum(float(r.get("open_qty") or 0) for r in rows), 2),
        "open_orders": sum(int(r.get("orders_open") or 0) for r in rows),
        "late_orders": sum(int(r.get("orders_delayed") or 0) for r in rows),
        "late_value": round(sum(float(r.get("late_value") or 0) for r in rows), 2),
        "closed_orders": sum(int(r.get("closed_orders") or 0) for r in rows),
        "otif_measured": measured, "otif_orders": good, "otif_percent": round(good * 100.0 / measured, 1) if measured else None,
        "order_to_dispatch_days": _weighted_lead(rows),
        "average_rate": round(value / qty, 2) if qty else None,
        "dispatches": sum(int(r.get("dispatches") or 0) for r in rows),
        "cancelled_orders": sum(int(r.get("cancelled_orders") or 0) for r in rows),
        "short_closed_orders": sum(int(r.get("short_closed_orders") or 0) for r in rows),
        "open_without_rate": sum(int(r.get("open_without_rate") or 0) for r in rows),
        "closed_without_due": sum(int(r.get("closed_without_due") or 0) for r in rows),
    }


def _merge_months(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    for row in rows:
        for month in row.get("months") or []:
            bucket = merged.setdefault(month["month"], {"month": month["month"], "booked_value": 0.0, "dispatched_value": 0.0, "dispatched_qty": 0.0,
                                                        "booked_qty": 0.0, "closed_orders": 0, "otif_measured": 0, "otif_orders": 0})
            for key in ("booked_value", "dispatched_value", "dispatched_qty", "booked_qty", "closed_orders", "otif_measured", "otif_orders"):
                bucket[key] = round(bucket[key] + (month.get(key) or 0), 2)
    out = []
    for key in sorted(merged):
        bucket = merged[key]
        out.append({**bucket, "otif_percent": round(bucket["otif_orders"] * 100.0 / bucket["otif_measured"], 1) if bucket["otif_measured"] else None,
                    "otif_target": OTIF_TARGET})
    return out


def _complaints_of(ctx: Ctx, name: str, start: date, end: date) -> list[dict[str, Any]]:
    """Customer complaints (customer rejections) of this customer in the period. The rejection list carries the
    customer's name, not its id, so it is matched on the name (case and spaces ignored)."""
    wanted = " ".join(str(name or "").lower().split())
    out = []
    for plant_id, rows in ctx.data("complaints").items():
        for row in rows if isinstance(rows, list) else []:
            if " ".join(str(row.get("customer_name") or "").lower().split()) != wanted or not wanted:
                continue
            day = parse_day(str(row.get("effective_date") or row.get("created_at") or "")[:10], date.min)
            if day < start or day > end:
                continue
            out.append({"id": row.get("id"), "date": day.isoformat(), "reason": row.get("reason_label") or row.get("reason_code"), "qty": row.get("rejected_qty"),
                        "size_label": row.get("size_label"), "invoice_ref": row.get("invoice_ref"), "dispatch_ref": row.get("dispatch_ref"),
                        "status": row.get("closure_status") or row.get("status"), "cost_impact": row.get("cost_impact"), "plant_id": plant_id})
    out.sort(key=lambda row: row["date"], reverse=True)
    return out


def _freight_of(ctx: Ctx, customer_id: str) -> Optional[dict[str, Any]]:
    found = [row for payload in ctx.data("freight").values() for row in ((payload or {}).get("rows") or []) if str(row.get("customer_id")) == customer_id]
    if not found:
        return None
    kg = sum(float(row.get("kg") or 0) for row in found)
    cost = sum(float(row.get("cost") or 0) for row in found)
    trips = sum(int(row.get("trips") or 0) for row in found)
    return {"kg": round(kg, 2), "cost": round(cost, 2), "trips": trips, "cost_per_kg": round(cost / kg, 2) if kg else None}


def _card_stages(token: str, plant_ids_by_order: dict[str, str], cache_scope: str) -> tuple[dict[str, list[dict[str, Any]]], Optional[str]]:
    """The live job cards of each open order (production planner list, one call per order, side by side)."""
    jobs = [(order_id, _POOL.submit(fetch_part, f"{PRODUCTION_SERVICE_URL}/job-cards", token, params={"sales_order_id": order_id, "limit": 200},
                                    plant_id=plant_id, cache_scope=cache_scope)) for order_id, plant_id in plant_ids_by_order.items()]
    by_line: dict[str, list[dict[str, Any]]] = {}
    error = None
    for order_id, future in jobs:
        try:
            result = future.result(timeout=PART_TIMEOUT_SECONDS + 5)
        except Exception:
            result = PartResult(ok=False, error="The production service took too long to answer.")
        if not result.ok:
            error = error or result.error
            continue
        for card in result.data if isinstance(result.data, list) else []:
            key = str(card.get("sales_order_line_id") or f"order:{order_id}")
            by_line.setdefault(key, []).append(card)
    return by_line, error


def customer_page(token: str, plant_scope: dict, start: date, end: date, cache_scope: str, compare: Optional[str], customer_id: str,
                  today: date) -> dict[str, Any]:
    wants_compare = normalize_compare(compare) == "previous"
    previous_range = previous_period(start, end)
    future = _C360_POOL.submit(_one_summary, token, plant_scope, customer_id, previous_range[0], previous_range[1], cache_scope, today) if wants_compare else None
    specs = {
        **_one_specs(customer_id, start, end),
        **_list_specs(start, end),
        "complaints": (f"{INVENTORY_SERVICE_URL}/inventory/quality/customer-rejections", {"limit": 500}),
        "freight": (f"{PRODUCTION_SERVICE_URL}/transport/reports/customer-cost", {"from": start.isoformat(), "to": end.isoformat()}),
    }
    ctx = _context(token, plant_scope, specs, start, end, cache_scope, today)
    one_ok = ctx.ok("one")
    masters = _masters(ctx)
    master = masters.get(customer_id) or {}
    one_rows = _feed_rows(ctx, "one") if one_ok else []
    figures = _one_figures(one_rows) if one_ok else None
    otif = figures["otif_percent"] if figures else None
    risk, reason = risk_of(figures["late_orders"], otif) if figures else (None, None)

    open_lines: list[dict[str, Any]] = []
    dispatches: list[dict[str, Any]] = []
    sizes: list[dict[str, Any]] = []
    closures: list[dict[str, Any]] = []
    for plant_id, payload in ctx.data("one").items():
        open_lines += [{**row, "plant_id": row.get("plant_id") or plant_id} for row in (payload or {}).get("open_lines") or []]
        dispatches += (payload or {}).get("dispatches") or []
        sizes += (payload or {}).get("sizes") or []
        closures += (payload or {}).get("closures") or []
    open_lines.sort(key=lambda row: (-(row.get("days_late") or 0), row.get("due_date") or "9999-12-31"))
    dispatches.sort(key=lambda row: row.get("date") or "", reverse=True)

    # Stages of the open lines (production): one call per open order, side by side.
    orders = {str(row["order_id"]): str(row.get("plant_id") or "") for row in open_lines if row.get("status") != "approved"}
    by_line, stage_error = _card_stages(token, {oid: next((p for p in ctx.plant_ids if p.lower() == pid.lower()), pid) for oid, pid in orders.items()},
                                        cache_scope) if orders else ({}, None)
    for row in open_lines:
        cards = by_line.get(str(row.get("line_id"))) or by_line.get(f"order:{row.get('order_id')}") or []
        row["stage"] = stage_words(cards, str(row.get("status") or "")) if not stage_error or cards else None
        row["job_cards"] = [card.get("job_card_no") for card in cards if card.get("job_card_no")]

    plant_ctx_ok = ctx.ok("cust")
    plant_rows = _feed_rows(ctx) if plant_ctx_ok else []
    plant_measured = sum(int(r.get("otif_measured") or 0) for r in plant_rows)
    plant_value = sum(float(r.get("dispatched_value") or 0) for r in plant_rows)
    plant_qty = sum(float(r.get("dispatched_qty") or 0) for r in plant_rows)
    plant = {
        "otif_percent": round(sum(int(r.get("otif_orders") or 0) for r in plant_rows) * 100.0 / plant_measured, 1) if plant_measured else None,
        "order_to_dispatch_days": _weighted_lead(plant_rows),
        "average_rate": round(plant_value / plant_qty, 2) if plant_qty else None,
        "customers": len(plant_rows),
        "share_percent": round(figures["dispatched_value"] * 100.0 / plant_value, 1) if figures and plant_value else None,
    } if plant_ctx_ok else None
    report: dict[str, Any] = {
        "available_range": {"start_date": start.isoformat(), "end_date": end.isoformat()},
        "customer": {
            "id": customer_id, "name": master.get("name") or ("Customer not in Masters" if ctx.ok("customers") else None),
            "code": master.get("customer_code"), "city": _city(master), "state": master.get("billing_state") or master.get("shipping_state"),
            "since": str(master.get("created_at") or "")[:10] or None,
            "first_order_day": min((r.get("first_order_day") for r in one_rows if r.get("first_order_day")), default=None),
            "last_order_day": max((r.get("last_order_day") for r in one_rows if r.get("last_order_day")), default=None),
            "last_dispatch_day": max((r.get("last_dispatch_day") for r in one_rows if r.get("last_dispatch_day")), default=None),
            "payment_terms": master.get("payment_terms"), "category": master.get("category"), "route_km": master.get("route_km"),
            "contact": master.get("primary_contact_name"), "phone": master.get("primary_contact_phone"),
            "plants": sorted({str(r.get("plant_id")) for r in one_rows}),
        },
        "summary": {**(figures or {}), "risk": risk, "risk_label": RISK_WORDS.get(risk or "", None), "risk_reason": reason, "otif_target": OTIF_TARGET},
        "plant": plant,
        "months": _merge_months(one_rows),
        "open_lines": open_lines,
        "dispatches": dispatches,
        "sizes": sizes,
        "closures": closures,
        "complaints": _complaints_of(ctx, master.get("name") or "", start, end) if ctx.ok("complaints") else [],
        "freight": _freight_of(ctx, customer_id) if ctx.ok("freight") else None,
    }
    notes = [
        _note(figures["open_without_rate"], "1 open order has no rate (not in ₹ totals)", "{n} open orders have no rate (not in ₹ totals)", "/sales-orders", "no_rate")
        if figures else None,
        _note(figures["closed_without_due"], "1 closed order had no due date (left out of on time)", "{n} closed orders had no due date (left out of on time)",
              "/sales-orders", "closed_no_due") if figures else None,
        {"key": "no_city", "count": 1, "text": "This customer has no city in Masters", "href": "/masters/customers"} if master and not _city(master) else None,
    ]
    status = ctx.part_status({"summary": ("one", None), "plant": ("cust", None), "names": ("customers", None), "complaints": ("complaints", None),
                              "freight": ("freight", None)})
    status["stages"] = {"ok": stage_error is None, "error": stage_error, "ms": None, "cached": None}
    report["meta"] = {**ctx.meta({}, notes), "parts": status}
    if future is not None:
        _with_compare(report, ONE_PERIOD_KEYS, previous_range, future, lambda previous: previous.get("summary"))
    return report
