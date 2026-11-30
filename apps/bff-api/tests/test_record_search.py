"""Ctrl K record search (30 Nov 2026, Stream D): plant-scoped fan-out, and no hit a role cannot open."""
import asyncio
import json
from pathlib import Path
from unittest.mock import patch

import httpx
import jwt
from starlette.requests import Request

from src.routes import record_search as rs

NAV_MODEL = Path(__file__).resolve().parents[2] / "web-ui" / "lib" / "nav-model.json"


def _token(*roles):
    return jwt.encode({"sub": "t@example.com", "roles": list(roles), "role": roles[0] if roles else None}, "x" * 32, algorithm="HS256")


def _request(plant=b"plant-a"):
    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}
    return Request({"type": "http", "method": "GET", "path": "/api/search/records", "headers": [(b"x-plant-id", plant)], "query_string": b""}, receive)


def _page_roles(model, href):
    for workspace in model["workspaces"]:
        for page in workspace["pages"]:
            for tab in [page, *(page.get("tabs") or [])]:
                if tab["href"] == href:
                    roles = set(page.get("roles") or []) - {"Owner", "Admin"}
                    if tab is not page and tab.get("roles"):
                        roles &= set(tab["roles"])
                    return roles
    raise AssertionError(f"{href} not in the nav model")


def test_role_sets_match_the_sidebar_pages_the_hits_open():
    model = json.loads(NAV_MODEL.read_text())
    assert rs.ORDERS_ROLES == _page_roles(model, "/sales-orders")
    assert rs.JOB_CARD_ROLES == _page_roles(model, "/production/job-cards")
    assert rs.REEL_TRACE_ROLES == _page_roles(model, "/inventory/genealogy")
    assert rs.GRN_REGISTER_ROLES == _page_roles(model, "/purchase/receipts")
    assert rs.PURCHASE_ORDER_ROLES == _page_roles(model, "/purchase")


def test_kinds_per_role():
    assert rs.searchable_kinds({"Owner"}) == ["sales_order", "job_card", "reel", "grn", "vendor", "customer"]
    assert rs.searchable_kinds({"Operator"}) == ["job_card"]
    assert rs.searchable_kinds({"Store"}) == ["reel", "grn", "vendor"]
    assert rs.searchable_kinds({"Sales"}) == ["sales_order", "job_card", "customer"]
    assert rs.searchable_kinds({"Accounts"}) == ["grn"]
    assert rs.searchable_kinds({"Watchman"}) == []
    assert rs.searchable_kinds({"Watchman", "Store"}) == ["reel", "grn", "vendor"]


def test_vendor_and_customer_links_follow_the_role():
    vendors = [{"id": "v1", "name": "Seema Paper Mills Ltd", "supplier_code": "SPM-001"}, {"id": "v2", "name": "Vinsol Adhesives"}]
    assert [hit["href"] for hit in rs.vendor_hits(vendors, "seema", {"Owner"})] == ["/masters/vendors?edit=v1"]
    assert [hit["href"] for hit in rs.vendor_hits(vendors, "spm001", {"Store"})] == ["/purchase?q=Seema%20Paper%20Mills%20Ltd"]
    customers = [{"id": "c1", "name": "Sunrise Synthetics Pvt Ltd", "customer_code": "SYN-001"}]
    assert rs.customer_hits(customers, "sunrise", {"Sales"})[0]["href"] == "/sales-orders?search=Sunrise%20Synthetics%20Pvt%20Ltd"


def test_fan_out_skips_kinds_the_role_cannot_open_and_forwards_the_plant():
    calls = []

    async def fake_get(base_url, path, token, plant, params=None):
        calls.append((path, plant))
        if path == "/job-cards":
            return [{"id": "j1", "job_card_no": "26/11/01", "status": "IN_PROGRESS", "released_qty": 200.0}]
        if path == "/reels":
            return [{"id": "r1", "reel_code": "AIT 00001"}]
        return []

    with patch.object(rs, "_get", fake_get):
        body = asyncio.run(rs.search_records(_request(), q="26/11/01", token=_token("Operator")))
    assert [path for path, _ in calls] == ["/job-cards"]
    assert all(plant == "plant-a" for _, plant in calls)
    assert [(hit["kind"], hit["label"], hit["href"]) for hit in body["items"]] == [("job_card", "26/11/01", "/production/job-cards/j1")]


def test_a_slow_or_failing_source_is_a_warning_not_an_error():
    async def fake_get(base_url, path, token, plant, params=None):
        if path == "/sales-orders":
            raise httpx.ConnectError("down")
        if path == "/job-cards":
            await asyncio.sleep(5)
        if path == "/inventory/procurement/receipts":
            raise httpx.HTTPStatusError("no", request=httpx.Request("GET", "http://x"), response=httpx.Response(403))
        return []

    with patch.object(rs, "_get", fake_get), patch.object(rs, "SOURCE_TIMEOUT_SECONDS", 0.05):
        body = asyncio.run(rs.search_records(_request(), q="P/26/001", token=_token("Owner")))
    sources = {warning["source"] for warning in body["warnings"]}
    assert sources == {"sales orders", "job cards"}
    assert body["items"] == []


def test_short_text_and_gate_only_get_nothing():
    assert asyncio.run(rs.search_records(_request(), q="a", token=_token("Owner")))["items"] == []
    assert asyncio.run(rs.search_records(_request(), q="AIT 00001", token=_token("Watchman")))["searched"] == []
