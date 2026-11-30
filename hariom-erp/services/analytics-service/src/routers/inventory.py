from fastapi import APIRouter, Depends, HTTPException, Query, Response
from typing import List, Dict, Any
from collections import defaultdict
from src.dependencies import get_current_user_claims, get_token, get_plant_scope
from src.utils import service_get, scope_plant_ids
from src.config import INVENTORY_SERVICE_URL

router = APIRouter(prefix="/inventory", tags=["Inventory Insight"])

@router.get("/valuation")
def inventory_valuation(
    token: str = Depends(get_token),
    plant_scope: dict = Depends(get_plant_scope),
    claims: dict = Depends(get_current_user_claims),
):
    """Stock value in ₹ split by type (30 Nov 2026, Stream E), from the stock summary of each plant.
    Items without a cost are listed in ``no_cost_items`` and left out of the total (never counted as ₹0)."""
    from src.feeds import cache_scope_for
    from src.report_builder import _stock_value, build_context

    ctx = build_context(token, plant_scope, None, None, "day", ["stock"], cache_scope_for(claims))
    if not ctx.ok("stock"):
        raise HTTPException(status_code=502, detail=ctx.parts["stock"].error_text(ctx.plant_names) or "Could not load the stock value")
    value = _stock_value(ctx.data("stock"))
    return {
        "total_value": value["total_inr"],
        "breakdown": [{"type": row["type"], "label": row["label"], "value": row["value_inr"], "items": row["items"], "no_cost_items": row["no_cost_items"]}
                      for row in value["by_type"]],
        "no_cost_count": value["no_cost_count"],
        "no_cost_items": value["no_cost_items"],
        "items": [],
        "calculated_at": ctx.calculated_at,
        "meta": ctx.meta({"total_value": ("stock", None)}, []),
    }


@router.get("/locations")
def inventory_by_location(
    token: str = Depends(get_token),
    plant_scope: dict = Depends(get_plant_scope),
):
    location_totals: dict[str, dict[str, Any]] = {}
    for scoped_plant_id in scope_plant_ids(plant_scope):
        locations = service_get(f"{INVENTORY_SERVICE_URL}/inventory/locations", token, plant_id=scoped_plant_id) or []
        ledger_rows = (service_get(f"{INVENTORY_SERVICE_URL}/ledger", token, plant_id=scoped_plant_id) or {}).get("ledger", [])
        for location in locations:
            location_totals[str(location.get("id"))] = {
                "location_id": location.get("id"),
                "code": location.get("code"),
                "warehouse": location.get("warehouse"),
                "zone": location.get("zone"),
                "bin": location.get("bin"),
                "purpose": location.get("purpose"),
                "qty": 0.0,
            }
        for row in ledger_rows:
            location_id = str(row.get("location_id") or "")
            if not location_id or location_id not in location_totals:
                continue
            location_totals[location_id]["qty"] += float(row.get("qty_change") or 0.0)
    return sorted(
        [
            {**payload, "qty": round(payload["qty"], 2)}
            for payload in location_totals.values()
        ],
        key=lambda item: (item["warehouse"] or "", item["zone"] or "", item["bin"] or ""),
    )


@router.get("/slitting-genealogy")
def slitting_genealogy(
    token: str = Depends(get_token),
    plant_scope: dict = Depends(get_plant_scope),
):
    child_rows: list[dict[str, Any]] = []
    for scoped_plant_id in scope_plant_ids(plant_scope):
        reels = service_get(f"{INVENTORY_SERVICE_URL}/reels", token, plant_id=scoped_plant_id) or []
        for reel in reels:
            if reel.get("parent_reel_id"):
                child_rows.append(
                    {
                        "plant_id": scoped_plant_id,
                        "parent_reel_id": reel.get("parent_reel_id"),
                        "child_reel_id": reel.get("id"),
                        "child_reel_code": reel.get("reel_code"),
                        "weight_kg": float(reel.get("current_weight_kg") or 0.0),
                        "stock_status": reel.get("stock_status"),
                        "location_id": reel.get("location_id"),
                        "genealogy": reel.get("genealogy_metadata") or {},
                    }
                )
    grouped: dict[str, dict[str, Any]] = defaultdict(lambda: {"parent_reel_id": None, "children": [], "total_child_weight_kg": 0.0})
    for row in child_rows:
        parent_key = str(row["parent_reel_id"])
        grouped[parent_key]["parent_reel_id"] = row["parent_reel_id"]
        grouped[parent_key]["children"].append(row)
        grouped[parent_key]["total_child_weight_kg"] += row["weight_kg"]
    return [
        {
            "parent_reel_id": payload["parent_reel_id"],
            "total_child_weight_kg": round(payload["total_child_weight_kg"], 2),
            "children": payload["children"],
        }
        for payload in grouped.values()
    ]
