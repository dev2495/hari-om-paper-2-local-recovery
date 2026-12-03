"""Masters are the materials (client rule 2026-10-18: "not showing the list of material in the P.O").

Every paper, adhesive, parchment colour and packing master is something the plant buys, receives,
issues and counts, so each needs a stock item in the plant. This keeps the item master in step:
for every master without a stock item of the same code, the inventory service creates one.
Existing items are never changed. Codes follow the masters so purchase, inward, issue, theory and
the month-end stock count all meet on the same item code.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
from typing import Any

import httpx

from src.services.workspace import current_user_claims

logger = logging.getLogger(__name__)
MASTER_URL = os.getenv("MASTER_SERVICE_URL", "http://127.0.0.1:18002")
INVENTORY_URL = os.getenv("INVENTORY_SERVICE_URL", "http://127.0.0.1:18005")
http_client = httpx.AsyncClient(timeout=20.0)

AUTHORITATIVE_MASTER_TYPES = ("RAW_PAPER", "ADHESIVE", "PARCHMENT", "PACKAGING")
_synced_plants: set[str] = set()
_plant_locks: dict[str, asyncio.Lock] = {}


def _plant_lock(plant: str) -> asyncio.Lock:
    lock = _plant_locks.get(plant)
    if lock is None:
        lock = asyncio.Lock()
        _plant_locks[plant] = lock
    return lock


def mark_plant_dirty(plant_header: str | None) -> None:
    """Force the next items read for this plant to catch up if a master save sync failed."""
    plant = str(plant_header or "").strip()
    if not plant or plant.upper() == "ALL":
        _synced_plants.clear()
    else:
        _synced_plants.discard(plant)


def _active(row: dict[str, Any]) -> bool:
    return str(row.get("active", True)).lower() != "false" and str(row.get("is_active", True)).lower() != "false"


def _text(*parts: Any) -> str:
    return " ".join(str(part).strip() for part in parts if part not in (None, "") and str(part).strip())


def _gsm(value: Any) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return ""
    return f"{number:g} GSM"


def _nominals(values: dict[str, Any]) -> dict[str, float] | None:
    """Master values that inward QC centres its bands on (only real positive numbers)."""
    out: dict[str, float] = {}
    for key, value in values.items():
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if number > 0 and number == number:
            out[key] = number
    return out or None


def _slug(value: str) -> str:
    return re.sub(r"[^A-Z0-9]+", "-", str(value or "").strip().upper()).strip("-")


def parchment_item_code(color: str, vendor_name: str = "", vendor_id: str = "") -> str:
    """PARCH-<COLOUR>-<VENDOR>: separate stock item per colour + vendor (same colour from 2 vendors stays distinct)."""
    color_slug = _slug(color) or "COLOR"
    vendor_slug = _slug(vendor_name)
    if not vendor_slug and vendor_id:
        vendor_slug = _slug(str(vendor_id)[:8])
    if not vendor_slug:
        return f"PARCHMENT-{color_slug}"[:50]
    candidate = f"PARCH-{color_slug}-{vendor_slug}"
    if len(candidate) <= 50:
        return candidate
    # Preserve both colour and vendor uniqueness inside the 50-char limit.
    import hashlib
    suffix = hashlib.sha1(f"{color_slug}|{vendor_slug}|{vendor_id}".encode()).hexdigest()[:6].upper()
    return f"PARCH-{color_slug[:22].rstrip('-')}-{vendor_slug[:12].rstrip('-')}-{suffix}"[:50]


def _tool_code(row: dict[str, Any]) -> str:
    cat = _slug(str(row.get("category") or "TOOL")) or "TOOL"
    raw_code = str(row.get("tool_code") or row.get("code") or "").strip()
    tid = str(row.get("id") or "")
    code = _slug(raw_code) if raw_code else f"TOOL-{cat}-{tid[:8].upper()}"
    if not code.startswith("TOOL-"):
        code = f"TOOL-{code}"
    return code[:50]


def master_sync_payload(
    papers: list[dict],
    adhesives: list[dict],
    colors: list[dict],
    vendors: list[dict],
    boxes: list[dict],
    sheets: list[dict],
    faddas: list[dict],
    tools: list[dict] | None = None,
    *,
    authoritative_types: list[str] | tuple[str, ...] = AUTHORITATIVE_MASTER_TYPES,
) -> dict[str, Any]:
    """Build active stock item lines AND inactive item codes for every master record.

    Any master disabled in masterdb (including a parchment colour whose parent company is disabled,
    or a discontinued/disabled physical tool) is emitted in ``inactive_lines`` so inventory-service
    soft-deactivates it and prevents it from leaking into Opening Stock, PO, GRN, Issue or QC lists.
    """
    lines: list[dict[str, Any]] = []
    inactive_lines: list[dict[str, str]] = []
    seen_inactive: set[tuple[str, str]] = set()

    def _add_inactive(code: str, item_type: str) -> None:
        cleaned = str(code or "").strip()[:50]
        if not cleaned:
            return
        pair = (cleaned.upper(), item_type)
        if pair not in seen_inactive:
            seen_inactive.add(pair)
            inactive_lines.append({"item_code": cleaned, "type": item_type})

    for row in papers:
        code = str(row.get("code") or "").strip()
        if not code:
            continue
        if _active(row):
            lines.append({
                "item_code": code,
                "name": _text(row.get("variety") or "Paper", _gsm(row.get("gsm"))) or code,
                "type": "RAW_PAPER",
                "uom": "KG",
                "nominals": _nominals({"gsm": row.get("gsm"), "bf": row.get("bf"), "caliper_mm": row.get("thickness_mm"), "ply_bond": row.get("ply_bond"), "bulk": row.get("bulk_factor"), "width_mm": row.get("width_mm")}),
                "group": str(row.get("variety") or "").strip() or None,
            })
        else:
            _add_inactive(code, "RAW_PAPER")

    for row in adhesives:
        code = str(row.get("internal_code") or row.get("code") or "").strip()
        if not code:
            continue
        if _active(row):
            lines.append({
                "item_code": code,
                "name": _text(row.get("name"), f"({row.get('variety')})" if row.get("variety") else "") or code,
                "type": "ADHESIVE",
                "uom": "KG",
                "nominals": _nominals({"viscosity": row.get("viscosity"), "solid_content": row.get("solid_content_percent"), "ph": row.get("ph")}),
                "group": str(row.get("variety") or "").strip() or None,
            })
        else:
            _add_inactive(code, "ADHESIVE")

    vendors_by_id = {str(row.get("id")): row for row in vendors if row.get("id") is not None}
    for row in colors:
        color = str(row.get("color_name") or "").strip()
        if not color:
            continue
        vid = str(row.get("vendor_id") or "").strip()
        vendor = vendors_by_id.get(vid)
        vname = str(row.get("vendor_name") or (vendor.get("name") if vendor else "") or "").strip()
        vendor_active = _active(vendor) if vendor is not None else True
        code = parchment_item_code(color, vname, vid)
        if _active(row) and vendor_active:
            lines.append({
                "item_code": code,
                "name": _text("Parchment", color, f"· {vname}" if vname else ""),
                "type": "PARCHMENT",
                "uom": "KG",
                "group": color.upper() or None,
            })
        else:
            _add_inactive(code, "PARCHMENT")

    for row in boxes:
        code = str(row.get("code") or "").strip()
        if not code:
            continue
        if _active(row):
            lines.append({
                "item_code": code,
                "name": _text("Box", code, row.get("size_label")),
                "type": "PACKAGING",
                "uom": "PCS",
                "nominals": _nominals({"unit_weight_kg": row.get("weight_kg")}),
                "group": "BOX",
            })
        else:
            _add_inactive(code, "PACKAGING")

    for row in sheets:
        code = str(row.get("sku") or "").strip()
        if not code:
            continue
        if _active(row):
            # All packing items except Box are stocked in KG; per-pc weight converts pieces to kg at Process step.
            lines.append({
                "item_code": code,
                "name": _text("Plastic sheet", code, row.get("size_label")),
                "type": "PACKAGING",
                "uom": "KG",
                "nominals": _nominals({"unit_weight_kg": row.get("weight_kg")}),
                "group": "PLASTIC",
            })
        else:
            _add_inactive(code, "PACKAGING")

    for row in faddas:
        code = str(row.get("sku") or "").strip()
        if not code:
            continue
        if _active(row):
            lines.append({
                "item_code": code,
                "name": _text("Fadda", code),
                "type": "PACKAGING",
                "uom": "KG",
                "nominals": _nominals({"unit_weight_kg": row.get("weight_kg")}),
                "group": "FADDA",
            })
        else:
            _add_inactive(code, "PACKAGING")

    for row in (tools or []):
        code = _tool_code(row)
        status = str(row.get("status") or "ACTIVE").strip().upper()
        if not _active(row) or status == "DISCONTINUED":
            _add_inactive(code, "TOOL")
            continue
        tid = str(row.get("id") or "")
        label = _text(row.get("category"), row.get("name"), row.get("spec_text")) or code
        lines.append({
            "item_code": code,
            "name": label[:200],
            "type": "TOOL",
            "uom": "PCS",
            "inward_uom": "PCS",
            "inward_to_base_factor": 1.0,
            "qc_required": False,
            "group": str(row.get("category") or "").strip().upper() or None,
            "nominals": {"tool_definition_id": tid} if tid else None,
        })

    for line in lines:
        line["item_code"] = line["item_code"][:50]
        line["name"] = line["name"][:200]

    return {
        "lines": lines,
        "inactive_lines": inactive_lines,
        "authoritative_types": list(authoritative_types),
    }


def master_lines(papers: list[dict], adhesives: list[dict], colors: list[dict], vendors: list[dict],
                 boxes: list[dict], sheets: list[dict], faddas: list[dict], tools: list[dict] | None = None) -> list[dict[str, Any]]:
    """Stock item lines (code, name, type, unit) for every active master record."""
    return master_sync_payload(papers, adhesives, colors, vendors, boxes, sheets, faddas, tools=tools)["lines"]


async def _get(url: str, headers: dict[str, str], params: dict[str, Any] | None = None) -> list[dict]:
    response = await http_client.get(url, headers=headers, params=params)
    if response.status_code >= 400:
        raise RuntimeError(f"{url} returned {response.status_code}")
    data = response.json()
    return data if isinstance(data, list) else data.get("items") or []


def plants_for(token: str, plant_header: str | None) -> list[str]:
    plant = str(plant_header or "").strip()
    if plant and plant.upper() != "ALL":
        return [plant]
    claims = current_user_claims(token)
    plants = [str(value) for value in claims.get("allowed_plants") or [] if str(value).strip()]
    return plants or ([str(claims["plant_id"])] if claims.get("plant_id") else [])


# The roles inventory lets create stock items from masters (inventory routers/items.py
# MASTER_SYNC_ROLES; Owner and Admin always pass). Pages call the catch-up sync for every role.
MASTER_SYNC_ROLES = frozenset({"Owner", "Admin", "PlantManager", "Purchase", "Store", "GRN", "Planner", "RMIssue"})


def can_sync(token: str) -> bool:
    claims = current_user_claims(token)
    roles = {str(role) for role in (claims.get("effective_roles") or claims.get("roles") or []) if role}
    for key in ("acting_role", "role"):
        if claims.get(key):
            roles.add(str(claims[key]))
    return bool(roles & MASTER_SYNC_ROLES)


async def sync_master_items(token: str, plant_header: str | None) -> dict[str, Any]:
    """Synchronize active and disabled masters into inventorydb.item_master for the request's plant(s)."""
    result: dict[str, Any] = {"plants": [], "created": [], "conflicts": []}
    if not can_sync(token):
        # Floor, QC and sales roles open rack and count pages too; the store keeps the material list
        # in step for them. Nothing to do and nothing failed, so no 502 and no retry on every page.
        result["skipped"] = "ROLE"
        return result
    deactivated_all: list[str] = []
    reactivated_all: list[str] = []
    inc = {"include_inactive": "true"}
    for plant in plants_for(token, plant_header):
        headers = {"Authorization": f"Bearer {token}", "X-Plant-ID": plant}
        papers, adhesives, colors, vendors, boxes, sheets, faddas = await asyncio.gather(
            _get(f"{MASTER_URL}/master/papers/", headers, params=inc),
            _get(f"{MASTER_URL}/master/adhesives/", headers, params=inc),
            _get(f"{MASTER_URL}/master/parchment/colors", headers, params=inc),
            _get(f"{MASTER_URL}/master/parchment/vendors", headers, params=inc),
            _get(f"{MASTER_URL}/master/packaging/boxes", headers, params=inc),
            _get(f"{MASTER_URL}/master/packaging/plastic-sheets", headers, params=inc),
            _get(f"{MASTER_URL}/master/packaging/fadda", headers, params=inc),
        )
        try:
            tools = await _get(
                f"{MASTER_URL}/master/tools/",
                headers,
                params={"include_inactive": "true", "include_unavailable": "true"},
            )
        except Exception:
            tools = []
        payload = master_sync_payload(
            papers, adhesives, colors, vendors, boxes, sheets, faddas, tools=tools,
            authoritative_types=AUTHORITATIVE_MASTER_TYPES,
        )
        response = await http_client.post(f"{INVENTORY_URL}/items/sync-from-masters", headers=headers, json=payload)
        if response.status_code >= 400:
            raise RuntimeError(f"inventory sync returned {response.status_code}: {response.text[:200]}")
        body = response.json()
        _synced_plants.add(plant)
        deactivated = body.get("deactivated") or []
        reactivated = body.get("reactivated") or []
        result["plants"].append({
            "plant_id": plant,
            "created": len(body.get("created") or []),
            "deactivated": len(deactivated),
            "reactivated": len(reactivated),
        })
        result["created"].extend(body.get("created") or [])
        result["conflicts"].extend(body.get("conflicts") or [])
        deactivated_all.extend(deactivated)
        reactivated_all.extend(reactivated)
    result["deactivated"] = deactivated_all
    result["reactivated"] = reactivated_all
    return result


async def ensure_plant_synced(token: str, plant_header: str | None) -> None:
    """One-time catch-up sync per plant after BFF startup (or after a failed master save sync).

    Guarantees that any masters disabled prior to deploy are deactivated in inventorydb before the
    first GET /api/inventory/items returns, even if the user's browser cached an earlier sync marker.
    """
    if not can_sync(token):
        return
    plants = plants_for(token, plant_header)
    missing = [plant for plant in plants if plant not in _synced_plants]
    if not missing:
        return
    for plant in missing:
        async with _plant_lock(plant):
            if plant in _synced_plants:
                continue
            try:
                await asyncio.wait_for(sync_master_items(token, plant), timeout=8.0)
            except Exception:
                logger.warning("startup catch-up master item sync failed for plant %s", plant, exc_info=True)


async def sync_quietly(token: str, plant_header: str | None) -> None:
    """After a master is saved/disabled: awaited best effort, never fails the master save."""
    mark_plant_dirty(plant_header)
    try:
        await asyncio.wait_for(sync_master_items(token, plant_header), timeout=8.0)
    except Exception:  # pragma: no cover - best effort
        logger.warning("master item sync failed", exc_info=True)
