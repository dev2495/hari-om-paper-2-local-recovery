"""Open PO BFF routes (R2 review, 29 Nov 2026): explicit routes with typed ids and a fixed action set.

The old catch-all appended whatever path came after /open-orders/ to the inventory URL, and httpx collapsed "..",
so "..%2F..%2F..%2Fhealth" reached inventory's health and "x%2F.." posted a new open PO past the BFF vendor check.
"""
import asyncio
import json
import uuid

import httpx
import pytest
from fastapi import FastAPI, Response

from src.routes import purchase

OPEN_ID = str(uuid.uuid4())
PO_ID = str(uuid.uuid4())


def _app(forwarded):
    app = FastAPI()
    app.include_router(purchase.router, prefix="/api/purchase")
    app.dependency_overrides[purchase.get_token] = lambda: "test-token"

    async def proxy(base_url, service_path, request, token, **kwargs):
        body = await request.body()
        forwarded.append((request.method, service_path, dict(request.query_params), json.loads(body) if body else None, token))
        return Response(json.dumps({"ok": True}), media_type="application/json")

    return app, proxy


def _run(app, method, path, **kwargs):
    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            return await client.request(method, path, headers={"X-Plant-ID": "plant-a"}, **kwargs)
    return asyncio.run(go())


@pytest.mark.parametrize("method, path, service_path", [
    ("GET", "/api/purchase/open-orders?status=ACTIVE", "/inventory/purchase/open-orders"),
    ("GET", "/api/purchase/open-orders/planner?start=2026-12-01", "/inventory/purchase/open-orders/planner"),
    ("GET", "/api/purchase/open-orders/reports/vendor-on-time?from=2026-11&to=2026-12", "/inventory/purchase/open-orders/reports/vendor-on-time"),
    ("GET", f"/api/purchase/open-orders/{OPEN_ID}", f"/inventory/purchase/open-orders/{OPEN_ID}"),
    ("PUT", f"/api/purchase/open-orders/{OPEN_ID}", f"/inventory/purchase/open-orders/{OPEN_ID}"),
    ("GET", f"/api/purchase/open-orders/{OPEN_ID}/print", f"/inventory/purchase/open-orders/{OPEN_ID}/print"),
    ("GET", f"/api/purchase/open-orders/{OPEN_ID}/pdf", f"/inventory/purchase/open-orders/{OPEN_ID}/pdf"),
    ("POST", f"/api/purchase/open-orders/{OPEN_ID}/approve", f"/inventory/purchase/open-orders/{OPEN_ID}/approve"),
    ("POST", f"/api/purchase/open-orders/{OPEN_ID}/reject", f"/inventory/purchase/open-orders/{OPEN_ID}/reject"),
    ("POST", f"/api/purchase/open-orders/{OPEN_ID}/amend", f"/inventory/purchase/open-orders/{OPEN_ID}/amend"),
    ("POST", f"/api/purchase/open-orders/{OPEN_ID}/short-close", f"/inventory/purchase/open-orders/{OPEN_ID}/short-close"),
    ("POST", f"/api/purchase/open-orders/{OPEN_ID}/cancel", f"/inventory/purchase/open-orders/{OPEN_ID}/cancel"),
    ("POST", f"/api/purchase/open-orders/{OPEN_ID}/release-check", f"/inventory/purchase/open-orders/{OPEN_ID}/release-check"),
    ("POST", f"/api/purchase/open-orders/{OPEN_ID}/dated-orders", f"/inventory/purchase/open-orders/{OPEN_ID}/dated-orders"),
    ("POST", f"/api/purchase/open-orders/dated/{PO_ID}/reschedule", f"/inventory/purchase/open-orders/dated/{PO_ID}/reschedule"),
    ("POST", f"/api/purchase/open-orders/dated/{PO_ID}/pull-next", f"/inventory/purchase/open-orders/dated/{PO_ID}/pull-next"),
])
def test_each_open_po_route_reaches_its_inventory_route(monkeypatch, method, path, service_path):
    forwarded = []
    app, proxy = _app(forwarded)
    monkeypatch.setattr(purchase, "proxy_to_service", proxy)
    monkeypatch.setattr(purchase, "emit_from_response", lambda *a, **k: asyncio.sleep(0))
    response = _run(app, method, path, **({"json": {"expected_version": 1}} if method in {"POST", "PUT"} else {}))
    assert response.status_code == 200, response.text
    assert forwarded[0][1] == service_path and forwarded[0][4] == "test-token"


@pytest.mark.parametrize("method, path", [
    ("GET", "/api/purchase/open-orders/..%2F..%2F..%2Fhealth"),
    ("GET", "/api/purchase/open-orders/..%2F..%2F..%2Freel-issues"),
    ("GET", "/api/purchase/open-orders/%2E%2E/%2E%2E/%2E%2E/health"),
    ("POST", "/api/purchase/open-orders/x%2F.."),
    ("POST", "/api/purchase/open-orders/%2E%2E"),
    ("POST", "/api/purchase/open-orders/%2E%2E/dated-orders"),
    ("GET", "/api/purchase/open-orders/not-a-uuid"),
    ("POST", f"/api/purchase/open-orders/{OPEN_ID}/delete-everything"),
    ("POST", f"/api/purchase/open-orders/{OPEN_ID}/..%2F..%2Forders"),
    ("GET", f"/api/purchase/open-orders/{OPEN_ID}/..%2F..%2F..%2Fhealth"),
    ("GET", f"/api/purchase/open-orders/{OPEN_ID}/history"),
    ("POST", f"/api/purchase/open-orders/dated/{PO_ID}/approve"),
    ("POST", "/api/purchase/open-orders/dated/..%2F..%2Forders/pull-next"),
])
def test_path_tricks_and_unknown_actions_are_never_proxied(monkeypatch, method, path):
    forwarded = []
    app, proxy = _app(forwarded)
    monkeypatch.setattr(purchase, "proxy_to_service", proxy)
    response = _run(app, method, path, **({"json": {"supplier_id": str(uuid.uuid4())}} if method == "POST" else {}))
    assert response.status_code in (404, 405), (response.status_code, response.text)
    assert forwarded == []


def test_service_path_segments_are_quoted():
    assert purchase._open_order_path("dated", "../x", "pull-next") == "/inventory/purchase/open-orders/dated/..%2Fx/pull-next"
