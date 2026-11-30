"""Dashboard summaries (30 Nov 2026, Stream E: real numbers).

Both endpoints are built from the same parts as the reports (src/report_builder.py): no per-card or
per-order calls. ``current_stock_value`` is the stock value in ₹ (it used to add kg and pcs together),
low stock follows the stock-alert reorder rule, and a part that failed reads ``None`` with its reason in
``meta.parts`` instead of 0.
"""
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query

from src.config import SPEC_SERVICE_URL
from src.date_utils import plant_today
from src.dependencies import get_current_user_claims, get_plant_scope, get_token
from src.feeds import cache_scope_for, fetch_part
from src.report_builder import build_context, inventory_report, owner_pack, production_report, sales_report
from src.utils import scope_plant_ids

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])

DISPATCH_EVENT_TYPES = {"SALES_ORDER_DISPATCH_RECORDED", "SO_LINE_DISPATCH_RECORDED"}


def _parse_dt(value: Any) -> Optional[datetime]:
    if value in (None, ""):
        return None
    try:
        return datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None


def _dispatch_qty_from_timeline_events(events: List[Dict[str, Any]], today_iso: str) -> float:
    """Kept for the sales timeline shape (tests): dispatch events of one day."""
    total = 0.0
    for event in events or []:
        if str(event.get("event_type") or "").upper() not in DISPATCH_EVENT_TYPES:
            continue
        ts = _parse_dt(event.get("created_at") or event.get("timestamp"))
        if ts and ts.date().isoformat() == today_iso:
            qty = event.get("qty") if event.get("qty") is not None else (event.get("payload") or {}).get("qty")
            total += float(qty or 0.0)
    return total


def _stage_share(series: List[Dict[str, Any]], stage: str) -> Optional[float]:
    made = sum(float(row.get(f"{stage}_made") or 0) for row in series)
    rejected = sum(float(row.get(f"{stage}_rejected") or 0) for row in series)
    return round(rejected * 100.0 / made, 2) if made else None


@router.get("/overview")
def dashboard_overview(
    token: str = Depends(get_token),
    plant_scope: dict = Depends(get_plant_scope),
    claims: dict = Depends(get_current_user_claims),
):
    today = plant_today().isoformat()
    scope = cache_scope_for(claims)
    ctx = build_context(token, plant_scope, today, today, "day", ["prod", "sales", "stock"], scope)
    production, sales, inventory = production_report(ctx), sales_report(ctx), inventory_report(ctx)
    floor_series = [row for block in ctx.section("prod", "floor").values() for row in block.get("series") or []]
    floor_ok = ctx.section_ok("prod", "floor")
    specs = 0
    specs_ok = True
    for plant_id in scope_plant_ids(plant_scope):
        result = fetch_part(f"{SPEC_SERVICE_URL}/specs/", token, params={"status": "approved", "active_only": True}, plant_id=plant_id, cache_scope=scope)
        if result.ok and isinstance(result.data, list):
            specs += len(result.data)
        else:
            specs_ok = False
    s = sales["summary"]
    closed, open_orders = s.get("closed_orders"), s.get("open_orders")
    return {
        "today_production": production["summary"]["packed_qty"],
        "today_dispatch": s.get("dispatch_qty"),
        "current_stock_value": inventory["summary"]["total_value"],
        "stock_value_by_type": inventory["summary"]["value_by_type"],
        "no_cost_count": inventory["summary"]["no_cost_count"],
        "shrink_percent": _stage_share(floor_series, "oven") if floor_ok else None,
        "scrap_percent": _stage_share(floor_series, "process") if floor_ok else None,
        "bamboo_loss_percent": _stage_share(floor_series, "winder") if floor_ok else None,
        "active_specs": specs if specs_ok else None,
        "low_stock_items": [
            {"item_code": row.get("item_code"), "item_name": row.get("name"), "current_stock": row.get("usable_qty"),
             "reorder_level": row.get("reorder_level"), "category": row.get("type"), "severity": row.get("severity")}
            for row in inventory["risk_items"]["low_stock"]
        ],
        "so_backlog": s.get("backlog_orders"),
        "fill_rate": round(closed * 100.0 / (closed + open_orders), 2) if closed is not None and open_orders is not None and (closed + open_orders) else None,
        "approval_queue": s.get("approval_queue"),
        "meta": ctx.meta({"production": ("prod", "floor"), "sales": ("sales", None), "stock": ("stock", None)},
                         inventory["meta"]["data_notes"] + sales["meta"]["data_notes"]),
    }


@router.get("/owner")
def dashboard_owner(
    start_date: Optional[str] = Query(default=None),
    end_date: Optional[str] = Query(default=None),
    granularity: Optional[str] = Query(default="day"),
    token: str = Depends(get_token),
    plant_scope: dict = Depends(get_plant_scope),
    claims: dict = Depends(get_current_user_claims),
):
    ctx = build_context(token, plant_scope, start_date, end_date, granularity,
                        ["prod", "sales", "stock", "ready", "flagged", "machines", "customers", "close"], cache_scope_for(claims))
    pack = owner_pack(ctx)
    production, sales, inventory = pack["production"], pack["sales"], pack["inventory"]
    return {
        "headline": {
            "released_so_backlog": sales["summary"]["backlog_orders"],
            "today_production": production["summary"]["packed_qty"],
            "today_dispatch": sales["summary"]["dispatch_qty"],
            "current_stock_value": inventory["summary"]["total_value"],
            "active_job_cards": production["summary"]["active_job_cards"],
        },
        "production": {
            "stage_pipeline": {row["stage_type"]: row["count"] for row in production["stage_pipeline"]},
            "blocked_jobs": production["summary"]["blocked_jobs"],
            "machine_hotspots": production["machine_utilization"][:5],
        },
        "commercial": {"delayed_orders": sales["summary"]["delayed_orders"], "dispatch_pending_orders": sales["summary"]["backlog_orders"]},
        "inventory": {"low_stock_items": inventory["risk_items"]["low_stock"], "dispatch_ready_jobs": inventory["summary"]["dispatch_ready_job_count"]},
        "actions": {"approval_queue": sales["summary"]["approval_queue"], "delayed_dispatches": sales["summary"]["delayed_orders"]},
        "filters": pack["filters"],
        "meta": pack["meta"],
        "report_pack": pack,
    }
