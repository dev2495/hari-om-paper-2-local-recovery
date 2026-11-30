"""Vendor materials and the oven batch time (30 Nov 2026, Stream A; plan sections 3 and 6).

Masters (mounted at /api/master):
    GET    /vendors/{vendor_id}/materials            linked materials + last rate / last received (inventory GRN lines)
    POST   /vendors/{vendor_id}/materials            link one or more (Masters › Vendors, or "Link and use" on a form)
    PATCH  /vendors/{vendor_id}/materials/{link_id}  the vendor's own name for it
    DELETE /vendors/{vendor_id}/materials/{link_id}  unlink
    GET    /vendor-materials                         every link of the plant (for the PO / open PO / GRN material lists)
    POST   /vendor-materials/seed-from-history       day-one links from POs, open POs and GRNs (Owner / Admin; idempotent)

Production (mounted at /api/production):
    GET    /machines/oven-batch-times                average oven batch time per oven from the floor log

The last rate itself is also open at /api/purchase/v2/vendor-material-facts (the v2 proxy) for the Rate hint.
"""
from __future__ import annotations

import os
from typing import Any

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from src.middleware.auth import get_token
from src.services.http_client import proxy_to_service

router = APIRouter()
oven_router = APIRouter()

MASTER_SERVICE_URL = os.getenv("MASTER_SERVICE_URL", "http://127.0.0.1:18002")
INVENTORY_SERVICE_URL = os.getenv("INVENTORY_SERVICE_URL", "http://127.0.0.1:18005")
PRODUCTION_SERVICE_URL = os.getenv("PRODUCTION_SERVICE_URL", "http://127.0.0.1:18004")
_client = httpx.AsyncClient(timeout=30.0)


def _headers(token: str, request: Request) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {token}"}
    plant = request.headers.get("X-Plant-ID") or request.query_params.get("plant_id")
    if plant:
        headers["X-Plant-ID"] = plant
    return headers


def _json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return {"detail": response.text or "Upstream service answered without JSON"}


def _fail(response: httpx.Response, what: str) -> JSONResponse:
    body = _json(response)
    if not isinstance(body, dict):
        body = {"detail": f"{what} could not be loaded"}
    return JSONResponse(status_code=response.status_code, content=body)


def merge_facts(links: list[dict[str, Any]], facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each linked material with its last rate and last received date (matched by item id, else by code)."""
    by_id = {str(row.get("item_id")): row for row in facts if row.get("item_id")}
    by_code = {str(row.get("item_code") or "").upper(): row for row in facts if row.get("item_code")}
    merged = []
    for link in links:
        fact = by_id.get(str(link.get("item_id") or "")) or by_code.get(str(link.get("item_code") or "").upper()) or {}
        merged.append({**link, **{key: fact.get(key) for key in (
            "last_rate", "last_rate_date", "last_rate_grn_no", "last_rate_receipt_id", "last_received_date", "last_received_grn_no", "uom", "receipts")}})
    return merged


@router.get("/vendors/{vendor_id}/materials")
async def vendor_materials(vendor_id: str, request: Request, token: str = Depends(get_token)):
    headers = _headers(token, request)
    links = await _client.get(f"{MASTER_SERVICE_URL}/master/suppliers/{vendor_id}/materials", headers=headers)
    if links.status_code >= 300:
        return _fail(links, "The vendor's materials")
    body = _json(links)
    facts_ok = True
    facts: list[dict[str, Any]] = []
    plant = headers.get("X-Plant-ID", "")
    if plant and plant.upper() != "ALL":
        try:
            response = await _client.get(f"{INVENTORY_SERVICE_URL}/inventory/procurement/vendor-material-facts",
                                         params={"supplier_id": vendor_id}, headers=headers)
            facts_ok = response.status_code < 300
            facts = (_json(response) or {}).get("items") or [] if facts_ok else []
        except httpx.RequestError:
            facts_ok = False
    else:
        facts_ok = False
    items = merge_facts(body.get("items") or [], facts)
    # Received materials not linked yet are listed apart, so the vendor page can offer to link them.
    linked_ids = {str(row.get("item_id")) for row in items if row.get("item_id")}
    linked_codes = {str(row.get("item_code") or "").upper() for row in items}
    unlinked = [row for row in facts if str(row.get("item_id")) not in linked_ids and str(row.get("item_code") or "").upper() not in linked_codes]
    return {"supplier_id": vendor_id, "items": items, "count": len(items), "received_not_linked": unlinked,
            "facts_loaded": facts_ok}


@router.post("/vendors/{vendor_id}/materials")
async def link_vendor_materials(vendor_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(MASTER_SERVICE_URL, f"/master/suppliers/{vendor_id}/materials", request, token)


@router.patch("/vendors/{vendor_id}/materials/{link_id}")
async def rename_vendor_material(vendor_id: str, link_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(MASTER_SERVICE_URL, f"/master/suppliers/{vendor_id}/materials/{link_id}", request, token)


@router.delete("/vendors/{vendor_id}/materials/{link_id}")
async def unlink_vendor_material(vendor_id: str, link_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(MASTER_SERVICE_URL, f"/master/suppliers/{vendor_id}/materials/{link_id}", request, token)


@router.get("/vendor-materials")
async def plant_vendor_materials(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(MASTER_SERVICE_URL, "/master/vendor-materials", request, token)


@router.post("/vendor-materials/seed-from-history")
async def seed_vendor_materials(request: Request, token: str = Depends(get_token)):
    """Day-one links for the plant in X-Plant-ID: every vendor to every material it appeared with on a PO, an open
    PO or a GRN. Safe to run again (existing links are kept; a second run adds 0). Owner / Admin (both services
    check). Returns the count per vendor for the release note."""
    headers = _headers(token, request)
    plant = headers.get("X-Plant-ID", "")
    if not plant or plant.upper() == "ALL":
        return JSONResponse(status_code=422, content={"detail": "Choose one plant; the history is read and linked plant by plant."})
    history = await _client.get(f"{INVENTORY_SERVICE_URL}/inventory/procurement/vendor-material-history", headers=headers)
    if history.status_code >= 300:
        return _fail(history, "The purchase history")
    rows = (_json(history) or {}).get("rows") or []
    seed_rows = [{"supplier_id": row["supplier_id"], "item_code": row["item_code"], "item_id": row.get("item_id"),
                  "item_name": row.get("item_name"), "material_type": row.get("material_type")}
                 for row in rows if row.get("supplier_id") and row.get("item_code")]
    seeded = await _client.post(f"{MASTER_SERVICE_URL}/master/vendor-materials/seed", json={"rows": seed_rows}, headers=headers)
    if seeded.status_code >= 300:
        return _fail(seeded, "The vendor materials")
    body = _json(seeded)
    return {**body, "history_pairs": len(seed_rows)}


@oven_router.get("/machines/oven-batch-times")
async def oven_batch_times(request: Request, token: str = Depends(get_token)):
    """"Last 30 days: 5.9 h per batch (42 batches, from the oven log)" per oven (production floor log)."""
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/machines/oven-batch-times", request, token)
