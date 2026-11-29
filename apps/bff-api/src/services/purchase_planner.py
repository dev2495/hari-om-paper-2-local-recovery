"""Purchase planner read model (R2, 29 Nov 2026): the RM calendar's MRP picture plus open PO supply.

``build_planner`` is pure (unit-tested): it takes the RM inward calendar payload (``rm_calendar.calendar_for``,
unchanged) and inventory's open PO supply (``/inventory/purchase/open-orders/planner``) and adds

- ``shortages``: one red chip per material on its first shortage day;
- ``grades``: per material, the next 30 days of need, stock, QC pending, coming, the first short day and the
  open POs that carry it, cheapest first;
- ``spec_note``: how many order lines are not counted (no approved spec / recipe);
- ``excel.open_orders``: open PO balances per material for the Excel export.

Demand comes from the spec BOM, which has no paper width, so need is per grade only (``width_note``).
"""
from __future__ import annotations

import os
from datetime import date, timedelta
from typing import Any, Optional

import httpx
from fastapi import HTTPException

from src.services.http_client import http_client

INVENTORY_URL = os.getenv("INVENTORY_SERVICE_URL", "http://127.0.0.1:18005")
NEED_DAYS = 30
WIDTH_NOTE = "Need by width is not known: the spec BOM gives paper per grade, not per reel width."


def _num(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _r(value: float) -> float:
    return round(value + 0.0, 3)


def build_planner(calendar: dict[str, Any], supply: dict[str, Any], *, need_days: int = NEED_DAYS) -> dict[str, Any]:
    days = list(calendar.get("days") or [])
    window = days[:need_days]
    last_day = window[-1] if window else None
    carriers: dict[str, list[dict[str, Any]]] = supply.get("carriers") or {}
    grades, shortages = [], []
    for material in calendar.get("materials") or []:
        item_id = str(material.get("item_id"))
        need_30 = _r(sum(_num(value) for value in (material.get("need") or [])[:need_days]))
        coming_30 = _r(sum(_num(value) for value in (material.get("arrive") or [])[:need_days]))
        short = material.get("first_short") or None
        # Priced carriers first, cheapest first; a blank or ₹0 rate ("rate not agreed yet") never ranks as cheapest.
        carried = sorted(carriers.get(item_id) or [], key=lambda row: (not (float(row.get("rate") or 0) > 0), float(row.get("rate") or 0)))
        short_in_window = bool(short and last_day and str(short.get("date")) <= last_day)
        if short:
            shortages.append({"item_id": item_id, "item_code": material.get("item_code"), "item_name": material.get("item_name"),
                              "uom": material.get("uom"), "date": short.get("date"), "qty_kg": _r(_num(short.get("qty"))),
                              "kind": short.get("kind"), "carried_by": len(carried)})
        if not (need_30 > 0 or short_in_window or carried):
            continue
        grades.append({
            "item_id": item_id, "item_code": material.get("item_code"), "item_name": material.get("item_name"),
            "material_class": material.get("material_class"), "uom": material.get("uom"),
            "need_30": need_30, "stock_now": _r(_num(material.get("stock_now"))), "qc_pending": _r(_num(material.get("qc_pending"))),
            "coming_30": coming_30,
            "short_from": short.get("date") if short_in_window else None,
            "short_qty": _r(_num(short.get("qty"))) if short_in_window else None,
            "carriers": carried, "cheapest": carried[0] if carried else None, "width_note": WIDTH_NOTE,
        })
    grades.sort(key=lambda row: (row["short_from"] or "9999-12-31", row["material_class"] != "PAPER", str(row["item_code"] or "")))
    not_counted = [row for row in calendar.get("warnings") or [] if row.get("not_counted")]
    spec_note = None
    if not_counted:
        count = len({(row.get("order_no"), row.get("line_id")) for row in not_counted})
        spec_note = {"count": count, "text": f"{count} order line{'s have' if count != 1 else ' has'} no approved spec; "
                                             f"{'their' if count != 1 else 'its'} paper is not counted."}
    excel_rows = []
    for order in supply.get("open_orders") or []:
        for line in order.get("lines") or []:
            excel_rows.append({"open_po_no": order.get("open_po_no"), "status": order.get("status_label"), "supplier_name": order.get("supplier_name"),
                               "item_code": line.get("item_code"), "item_name": line.get("item_name"), "rate": line.get("rate"),
                               "qty_kg": line.get("qty_kg"), "called_off_kg": line.get("called_off_kg"), "received_kg": line.get("received_kg"),
                               "balance_kg": line.get("balance_kg"), "open_po_total_kg": order.get("total_qty_kg"),
                               "open_po_balance_kg": order.get("balance_kg"), "valid_till": order.get("valid_till")})
    return {
        "today": supply.get("today") or calendar.get("today"), "calendar": calendar,
        "open_orders": supply.get("open_orders") or [], "deliveries": supply.get("deliveries") or [],
        "shortages": sorted(shortages, key=lambda row: (str(row["date"]), str(row["item_code"] or ""))),
        "grades": grades, "spec_note": spec_note, "excel": {"open_orders": excel_rows},
    }


async def fetch_open_supply(token: str, plant_id: str, start: date, end: date) -> dict[str, Any]:
    try:
        response = await http_client.get(f"{INVENTORY_URL}/inventory/purchase/open-orders/planner",
                                         headers={"Authorization": f"Bearer {token}", "X-Plant-ID": plant_id},
                                         params={"start": start.isoformat(), "end": end.isoformat()})
    except httpx.RequestError as exc:
        raise HTTPException(502, "Open POs could not be loaded; the planner was not calculated") from exc
    if response.status_code >= 400:
        try:
            detail = response.json().get("detail")
        except ValueError:
            detail = None
        raise HTTPException(response.status_code if response.status_code in (401, 403, 404, 422) else 502,
                            detail if isinstance(detail, str) else "Open POs could not be loaded; the planner was not calculated")
    return response.json()


async def planner_for(token: str, plant_id: Optional[str], *, start: Optional[date], end: Optional[date], weeks: int = 8) -> dict[str, Any]:
    from src.services.rm_calendar import calendar_for, ist_today

    if not plant_id or plant_id.upper() == "ALL":
        raise HTTPException(400, "Select one plant to open the purchase planner")
    today = ist_today()
    first = start or today.replace(day=1)
    last = end or (first + timedelta(days=41))
    supply = await fetch_open_supply(token, plant_id, first, last)
    calendar = await calendar_for(token, plant_id, weeks=weeks)
    return build_planner(calendar, supply)
