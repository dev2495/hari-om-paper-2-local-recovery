"""Incoming QC bill proxies (29 Nov 2026): the bill key stays one path segment under /inventory/quality/incoming/bills."""
import asyncio
import json

import httpx
import pytest
from fastapi import FastAPI, Response

from src.routes import inventory


def _app(forwarded):
    app = FastAPI()
    app.include_router(inventory.router, prefix="/api/inventory")
    app.dependency_overrides[inventory.get_token] = lambda: "test-token"

    async def proxy(base_url, service_path, request, token):
        forwarded.append((request.method, service_path, token))
        return Response(json.dumps({"rows": []}), media_type="application/json")

    return app, proxy


@pytest.mark.parametrize("value, segment", [
    ("R:7d3c2a1e-0000-4000-8000-000000000001", "R:7d3c2a1e-0000-4000-8000-000000000001"),
    ("../purchase", "..%2Fpurchase"),
    ("..", "%2E%2E"),
    (".", "%2E"),
    ("a?b#c", "a%3Fb%23c"),
    ("G:B/26/01", "G:B%2F26%2F01"),
])
def test_bill_key_is_one_quoted_segment(value, segment):
    assert inventory._bill_segment(value) == segment


@pytest.mark.parametrize("method, suffix", [("GET", ""), ("POST", "/entries"), ("POST", "/change-decision")])
def test_dot_dot_bill_key_never_climbs_out_of_the_bill_routes(monkeypatch, method, suffix):
    forwarded = []
    app, proxy = _app(forwarded)
    monkeypatch.setattr(inventory, "proxy_to_service", proxy)

    async def no_notice(*args, **kwargs):
        return None

    import src.services.incoming_bill_events as events
    monkeypatch.setattr(events, "notify_bill_entries", no_notice)

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            # %2E%2E reaches the route as the bill key ".." (the path is decoded before routing).
            response = await client.request(method, f"/api/inventory/quality/incoming/bills/%2E%2E{suffix}",
                                            **({"json": {"rows": []}} if method == "POST" else {}))
            assert response.status_code == 200, response.text

    asyncio.run(run())
    assert forwarded == [(method, f"/inventory/quality/incoming/bills/%2E%2E{suffix}", "test-token")]
