"""Deep-cut reports endpoints introduced by the reports-suite redesign.

These endpoints reshape the existing service data into the new screenshot-grade
report formats. Each route follows the same plant-scope + token pattern as the
rest of analytics-service and degrades gracefully when an upstream service is
unavailable.
"""
from __future__ import annotations

from collections import defaultdict
import os
from zoneinfo import ZoneInfo
from datetime import date, datetime, timedelta
from typing import Any, Optional

from fastapi import APIRouter, Depends, Query

from src.config import (
    INVENTORY_SERVICE_URL,
    MASTER_DATA_SERVICE_URL,
    PRODUCTION_SERVICE_URL,
    SALES_SERVICE_URL,
)
from src.date_utils import parse_date_range
from src.date_utils import plant_today
from src.dependencies import get_current_user_claims, get_plant_scope, get_token
from src.feeds import cache_scope_for
from src.report_builder import build_context, machine_use_rows, overall_machine_use
from src.utils import scope_plant_ids, service_get

router = APIRouter(prefix="/deep", tags=["Deep Cuts"])


def _parse_dt(value: Any) -> Optional[datetime]:
    if value in (None, ""):
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None


def _safe_float(value: Any, fallback: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return fallback
    if result != result:  # NaN check
        return fallback
    return result


# ---------------------------------------------------------------------------
# /deep/machine-utilization — 7×24 heat map of run hours from the floor log (30 Nov 2026, Stream E)
# Machine use = run hours logged ÷ available shift hours of that machine (one definition everywhere).
# ---------------------------------------------------------------------------


def _floor_ctx(token: str, plant_scope: dict, start_date: Optional[str], end_date: Optional[str], default_back: int, parts: list[str], claims: Optional[dict]):
    today = plant_today()
    start = start_date or (today - timedelta(days=default_back)).isoformat()
    end = end_date or today.isoformat()
    return build_context(token, plant_scope, start, end, "day", parts, cache_scope_for(claims))


@router.get("/machine-utilization")
def machine_utilization(
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    token: str = Depends(get_token),
    plant_scope: dict = Depends(get_plant_scope),
    claims: dict = Depends(get_current_user_claims),
):
    ctx = _floor_ctx(token, plant_scope, start_date, end_date, 6, ["prod", "machines"], claims)
    floor = ctx.section("prod", "floor")
    ok = ctx.section_ok("prod", "floor") and ctx.ok("machines")
    rows = machine_use_rows(ctx.data("machines"), floor, ctx.start, ctx.end, ctx.today) if ok else []
    grids = {}
    for block in floor.values():
        grids.update(block.get("heatmap") or {})
    machines = []
    for row in rows:
        grid = grids.get(row["machine_id"]) or [[0.0] * 24 for _ in range(7)]
        stage = str(row.get("stage") or "")
        machines.append({
            "key": row["machine_id"], "machine_id": row["machine_id"], "stage": stage, "machine": row["machine_code"],
            "machine_name": row["machine_name"], "plant_id": row["plant_id"],
            "label": f"{row['machine_name'] or row['machine_code']}",
            "heatmap": grid, "total_hours": row["run_hours"], "available_hours": row["available_hours"],
            "use_percent": row["utilization_percent"], "runs": row["runs"], "untimed_runs": row["untimed_runs"],
            "peak_hour_load": round(max((max(r) for r in grid), default=0.0), 2),
        })
    untimed = sum(int(block.get("untimed_runs") or 0) for block in floor.values())
    return {
        "available_range": {"start_date": ctx.start.isoformat(), "end_date": ctx.end.isoformat()},
        "day_labels": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
        "hour_labels": [f"{h:02d}" for h in range(24)],
        "machines": machines,
        "summary": {"machines_tracked": len(machines) if ok else None, "use_percent": overall_machine_use(rows) if ok else None,
                    "run_hours": round(sum(r["run_hours"] for r in rows), 2) if ok else None,
                    "available_hours": round(sum(r["available_hours"] for r in rows), 2) if ok else None, "untimed_runs": untimed if ok else None},
        "meta": ctx.meta({"machines": ("prod", "floor") if ctx.ok("machines") else ("machines", None)},
                         [{"key": "untimed_runs", "count": untimed, "href": "/production/job-cards",
                           "text": f"{untimed} floor run{'' if untimed == 1 else 's'} {'has' if untimed == 1 else 'have'} no start or end time (left out of machine use)"} if ok and untimed else None]),
    }


# ---------------------------------------------------------------------------
# /deep/customer-360 — per-customer P&L view across sales + dispatch
# ---------------------------------------------------------------------------


@router.get("/customer-360")
def customer_360(
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    token: str = Depends(get_token),
    plant_scope: dict = Depends(get_plant_scope),
):
    today = date.today()
    start, end = parse_date_range(start_date or (today - timedelta(days=30)).isoformat(), end_date or today.isoformat())

    customers: dict[str, dict[str, Any]] = defaultdict(lambda: {
        "customer_id": None,
        "customer_name": "",
        "orders_open": 0,
        "orders_closed": 0,
        "orders_delayed": 0,
        "dispatched_qty": 0.0,
        "dispatched_value": 0.0,
        "open_value": 0.0,
        "on_time_count": 0,
        "completed_count": 0,
        "last_dispatch_at": None,
    })

    for plant_id in scope_plant_ids(plant_scope):
        customer_rows = service_get(
            f"{MASTER_DATA_SERVICE_URL}/master/customers/",
            token,
            plant_id=plant_id,
            required=True,
        ) or []
        customer_names = {
            str(customer.get("id")): str(customer.get("name") or customer.get("customer_code") or customer.get("id"))
            for customer in customer_rows
            if isinstance(customer, dict) and customer.get("id")
        }
        orders = service_get(
            f"{SALES_SERVICE_URL}/sales-orders",
            token,
            params={"limit": 500},
            plant_id=plant_id,
            required=True,
        ) or []
        orders = orders if isinstance(orders, list) else orders.get("items") or []
        for order in orders:
            cust_id = str(order.get("customer_id") or order.get("customer_name") or "UNKNOWN")
            row = customers[cust_id]
            row["customer_id"] = cust_id
            row["customer_name"] = customer_names.get(cust_id) or row["customer_name"] or cust_id
            status = str(order.get("status") or "").upper()
            lines = [line for line in (order.get("lines") or []) if isinstance(line, dict)]
            # Colour-wise rates: the sales line reports its qty-weighted effective rate.
            line_rate = lambda line: _safe_float(line.get("effective_rate_per_pc") if line.get("effective_rate_per_pc") is not None else line.get("rate_per_pc"))  # noqa: E731
            ordered_value = sum(_safe_float(line.get("qty")) * line_rate(line) for line in lines)
            fulfilled_value = sum(_safe_float(line.get("fulfilled_qty")) * line_rate(line) for line in lines)
            open_value = max(0.0, ordered_value - fulfilled_value)
            due_dates = [_parse_dt(line.get("due_date")) for line in lines]
            promise = max((value for value in due_dates if value), default=None)
            dispatch_events = [
                (_parse_dt(log.get("created_at")), _safe_float(log.get("qty")), line_rate(line))
                for line in lines
                for log in (line.get("dispatch_logs") or [])
                if isinstance(log, dict)
            ]
            range_events = [
                event for event in dispatch_events
                if event[0] and start <= event[0].date() <= end
            ]
            dispatched = max((event[0] for event in range_events), default=None)
            final_dispatch = max((event[0] for event in dispatch_events if event[0]), default=None)
            period_dispatch_qty = sum(event[1] for event in range_events)
            period_dispatch_value = sum(event[1] * event[2] for event in range_events)
            if dispatched:
                row["last_dispatch_at"] = max(filter(None, [dispatched.isoformat(), row.get("last_dispatch_at")]))
            if status in {"CLOSED", "COMPLETED", "DISPATCHED"}:
                if final_dispatch and start <= final_dispatch.date() <= end:
                    row["orders_closed"] += 1
                    row["completed_count"] += 1
                    if promise and final_dispatch.date() <= promise.date():
                        row["on_time_count"] += 1
            elif status in {
                "DRAFT",
                "SUBMITTED",
                "APPROVED",
                "OPEN",
                "RELEASED",
                "PARTIALLY_RELEASED",
                "PARTIALLY_DISPATCHED",
                "IN_PROGRESS",
                "PLANNED",
                "CONFIRMED",
            }:
                row["orders_open"] += 1
                row["open_value"] += open_value
                if promise and promise.date() < today:
                    row["orders_delayed"] += 1

            # Dispatch metrics are period-based and sourced from immutable logs;
            # current open order book remains a point-in-time metric.
            row["dispatched_qty"] += period_dispatch_qty
            row["dispatched_value"] += period_dispatch_value

    rows: list[dict[str, Any]] = []
    for cust in customers.values():
        otif = (
            round((cust["on_time_count"] / cust["completed_count"] * 100.0), 1)
            if cust["completed_count"]
            else 0.0
        )
        risk = "ok"
        if cust["orders_delayed"] >= 3 or (cust["orders_delayed"] >= 1 and otif < 75.0):
            risk = "critical"
        elif cust["orders_delayed"] >= 1 or otif < 90.0:
            risk = "watch"
        rows.append(
            {
                **cust,
                "dispatched_value": round(cust["dispatched_value"], 2),
                "open_value": round(cust["open_value"], 2),
                "dispatched_qty": round(cust["dispatched_qty"], 2),
                "otif_percent": otif,
                "risk": risk,
            }
        )
    rows.sort(key=lambda r: r["dispatched_value"] + r["open_value"], reverse=True)
    summary = {
        "active_customers": sum(1 for r in rows if r["orders_open"] > 0),
        "at_risk_customers": sum(1 for r in rows if r["risk"] in {"watch", "critical"}),
        "total_open_value": round(sum(r["open_value"] for r in rows), 2),
        "total_dispatched_value": round(sum(r["dispatched_value"] for r in rows), 2),
    }
    return {
        "available_range": {"start_date": start.isoformat(), "end_date": end.isoformat()},
        "summary": summary,
        "rows": rows[:50],
    }


# ---------------------------------------------------------------------------
# /deep/operator-productivity — operators from the floor log (30 Nov 2026, Stream E)
# ---------------------------------------------------------------------------


@router.get("/operator-productivity")
def operator_productivity(
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    token: str = Depends(get_token),
    plant_scope: dict = Depends(get_plant_scope),
    claims: dict = Depends(get_current_user_claims),
):
    ctx = _floor_ctx(token, plant_scope, start_date, end_date, 7, ["prod"], claims)
    ok = ctx.section_ok("prod", "floor")
    rows = []
    for block in ctx.section("prod", "floor").values():
        for row in block.get("operators") or []:
            rows.append({**row, "primary_stage": row.get("stage_label"), "output_qty": row.get("good"), "completed_stages": row.get("runs")})
    rows.sort(key=lambda r: (-(r.get("good") or 0), str(r.get("operator"))))
    return {
        "available_range": {"start_date": ctx.start.isoformat(), "end_date": ctx.end.isoformat()},
        "summary": {"operators": len({r["operator_key"] for r in rows}) if ok else None, "runs": sum(r["runs"] for r in rows) if ok else None,
                    "completed_stages": sum(r["runs"] for r in rows) if ok else None,
                    "rejected": sum(r["rejected"] for r in rows) if ok else None},
        "rows": rows,
        "meta": ctx.meta({"rows": ("prod", "floor")}, []),
    }


# ---------------------------------------------------------------------------
# /deep/leadtime-anatomy — order → release (sales), days per floor stage (floor log), release → last
# dispatch (sales), for orders closed in the period (30 Nov 2026, Stream E)
# ---------------------------------------------------------------------------


@router.get("/leadtime-anatomy")
def leadtime_anatomy(
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    token: str = Depends(get_token),
    plant_scope: dict = Depends(get_plant_scope),
    claims: dict = Depends(get_current_user_claims),
):
    ctx = _floor_ctx(token, plant_scope, start_date, end_date, 30, ["sales", "prod"], claims)
    sales_ok, floor_ok = ctx.ok("sales"), ctx.section_ok("prod", "floor")
    totals = {}
    if sales_ok:
        from src.report_builder import _sales_totals
        totals = _sales_totals(ctx)
    stages = []
    if sales_ok and totals.get("order_to_release_days") is not None:
        stages.append({"label": "1. Order → released", "days": totals["order_to_release_days"], "samples": int(totals.get("closed_orders") or 0)})
    if floor_ok:
        from src.report_builder import _merge_stage_days
        for index, row in enumerate(_merge_stage_days(ctx.section("prod", "floor").values()), start=2):
            stages.append({"label": f"{index}. {row['label']}", "days": row["avg_days"], "samples": row["samples"]})
    if sales_ok and totals.get("release_to_dispatch_days") is not None:
        stages.append({"label": f"{len(stages) + 1}. Released → last dispatch", "days": totals["release_to_dispatch_days"], "samples": int(totals.get("closed_orders") or 0)})
    return {
        "available_range": {"start_date": ctx.start.isoformat(), "end_date": ctx.end.isoformat()},
        "stages": stages,
        "total_average_days": totals.get("order_to_dispatch_days") if sales_ok else None,
        "samples": int(totals.get("closed_orders") or 0) if sales_ok else None,
        "p50": None, "p90": None,
        "meta": ctx.meta({"orders": ("sales", None), "stages": ("prod", "floor")}, []),
    }


def _percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    k = (len(s) - 1) * (p / 100.0)
    f = int(k)
    c = min(f + 1, len(s) - 1)
    if f == c:
        return round(s[int(k)], 2)
    d0 = s[f] * (c - k)
    d1 = s[c] * (k - f)
    return round(d0 + d1, 2)


# ---------------------------------------------------------------------------
# /deep/scrap-cost-ladder — rejections by reason from the floor log (30 Nov 2026, Stream E). The floor
# records rejections in pieces (bamboos at Winding and Oven), not in ₹, so the ladder is in quantity per
# stage unit; value_inr stays None rather than a made-up rupee figure.
# ---------------------------------------------------------------------------


@router.get("/scrap-cost-ladder")
def scrap_cost_ladder(
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    token: str = Depends(get_token),
    plant_scope: dict = Depends(get_plant_scope),
    claims: dict = Depends(get_current_user_claims),
):
    ctx = _floor_ctx(token, plant_scope, start_date, end_date, 30, ["prod"], claims)
    ok = ctx.section_ok("prod", "floor")
    buckets: dict[tuple, dict[str, Any]] = {}
    for block in ctx.section("prod", "floor").values():
        for row in block.get("rejects") or []:
            key = (row["stage"], row["reason"])
            bucket = buckets.setdefault(key, {"reason": row["reason"], "stage": row["stage"], "stage_label": row.get("stage_label"), "unit": row.get("unit"),
                                              "qty": 0, "events": 0, "value_inr": None, "qty_kg": None})
            bucket["qty"] += int(row.get("qty") or 0)
            bucket["events"] += int(row.get("events") or 0)
    rows = sorted(buckets.values(), key=lambda r: -r["qty"])
    total = sum(r["qty"] for r in rows)
    running = 0
    for row in rows:
        running += row["qty"]
        row["cumulative_pct"] = round(running * 100.0 / total, 1) if total else 0.0
    return {
        "available_range": {"start_date": ctx.start.isoformat(), "end_date": ctx.end.isoformat()},
        "summary": {"total_qty": total if ok else None, "reason_count": len(rows) if ok else None, "events": sum(r["events"] for r in rows) if ok else None,
                    "total_value_inr": None, "total_qty_kg": None},
        "rows": rows,
        "meta": ctx.meta({"rows": ("prod", "floor")}, []),
    }


# ---------------------------------------------------------------------------
# /deep/item-velocity — velocity matrix (days-on-hand × value × burn)
# ---------------------------------------------------------------------------


@router.get("/item-velocity")
def item_velocity(
    horizon_days: int = Query(30, ge=7, le=90),
    token: str = Depends(get_token),
    plant_scope: dict = Depends(get_plant_scope),
):
    items_by_code: dict[str, dict[str, Any]] = {}

    for plant_id in scope_plant_ids(plant_scope):
        balances = service_get(
            f"{INVENTORY_SERVICE_URL}/all-balances",
            token,
            plant_id=plant_id, required=True,
        ) or {}
        items = balances.get("items") if isinstance(balances, dict) else balances
        items = items or []
        for item in items:
            code = item.get("item_code") or item.get("code") or item.get("name")
            if not code:
                continue
            existing = items_by_code.setdefault(
                code,
                {
                    "item_code": code,
                    "name": item.get("name") or code,
                    "type": item.get("type") or "ITEM",
                    "available_qty": 0.0,
                    "value_inr": 0.0,
                    "issued_30d": 0.0,
                },
            )
            existing["available_qty"] += _safe_float(item.get("available_qty"))
            existing["value_inr"] += _safe_float(item.get("value_inr") or item.get("total_value") or 0.0)

        # The stock ledger caps pages at 500 and does not return item codes.
        # Aggregate at source, so a high-volume plant is not truncated or zeroed
        # by a rejected oversized ledger request.
        today = datetime.now(ZoneInfo(os.getenv("PLANT_TIMEZONE", "Asia/Kolkata"))).date()
        issued_rows = service_get(
            f"{INVENTORY_SERVICE_URL}/transactions/aggregate-by-item",
            token,
            params={"start_date": (today - timedelta(days=horizon_days - 1)).isoformat(),
                    "end_date": today.isoformat(), "transaction_types": "ISSUE_PRODUCTION,DISPATCH"},
            plant_id=plant_id, required=True,
        ) or []
        for row in issued_rows:
            code = row.get("item_code")
            if code in items_by_code:
                items_by_code[code]["issued_30d"] += _safe_float(row.get("issued_kg"))

    out: list[dict[str, Any]] = []
    for row in items_by_code.values():
        issued = row["issued_30d"]
        available = row["available_qty"]
        burn_per_day = (issued / horizon_days) if horizon_days > 0 else 0.0
        days_on_hand = (available / burn_per_day) if burn_per_day > 0 else (180.0 if available > 0 else 0.0)
        tone = "ok-rm" if row["type"] != "FG" else "ok-fg"
        if days_on_hand <= 5:
            tone = "critical"
        elif days_on_hand <= 12:
            tone = "warn"
        elif days_on_hand >= 60:
            tone = "dead"
        out.append(
            {
                "item_code": row["item_code"],
                "name": row["name"],
                "type": row["type"],
                "available_qty": round(available, 2),
                "value_inr": round(row["value_inr"], 2),
                "issued_30d": round(issued, 2),
                "burn_per_day": round(burn_per_day, 2),
                "days_on_hand": round(min(180.0, days_on_hand), 1),
                "tone": tone,
            }
        )
    out.sort(key=lambda r: (r["tone"] != "critical", r["tone"] != "warn", -r["value_inr"]))

    summary = {
        "critical": sum(1 for r in out if r["tone"] == "critical"),
        "watch": sum(1 for r in out if r["tone"] == "warn"),
        "dead": sum(1 for r in out if r["tone"] == "dead"),
        "healthy": sum(1 for r in out if r["tone"] in {"ok-rm", "ok-fg"}),
        "horizon_days": horizon_days,
    }
    return {"summary": summary, "rows": out[:80]}
