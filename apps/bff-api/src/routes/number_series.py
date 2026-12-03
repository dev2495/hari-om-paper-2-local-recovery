"""Unified Number Series Settings BFF aggregator across sales, production, and inventory services."""
from __future__ import annotations

import asyncio
import os
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request

from src.middleware.auth import get_token
from src.services.http_client import proxy_to_service
from src.services.workspace import emit_from_response, response_body_json

router = APIRouter(prefix="/system/number-series", tags=["number-series"])

SALES_SERVICE_URL = os.getenv("SALES_SERVICE_URL", "http://127.0.0.1:18008")
PRODUCTION_SERVICE_URL = os.getenv("PRODUCTION_SERVICE_URL", "http://127.0.0.1:18004")
INVENTORY_SERVICE_URL = os.getenv("INVENTORY_SERVICE_URL", "http://127.0.0.1:18005")

SERIES_OWNER: dict[str, tuple[str, str]] = {
    "SALES_ORDER": (SALES_SERVICE_URL, "/sales-orders/number-series"),
    "JOB_CARD": (PRODUCTION_SERVICE_URL, "/planning/number-series"),
    "FG_BOX": (PRODUCTION_SERVICE_URL, "/planning/number-series"),
    "TRANSPORT_TRIP": (PRODUCTION_SERVICE_URL, "/planning/number-series"),
}


async def _fetch(client: httpx.AsyncClient, url: str, headers: dict[str, str]) -> list[dict[str, Any]]:
    try:
        res = await client.get(url, headers=headers)
        if res.status_code == 200:
            body = res.json()
            return body.get("items") or []
    except Exception:
        return []
    return []


@router.get("")
async def list_all_number_series(request: Request, token: str = Depends(get_token)):
    plant_id = request.headers.get("X-Plant-ID", "")
    headers = {"Authorization": f"Bearer {token}"}
    if plant_id:
        headers["X-Plant-ID"] = plant_id
    async with httpx.AsyncClient(timeout=10.0) as client:
        sales_items, prod_items, inv_items = await asyncio.gather(
            _fetch(client, f"{SALES_SERVICE_URL}/sales-orders/number-series", headers),
            _fetch(client, f"{PRODUCTION_SERVICE_URL}/planning/number-series", headers),
            _fetch(client, f"{INVENTORY_SERVICE_URL}/inventory/number-series", headers),
        )
    return {"items": [*sales_items, *prod_items, *inv_items]}


@router.put("/{series_key}")
async def update_number_series(series_key: str, request: Request, token: str = Depends(get_token)):
    key = str(series_key).strip().upper()
    base_url, path_prefix = SERIES_OWNER.get(key, (INVENTORY_SERVICE_URL, "/inventory/number-series"))
    response = await proxy_to_service(base_url, f"{path_prefix}/{key}", request, token)
    payload = response_body_json(response) or {}
    await emit_from_response(
        response,
        token=token,
        event_type="NUMBER_SERIES_UPDATED",
        title=f"Number series updated: {payload.get('label') or key}",
        message=f"Next formatted number preview: {payload.get('preview') or key}",
        href="/system/number-series",
        recipient_roles=["Owner", "Admin"],
        payload={"series_key": key, "preview": payload.get("preview")},
    )
    return response
