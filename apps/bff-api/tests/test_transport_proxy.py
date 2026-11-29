"""Transport BFF proxies (R3, 29 Nov 2026): every contract route reaches production-service /transport/* unchanged."""
import asyncio
import json

import httpx
import pytest
from fastapi import FastAPI, Response

from src.routes import transport


def _app(forwarded):
    app = FastAPI()
    app.include_router(transport.router, prefix="/api/transport")
    app.dependency_overrides[transport.get_token] = lambda: "test-token"

    async def proxy(base_url, service_path, request, token):
        body = await request.body()
        forwarded.append((request.method, service_path, dict(request.query_params), json.loads(body) if body else None,
                          request.headers.get("X-Plant-ID"), token))
        return Response(json.dumps({"ok": True}), media_type="application/json")

    return app, proxy


@pytest.mark.parametrize("method, path, service_path", [
    ("GET", "/api/transport/vehicles?active=true&type=TEMPO", "/transport/vehicles"),
    ("POST", "/api/transport/trips/v1/close", "/transport/trips/v1/close"),
    ("GET", "/api/transport/trips/match?vehicle_no=GJ15AV7527", "/transport/trips/match"),
    ("POST", "/api/transport/trips/attach-dispatch/d-1", "/transport/trips/attach-dispatch/d-1"),
    ("PATCH", "/api/transport/maintenance/e-1", "/transport/maintenance/e-1"),
    ("GET", "/api/transport/reports/customer-cost?basis=full&from=2026-10-01&to=2026-10-31", "/transport/reports/customer-cost"),
    ("POST", "/api/transport/vehicles/v-1/tyres/opening", "/transport/vehicles/v-1/tyres/opening"),
    ("GET", "/api/transport/fuel-stations/s-1/ledger", "/transport/fuel-stations/s-1/ledger"),
])
def test_routes_forward_to_production_transport(monkeypatch, method, path, service_path):
    forwarded = []
    app, proxy = _app(forwarded)
    monkeypatch.setattr(transport, "proxy_to_service", proxy)

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            kwargs = {"json": {"closing_km": 68246}} if method in {"POST", "PATCH"} else {}
            response = await client.request(method, path, headers={"X-Plant-ID": "plant-a"}, **kwargs)
            assert response.status_code == 200, response.text

    asyncio.run(run())
    assert forwarded[0][1] == service_path and forwarded[0][4] == "plant-a" and forwarded[0][5] == "test-token"


def test_path_values_are_quoted_so_they_stay_under_transport():
    assert transport._service_path("/trips/{trip_id}", {"trip_id": "../dispatch"}) == "/transport/trips/..%2Fdispatch"


def test_unknown_transport_path_is_not_proxied(monkeypatch):
    forwarded = []
    app, proxy = _app(forwarded)
    monkeypatch.setattr(transport, "proxy_to_service", proxy)

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.delete("/api/transport/vehicles/v-1")).status_code == 405
            assert (await client.get("/api/transport/anything-else")).status_code == 404

    asyncio.run(run())
    assert forwarded == []


def test_watchman_may_open_only_the_trip_match():
    from src.main import watchman_may_open

    class Me:
        @staticmethod
        def json():
            return {"roles": ["Watchman"]}

    assert watchman_may_open("/api/transport/trips/match", Me())
    assert not watchman_may_open("/api/transport/trips", Me())
    assert not watchman_may_open("/api/transport/vehicles", Me())
