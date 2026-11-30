"""Record search for the Ctrl K box (30 Nov 2026, plan section 11, Stream D).

One typed text is looked up in parallel in the services' existing list / search endpoints: sales orders
(sales), job cards (production), AIT reels and GRNs (inventory), vendors and customers (masterdata). Each
source has a short timeout; a slow or failing source is reported in ``warnings`` and the others still answer.

Plant scope: the caller's X-Plant-ID goes to every service (they scope their reads). Roles: a kind is only
searched for a role that can open the page its hits link to (the same roles as the sidebar's page and tab in
apps/web-ui/lib/nav-model.json), so a role never gets a hit it cannot open. The services check the token too.
"""
from __future__ import annotations

import asyncio
import os
import re
from typing import Any, Awaitable, Callable
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Depends, Query, Request

from src.middleware.auth import get_token
from src.services.workspace import current_user_claims

router = APIRouter()

SALES_SERVICE_URL = os.getenv("SALES_SERVICE_URL", "http://127.0.0.1:18008")
PRODUCTION_SERVICE_URL = os.getenv("PRODUCTION_SERVICE_URL", "http://127.0.0.1:18004")
INVENTORY_SERVICE_URL = os.getenv("INVENTORY_SERVICE_URL", "http://127.0.0.1:18005")
MASTER_SERVICE_URL = os.getenv("MASTER_SERVICE_URL", "http://127.0.0.1:18002")

SOURCE_TIMEOUT_SECONDS = float(os.getenv("RECORD_SEARCH_TIMEOUT_SECONDS", "2.5"))
PER_KIND = 6
search_http_client = httpx.AsyncClient(timeout=httpx.Timeout(SOURCE_TIMEOUT_SECONDS, connect=1.0))

PRIVILEGED = {"Owner", "Admin"}
# Who may open the page each kind of hit links to (Owner and Admin always). Kept equal to nav-model.json:
ORDERS_ROLES = {"Sales", "Planner", "PlantManager", "Dispatch"}  # Sales › Orders
JOB_CARD_ROLES = {"Planner", "PlantManager", "QC", "InProcessQC", "Operator", "Sales", "Dispatch"}  # Production › Job cards
REEL_TRACE_ROLES = {"Store", "Planner", "PlantManager", "Dispatch", "GRN", "RMIssue"}  # Stores › Stock › Reel trace
GRN_REGISTER_ROLES = {"Store", "PlantManager", "Accounts", "GRN", "InwardQC"}  # Stores › Goods inward › GRN register
PURCHASE_ORDER_ROLES = {"Store", "Planner", "PlantManager"}  # Purchase › Purchase orders (a vendor's POs)

KIND_LABEL = {
    "sales_order": "Sales order",
    "job_card": "Job card",
    "reel": "AIT reel",
    "grn": "GRN",
    "vendor": "Vendor",
    "customer": "Customer",
}


def caller_roles(token: str | None) -> set[str]:
    claims = current_user_claims(token)
    roles = {str(role) for role in (claims.get("roles") or []) if role}
    if claims.get("role"):
        roles.add(str(claims["role"]))
    return roles


def is_gate_only(roles: set[str]) -> bool:
    return "Watchman" in roles and roles <= {"Watchman"}


def _may(roles: set[str], allowed: set[str]) -> bool:
    if is_gate_only(roles):
        return False
    return bool(roles & PRIVILEGED) or bool(roles & allowed)


def searchable_kinds(roles: set[str]) -> list[str]:
    """The kinds this caller may get hits for, in the order they are listed."""
    if is_gate_only(roles):
        return []
    kinds = []
    if _may(roles, ORDERS_ROLES):
        kinds.append("sales_order")
    if _may(roles, JOB_CARD_ROLES):
        kinds.append("job_card")
    if _may(roles, REEL_TRACE_ROLES):
        kinds.append("reel")
    if _may(roles, GRN_REGISTER_ROLES):
        kinds.append("grn")
    if _may(roles, PURCHASE_ORDER_ROLES):  # Owner / Admin open the vendor master; purchase roles the vendor's POs
        kinds.append("vendor")
    if _may(roles, ORDERS_ROLES):  # Owner / Admin open the customer master; order roles the customer's orders
        kinds.append("customer")
    return kinds


