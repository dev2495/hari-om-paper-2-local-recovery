"""Review 29 Nov 2026 (N-G, N-H): NaN / Infinity never reach a service or make the BFF answer 500, and a blank or
₹0 rate never ranks as the cheapest open PO."""
import asyncio
import json
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi import HTTPException
from starlette.requests import Request

from src.routes import purchase
from src.services import http_client as http_client_module
from src.services.http_client import NON_FINITE_DETAIL, proxy_to_service, strict_json_loads
from src.services.purchase_planner import build_planner

RAW_BODIES = [b'{"rate": NaN}', b'{"lines": [{"qty_kg": Infinity}]}', b'{"x": -Infinity}', b'{"qty": 1e999}']


def _request(raw: bytes, method="POST"):
    async def receive():
        return {"type": "http.request", "body": raw, "more_body": False}

    headers = [(b"x-plant-id", b"plant"), (b"content-type", b"application/json")]
    return Request({"type": "http", "method": method, "path": "/", "headers": headers, "query_string": b""}, receive)


@pytest.mark.parametrize("raw", RAW_BODIES)
def test_strict_loads_refuses_non_finite_numbers_in_words(raw):
    with pytest.raises(HTTPException) as refused:
        strict_json_loads(raw)
    assert refused.value.status_code == 422 and refused.value.detail == NON_FINITE_DETAIL
    assert strict_json_loads(b'{"rate": 35.35, "qty": 10, "note": "NaN in text is fine"}')["rate"] == 35.35


@pytest.mark.parametrize("raw", RAW_BODIES)
def test_create_open_order_answers_422_before_any_upstream_call(raw):
    with patch("src.services.rm_calendar.master_vendors", new=AsyncMock()) as vendors, \
            patch.object(http_client_module.http_client, "request", new=AsyncMock()) as upstream:
        with pytest.raises(HTTPException) as refused:
            asyncio.run(purchase.create_open_order(_request(raw), "token"))
    assert refused.value.status_code == 422 and "plain number" in refused.value.detail
    vendors.assert_not_awaited()
    upstream.assert_not_awaited()


@pytest.mark.parametrize("raw", RAW_BODIES)
def test_every_proxy_refuses_a_raw_non_finite_body(raw):
    """The dated-PO revision route (and every other raw-body proxy) never forwards NaN."""
    with patch.object(http_client_module.http_client, "request", new=AsyncMock()) as upstream:
        with pytest.raises(HTTPException) as refused:
            asyncio.run(purchase.revise_purchase_order("po-1", _request(raw), "token"))
    assert refused.value.status_code == 422
    upstream.assert_not_awaited()


def test_a_parsed_nan_json_body_is_422_not_a_500_on_re_encode():
    with patch.object(http_client_module.http_client, "request", new=AsyncMock()) as upstream:
        with pytest.raises(HTTPException) as refused:
            asyncio.run(proxy_to_service("http://inv", "/inventory/x", _request(b"{}"), "token", json_body={"rate": float("nan")}))
    assert refused.value.status_code == 422
    upstream.assert_not_awaited()


def test_normal_and_non_json_bodies_still_pass():
    upstream = AsyncMock(return_value=httpx.Response(200, json={"ok": True}))
    with patch.object(http_client_module.http_client, "request", new=upstream):
        ok = asyncio.run(purchase.revise_purchase_order("po-1", _request(json.dumps({"lines": [{"unit_cost": 35.35}]}).encode()), "token"))
        broken = asyncio.run(purchase.revise_purchase_order("po-1", _request(b"{not json"), "token"))
    assert ok.status_code == 200 and broken.status_code == 200 and upstream.await_count == 2


def test_blank_or_zero_rate_never_ranks_cheapest():
    calendar = {"days": ["2026-12-01"], "materials": [{"item_id": "kraft", "item_code": "K", "need": [100], "arrive": [0]}]}
    carriers = {"kraft": [{"open_order_no": "U-II/1", "rate": 0}, {"open_order_no": "U-II/2", "rate": None},
                          {"open_order_no": "U-II/3", "rate": 44.0}, {"open_order_no": "U-II/4", "rate": 41.5}]}
    grade = build_planner(calendar, {"carriers": carriers})["grades"][0]
    assert grade["cheapest"]["open_order_no"] == "U-II/4"
    assert [row["open_order_no"] for row in grade["carriers"]] == ["U-II/4", "U-II/3", "U-II/1", "U-II/2"]
