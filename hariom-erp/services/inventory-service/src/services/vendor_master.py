"""The vendor of an open PO comes from this plant's vendor master, checked by inventory itself (R2 review, 29 Nov 2026).

The BFF used to be the only check: a direct call (or a path trick past the BFF) could raise an open PO for a made-up
vendor and GSTIN. Now inventory reads the master row (``/master/suppliers/`` scoped to the X-Plant-ID plant) and builds
the vendor name, snapshot and contact itself; whatever name or snapshot the caller sent is ignored.
"""
from __future__ import annotations

import logging
import os
from typing import Any, Optional

import httpx
from fastapi import HTTPException

log = logging.getLogger(__name__)
_TIMEOUT = 6.0


def _master_url() -> str:
    return (os.getenv("MASTERDATA_SERVICE_URL") or os.getenv("MASTER_DATA_SERVICE_URL") or os.getenv("MASTER_SERVICE_URL")
            or "http://masterdata-service:8002").rstrip("/")


def fetch_vendors(token: str, plant_id: str) -> list[dict[str, Any]]:
    """Active vendors of the plant, or 503 when the master cannot be read (never saved unchecked)."""
    if not token:
        raise HTTPException(503, "The vendor list could not be checked just now. Try again in a minute.")
    try:
        response = httpx.get(f"{_master_url()}/master/suppliers/", headers={"Authorization": f"Bearer {token}", "X-Plant-ID": str(plant_id)},
                             timeout=_TIMEOUT)
        rows = response.json() if response.status_code < 400 else None
    except (httpx.RequestError, ValueError) as exc:
        log.warning("vendor master unavailable: %s", exc)
        rows = None
    if rows is None:
        raise HTTPException(503, "The vendor list could not be checked just now. Try again in a minute.")
    rows = rows if isinstance(rows, list) else rows.get("items", []) if isinstance(rows, dict) else []
    return [row for row in rows if isinstance(row, dict) and row.get("id") and row.get("active", row.get("is_active", True)) is not False]


def vendor_facts(vendor: dict[str, Any]) -> dict[str, Any]:
    """Name, address, GSTIN, contact and the other facts a PO prints (same as the BFF's ``_vendor_facts``)."""
    clean = lambda value: str(value or "").strip()  # noqa: E731
    place = ", ".join(part for part in (clean(vendor.get("city")), clean(vendor.get("state"))) if part)
    if clean(vendor.get("pin_code")):
        place = f"{place} - {clean(vendor.get('pin_code'))}" if place else clean(vendor.get("pin_code"))
    country = clean(vendor.get("country"))
    address = clean(vendor.get("full_address")) or ", ".join(part for part in (clean(vendor.get("address")), clean(vendor.get("address_line2")), place,
                                                                               country if country and country.lower() != "india" else "") if part)
    phone = " / ".join(str(part) for part in (vendor.get("contact_phone"), vendor.get("alt_phone")) if part)
    facts = {
        "supplier_name": clean(vendor.get("name")) or None,
        "supplier_contact": " · ".join(str(part) for part in (vendor.get("contact_name") or vendor.get("contact_person"), vendor.get("contact_phone")) if part) or None,
        "supplier_address": address or None, "supplier_gst_no": vendor.get("gst_no") or None,
        "supplier_legal_name": vendor.get("legal_name") or None, "supplier_pan_no": vendor.get("pan_no") or None,
        "supplier_state": vendor.get("state") or None, "supplier_state_code": vendor.get("state_code") or None,
        "supplier_phone": phone or None, "supplier_email": vendor.get("contact_email") or None, "supplier_msme_no": vendor.get("msme_no") or None,
    }
    return {key: value for key, value in facts.items() if value not in (None, "")}


def checked_vendor(token: str, plant_id: str, supplier_id: Any) -> tuple[str, dict[str, Any], Optional[str]]:
    """(master name, snapshot without the name, contact person) for an active vendor of this plant, or 422."""
    vendor = next((row for row in fetch_vendors(token, plant_id) if str(row.get("id")) == str(supplier_id)), None)
    if vendor is None:
        raise HTTPException(422, "Pick a vendor from this plant's vendor list. This vendor is not in it (unknown, switched off or another plant's).")
    facts = vendor_facts(vendor)
    name = facts.pop("supplier_name", None)
    if not name:
        raise HTTPException(422, "This vendor has no name in the vendor master. Fix it in Masters › Vendors first.")
    contact = str(vendor.get("contact_name") or vendor.get("contact_person") or "").strip() or None
    return name, facts, contact
