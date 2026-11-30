"""30 Nov 2026 Reports R4: Suppliers & paper (server addition 5), on the report-builder pattern.

GET /reports/suppliers?start_date&end_date[&compare=previous|none]: per supplier received kg / reels / ₹,
first-pass QC, rejects, weight short, on time against dated POs and ₹/kg; per grade; the rate by month; the
reels and GRNs behind each supplier. The inventory supplier feed is read per plant side by side (2-minute
cache); a plant that fails is named with its reason and its figures read None, never 0. ``compare`` adds the
same headline figures for the period before (same length, ``previous_period``).
"""
from __future__ import annotations

from datetime import date
from typing import Any, Optional

from fastapi import APIRouter, Depends, Query

from src.config import INVENTORY_SERVICE_URL
from src.dependencies import get_current_user_claims, get_plant_scope, get_token
from src.feeds import _POOL, PART_TIMEOUT_SECONDS, Part, PartResult, cache_scope_for, fetch_part, fetch_plants
from src.material_reports import SUPPLIER_PERIOD_KEYS, suppliers_report
from src.report_builder import _COMPARE_POOL, compare_block, normalize_compare, previous_period, resolve_period
from src.utils import scope_plant_ids

router = APIRouter(prefix="/reports", tags=["Reports"])

SUPPLIER_FEED_URL = f"{INVENTORY_SERVICE_URL}/supplier-report/feed"


def fetch_supplier_part(token: str, plant_ids: list[str], start: date, end: date, cache_scope: str, fetch=fetch_part) -> Part:
    params = {"date_from": start.isoformat(), "date_to": end.isoformat()}
    jobs = [(plant_id, _POOL.submit(fetch, SUPPLIER_FEED_URL, token, params=params, plant_id=plant_id, cache_scope=cache_scope)) for plant_id in plant_ids]
    part = Part(name="suppliers")
    for plant_id, future in jobs:
        try:
            result = future.result(timeout=PART_TIMEOUT_SECONDS + 5)
        except Exception:
            result = PartResult(ok=False, status=504, error="The answer took too long.")
        part.ms = max(part.ms, result.ms)
        part.cached = part.cached and result.cached
        if result.ok:
            part.by_plant[plant_id] = result.data
        else:
            part.errors[plant_id] = result.error or "Could not load."
    return part


def build_suppliers(token: str, plant_scope: dict, start_date: Optional[str], end_date: Optional[str], compare: Optional[str], cache_scope: str,
                    today: Optional[date] = None, fetch=fetch_part, plants: Optional[list[dict[str, Any]]] = None) -> dict[str, Any]:
    from src.date_utils import plant_today

    today = today or plant_today()
    start, end = resolve_period(start_date, end_date, today)
    plant_ids = scope_plant_ids(plant_scope)
    plants = plants if plants is not None else fetch_plants(token, cache_scope)
    names = {str(p.get("id")): str(p.get("name") or p.get("code") or p.get("id")) for p in plants}
    wants_compare = normalize_compare(compare) == "previous"
    previous_range = previous_period(start, end) if wants_compare else None
    # The period before runs on the compare pool (it fans out on the feeds pool; never wait on your own pool).
    previous_future = _COMPARE_POOL.submit(fetch_supplier_part, token, plant_ids, previous_range[0], previous_range[1], cache_scope, fetch) if previous_range else None
    part = fetch_supplier_part(token, plant_ids, start, end, cache_scope, fetch)
    report = suppliers_report({"suppliers": part}, plant_ids, names, start, end)
    report["meta"]["plant_scope"] = "ALL" if plant_scope.get("scope_all") else plant_scope.get("selected_plant_id")
    if previous_future is not None and previous_range is not None:
        try:
            before_part = previous_future.result(timeout=PART_TIMEOUT_SECONDS + 15)
            before = suppliers_report({"suppliers": before_part}, plant_ids, names, previous_range[0], previous_range[1])
            error = None if before_part.ok else f"The period before: {before_part.error_text(names)}"
            report["compare"] = compare_block(report["summary"], before["summary"] if before_part.ok else None, SUPPLIER_PERIOD_KEYS, previous_range, error)
            report["compare"]["suppliers"] = {row["supplier_key"]: {"first_pass_percent": row["first_pass_percent"], "rate_per_kg": row["rate_per_kg"],
                                                                    "kg": row["kg"], "on_time_percent": row["on_time_percent"]}
                                              for row in before["suppliers"]} if before_part.ok else {}
        except Exception as exc:  # the period itself still answers; the compare says why it is missing
            report["compare"] = compare_block(report["summary"], None, SUPPLIER_PERIOD_KEYS, previous_range,
                                              f"The period before could not be worked out ({type(exc).__name__}).")
    return report


@router.get("/suppliers")
def suppliers(
    start_date: Optional[str] = Query(default=None),
    end_date: Optional[str] = Query(default=None),
    compare: Optional[str] = Query(default="previous", description="previous (default): add the period before's figures; none: skip them"),
    token: str = Depends(get_token),
    plant_scope: dict = Depends(get_plant_scope),
    claims: dict = Depends(get_current_user_claims),
):
    return build_suppliers(token, plant_scope, start_date, end_date, compare, cache_scope_for(claims))