def _hit(kind: str, label: Any, href: str, subtitle: str = "") -> dict:
    return {"kind": kind, "kind_label": KIND_LABEL[kind], "label": str(label or ""), "subtitle": subtitle, "href": href}


def _rows(payload: Any) -> list[dict]:
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if isinstance(payload, dict):
        for key in ("items", "rows", "results", "data"):
            if isinstance(payload.get(key), list):
                return [row for row in payload[key] if isinstance(row, dict)]
    return []


def _words(value: Any) -> str:
    return str(value or "").replace("_", " ").strip().capitalize()


def _compact(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def name_matches(text: str, *values: Any) -> bool:
    """Case, spaces and separators ignored: "seema" finds "Seema Paper Mills Ltd", "spm001" finds "SPM-001"."""
    needle = _compact(text)
    return bool(needle) and any(needle in _compact(value) for value in values)


def _kg(value: Any) -> str:
    try:
        return f"{float(value):,.0f} kg"
    except (TypeError, ValueError):
        return ""


def sales_order_hits(payload: Any, text: str) -> list[dict]:
    out = []
    for row in _rows(payload):
        if not row.get("id") or not row.get("order_no"):
            continue
        bits = [f"PO {row['po_number']}" if row.get("po_number") else "", _words(row.get("status"))]
        out.append(_hit("sales_order", row["order_no"], f"/sales-orders/{row['id']}", " · ".join(bit for bit in bits if bit)))
    return out[:PER_KIND]


def job_card_hits(payload: Any, text: str) -> list[dict]:
    out = []
    for row in _rows(payload):
        if not row.get("id") or not row.get("job_card_no"):
            continue
        bits = [row.get("product_size_label") or row.get("product_code") or "", f"{row['released_qty']:,.0f} pcs" if isinstance(row.get("released_qty"), (int, float)) else "", _words(row.get("status"))]
        out.append(_hit("job_card", row["job_card_no"], f"/production/job-cards/{row['id']}", " · ".join(bit for bit in bits if bit)))
    return out[:PER_KIND]


def reel_hits(payload: Any, text: str) -> list[dict]:
    out = []
    for row in _rows(payload):
        if not row.get("id") or not row.get("reel_code"):
            continue
        bits = [row.get("supplier_name") or row.get("supplier_name_snapshot") or "", _kg(row.get("current_weight_kg")), _words(row.get("stock_status") or row.get("status"))]
        out.append(_hit("reel", row["reel_code"], f"/inventory/genealogy?reel={row['id']}", " · ".join(bit for bit in bits if bit)))
    return out[:PER_KIND]


def grn_hits(payload: Any, text: str) -> list[dict]:
    out = []
    for row in _rows(payload):
        if not row.get("id") or not row.get("grn_no"):
            continue
        bits = [row.get("supplier_name") or "", f"challan {row['supplier_challan_no']}" if row.get("supplier_challan_no") else "", str(row.get("received_date") or "")]
        out.append(_hit("grn", row["grn_no"], f"/purchase/receipts/{row['id']}", " · ".join(bit for bit in bits if bit)))
    return out[:PER_KIND]


def vendor_hits(payload: Any, text: str, roles: set[str]) -> list[dict]:
    privileged = bool(roles & PRIVILEGED)
    out = []
    for row in _rows(payload):
        name = row.get("name") or row.get("supplier_name")
        code = row.get("supplier_code") or row.get("code")
        if not row.get("id") or not name or not name_matches(text, name, code):
            continue
        href = f"/masters/vendors?edit={row['id']}" if privileged else f"/purchase?q={quote(str(name))}"
        bits = [str(code or ""), _words(row.get("category") or row.get("supplier_type")), "" if privileged else "its purchase orders"]
        out.append(_hit("vendor", name, href, " · ".join(bit for bit in bits if bit)))
    return out[:PER_KIND]


def customer_hits(payload: Any, text: str, roles: set[str]) -> list[dict]:
    privileged = bool(roles & PRIVILEGED)
    out = []
    for row in _rows(payload):
        name = row.get("name") or row.get("customer_name")
        code = row.get("customer_code") or row.get("code")
        if not row.get("id") or not name or not name_matches(text, name, code):
            continue
        href = f"/masters/customers?edit={row['id']}" if privileged else f"/sales-orders?search={quote(str(name))}"
        bits = [str(code or ""), "" if privileged else "their orders"]
        out.append(_hit("customer", name, href, " · ".join(bit for bit in bits if bit)))
    return out[:PER_KIND]


async def _get(base_url: str, path: str, token: str, plant: str | None, params: dict[str, Any] | None = None) -> Any:
    headers = {"Authorization": f"Bearer {token}"}
    if plant:
        headers["X-Plant-ID"] = plant
    response = await search_http_client.get(f"{base_url}{path}", headers=headers, params=params or {})
    response.raise_for_status()
    return response.json()


def _sources(text: str, token: str, plant: str | None, roles: set[str]) -> dict[str, Callable[[], Awaitable[list[dict]]]]:
    async def sales_orders():
        return sales_order_hits(await _get(SALES_SERVICE_URL, "/sales-orders", token, plant, {"search": text, "limit": PER_KIND, "sort": "newest"}), text)

    async def job_cards():
        return job_card_hits(await _get(PRODUCTION_SERVICE_URL, "/job-cards", token, plant, {"search": text, "limit": PER_KIND}), text)

    async def reels():
        return reel_hits(await _get(INVENTORY_SERVICE_URL, "/reels", token, plant, {"search": text, "limit": PER_KIND}), text)

    async def grns():
        return grn_hits(await _get(INVENTORY_SERVICE_URL, "/inventory/procurement/receipts", token, plant, {"q": text, "limit": PER_KIND}), text)

    async def vendors():
        return vendor_hits(await _get(MASTER_SERVICE_URL, "/master/suppliers/", token, plant), text, roles)

    async def customers():
        return customer_hits(await _get(MASTER_SERVICE_URL, "/master/customers/", token, plant), text, roles)

    return {"sales_order": sales_orders, "job_card": job_cards, "reel": reels, "grn": grns, "vendor": vendors, "customer": customers}


SOURCE_NAME = {"sales_order": "sales orders", "job_card": "job cards", "reel": "reels", "grn": "GRNs", "vendor": "vendors", "customer": "customers"}


def _plain_error(error: BaseException) -> str:
    if isinstance(error, asyncio.TimeoutError):
        return "took too long"
    if isinstance(error, httpx.HTTPStatusError):
        return f"answered {error.response.status_code}"
    if isinstance(error, httpx.RequestError):
        return "not reachable"
    return "failed"


@router.get("/records")
async def search_records(request: Request, q: str = Query(default="", max_length=80), token: str = Depends(get_token)):
    text = " ".join(q.split())
    roles = caller_roles(token)
    kinds = searchable_kinds(roles)
    if len(text) < 2 or not kinds:
        return {"query": text, "items": [], "warnings": [], "searched": kinds if len(text) >= 2 else []}
    plant = request.headers.get("X-Plant-ID")
    sources = _sources(text, token, plant, roles)
    # A reel number has digits; a vendor or customer name has letters. Skip the lookups that cannot match.
    has_digit = any(ch.isdigit() for ch in text)
    has_alpha = any(ch.isalpha() for ch in text)
    wanted = [kind for kind in kinds if not (kind == "reel" and not has_digit) and not (kind in {"vendor", "customer"} and not has_alpha)]
    results = await asyncio.gather(*(asyncio.wait_for(sources[kind](), timeout=SOURCE_TIMEOUT_SECONDS) for kind in wanted), return_exceptions=True)
    items: list[dict] = []
    warnings: list[dict] = []
    for kind, result in zip(wanted, results):
        if isinstance(result, BaseException):
            # A 403 means the service does not let this role read that list: no hits, and nothing to report.
            if isinstance(result, httpx.HTTPStatusError) and result.response.status_code in (401, 403):
                continue
            warnings.append({"source": SOURCE_NAME[kind], "message": _plain_error(result)})
            continue
        items.extend(result)
    return {"query": text, "items": items, "warnings": warnings, "searched": wanted}
