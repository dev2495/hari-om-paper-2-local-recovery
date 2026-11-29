"""Review 29 Nov 2026 (N-B): catch-all proxies never walk out of their service route."""
import asyncio
import json
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi import HTTPException
from starlette.requests import Request

from src.main import app
from src.routes import auth, gate, production, purchase, spec
from src.services import http_client as http_client_module
from src.services.http_client import unsafe_service_path

TRAVERSALS = [
    "../../health",
    "..%2F..%2Fhealth",
    "%2e%2e/%2e%2e/health",
    "%2E%2E%2F%2E%2E%2Fhealth",
    "%252e%252e/%252e%252e/health",
    "%25252e%25252e%25252fhealth",
    "..\\..\\health",
    "..%5C..%5Chealth",
    "orders/./x",
    "orders/%2e/x",
    "orders//x",
    "orders/%2F/x",
    "a/b/..",
    ".",
]
NORMAL = ["", "orders", "orders/", "purchase-orders/1b2c/lines", "files/report.v2.pdf", "a..b/c", "search/50%"]


@pytest.mark.parametrize("path", TRAVERSALS)
def test_traversal_variants_are_unsafe(path):
    assert unsafe_service_path("/inventory/procurement/" + path)


@pytest.mark.parametrize("path", NORMAL)
def test_normal_paths_stay_safe(path):
    assert not unsafe_service_path("/inventory/procurement/" + path)
    assert not unsafe_service_path("/jobs/")


def _request(method="GET", body=None, path="/"):
    payload = json.dumps(body).encode() if body is not None else b""

    async def receive():
        return {"type": "http.request", "body": payload, "more_body": False}

    headers = [(b"x-plant-id", b"plant")]
    if body is not None:
        headers.append((b"content-type", b"application/json"))
    return Request({"type": "http", "method": method, "path": path, "headers": headers, "query_string": b""}, receive)


def _proxies():
    return [
        ("purchase v2", lambda p: purchase.procurement_v2_proxy(p, _request(), "token")),
        ("spec season", lambda p: spec.season_proxy(_request(), p, "token")),
        ("spec qc-rules", lambda p: spec.seasonal_rules_proxy(_request(), p, "token")),
        ("spec qc-overlays", lambda p: spec.seasonal_overlays_proxy(_request(), p, "token")),
        ("production entries", lambda p: production.continuous_entries("card", _request(), p, "token")),
        ("production effects", lambda p: production.continuous_effects("card", _request("POST"), p, "token")),
        ("production card id", lambda p: production.continuous_entries(p, _request(), "", "token")),
    ]


@pytest.mark.parametrize("name,call", _proxies(), ids=[name for name, _ in _proxies()])
@pytest.mark.parametrize("path", TRAVERSALS)
def test_every_catch_all_proxy_refuses_traversal_before_calling_upstream(name, call, path):
    from urllib.parse import unquote

    decoded = unquote(path)  # what Starlette hands the route after its single decode
    upstream = AsyncMock(return_value=httpx.Response(200, json={}))
    with patch.object(http_client_module.http_client, "request", new=upstream):
        with pytest.raises(HTTPException) as refused:
            asyncio.run(call(decoded))
    assert refused.value.status_code == 404
    upstream.assert_not_awaited()


@pytest.mark.parametrize("name,call", _proxies()[:6], ids=[name for name, _ in _proxies()[:6]])
def test_every_catch_all_proxy_still_forwards_normal_paths(name, call):
    upstream = AsyncMock(return_value=httpx.Response(200, json={"ok": True}))
    with patch.object(http_client_module.http_client, "request", new=upstream):
        response = asyncio.run(call("rows/abc-123"))
    assert response.status_code == 200
    url = upstream.call_args.kwargs["url"]
    assert url.endswith("/rows/abc-123") and ".." not in url


@pytest.mark.parametrize("path", ["..%2Fhealth", "%252e%252e/health", "x/..%5Chealth", "x//y", "%2e"])
def test_gate_passthrough_refuses_traversal(path):
    from urllib.parse import unquote

    upstream = AsyncMock()
    with patch.object(gate, "_call", new=upstream):
        with pytest.raises(HTTPException) as refused:
            asyncio.run(gate.gate_passthrough(unquote(path), _request(), "token"))
    assert refused.value.status_code == 404
    upstream.assert_not_awaited()


@pytest.mark.parametrize(
    "url",
    [
        "/api/purchase/v2/..%2F..%2Fhealth",
        "/api/purchase/v2/%2e%2e/%2e%2e/health",
        "/api/purchase/v2/%252e%252e/%252e%252e/health",
        "/api/spec/season/..%5C..%5Chealth",
        "/api/spec/qc-rules/%2e%2e%2fhealth",
        "/api/spec/qc-overlays/%252E%252E%252Fhealth",
        "/api/production/job-cards/%2e%2e/entries/x",
        "/api/production/job-cards/c/effects/..%2F..%2Fhealth",
        "/api/auth/users/%2e%2e",
        "/api/gate/..%2Fdocuments",
    ],
)
def test_public_ingress_refuses_encoded_traversal_before_any_route(monkeypatch, url):
    calls = []

    async def validate(target, **kwargs):
        calls.append(target)
        return httpx.Response(200, json={"roles": ["QC"]})

    monkeypatch.setattr(auth.http_client, "get", validate)

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
            return await client.request("GET", url, headers={"Authorization": "Bearer token"})

    response = asyncio.run(run())
    assert response.status_code == 404
    assert calls == []  # refused before the session check or any upstream call
