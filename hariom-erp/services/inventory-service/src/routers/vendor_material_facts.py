"""What the purchase records say about a vendor and a material (30 Nov 2026, plan section 3).

    GET /inventory/procurement/vendor-material-facts?supplier_id=…[&item_id=…]
        Per material of that vendor's received GRN lines: the last rate ("Last: ₹46.50/kg on 12 Nov · GRN P/26/011")
        and the last received date. Read only; any signed-in user of the plant (the PO, open PO and inward forms).
    GET /inventory/procurement/vendor-material-history
        Every (vendor, material) pair that appeared on a PO, an open PO or a GRN of this plant: the day-one seed
        of the vendor materials list (the BFF sends it to the masters service). Owner / Admin.
"""
from __future__ import annotations

import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import ItemMaster, PurchaseOrder, PurchaseOrderLine, PurchaseReceipt, PurchaseReceiptLine
from ..models_open_po import PurchaseOpenOrder, PurchaseOpenOrderLine
from ..utils.auth import get_current_plant, get_current_user, require_role

router = APIRouter(prefix="/inventory/procurement", tags=["vendor-material-facts"])

UNIT_WORDS = {"KG": "kg", "PCS": "pc", "L": "litre", "MT": "t", "NOS": "no."}


def _enum(value: Any) -> str:
    return str(getattr(value, "value", value) or "")


def line_rate(line: Any) -> Optional[float]:
    """The rate a GRN line was received at: the invoice (or challan) rate, else the PO rate, else the cost the
    stock was valued at. A zero or missing rate is "no rate" (never shown as ₹0)."""
    for value in (getattr(line, "invoice_rate", None), getattr(line, "po_rate", None), getattr(line, "unit_cost", None)):
        try:
            number = float(value) if value is not None else None
        except (TypeError, ValueError):
            number = None
        if number is not None and number > 0:
            return round(number, 4)
    return None


def last_facts(rows: list[tuple[Any, Any, Any]]) -> dict[str, dict[str, Any]]:
    """``rows`` are (receipt line, receipt, item) newest first. Per item: the last received date and GRN, and the
    newest line that has a rate (its rate, date and GRN)."""
    facts: dict[str, dict[str, Any]] = {}
    for line, receipt, item in rows:
        key = str(line.item_id)
        uom = _enum(getattr(item, "uom", None)) or "KG"
        entry = facts.get(key)
        if entry is None:
            entry = facts[key] = {
                "item_id": key, "item_code": getattr(item, "item_code", None), "item_name": getattr(item, "name", None),
                "material_type": _enum(getattr(item, "type", None)) or None, "uom": uom,
                "last_received_date": receipt.received_date.isoformat() if receipt.received_date else None,
                "last_received_grn_no": receipt.grn_no, "last_rate": None, "last_rate_date": None, "last_rate_grn_no": None,
                "last_rate_receipt_id": None, "receipts": 0,
            }
        entry["receipts"] += 1
        rate = line_rate(line)
        if entry["last_rate"] is None and rate is not None:
            entry.update(last_rate=rate, last_rate_date=receipt.received_date.isoformat() if receipt.received_date else None,
                         last_rate_grn_no=receipt.grn_no, last_rate_receipt_id=str(receipt.id))
    return facts


@router.get("/vendor-material-facts")
def vendor_material_facts(
    supplier_id: uuid.UUID = Query(...),
    item_id: Optional[uuid.UUID] = Query(default=None),
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(get_current_user),
):
    vendor = func.coalesce(PurchaseReceipt.supplier_id, PurchaseOrder.supplier_id)
    query = (
        db.query(PurchaseReceiptLine, PurchaseReceipt, ItemMaster)
        .join(PurchaseReceipt, PurchaseReceipt.id == PurchaseReceiptLine.receipt_id)
        .outerjoin(PurchaseOrder, PurchaseOrder.id == PurchaseReceipt.purchase_order_id)
        .join(ItemMaster, ItemMaster.id == PurchaseReceiptLine.item_id)
        .filter(PurchaseReceipt.plant_id == plant_id, PurchaseReceipt.status != "VOID", vendor == supplier_id)
    )
    if item_id:
        query = query.filter(PurchaseReceiptLine.item_id == item_id)
    rows = query.order_by(PurchaseReceipt.received_date.desc(), PurchaseReceipt.created_at.desc(), PurchaseReceiptLine.created_at.desc()).limit(5000).all()
    facts = last_facts(rows)
    return {"supplier_id": str(supplier_id), "items": sorted(facts.values(), key=lambda row: str(row.get("item_code") or "")), "count": len(facts)}


@router.get("/vendor-material-history")
def vendor_material_history(
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin"])),
):
    """Distinct (vendor, material) pairs from POs (every status), open POs and GRNs of this plant."""
    pairs: dict[tuple[str, str], dict[str, Any]] = {}

    def add(supplier_id: Any, supplier_name: Any, item: Any, source: str) -> None:
        if not supplier_id or item is None:
            return
        key = (str(supplier_id), str(item.id))
        row = pairs.get(key)
        if row is None:
            row = pairs[key] = {"supplier_id": str(supplier_id), "supplier_name": supplier_name, "item_id": str(item.id),
                                "item_code": item.item_code, "item_name": item.name, "material_type": _enum(item.type) or None, "sources": []}
        if source not in row["sources"]:
            row["sources"].append(source)
        if not row.get("supplier_name") and supplier_name:
            row["supplier_name"] = supplier_name

    for order, item in (db.query(PurchaseOrder, ItemMaster).join(PurchaseOrderLine, PurchaseOrderLine.purchase_order_id == PurchaseOrder.id)
                        .join(ItemMaster, ItemMaster.id == PurchaseOrderLine.item_id).filter(PurchaseOrder.plant_id == plant_id).all()):
        add(order.supplier_id, order.supplier_name_snapshot, item, "PO")
    for order, item in (db.query(PurchaseOpenOrder, ItemMaster).join(PurchaseOpenOrderLine, PurchaseOpenOrderLine.open_order_id == PurchaseOpenOrder.id)
                        .join(ItemMaster, ItemMaster.id == PurchaseOpenOrderLine.item_id).filter(PurchaseOpenOrder.plant_id == plant_id).all()):
        add(order.supplier_id, order.supplier_name_snapshot, item, "OPEN_PO")
    for receipt, order, item in (db.query(PurchaseReceipt, PurchaseOrder, ItemMaster)
                                 .join(PurchaseReceiptLine, PurchaseReceiptLine.receipt_id == PurchaseReceipt.id)
                                 .outerjoin(PurchaseOrder, PurchaseOrder.id == PurchaseReceipt.purchase_order_id)
                                 .join(ItemMaster, ItemMaster.id == PurchaseReceiptLine.item_id)
                                 .filter(PurchaseReceipt.plant_id == plant_id, PurchaseReceipt.status != "VOID").all()):
        add(receipt.supplier_id or (order.supplier_id if order else None),
            receipt.supplier_name_snapshot or (order.supplier_name_snapshot if order else None), item, "GRN")
    rows = sorted(pairs.values(), key=lambda row: (str(row.get("supplier_name") or ""), str(row.get("item_code") or "")))
    return {"plant_id": plant_id, "rows": rows, "count": len(rows)}
