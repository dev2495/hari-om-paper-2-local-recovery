"""Procurement V2 receipts, commercial review, plans, alerts and RM cost control."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
import csv
import io
import json
import uuid
from io import BytesIO
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select, or_, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..database import get_db
from ..reasons import ReasonChoice, reason_input, resolve_reason, token_of
from ..models import (
    CostSource,
    DocumentSeries,
    ItemMaster,
    InventoryLocation,
    LabelPrintJob,
    LotLabelRecord,
    MrpRun,
    PaperReel,
    PlanConversion,
    ProcurementPlan,
    ProcurementPlanEntry,
    PurchaseDebitNote,
    PurchaseDebitNoteLine,
    PurchaseDebitNoteSettlement,
    PurchaseDeliverySchedule,
    PurchaseDiscrepancy,
    PurchaseOrder,
    PurchaseOrderLine,
    PurchaseOrderRevision,
    PurchaseOrderRevisionLine,
    PurchaseReceipt,
    PurchaseReceiptLine,
    ReceiptInvoiceAllocation,
    ReceiptStockAllocation,
    ReceiptScheduleAllocation,
    ReferenceType,
    ReelScanEvent,
    ReelScanEventType,
    ReelScanSource,
    ReelStatus,
    RmCostComponent,
    RmCostSheet,
    RmCostVersion,
    StockAlertEpisode,
    StockAlertPolicy,
    StockBatch,
    StockTransaction,
    SupplierInvoice,
    SupplierInvoiceLine,
    TransactionType,
)
from ..quality_task_queue import enqueue_incoming_qc_task
from ..services.labels import reel_label_payload, batch_label_payload, with_reel_facts
from ..services.reel_serial import next_reel_serial
from ..services.tank_serial import is_tank_item, next_tank_serial
from ..services.parchment_serial import is_parchment_item, next_parchment_serial
from ..services.adhesive_barrels import is_adhesive_item, resolve_barrel_type
from ..services.receipt_quality import initial_quality, inward_stock_status, refresh_receipt_stock
from ..services.procurement import (
    ProcurementRuleError,
    financial_year,
    alert_severity,
    calculate_landed_cost,
    canonical_hash,
    compare_rates,
    grn_number,
    grn_series_for,
    GRN_SERIES_PREFIX,
    month_start,
    mrp_suggestion,
    normalize_challan_number,
    normalize_invoice_number,
    over_receipt,
    physical_form,
    quantity_claim,
)
from ..services.books import assert_books_open
from ..services.locations import RECEIVING_PURPOSES, default_receiving_location
from ..services.procurement_documents import render_debit_note_pdf
from ..services import rm_calendar
from ..services.open_orders import moved_out_kg, po_status_words
from ..services.stock_calc import get_usable_item_qty
from ..utils.auth import get_current_plant, get_current_user, is_actual_owner, require_cost_administrator, require_owner, require_role
from ..utils.people import people_names
from .purchase import _actor, _next_doc_no, _next_purchase_order_no, _persist_revision


router = APIRouter(prefix="/inventory/procurement", tags=["procurement-v2"])


def _enum(value: Any) -> str:
    return str(getattr(value, "value", value))


def _plant_uuid(plant_id: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(plant_id))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Procurement paper lots require a concrete UUID plant") from exc


class PaperLotInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    source_reel_no: str = Field(min_length=1, max_length=120)
    net_weight_kg: float = Field(gt=0)
    gross_weight_kg: Optional[float] = Field(default=None, gt=0)
    tare_weight_kg: Optional[float] = Field(default=None, ge=0)
    width_mm: float = Field(gt=0)
    physical_form: Optional[str] = Field(default=None, pattern="^(REEL|COIL)$")
    vendor_batch_no: Optional[str] = Field(default=None, max_length=120)
    location_id: Optional[uuid.UUID] = None


class AdhesiveBarrelInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    net_weight_kg: float = Field(gt=0)
    gross_weight_kg: Optional[float] = Field(default=None, gt=0)
    vendor_batch_no: Optional[str] = Field(default=None, max_length=120)
    barrel_type_id: Optional[uuid.UUID] = None
    location_id: Optional[uuid.UUID] = None


class GovernedReceiptLineInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    po_line_id: uuid.UUID
    quantity: Optional[float] = Field(default=None, gt=0)
    invoice_quantity: Optional[float] = Field(default=None, gt=0)
    invoice_rate: Optional[float] = Field(default=None, ge=0)
    tax_amount: float = Field(default=0, ge=0)
    charge_amount: float = Field(default=0, ge=0)
    batch_no: Optional[str] = Field(default=None, max_length=100)
    location_id: Optional[uuid.UUID] = None
    sample_count: Optional[int] = Field(default=None, ge=0)
    lots: list[PaperLotInput] = Field(default_factory=list)
    barrel_type_id: Optional[uuid.UUID] = None
    barrel_count: Optional[int] = Field(default=None, ge=1, le=500)
    barrels: list[AdhesiveBarrelInput] = Field(default_factory=list)
    # Optional reference metadata for bulk parchment lots (e.g. coil count, width mm)
    coil_count: Optional[int] = Field(default=None, ge=0, le=5000)
    width_mm: Optional[float] = Field(default=None, gt=0)
    # Optional inward pack unit & qty (e.g. 5 BOX -> 50 PCS in base UOM)
    inward_qty: Optional[float] = Field(default=None, gt=0)
    inward_uom: Optional[str] = Field(default=None, max_length=20)


class GovernedReceiptCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    request_id: uuid.UUID
    purchase_order_id: uuid.UUID
    received_date: date
    # The supplier's delivery challan number is required on every inward (client 2026-10-26).
    supplier_challan_no: str = Field(min_length=1, max_length=120)
    invoice_pending: bool = False
    invoice_no: Optional[str] = Field(default=None, max_length=120)
    invoice_date: Optional[date] = None
    invoice_document_ref: Optional[str] = Field(default=None, max_length=500)
    currency: str = Field(default="INR", pattern="^[A-Z]{3}$")
    # Receiving more than the PO line still has open needs a reason (client 2026-10-26).
    over_receipt_reason: Optional[str] = Field(default=None, max_length=500)
    # ... picked from Masters › Reason codes, OVER_RECEIPT (owner decision 4, 1 Nov 2026).
    over_receipt_reason_code: Optional[str] = Field(default=None, max_length=80)
    over_receipt_reason_note: Optional[str] = Field(default=None, max_length=500)
    # The vendor's short / mill name printed on reel labels (vendor master "Mill / short name"), e.g. AKSHAT.
    mill_name: Optional[str] = Field(default=None, max_length=60)
    lines: list[GovernedReceiptLineInput] = Field(min_length=1)
    # Gate (6 Nov 2026): the bill photographed at the gate (Goods inward › At the gate). Optional; posting
    # links the entry and its photos to this GRN and to every reel and lot of it.
    gate_entry_id: Optional[uuid.UUID] = None

    @field_validator("invoice_no", "over_receipt_reason")
    @classmethod
    def clean_invoice_no(cls, value: Optional[str]) -> Optional[str]:
        cleaned = str(value or "").strip()
        return cleaned or None

    @field_validator("supplier_challan_no")
    @classmethod
    def clean_challan_no(cls, value: str) -> str:
        cleaned = " ".join(str(value or "").split())
        if not cleaned or not any(char.isalnum() for char in cleaned):
            raise ValueError("Enter the supplier challan number")
        return cleaned


def _receipt_payload(receipt: PurchaseReceipt, db: Session) -> dict[str, Any]:
    invoice = db.query(SupplierInvoice).filter(SupplierInvoice.id == receipt.supplier_invoice_id).first() if receipt.supplier_invoice_id else None
    stock_rows = db.query(ReceiptStockAllocation).join(
        PurchaseReceiptLine, ReceiptStockAllocation.receipt_line_id == PurchaseReceiptLine.id,
    ).filter(PurchaseReceiptLine.receipt_id == receipt.id).all()
    lots = []
    for allocation in stock_rows:
        if allocation.reel_id:
            reel = db.query(PaperReel).filter(PaperReel.id == allocation.reel_id).first()
            if reel:
                label = db.query(LotLabelRecord).filter(LotLabelRecord.reel_id == reel.id).first()
                lots.append({
                    "id": str(reel.id), "entity_type": "REEL", "receipt_line_id": str(allocation.receipt_line_id),
                    "at_no": (reel.inward_metadata or {}).get("amigo_no") or reel.reel_code, "source_reel_no": reel.source_reel_no,
                    "physical_form": reel.physical_form, "net_weight_kg": float(reel.inward_weight_kg or 0),
                    "current_weight_kg": float(reel.current_weight_kg or 0), "width_mm": reel.width_mm,
                    "stock_status": reel.stock_status, "commercial_status": reel.commercial_status,
                    # Saved snapshot (its QR unchanged) plus the label lines as of now (client 2026-10-30).
                    "label": with_reel_facts(db, label.content_snapshot, reel) if label else None,
                })
        elif allocation.batch_id:
            batch = db.get(StockBatch, allocation.batch_id)
            if batch:
                meta = batch.inward_metadata or {}
                label = meta.get("saved_label") or batch_label_payload(batch, inward_date=receipt.received_date)
                lots.append({
                    "id": str(batch.id),
                    "at_no": meta.get("amigo_no") or batch.batch_no,
                    "entity_type": "BATCH",
                    "receipt_line_id": str(allocation.receipt_line_id),
                    "quantity": float(batch.received_qty),
                    "net_weight_kg": float(batch.received_qty) if str(label.get("uom") or "").upper() == "KG" else 0.0,
                    "uom": label.get("uom"),
                    "stock_status": batch.stock_status,
                    "is_barrel": bool(meta.get("tracking_unit") == "BARREL" or label.get("is_barrel")),
                    "container_label": meta.get("container_label") or label.get("container_label"),
                    "barrel_index": meta.get("barrel_index"),
                    "barrel_count": meta.get("barrel_count"),
                    "coil_count": meta.get("coil_count"),
                    "label": label,
                })

    # Rate cases still open per line, including those opened from a challan rate while the invoice is pending.
    line_ids = [line.id for line in receipt.lines or []]
    open_rate_lines = {row[0] for row in db.query(ReceiptInvoiceAllocation.receipt_line_id).join(
        PurchaseDiscrepancy, PurchaseDiscrepancy.allocation_id == ReceiptInvoiceAllocation.id,
    ).filter(ReceiptInvoiceAllocation.receipt_line_id.in_(line_ids), PurchaseDiscrepancy.discrepancy_type == "RATE",
             PurchaseDiscrepancy.status.in_(["OPEN", "UNDER_REVIEW"])).all()} if line_ids else set()
    return {
        "id": str(receipt.id), "request_id": str(receipt.request_id) if receipt.request_id else None,
        "purchase_order_id": str(receipt.purchase_order_id) if receipt.purchase_order_id else None,
        "receipt_kind": receipt.receipt_kind, "supplier_id": str(receipt.supplier_id or receipt.order.supplier_id) if receipt.supplier_id or receipt.order else None,
        "supplier_name": receipt.supplier_name_snapshot or (receipt.order.supplier_name_snapshot if receipt.order else None),
        # GSTIN as saved on the PO revision (vendor master snapshot); a manual GRN has none, the web shows the master's.
        "supplier_gst_no": (receipt.order.metadata_json or {}).get("supplier_gst_no") if receipt.order else None,
        "manual_reason": receipt.manual_reason, "approval_history": receipt.approval_history or [], "po_no": receipt.order.po_no if receipt.order else None,
        "grn_no": receipt.grn_no, "supplier_challan_no": receipt.supplier_challan_no,
        "received_date": receipt.received_date.isoformat(), "status": receipt.status,
        "invoice_pending": receipt.invoice_pending, "commercial_status": receipt.commercial_status,
        "supplier_invoice_id": str(receipt.supplier_invoice_id) if receipt.supplier_invoice_id else None,
        "invoice_no": invoice.invoice_no if invoice else None,
        "invoice_date": invoice.invoice_date.isoformat() if invoice else None,
        "posting_version": receipt.posting_version,
        "lines": [{
            "id": str(line.id), "po_line_id": str(line.purchase_order_line_id) if line.purchase_order_line_id else None, "item_id": str(line.item_id),
            "item_code": line.item.item_code if line.item else None, "item_name": line.item.name if line.item else None,
            "quantity": float(line.qty_received or 0), "uom": line.order_line.uom if line.order_line else _enum(line.item.uom),
            "po_rate": float(line.po_rate) if line.po_rate is not None else None, "invoice_rate": float(line.invoice_rate) if line.invoice_rate is not None else None,
            "tracking_mode": line.tracking_mode, "qc_status": line.qc_status, "commercial_status": line.commercial_status,
            "rate_review_open": line.id in open_rate_lines,
        } for line in receipt.lines or []],
        "lots": lots, "lot_count": len(lots), "received_kg": round(sum(float(row.get("net_weight_kg", 0)) for row in lots), 3),
    }


@router.get("/receivable-lines")
def receivable_lines(
    supplier_id: Optional[uuid.UUID] = Query(default=None),
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(get_current_user),
):
    query = db.query(PurchaseOrderLine).join(PurchaseOrder).filter(
        PurchaseOrder.plant_id == plant_id,
        PurchaseOrder.status.in_(["APPROVED", "PARTIALLY_RECEIVED"]),
        PurchaseOrderLine.qty_received + PurchaseOrderLine.qty_short_closed < PurchaseOrderLine.qty_ordered,
    )
    if supplier_id:
        query = query.filter(PurchaseOrder.supplier_id == supplier_id)
    items = []
    for line in query.order_by(PurchaseOrder.expected_date.asc().nullslast(), PurchaseOrder.po_no).all():
        items.append({
            "po_id": str(line.purchase_order_id), "po_no": line.order.po_no, "revision_no": line.order.current_revision_no,
            "supplier_id": str(line.order.supplier_id), "supplier_name": line.order.supplier_name_snapshot,
            "po_line_id": str(line.id), "logical_line_id": str(line.logical_line_id), "item_id": str(line.item_id),
            "item_code": line.item.item_code if line.item else None, "item_name": line.item.name if line.item else None,
            "tracking_mode": _enum(line.item.tracking_mode) if line.item else "BULK", "uom": line.uom,
            "ordered_qty": float(line.qty_ordered), "received_qty": float(line.qty_received),
            "open_qty": round(float(line.qty_ordered) - float(line.qty_received) - float(line.qty_short_closed), 3),
            "approved_rate": float(line.unit_cost), "expected_unit_count": line.expected_unit_count,
            "received_unit_count": line.received_unit_count, "count_basis": line.count_basis,
            "count_variance": ((line.received_unit_count or 0) - line.expected_unit_count)
                if line.received_unit_count is not None and line.expected_unit_count is not None else None,
            "specification": line.metadata_json or {},
            # Dated PO (R2): its open PO, for the GRN quick actions ("Pull next delivery into this PO").
            "open_order_id": str(line.order.open_order_id) if line.order.open_order_id else None,
            "open_order_no": (line.order.metadata_json or {}).get("open_order_no"),
            "open_order_line_id": str(line.open_order_line_id) if line.open_order_line_id else None,
            "delivery_date": line.order.expected_date.isoformat() if line.order.expected_date else None,
            "po_version": int(line.order.version or 1),
        })
    return {"items": items}


def _validate_receipt(payload: GovernedReceiptCreate, db: Session = None, plant_id: str = None) -> None:
    if db is not None:
        location_ids = {location_id for line in payload.lines for location_id in [line.location_id, *[lot.location_id for lot in line.lots]] if location_id}
        if location_ids and db.query(InventoryLocation).filter(InventoryLocation.id.in_(location_ids), InventoryLocation.plant_id == plant_id, InventoryLocation.active == "true").count() != len(location_ids):
            raise HTTPException(422, "Put the goods in an active location of this plant. That location is closed or belongs to another plant.")
        # Goods inward lands on a store rack or the QC bay (RECEIVING_PURPOSES): never the production floor
        # (stock reaches it only through the issue desks), a dispatch bay (finished goods only) or the scrap
        # area, where material would sit outside every count while the book still has it (spec 2.7).
        floor = db.query(InventoryLocation).filter(
            InventoryLocation.id.in_(location_ids),
            InventoryLocation.purpose.isnot(None), InventoryLocation.purpose != "",
            func.upper(InventoryLocation.purpose).notin_(list(RECEIVING_PURPOSES)),
        ).first() if location_ids else None
        if floor is not None:
            where = {"WIP": "the production floor", "DISPATCH": "a dispatch bay", "SCRAP": "the scrap area"}.get(str(floor.purpose or "").upper(), "not a store rack")
            raise HTTPException(422, f"{floor.code} is {where}. Put goods inward on a store rack, such as the RM store.")
    line_ids = [line.po_line_id for line in payload.lines if line.po_line_id]
    if len(line_ids) != len(set(line_ids)):
        raise HTTPException(422, "Each PO line may appear once per receipt; add its physical lots to the same line")
    if not payload.invoice_pending and any(line.invoice_rate is None for line in payload.lines):
        raise HTTPException(422, "Enter an invoice rate for every material")
    if not payload.invoice_pending and (not payload.invoice_no or not payload.invoice_date):
        raise HTTPException(status_code=422, detail="Invoice number and invoice date are required unless invoice pending is selected")
    if payload.invoice_pending and payload.invoice_no:
        raise HTTPException(status_code=422, detail="Do not enter an invoice number while invoice pending is selected")


def _next_grn_no(db: Session, plant_id: str, item_types: list[Any], on_date: date) -> str:
    """Next inward number of the series the lines decide (P / A / IN), using editable NumberSeriesConfig."""
    from ..number_series import allocate_series_no

    series = grn_series_for(item_types)
    series_key = {"PAPER": "GRN_PAPER", "ADHESIVE": "GRN_ADHESIVE"}.get(series, "GRN_GENERAL")
    return allocate_series_no(
        db,
        str(plant_id),
        series_key,
        on_date=on_date,
        exists_fn=lambda cand: db.query(PurchaseReceipt.id)
        .filter(PurchaseReceipt.plant_id == plant_id, PurchaseReceipt.grn_no == cand)
        .first()
        is not None,
    )


def _next_receipt_reel_code(db: Session, plant_id: Any, received_date: date) -> dict[str, Any]:
    """The plant's AIT serial for a received reel or coil (owner decision 6, 1 Nov 2026): ``AIT 06243``, the
    series of the financial year of the GRN's received date (a backdated GRN keeps its own year).

    Returns ``{"serial", "reel_code", "metadata"}`` (see ``services.reel_serial.next_reel_serial``). Older reels
    keep their AT-yymmdd-nnn numbers.
    """
    return next_reel_serial(db, plant_id, received_date)


def _mill_name(value: Optional[str]) -> Optional[str]:
    cleaned = " ".join(str(value or "").split()).upper()
    return cleaned or None


# A GRN whose invoice is still to come (challan received · invoice pending) may still carry the
# rate typed from the challan (client 2026-10-30: "not able to edit the rate"). A rate that differs
# from the PO opens the same RATE review case as an invoice does. The case needs an invoice line, so
# it hangs on a placeholder invoice of status PENDING; attaching the real invoice later moves the
# lines and the case onto it, keeping the case and its decision.
PENDING_INVOICE_STATUS = "PENDING"


def _pending_invoice_key(receipt_id: Any) -> str:
    return f"PENDING:{receipt_id}"


def _open_pending_rate_case(
    db: Session, receipt: PurchaseReceipt, receipt_line: PurchaseReceiptLine, *, plant_id: str, supplier_id: Any,
    uom: str, qty: Decimal, po_rate: Any, invoice_rate: float, revision_line_id: Any, actor: str,
) -> Optional[PurchaseDiscrepancy]:
    comparison = compare_rates(qty, po_rate, invoice_rate)
    if not comparison.requires_review:
        return None
    holder = db.query(SupplierInvoice).filter(
        SupplierInvoice.plant_id == plant_id, SupplierInvoice.supplier_id == supplier_id,
        SupplierInvoice.normalized_invoice_no == _pending_invoice_key(receipt.id),
    ).first()
    if holder is None:
        holder = SupplierInvoice(
            plant_id=plant_id, supplier_id=supplier_id, invoice_no=f"Invoice pending · {receipt.grn_no}",
            normalized_invoice_no=_pending_invoice_key(receipt.id), invoice_date=receipt.received_date,
            currency="INR", status=PENDING_INVOICE_STATUS, created_by=actor,
        )
        db.add(holder)
        db.flush()
    invoice_line = SupplierInvoiceLine(invoice_id=holder.id, item_id=receipt_line.item_id, qty=qty, rate=invoice_rate, uom=uom)
    db.add(invoice_line)
    db.flush()
    allocation = ReceiptInvoiceAllocation(
        receipt_line_id=receipt_line.id, invoice_line_id=invoice_line.id, revision_line_id=revision_line_id,
        allocated_qty=qty, po_rate=po_rate, invoice_rate=invoice_rate, rate_delta=comparison.delta_per_kg,
        claimable_amount=comparison.claimable_amount,
    )
    db.add(allocation)
    db.flush()
    case = PurchaseDiscrepancy(
        plant_id=plant_id, allocation_id=allocation.id, discrepancy_type="RATE", quantity=qty, po_rate=po_rate,
        invoice_rate=invoice_rate, delta=comparison.delta_per_kg, claimable_amount=comparison.claimable_amount,
        evidence_json={"invoice_pending": True, "rate_source": "CHALLAN", "grn_no": receipt.grn_no}, status="OPEN",
    )
    db.add(case)
    db.flush()
    return case


def _pending_allocations(db: Session, receipt: PurchaseReceipt) -> dict[Any, tuple[ReceiptInvoiceAllocation, SupplierInvoiceLine]]:
    """Challan-rate allocations of a pending-invoice GRN, by receipt line."""
    line_ids = [line.id for line in receipt.lines or []]
    if not line_ids:
        return {}
    rows = db.query(ReceiptInvoiceAllocation, SupplierInvoiceLine).join(
        SupplierInvoiceLine, SupplierInvoiceLine.id == ReceiptInvoiceAllocation.invoice_line_id,
    ).join(SupplierInvoice, SupplierInvoice.id == SupplierInvoiceLine.invoice_id).filter(
        ReceiptInvoiceAllocation.receipt_line_id.in_(line_ids),
        SupplierInvoice.status == PENDING_INVOICE_STATUS,
    ).all()
    return {allocation.receipt_line_id: (allocation, invoice_line) for allocation, invoice_line in rows}


def _challan_key(challan_no: str) -> str:
    try:
        return normalize_challan_number(challan_no)
    except ProcurementRuleError as exc:
        raise HTTPException(422, "Enter the supplier challan number") from exc


def _challan_warnings(db: Session, plant_id: str, supplier_id: Any, challan_no: str) -> list[str]:
    """Warn (never block) when this supplier's challan number was already used on another inward."""
    if not supplier_id:
        return []
    earlier = db.query(PurchaseReceipt).filter(
        PurchaseReceipt.plant_id == plant_id, PurchaseReceipt.supplier_id == supplier_id,
        PurchaseReceipt.supplier_challan_key == _challan_key(challan_no),
    ).order_by(PurchaseReceipt.created_at.asc()).limit(5).all()
    if not earlier:
        return []
    used = ", ".join(f"{row.grn_no} ({row.received_date.strftime('%d %b %Y')})" for row in earlier)
    return [f"Challan {challan_no} was already used by this supplier on {used}. Check this is not the same delivery entered twice."]


def _over_receipt_text(index: int, item_code: str, received: Decimal, open_qty: Decimal, uom: str) -> str:
    unit = str(uom or "KG").lower()
    return (f"Line {index} ({item_code}): {float(received):g} {unit} is more than the {float(max(open_qty, Decimal('0'))):g} {unit} "
            f"still open on the PO. Choose a reason to receive more than the PO.")


def _over_receipt_choice(payload: Any, plant_id: Any, current_user: dict) -> ReasonChoice:
    """The OVER_RECEIPT reason picked from the master; free text alone is refused (owner decision 4)."""
    code, note = reason_input(payload, code_key="over_receipt_reason_code", note_keys=("over_receipt_reason_note",))
    return resolve_reason(category="OVER_RECEIPT", code=code, note=note, plant_id=plant_id,
                          token=token_of(current_user), what="receiving more than the PO")


def _width_variance(lots: list[Any], specification: dict[str, Any]) -> Optional[dict[str, Any]]:
    expected_raw = specification.get("width_mm")
    if expected_raw in {None, ""}:
        return None
    expected = Decimal(str(expected_raw))
    tolerance = Decimal(str(specification.get("width_tolerance_mm") or 0))
    violations = []
    for lot in lots:
        measured_raw = lot.get("width_mm") if isinstance(lot, dict) else getattr(lot, "width_mm", None)
        source_no = lot.get("source_reel_no") if isinstance(lot, dict) else getattr(lot, "source_reel_no", None)
        if measured_raw is None:
            continue
        measured = Decimal(str(measured_raw))
        if abs(measured - expected) > tolerance:
            violations.append({"source_reel_no": source_no, "measured_width_mm": str(measured), "delta_mm": str(measured - expected)})
    if not violations:
        return None
    return {"expected_width_mm": str(expected), "tolerance_mm": str(tolerance), "violations": violations}


def _resolved_adhesive_barrels(
    db: Session,
    plant_id: str,
    supplier_id: uuid.UUID,
    item: ItemMaster,
    requested: GovernedReceiptLineInput,
) -> tuple[list[dict[str, Any]], Decimal, Optional[uuid.UUID]]:
    """Expand an adhesive receipt line into per-barrel specs (1 StockBatch + 1 AIT serial per barrel)."""
    line_bt = resolve_barrel_type(db, plant_id, requested.barrel_type_id, supplier_id=supplier_id)
    if requested.barrels:
        specs: list[dict[str, Any]] = []
        for idx, barrel in enumerate(requested.barrels, start=1):
            bt = resolve_barrel_type(db, plant_id, barrel.barrel_type_id, supplier_id=supplier_id) if barrel.barrel_type_id else line_bt
            specs.append({
                "index": idx,
                "net_weight_kg": Decimal(str(barrel.net_weight_kg)),
                "gross_weight_kg": barrel.gross_weight_kg,
                "vendor_batch_no": (barrel.vendor_batch_no or requested.batch_no or "").strip().upper() or None,
                "barrel_type": bt,
                "location_id": barrel.location_id or requested.location_id,
            })
        total = sum((row["net_weight_kg"] for row in specs), Decimal("0"))
        return specs, total, (line_bt.id if line_bt else (specs[0]["barrel_type"].id if specs[0]["barrel_type"] else None))
    qty = Decimal(str(requested.quantity or 0))
    if qty <= 0:
        return [], Decimal("0"), (line_bt.id if line_bt else None)
    count = int(requested.barrel_count or 1)
    per = (qty / Decimal(count)).quantize(Decimal("0.001"))
    specs = []
    running = Decimal("0")
    for idx in range(1, count + 1):
        weight = (qty - running) if idx == count else per
        running += weight
        specs.append({
            "index": idx,
            "net_weight_kg": weight,
            "gross_weight_kg": None,
            "vendor_batch_no": (requested.batch_no or "").strip().upper() or None,
            "barrel_type": line_bt,
            "location_id": requested.location_id,
        })
    return specs, qty, (line_bt.id if line_bt else None)


@router.post("/receipts/preview")
def preview_receipt(
    payload: GovernedReceiptCreate,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Store", "PlantManager", "GRN"])),
):
    _validate_receipt(payload, db, plant_id)
    assert_books_open(db, plant_id, payload.received_date)
    order = db.query(PurchaseOrder).filter(PurchaseOrder.id == payload.purchase_order_id, PurchaseOrder.plant_id == plant_id).first()
    if not order or order.status not in {"APPROVED", "PARTIALLY_RECEIVED"}:
        raise HTTPException(status_code=409, detail="Select an approved purchase order in this plant")
    lines = {line.id: line for line in order.lines or []}
    warnings = _challan_warnings(db, plant_id, order.supplier_id, payload.supplier_challan_no)
    result = []
    for index, requested in enumerate(payload.lines, start=1):
        po_line = lines.get(requested.po_line_id)
        if not po_line:
            raise HTTPException(status_code=422, detail=f"Receipt line {index} is not part of the selected PO")
        is_reel = _enum(po_line.item.tracking_mode) == "REEL"
        is_adhesive = is_adhesive_item(po_line.item)
        if is_reel:
            received = sum(Decimal(str(lot.net_weight_kg)) for lot in requested.lots)
            unit_count = len(requested.lots)
        elif is_adhesive:
            barrel_specs, received, _ = _resolved_adhesive_barrels(db, plant_id, order.supplier_id, po_line.item, requested)
            unit_count = len(barrel_specs)
        else:
            received = Decimal(str(requested.quantity or 0))
            unit_count = 1 if received > 0 else 0
        if received <= 0 or (is_reel and not requested.lots):
            raise HTTPException(status_code=422, detail=f"Receipt line {index} needs physical lots or a positive quantity")
        open_qty = Decimal(str(po_line.qty_ordered)) - Decimal(str(po_line.qty_received)) - Decimal(str(po_line.qty_short_closed or 0))
        extra = over_receipt(received, open_qty)
        if extra > 0 and not payload.over_receipt_reason_code:
            raise HTTPException(status_code=422, detail=_over_receipt_text(index, po_line.item.item_code, received, open_qty, po_line.uom))
        invoice_qty = received if requested.invoice_quantity is None else Decimal(str(requested.invoice_quantity))
        # Invoice pending: a rate typed from the challan is still compared with the PO (client 2026-10-30).
        comparison = compare_rates(received, po_line.unit_cost, requested.invoice_rate) if requested.invoice_rate is not None else None
        quantity_review = not payload.invoice_pending and invoice_qty != received
        result.append({
            "po_line_id": str(po_line.id), "item_code": po_line.item.item_code, "tracking_mode": _enum(po_line.item.tracking_mode),
            "uom": _enum(po_line.item.uom), "quantity_kg": float(received), "physical_unit_count": unit_count, "po_rate": float(po_line.unit_cost),
            "open_qty": float(max(open_qty, Decimal("0"))), "over_po_qty": float(extra),
            "invoice_rate": requested.invoice_rate, "rate_delta": float(comparison.delta_per_kg) if comparison else None,
            "invoice_quantity_kg": float(invoice_qty) if not payload.invoice_pending else None,
            "quantity_delta_kg": float(invoice_qty - received) if not payload.invoice_pending else None,
            "signed_difference": float(comparison.signed_difference) if comparison else None,
            "claimable_amount": float(comparison.claimable_amount) if comparison else 0,
            "commercial_status": "INVOICE_PENDING" if payload.invoice_pending else ("RATE_REVIEW" if comparison.requires_review or quantity_review else "CLEAR"),
            "rate_review": bool(comparison and comparison.requires_review),
        })
    return {"purchase_order_id": str(order.id), "po_no": order.po_no, "revision_no": order.current_revision_no,
            "invoice_pending": payload.invoice_pending, "lines": result, "warnings": warnings,
            "grn_series": grn_series_for([lines[row.po_line_id].item.type for row in payload.lines]),
            "totals": {"quantity_kg": round(sum(row["quantity_kg"] for row in result), 3),
                       "physical_unit_count": sum(row["physical_unit_count"] for row in result),
                       "claimable_amount": round(sum(row["claimable_amount"] for row in result), 2)}}


@router.post("/receipts")
def post_governed_receipt(
    payload: GovernedReceiptCreate,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Store", "PlantManager", "GRN"])),
):
    _validate_receipt(payload, db, plant_id)
    # gate_entry_id stays out of the fingerprint when not sent, so replays of older requests still match.
    fingerprint = canonical_hash(payload.model_dump(mode="json", exclude={"request_id"} | ({"gate_entry_id"} if payload.gate_entry_id is None else set())))
    existing = db.query(PurchaseReceipt).filter(PurchaseReceipt.plant_id == plant_id, PurchaseReceipt.request_id == payload.request_id).first()
    if existing:
        if existing.request_fingerprint != fingerprint:
            raise HTTPException(status_code=409, detail="This receipt request key already exists with different details")
        response = _receipt_payload(existing, db)
        response["idempotent"] = True
        return response
    assert_books_open(db, plant_id, payload.received_date)
    if payload.gate_entry_id:
        from ..services import gate as gate_service
        gate_service.check_linkable(db, plant_id, payload.gate_entry_id)
    order = db.query(PurchaseOrder).filter(PurchaseOrder.id == payload.purchase_order_id, PurchaseOrder.plant_id == plant_id).with_for_update().first()
    if not order or order.status not in {"APPROVED", "PARTIALLY_RECEIVED"}:
        raise HTTPException(status_code=409, detail="Only an approved purchase order can receive material")
    revision = db.query(PurchaseOrderRevision).filter(
        PurchaseOrderRevision.purchase_order_id == order.id,
        PurchaseOrderRevision.revision_no == order.current_revision_no,
        PurchaseOrderRevision.approval_state == "APPROVED",
    ).first()
    if not revision:
        raise HTTPException(status_code=409, detail="The current PO revision is not approved")
    invoice = None
    if not payload.invoice_pending:
        normalized = normalize_invoice_number(payload.invoice_no or "")
        invoice = db.query(SupplierInvoice).filter(
            SupplierInvoice.plant_id == plant_id, SupplierInvoice.supplier_id == order.supplier_id,
            SupplierInvoice.normalized_invoice_no == normalized,
        ).first()
        if invoice and (invoice.invoice_date != payload.invoice_date or invoice.currency != payload.currency):
            raise HTTPException(status_code=409, detail="Invoice number already exists with a different date or currency")
        if not invoice:
            invoice = SupplierInvoice(
                plant_id=plant_id, supplier_id=order.supplier_id, invoice_no=payload.invoice_no or "",
                normalized_invoice_no=normalized, invoice_date=payload.invoice_date, currency=payload.currency,
                document_ref=payload.invoice_document_ref, created_by=_actor(current_user),
            )
            db.add(invoice)
            db.flush()
    order_lines = {line.id: line for line in order.lines or []}
    warnings = _challan_warnings(db, plant_id, order.supplier_id, payload.supplier_challan_no)
    grn_no = _next_grn_no(db, plant_id, [order_lines[row.po_line_id].item.type for row in payload.lines if row.po_line_id in order_lines], payload.received_date)
    receipt = PurchaseReceipt(
        plant_id=plant_id, purchase_order_id=order.id, supplier_id=order.supplier_id,
        supplier_name_snapshot=order.supplier_name_snapshot, request_id=payload.request_id,
        request_fingerprint=fingerprint, supplier_invoice_id=invoice.id if invoice else None,
        invoice_pending=payload.invoice_pending, commercial_status="INVOICE_PENDING" if payload.invoice_pending else "CLEAR",
        grn_no=grn_no, supplier_challan_no=payload.supplier_challan_no, supplier_challan_key=_challan_key(payload.supplier_challan_no),
        received_date=payload.received_date, status="POSTED", created_by=_actor(current_user),
    )
    db.add(receipt)
    db.flush()
    # A line or reel with no location goes to the plant's receiving default, the RM store (spec 2.7).
    default_location_id = default_receiving_location(db, plant_id, actor=_actor(current_user)).id
    revision_lines = {line.source_order_line_id: line for line in revision.lines or []}
    result_lots: list[dict[str, Any]] = []
    receipt_statuses: list[str] = []
    commercial_states: list[str] = []
    over_lines: list[dict[str, Any]] = []
    over_choice: Optional[ReasonChoice] = None
    rate_cases: list[dict[str, Any]] = []
    for index, requested in enumerate(payload.lines, start=1):
        po_line = order_lines.get(requested.po_line_id)
        revision_line = revision_lines.get(requested.po_line_id)
        if not po_line or not revision_line:
            raise HTTPException(status_code=422, detail=f"Receipt line {index} is not in the approved revision")
        is_reel = _enum(po_line.item.tracking_mode) == "REEL"
        is_adhesive = is_adhesive_item(po_line.item)
        barrel_specs: list[dict[str, Any]] = []
        resolved_bt_id: Optional[uuid.UUID] = None
        if is_reel:
            qty = sum(Decimal(str(lot.net_weight_kg)) for lot in requested.lots)
        elif is_adhesive:
            barrel_specs, qty, resolved_bt_id = _resolved_adhesive_barrels(db, plant_id, order.supplier_id, po_line.item, requested)
        else:
            qty = Decimal(str(requested.quantity or 0))
        if qty <= 0 or (is_reel and not requested.lots) or (not is_reel and requested.lots):
            raise HTTPException(status_code=422, detail=f"Receipt line {index} does not match the item's tracking mode")
        if _enum(po_line.item.type) == "RAW_PAPER" and po_line.uom != "KG":
            raise HTTPException(status_code=409, detail=f"Approved paper line {index} is not in KG")
        remaining = Decimal(str(po_line.qty_ordered)) - Decimal(str(po_line.qty_received)) - Decimal(str(po_line.qty_short_closed or 0))
        extra = over_receipt(qty, remaining)
        if extra > 0:
            if not payload.over_receipt_reason_code:
                raise HTTPException(status_code=422, detail=_over_receipt_text(index, po_line.item.item_code, qty, remaining, po_line.uom))
            if over_choice is None:
                over_choice = _over_receipt_choice(payload, plant_id, current_user)
            over_lines.append({"po_line_id": str(po_line.id), "item_code": po_line.item.item_code, "uom": po_line.uom,
                "open_qty": float(max(remaining, Decimal("0"))), "received_qty": float(qty), "over_qty": float(extra)})
        invoice_qty = qty if requested.invoice_quantity is None else Decimal(str(requested.invoice_quantity))
        comparison = None if payload.invoice_pending else compare_rates(qty, revision_line.unit_rate, requested.invoice_rate)
        width_evidence = _width_variance(requested.lots, revision_line.specification_json or {}) if is_reel else None
        commercial = "INVOICE_PENDING" if payload.invoice_pending else ("RATE_REVIEW" if comparison.requires_review or invoice_qty != qty or width_evidence else "CLEAR")
        quality_metadata, qc_status = initial_quality(po_line.item, plant_id, payload.received_date)
        if requested.sample_count is not None:
            quality_metadata["sample_count"] = requested.sample_count
        stock_status = inward_stock_status(qc_status)
        receipt_line = PurchaseReceiptLine(
            receipt_id=receipt.id, purchase_order_line_id=po_line.id, approved_revision_line_id=revision_line.id,
            item_id=po_line.item_id, barrel_type_id=resolved_bt_id, qty_received=qty, unit_cost=float(revision_line.unit_rate),
            po_rate=revision_line.unit_rate, invoice_rate=requested.invoice_rate,
            tracking_mode="REEL" if is_reel else "BULK", commercial_status=commercial, qc_status=qc_status,
        )
        db.add(receipt_line)
        db.flush()
        if is_reel:
            seen_source: set[str] = set()
            for lot_index, lot in enumerate(requested.lots, start=1):
                source_no = lot.source_reel_no.strip().upper()
                if source_no in seen_source:
                    raise HTTPException(status_code=422, detail=f"Duplicate vendor reel number in receipt line {index}: {source_no}")
                seen_source.add(source_no)
                duplicate = db.query(PaperReel).filter(
                    PaperReel.plant_id == _plant_uuid(plant_id), PaperReel.supplier_id == order.supplier_id,
                    PaperReel.source_reel_no == source_no,
                ).first()
                if duplicate:
                    raise HTTPException(status_code=409, detail=f"Vendor reel {source_no} is already inwarded as {duplicate.reel_code}")
                if lot.gross_weight_kg is not None and lot.tare_weight_kg is not None:
                    measured_net = round(lot.gross_weight_kg - lot.tare_weight_kg, 3)
                    if abs(measured_net - lot.net_weight_kg) > 0.001:
                        raise HTTPException(status_code=422, detail=f"Lot {lot_index} gross minus tare does not equal net kg")
                form = lot.physical_form or ("COIL" if _enum(po_line.item.type) == "PARCHMENT" else physical_form(lot.width_mm))
                serial = _next_receipt_reel_code(db, _plant_uuid(plant_id), payload.received_date)
                at_no = serial["reel_code"]
                # Quality specification is no longer typed on the PO (client 2026-10-26): the
                # material master's nominal values describe the reel when the PO line has none.
                spec = po_line.metadata_json or {}
                nominals = po_line.item.qc_nominals or {}
                reel = PaperReel(
                    plant_id=_plant_uuid(plant_id), reel_code=at_no, purchase_receipt_line_id=receipt_line.id,
                    paper_id=po_line.item_id, gsm=spec.get("gsm") or nominals.get("gsm"),
                    bf=spec.get("bf") or nominals.get("bf"), supplier_id=order.supplier_id,
                    supplier_name=order.supplier_name_snapshot, supplier_name_snapshot=order.supplier_name_snapshot,
                    inward_weight_kg=lot.net_weight_kg, net_weight_kg=lot.net_weight_kg,
                    gross_weight_kg=lot.gross_weight_kg, tare_weight_kg=lot.tare_weight_kg,
                    current_weight_kg=lot.net_weight_kg, physical_form=form, source_reel_no=source_no,
                    vendor_batch_no=lot.vendor_batch_no, width_mm=lot.width_mm,
                    unit_cost=float(revision_line.unit_rate),
                    cost_source=CostSource.SUPPLIER, status=ReelStatus.IN_STOCK, stock_status=stock_status,
                    commercial_status=commercial, location_id=lot.location_id or requested.location_id or default_location_id,
                    inward_date=payload.received_date,
                    inward_metadata={**quality_metadata, "po_id": str(order.id), "po_no": order.po_no, "po_revision": revision.revision_no,
                        "po_line_id": str(po_line.id), "receipt_id": str(receipt.id), "grn_no": receipt.grn_no,
                        "challan_no": payload.supplier_challan_no, "invoice_no": payload.invoice_no, "invoice_date": payload.invoice_date.isoformat() if payload.invoice_date else None,
                        "po_rate": str(revision_line.unit_rate), "invoice_rate": requested.invoice_rate,
                        "source_reel_no": source_no, "physical_form": form, **serial["metadata"],
                        **({"mill_name": _mill_name(payload.mill_name)} if _mill_name(payload.mill_name) else {})},
                )
                db.add(reel)
                db.flush()
                if qc_status == "PENDING":
                    # One durable QC task per held reel, committed with the receipt.
                    event_id = enqueue_incoming_qc_task(db, plant_id=plant_id, receipt_id=str(receipt.id),
                        reel_id=str(reel.id), grn_no=grn_no, po_no=order.po_no, stock_status=stock_status)
                    reel.inward_metadata = {**reel.inward_metadata,
                        "incoming_qc_task": {**reel.inward_metadata["incoming_qc_task"], "outbox_event_id": event_id}}
                db.add(ReceiptStockAllocation(receipt_line_id=receipt_line.id, reel_id=reel.id, allocated_qty=lot.net_weight_kg))
                label_snapshot = reel_label_payload(reel, po_line.item)
                db.add(LotLabelRecord(plant_id=plant_id, reel_id=reel.id, label_code=at_no, content_snapshot=label_snapshot))
                db.add(ReelScanEvent(plant_id=_plant_uuid(plant_id), reel_id=reel.id, event_type=ReelScanEventType.INWARD_SCAN,
                    source=ReelScanSource.INVENTORY, event_metadata={"receipt_id": str(receipt.id), "at_no": at_no, "source_reel_no": source_no}))
                result_lots.append({"id": str(reel.id), "at_no": serial["serial"], "source_reel_no": source_no,
                    "physical_form": form, "width_mm": lot.width_mm, "net_weight_kg": lot.net_weight_kg, "stock_status": stock_status,
                    "label": with_reel_facts(db, label_snapshot, reel, po_line.item)})
        elif is_adhesive:
            # Per-barrel adhesive inward: 1 StockBatch + 1 AIT barrel serial + 1 QR label per physical barrel/container.
            total_barrels = len(barrel_specs)
            for b_spec in barrel_specs:
                tank = next_tank_serial(db, plant_id, payload.received_date)
                b_qty = b_spec["net_weight_kg"]
                b_bt = b_spec["barrel_type"]
                typed_batch_no = b_spec["vendor_batch_no"]
                b_meta = {
                    **quality_metadata,
                    "po_id": str(order.id),
                    "po_no": order.po_no,
                    "receipt_id": str(receipt.id),
                    "grn_no": receipt.grn_no,
                    "challan_no": payload.supplier_challan_no,
                    "invoice_no": payload.invoice_no,
                    "bill_no": payload.invoice_no,
                    "received_date": payload.received_date.isoformat(),
                    "invoice_rate": requested.invoice_rate,
                    "legal_entity": order.legal_entity if hasattr(order, "legal_entity") else None,
                    "tracking_unit": "BARREL",
                    "issue_mode": "WHOLE_ONLY",
                    "barrel_index": b_spec["index"],
                    "barrel_count": total_barrels,
                    "billed_net_kg": float(b_qty),
                    **({"barrel_type_id": str(b_bt.id), "container_code": b_bt.container_code, "container_label": b_bt.container_label} if b_bt else {}),
                    **({"inward_gross_weight_kg": float(b_spec["gross_weight_kg"])} if b_spec.get("gross_weight_kg") is not None else {}),
                    **tank["metadata"],
                    **({"vendor_batch_no": typed_batch_no} if typed_batch_no else {}),
                }
                batch = StockBatch(
                    item_id=po_line.item_id,
                    batch_no=tank["batch_no"],
                    received_qty=float(b_qty),
                    billed_qty=b_qty,
                    location_id=b_spec["location_id"] or default_location_id,
                    stock_status=stock_status,
                    unit_cost=float(revision_line.unit_rate),
                    cost_source="SUPPLIER",
                    supplier_id=order.supplier_id,
                    supplier_name_snapshot=order.supplier_name_snapshot,
                    plant_id=plant_id,
                    inward_metadata=b_meta,
                )
                db.add(batch)
                db.flush()
                if receipt_line.batch_id is None:
                    receipt_line.batch_id = batch.id
                db.add(ReceiptStockAllocation(receipt_line_id=receipt_line.id, batch_id=batch.id, allocated_qty=b_qty))
                if qc_status == "PENDING":
                    event_id = enqueue_incoming_qc_task(db, plant_id=plant_id, receipt_id=str(receipt.id),
                        batch_id=str(batch.id), grn_no=grn_no, po_no=order.po_no, stock_status=stock_status)
                    batch.inward_metadata = {**batch.inward_metadata,
                        "incoming_qc_task": {**batch.inward_metadata["incoming_qc_task"], "outbox_event_id": event_id}}
                label_snapshot = batch_label_payload(batch, po_line.item, inward_date=payload.received_date)
                batch.inward_metadata = {**batch.inward_metadata, "saved_label": label_snapshot}
                db.add(StockTransaction(item_id=po_line.item_id, batch_id=batch.id, transaction_type=TransactionType.INWARD,
                    qty_change=float(b_qty), reference_type=ReferenceType.PURCHASE, reference_id=order.id, plant_id=plant_id,
                    effective_date=payload.received_date, location_id=batch.location_id, stock_status=stock_status,
                    external_ref=f"PGRN:{receipt.id}:{index}:B{b_spec['index']}",
                    movement_metadata={"receipt_id": str(receipt.id), "po_revision": revision.revision_no, "barrel_index": b_spec["index"], "barrel_count": total_barrels}))
                result_lots.append({
                    "id": str(batch.id),
                    "entity_type": "BATCH",
                    "at_no": tank["serial"],
                    "quantity": float(b_qty),
                    "net_weight_kg": float(b_qty),
                    "is_barrel": True,
                    "container_label": b_bt.container_label if b_bt else None,
                    "barrel_index": b_spec["index"],
                    "barrel_count": total_barrels,
                    "stock_status": stock_status,
                    "label": label_snapshot,
                })
        else:
            # Standard bulk lot (parchment colour+vendor total kg, packing, other).
            typed_batch_no = (requested.batch_no or "").strip().upper() or None
            parch = next_parchment_serial(db, plant_id, payload.received_date) if is_parchment_item(po_line.item) else None
            batch_no = parch["batch_no"] if parch else (typed_batch_no or f"{grn_no}-B{index:03d}")
            extra_bulk_meta = {
                **(parch["metadata"] if parch else {}),
                **({"tracking_unit": "LOT", "issue_mode": "WEIGHT_DEDUCTION"} if parch else {}),
                **({"vendor_batch_no": typed_batch_no} if parch and typed_batch_no else {}),
            }
            if requested.coil_count is not None:
                extra_bulk_meta["coil_count"] = int(requested.coil_count)
            if requested.width_mm is not None:
                extra_bulk_meta["width_mm"] = float(requested.width_mm)
            if requested.inward_qty is not None:
                extra_bulk_meta["inward_qty"] = float(requested.inward_qty)
            if requested.inward_uom:
                extra_bulk_meta["inward_uom"] = str(requested.inward_uom).strip().upper()
                extra_bulk_meta["inward_to_base_factor"] = float(getattr(po_line.item, "inward_to_base_factor", 1.0) or 1.0)
            batch = StockBatch(item_id=po_line.item_id, batch_no=batch_no, received_qty=float(qty), billed_qty=qty,
                location_id=requested.location_id or default_location_id, stock_status=stock_status,
                unit_cost=float(revision_line.unit_rate),
                cost_source="SUPPLIER", supplier_id=order.supplier_id, supplier_name_snapshot=order.supplier_name_snapshot,
                plant_id=plant_id, inward_metadata={**quality_metadata, "po_id": str(order.id), "receipt_id": str(receipt.id),
                    "grn_no": receipt.grn_no, "challan_no": payload.supplier_challan_no, "invoice_no": payload.invoice_no,
                    "received_date": payload.received_date.isoformat(), "invoice_rate": requested.invoice_rate,
                    **extra_bulk_meta})
            db.add(batch)
            db.flush()
            receipt_line.batch_id = batch.id
            db.add(ReceiptStockAllocation(receipt_line_id=receipt_line.id, batch_id=batch.id, allocated_qty=qty))
            if qc_status == "PENDING":
                event_id = enqueue_incoming_qc_task(db, plant_id=plant_id, receipt_id=str(receipt.id),
                    batch_id=str(batch.id), grn_no=grn_no, po_no=order.po_no, stock_status=stock_status)
                batch.inward_metadata = {**batch.inward_metadata,
                    "incoming_qc_task": {**batch.inward_metadata["incoming_qc_task"], "outbox_event_id": event_id}}
            batch.inward_metadata = {**batch.inward_metadata, "po_no": order.po_no, "bill_no": payload.invoice_no,
                "legal_entity": order.legal_entity if hasattr(order, "legal_entity") else None}
            batch.inward_metadata = {**batch.inward_metadata, "saved_label": batch_label_payload(batch, po_line.item, inward_date=payload.received_date)}
            db.add(StockTransaction(item_id=po_line.item_id, batch_id=batch.id, transaction_type=TransactionType.INWARD,
                qty_change=float(qty), reference_type=ReferenceType.PURCHASE, reference_id=order.id, plant_id=plant_id,
                effective_date=payload.received_date, location_id=batch.location_id, stock_status=stock_status,
                external_ref=f"PGRN:{receipt.id}:{index}", movement_metadata={"receipt_id": str(receipt.id), "po_revision": revision.revision_no}))
            if str(getattr(po_line.item.type, "value", po_line.item.type)).upper() == "TOOL":
                from .tool_assets import register_tool_assets_from_grn

                created_tools = register_tool_assets_from_grn(
                    db,
                    plant_id=plant_id,
                    item=po_line.item,
                    qty_pcs=int(round(float(qty))),
                    receipt_no=receipt.grn_no,
                    receipt_date=payload.received_date,
                    location_id=batch.location_id,
                    supplier_name=order.supplier_name_snapshot,
                    po_reference=order.po_no,
                    invoice_reference=payload.invoice_no or payload.supplier_challan_no,
                    current_user=current_user,
                )
                if created_tools:
                    batch.inward_metadata = {
                        **(batch.inward_metadata or {}),
                        "tool_asset_nos": [t.asset_no for t in created_tools],
                    }
        if invoice:
            invoice_line = SupplierInvoiceLine(invoice_id=invoice.id, item_id=po_line.item_id, qty=invoice_qty,
                rate=requested.invoice_rate, uom=po_line.uom, tax_amount=requested.tax_amount, charge_amount=requested.charge_amount)
            db.add(invoice_line)
            db.flush()
            allocation = ReceiptInvoiceAllocation(receipt_line_id=receipt_line.id, invoice_line_id=invoice_line.id,
                revision_line_id=revision_line.id, allocated_qty=qty, po_rate=revision_line.unit_rate,
                invoice_rate=requested.invoice_rate, rate_delta=comparison.delta_per_kg,
                claimable_amount=comparison.claimable_amount)
            db.add(allocation)
            db.flush()
            if comparison.requires_review:
                db.add(PurchaseDiscrepancy(plant_id=plant_id, allocation_id=allocation.id, discrepancy_type="RATE",
                    quantity=qty, po_rate=revision_line.unit_rate, invoice_rate=requested.invoice_rate,
                    delta=comparison.delta_per_kg, claimable_amount=comparison.claimable_amount, status="OPEN"))
            if invoice_qty != qty:
                db.add(PurchaseDiscrepancy(plant_id=plant_id, allocation_id=allocation.id, discrepancy_type="QUANTITY",
                    quantity=qty, po_rate=revision_line.unit_rate, invoice_rate=requested.invoice_rate,
                    delta=invoice_qty - qty, status="OPEN",
                    # Billed more than came in: claim the extra kg at the billed rate (as a manual GRN does).
                    claimable_amount=quantity_claim(invoice_qty, qty, requested.invoice_rate if requested.invoice_rate is not None else revision_line.unit_rate)))
            if width_evidence:
                first = width_evidence["violations"][0]
                db.add(PurchaseDiscrepancy(plant_id=plant_id, allocation_id=allocation.id, discrepancy_type="SPECIFICATION",
                    quantity=qty, po_rate=width_evidence["expected_width_mm"], invoice_rate=first["measured_width_mm"],
                    delta=first["delta_mm"], claimable_amount=0, evidence_json=width_evidence, status="OPEN"))
        elif requested.invoice_rate is not None and _open_pending_rate_case(
                db, receipt, receipt_line, plant_id=plant_id, supplier_id=order.supplier_id, uom=po_line.uom, qty=qty,
                po_rate=revision_line.unit_rate, invoice_rate=requested.invoice_rate, revision_line_id=revision_line.id,
                actor=_actor(current_user)) is not None:
            rate_cases.append({"po_line_id": str(po_line.id), "item_code": po_line.item.item_code,
                "po_rate": float(revision_line.unit_rate), "invoice_rate": requested.invoice_rate})
        po_line.qty_received = float(po_line.qty_received or 0) + float(qty)
        if is_reel:
            po_line.received_unit_count = int(po_line.received_unit_count or 0) + len(requested.lots)
        po_line.line_status = "CLOSED" if po_line.qty_received + po_line.qty_short_closed + 1e-9 >= po_line.qty_ordered else "PARTIAL"
        schedule_remaining = qty
        schedules = db.query(PurchaseDeliverySchedule).filter(
            PurchaseDeliverySchedule.purchase_order_line_id == po_line.id,
            PurchaseDeliverySchedule.confirmation_status != "CANCELLED",
        ).order_by(PurchaseDeliverySchedule.delivery_date, PurchaseDeliverySchedule.created_at).with_for_update().all()
        for schedule in schedules:
            schedule_open = Decimal(str(schedule.planned_qty)) - Decimal(str(schedule.received_qty or 0)) - Decimal(str(schedule.cancelled_qty or 0))
            if schedule_open <= 0 or schedule_remaining <= 0:
                continue
            applied = min(schedule_open, schedule_remaining)
            db.add(ReceiptScheduleAllocation(plant_id=plant_id, receipt_line_id=receipt_line.id,
                schedule_id=schedule.id, allocated_qty=float(applied)))
            schedule.version += 1
            schedule_remaining -= applied
        receipt_statuses.append(qc_status)
        commercial_states.append(commercial)
    order.status = "RECEIVED" if all(line.line_status == "CLOSED" for line in order.lines or []) else "PARTIALLY_RECEIVED"
    if over_lines:
        receipt.approval_history = [*(receipt.approval_history or []), {"action": "OVER_RECEIPT", "actor": _actor(current_user),
            "at": datetime.utcnow().isoformat(), "reason": over_choice.text if over_choice else payload.over_receipt_reason,
            "reason_code": over_choice.code if over_choice else None, "reason_label": over_choice.label if over_choice else None,
            "reason_note": over_choice.note if over_choice else None, "lines": over_lines}]
    receipt.status = "QC_PENDING" if "PENDING" in receipt_statuses else "POSTED"
    receipt.commercial_status = (
        "INVOICE_PENDING" if "INVOICE_PENDING" in commercial_states
        else "REVIEW_REQUIRED" if "RATE_REVIEW" in commercial_states
        else "CLEAR"
    )
    if payload.gate_entry_id:
        from ..services import gate as gate_service
        gate_service.link_on_grn_post(db, plant_id, payload.gate_entry_id, receipt, _actor(current_user))
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Receipt could not be posted because an invoice, lot, batch or request reference already exists") from exc
    db.refresh(receipt)
    response = _receipt_payload(receipt, db)
    response["created_lots"] = result_lots
    response["warnings"] = warnings
    # Challan rates that differ from the PO opened review cases although the invoice is pending.
    response["rate_review_cases"] = rate_cases
    return response


@router.get("/receipts")
def list_governed_receipts(
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0), q: Optional[str] = Query(default=None, max_length=200),
    receipt_kind: Optional[str] = Query(default=None, pattern="^(MANUAL|PO_LINKED)$"),
    invoice_pending: Optional[bool] = Query(default=None),
    db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(get_current_user),
):
    query = db.query(PurchaseReceipt).outerjoin(PurchaseOrder, PurchaseOrder.id == PurchaseReceipt.purchase_order_id).outerjoin(SupplierInvoice, SupplierInvoice.id == PurchaseReceipt.supplier_invoice_id).filter(PurchaseReceipt.plant_id == plant_id)
    if receipt_kind:
        query = query.filter(PurchaseReceipt.receipt_kind == receipt_kind)
    if invoice_pending is not None:
        query = query.filter(PurchaseReceipt.invoice_pending == invoice_pending)
    if q and q.strip():
        term = "%" + q.strip() + "%"
        query = query.filter(or_(PurchaseReceipt.grn_no.ilike(term), PurchaseReceipt.supplier_name_snapshot.ilike(term), PurchaseOrder.po_no.ilike(term),
                                 SupplierInvoice.invoice_no.ilike(term), PurchaseReceipt.supplier_challan_no.ilike(term)))
    total = query.count()
    rows = query.order_by(PurchaseReceipt.created_at.desc(), PurchaseReceipt.id).offset(offset).limit(limit).all()
    return {"items": [_receipt_payload(row, db) for row in rows], "total": total, "offset": offset, "limit": limit}


@router.get("/receipts/{receipt_id}")
def get_governed_receipt(receipt_id: uuid.UUID, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant), current_user: dict = Depends(get_current_user)):
    receipt = db.query(PurchaseReceipt).filter_by(id=receipt_id, plant_id=plant_id).first()
    if not receipt:
        raise HTTPException(404, "Receipt not found in this plant")
    return _receipt_payload(receipt, db)


class AttachedInvoiceLine(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    receipt_line_id: uuid.UUID
    invoice_rate: float = Field(ge=0)
    invoice_quantity: Optional[float] = Field(default=None, gt=0)
    tax_amount: float = Field(default=0, ge=0)
    charge_amount: float = Field(default=0, ge=0)


class AttachInvoiceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    expected_version: int = Field(ge=1)
    invoice_no: str = Field(min_length=1, max_length=120)
    invoice_date: date
    currency: str = Field(default="INR", pattern="^[A-Z]{3}$")
    invoice_document_ref: Optional[str] = Field(default=None, max_length=500)
    lines: list[AttachedInvoiceLine] = Field(min_length=1)

    @field_validator("invoice_no")
    @classmethod
    def clean_invoice_no(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("invoice number is required")
        return cleaned


@router.post("/receipts/{receipt_id}/attach-invoice")
def attach_invoice_to_receipt(
    receipt_id: uuid.UUID,
    payload: AttachInvoiceRequest,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Store", "PlantManager", "GRN"])),
):
    """Attach a delayed invoice and run the same approved-revision comparison.

    Every saved receipt line must be represented exactly once. The physical
    receipt remains immutable; this step creates commercial allocations and
    updates only the commercial/eligibility projection of its stock objects.
    """
    receipt = db.query(PurchaseReceipt).filter(
        PurchaseReceipt.id == receipt_id,
        PurchaseReceipt.plant_id == plant_id,
    ).with_for_update().first()
    if not receipt:
        raise HTTPException(status_code=404, detail="Receipt not found")

    normalized = normalize_invoice_number(payload.invoice_no)
    if not receipt.invoice_pending:
        existing_invoice = db.query(SupplierInvoice).filter(SupplierInvoice.id == receipt.supplier_invoice_id).first()
        saved_lines = {line.id: line for line in receipt.lines or []}
        exact = bool(existing_invoice and existing_invoice.normalized_invoice_no == normalized
                     and existing_invoice.invoice_date == payload.invoice_date and existing_invoice.currency == payload.currency
                     and existing_invoice.document_ref == payload.invoice_document_ref
                     and len(payload.lines) == len(saved_lines) and {line.receipt_line_id for line in payload.lines} == set(saved_lines))
        for requested in payload.lines:
            if not exact:
                break
            saved = saved_lines[requested.receipt_line_id]
            pair = db.query(ReceiptInvoiceAllocation, SupplierInvoiceLine).join(
                SupplierInvoiceLine, SupplierInvoiceLine.id == ReceiptInvoiceAllocation.invoice_line_id,
            ).filter(ReceiptInvoiceAllocation.receipt_line_id == saved.id, SupplierInvoiceLine.invoice_id == existing_invoice.id).first()
            invoice_qty = requested.invoice_quantity if requested.invoice_quantity is not None else saved.qty_received
            exact = bool(pair and Decimal(str(pair[1].rate)) == Decimal(str(requested.invoice_rate))
                         and Decimal(str(pair[1].qty)) == Decimal(str(invoice_qty))
                         and Decimal(str(pair[1].tax_amount)) == Decimal(str(requested.tax_amount))
                         and Decimal(str(pair[1].charge_amount)) == Decimal(str(requested.charge_amount)))
        if exact:
            return {**_receipt_payload(receipt, db), "idempotent": True}
        raise HTTPException(status_code=409, detail="This receipt already has an invoice with different details; refresh and use commercial review")
    if receipt.posting_version != payload.expected_version:
        raise HTTPException(status_code=409, detail="Receipt changed; refresh before attaching the invoice")

    receipt_lines = {line.id: line for line in receipt.lines or []}
    supplied = {line.receipt_line_id: line for line in payload.lines}
    if len(supplied) != len(payload.lines):
        raise HTTPException(status_code=422, detail="Each receipt line may appear only once")
    if set(supplied) != set(receipt_lines):
        raise HTTPException(status_code=422, detail="Invoice must cover every saved receipt line exactly once")

    order = receipt.order
    supplier_id = receipt.supplier_id or order.supplier_id
    invoice = db.query(SupplierInvoice).filter(
        SupplierInvoice.plant_id == plant_id,
        SupplierInvoice.supplier_id == supplier_id,
        SupplierInvoice.normalized_invoice_no == normalized,
    ).first()
    if invoice:
        if invoice.invoice_date != payload.invoice_date or invoice.currency != payload.currency:
            raise HTTPException(status_code=409, detail="Invoice number already exists with a different date or currency")
    else:
        invoice = SupplierInvoice(
            plant_id=plant_id,
            supplier_id=supplier_id,
            invoice_no=payload.invoice_no,
            normalized_invoice_no=normalized,
            invoice_date=payload.invoice_date,
            currency=payload.currency,
            document_ref=payload.invoice_document_ref,
            created_by=_actor(current_user),
        )
        db.add(invoice)
        db.flush()

    review_required = False
    pending_pairs = _pending_allocations(db, receipt)
    for receipt_line_id, requested in supplied.items():
        receipt_line = receipt_lines[receipt_line_id]
        qty = Decimal(str(receipt_line.qty_received))
        invoice_qty = Decimal(str(requested.invoice_quantity if requested.invoice_quantity is not None else receipt_line.qty_received))
        comparison = compare_rates(qty, receipt_line.po_rate if receipt_line.po_rate is not None else requested.invoice_rate, requested.invoice_rate)
        lot_widths = []
        for stock_allocation in db.query(ReceiptStockAllocation).filter(ReceiptStockAllocation.receipt_line_id == receipt_line.id).all():
            if stock_allocation.reel_id:
                saved_reel = db.query(PaperReel).filter(PaperReel.id == stock_allocation.reel_id).first()
                if saved_reel:
                    lot_widths.append({"source_reel_no": saved_reel.source_reel_no, "width_mm": saved_reel.width_mm})
        revision_line = db.query(PurchaseOrderRevisionLine).filter(PurchaseOrderRevisionLine.id == receipt_line.approved_revision_line_id).first()
        width_evidence = _width_variance(lot_widths, revision_line.specification_json or {}) if revision_line else None
        line_po_rate = receipt_line.po_rate if receipt_line.po_rate is not None else requested.invoice_rate
        pending_pair = pending_pairs.get(receipt_line.id)
        rate_case = None
        if pending_pair is not None:
            # The challan rate already opened a case: move its line and the case onto the real invoice.
            allocation, invoice_line = pending_pair
            invoice_line.invoice_id = invoice.id
            invoice_line.qty = invoice_qty
            invoice_line.rate = requested.invoice_rate
            invoice_line.tax_amount = requested.tax_amount
            invoice_line.charge_amount = requested.charge_amount
            allocation.po_rate = line_po_rate
            allocation.invoice_rate = requested.invoice_rate
            allocation.rate_delta = comparison.delta_per_kg
            allocation.claimable_amount = comparison.claimable_amount
            rate_case = db.query(PurchaseDiscrepancy).filter(
                PurchaseDiscrepancy.allocation_id == allocation.id, PurchaseDiscrepancy.discrepancy_type == "RATE",
            ).with_for_update().first()
            db.flush()
        rate_review = comparison.requires_review
        if rate_case is not None:
            same_rate = Decimal(str(rate_case.invoice_rate)) == Decimal(str(requested.invoice_rate))
            # Keep the rate first typed from the challan on the case; the case's own rate follows the invoice.
            challan_rate = (rate_case.evidence_json or {}).get("challan_rate", float(rate_case.invoice_rate))
            evidence = {**(rate_case.evidence_json or {}), "invoice_no": invoice.invoice_no, "invoice_rate": requested.invoice_rate, "challan_rate": challan_rate}
            if not comparison.requires_review:
                if rate_case.status in {"OPEN", "UNDER_REVIEW", "ACCEPTED"}:
                    rate_case.status = "RESOLVED"
                    rate_case.resolution_reason = f"Invoice {invoice.invoice_no} came at the PO rate (challan said ₹{challan_rate:g})."
                    rate_case.resolved_at = datetime.utcnow()
                    # The resolved row shows the invoice as it came, so it no longer shows a difference.
                    rate_case.po_rate = line_po_rate
                    rate_case.invoice_rate = requested.invoice_rate
                    rate_case.delta = comparison.delta_per_kg
                    rate_case.claimable_amount = comparison.claimable_amount
                    receipt_line.unit_cost = float(line_po_rate)
            elif rate_case.status == "ACCEPTED" and same_rate:
                rate_review = False  # The difference was already accepted at this very rate.
            elif rate_case.status in {"OPEN", "UNDER_REVIEW", "ACCEPTED"}:
                if rate_case.status == "ACCEPTED":
                    rate_case.status = "OPEN"
                    rate_case.resolution_reason = None
                    rate_case.resolved_at = None
                    receipt_line.unit_cost = float(line_po_rate)
                rate_case.quantity = qty
                rate_case.po_rate = line_po_rate
                rate_case.invoice_rate = requested.invoice_rate
                rate_case.delta = comparison.delta_per_kg
                rate_case.claimable_amount = comparison.claimable_amount
            rate_case.evidence_json = evidence
            rate_case.version += 1
        line_state = "MANUAL_REVIEW" if receipt.receipt_kind == "MANUAL" else ("RATE_REVIEW" if rate_review or invoice_qty != qty or width_evidence else "CLEAR")
        review_required = review_required or rate_review or invoice_qty != qty or bool(width_evidence)

        if pending_pair is None:
            invoice_line = SupplierInvoiceLine(
                invoice_id=invoice.id,
                item_id=receipt_line.item_id,
                qty=invoice_qty,
                rate=requested.invoice_rate,
                uom=receipt_line.order_line.uom if receipt_line.order_line else _enum(receipt_line.item.uom),
                tax_amount=requested.tax_amount,
                charge_amount=requested.charge_amount,
            )
            db.add(invoice_line)
            db.flush()
            allocation = ReceiptInvoiceAllocation(
                receipt_line_id=receipt_line.id,
                invoice_line_id=invoice_line.id,
                revision_line_id=receipt_line.approved_revision_line_id,
                allocated_qty=qty,
                po_rate=line_po_rate,
                invoice_rate=requested.invoice_rate,
                rate_delta=comparison.delta_per_kg,
                claimable_amount=comparison.claimable_amount,
            )
            db.add(allocation)
            db.flush()
        if comparison.requires_review and rate_case is None:
            db.add(PurchaseDiscrepancy(
                plant_id=plant_id,
                allocation_id=allocation.id,
                discrepancy_type="RATE",
                quantity=qty,
                po_rate=receipt_line.po_rate if receipt_line.po_rate is not None else requested.invoice_rate,
                invoice_rate=requested.invoice_rate,
                delta=comparison.delta_per_kg,
                claimable_amount=comparison.claimable_amount,
                status="OPEN",
            ))
        if invoice_qty != qty:
            db.add(PurchaseDiscrepancy(
                plant_id=plant_id,
                allocation_id=allocation.id,
                discrepancy_type="QUANTITY",
                quantity=qty,
                po_rate=receipt_line.po_rate if receipt_line.po_rate is not None else requested.invoice_rate,
                invoice_rate=requested.invoice_rate,
                delta=invoice_qty - qty,
                # Billed more than came in: claim the extra kg at the billed rate (as a manual GRN does).
                claimable_amount=quantity_claim(invoice_qty, qty, requested.invoice_rate if requested.invoice_rate is not None else receipt_line.po_rate),
                status="OPEN",
            ))
        if width_evidence:
            first = width_evidence["violations"][0]
            db.add(PurchaseDiscrepancy(
                plant_id=plant_id, allocation_id=allocation.id, discrepancy_type="SPECIFICATION", quantity=qty,
                po_rate=width_evidence["expected_width_mm"], invoice_rate=first["measured_width_mm"],
                delta=first["delta_mm"], claimable_amount=0, evidence_json=width_evidence, status="OPEN",
            ))

        receipt_line.invoice_rate = requested.invoice_rate
        receipt_line.commercial_status = line_state
        # A difference already accepted at this rate keeps its accepted cost; otherwise stock costs at the PO rate.
        lot_cost = float(rate_case.invoice_rate) if rate_case is not None and rate_case.status == "ACCEPTED" else float(line_po_rate)
        for stock_allocation in db.query(ReceiptStockAllocation).filter(ReceiptStockAllocation.receipt_line_id == receipt_line.id).all():
            if stock_allocation.reel_id:
                reel = db.query(PaperReel).filter(PaperReel.id == stock_allocation.reel_id).first()
                if reel:
                    reel.unit_cost = lot_cost
                    reel.cost_source = CostSource.SUPPLIER
                    reel.commercial_status = receipt_line.commercial_status
                    reel.inward_metadata = {**(reel.inward_metadata or {}), "invoice_no": invoice.invoice_no,
                        "invoice_date": invoice.invoice_date.isoformat(), "invoice_rate": requested.invoice_rate}
            elif stock_allocation.batch_id:
                batch = db.query(StockBatch).filter(StockBatch.id == stock_allocation.batch_id).first()
                if batch:
                    batch.unit_cost = lot_cost
                    batch.cost_source = "SUPPLIER"
                    batch.inward_metadata = {**(batch.inward_metadata or {}), "invoice_no": invoice.invoice_no,
                        "invoice_date": invoice.invoice_date.isoformat(), "invoice_rate": requested.invoice_rate}

        db.flush()
        refresh_receipt_stock(db, receipt_line)

    if pending_pairs:
        # Every challan-rate line now sits on the real invoice; drop the empty placeholder.
        holder_ids = [row[0] for row in db.query(SupplierInvoice.id).filter(
            SupplierInvoice.plant_id == plant_id, SupplierInvoice.normalized_invoice_no == _pending_invoice_key(receipt.id),
            SupplierInvoice.status == PENDING_INVOICE_STATUS).all()]
        for holder_id in holder_ids:
            if not db.query(SupplierInvoiceLine.id).filter(SupplierInvoiceLine.invoice_id == holder_id).first():
                db.query(SupplierInvoice).filter(SupplierInvoice.id == holder_id).delete(synchronize_session=False)
    receipt.supplier_invoice_id = invoice.id
    receipt.invoice_pending = False
    receipt.commercial_status = "MANUAL_REVIEW" if receipt.receipt_kind == "MANUAL" else ("REVIEW_REQUIRED" if review_required else "CLEAR")
    receipt.posting_version += 1
    # Weight check of the bill (6 Nov 2026): regroup by invoice and let a waiting weight claim draft its
    # debit note now that the invoice is here. Never stops the attachment.
    from ..services.weight_variance import Context as WeightContext, on_invoice_attached
    on_invoice_attached(db, receipt, WeightContext(actor=_actor(current_user), token=token_of(current_user)))
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Invoice attachment conflicts with an existing invoice or discrepancy") from exc
    db.refresh(receipt)
    return _receipt_payload(receipt, db)


def _discrepancy_payload(row: PurchaseDiscrepancy, db: Session) -> dict[str, Any]:
    allocation = db.query(ReceiptInvoiceAllocation).filter(ReceiptInvoiceAllocation.id == row.allocation_id).first()
    receipt_line = db.query(PurchaseReceiptLine).filter(PurchaseReceiptLine.id == allocation.receipt_line_id).first() if allocation else None
    receipt = db.query(PurchaseReceipt).filter(PurchaseReceipt.id == receipt_line.receipt_id).first() if receipt_line else None
    invoice_line = db.query(SupplierInvoiceLine).filter(SupplierInvoiceLine.id == allocation.invoice_line_id).first() if allocation else None
    invoice = db.query(SupplierInvoice).filter(SupplierInvoice.id == invoice_line.invoice_id).first() if invoice_line else None
    # A case opened from the challan rate while the invoice is pending has no supplier invoice yet.
    invoice_pending = bool(invoice and invoice.status == PENDING_INVOICE_STATUS)
    if invoice_pending:
        invoice = None
    order = receipt.order if receipt else None
    item = receipt_line.item if receipt_line else None
    return {"id": str(row.id), "type": row.discrepancy_type, "status": row.status, "version": row.version, "invoice_pending": invoice_pending,
        "po_id": str(order.id) if order else None, "po_no": order.po_no if order else None,
        "revision_no": order.current_revision_no if order else None, "receipt_id": str(receipt.id) if receipt else None,
        "grn_no": receipt.grn_no if receipt else None, "invoice_no": invoice.invoice_no if invoice else None,
        "invoice_date": invoice.invoice_date.isoformat() if invoice else None, "supplier_id": str(order.supplier_id) if order else str(receipt.supplier_id) if receipt and receipt.supplier_id else None,
        "supplier_name": order.supplier_name_snapshot if order else receipt.supplier_name_snapshot if receipt else None, "item_id": str(item.id) if item else None,
        "item_code": item.item_code if item else None, "item_name": item.name if item else None,
        "quantity_kg": float(row.quantity), "invoice_quantity_kg": float(invoice_line.qty) if invoice_line else None,
        "quantity_delta_kg": float(row.delta) if row.discrepancy_type == "QUANTITY" else 0,
        "po_rate": float(row.po_rate), "invoice_rate": float(row.invoice_rate),
        "delta": float(row.delta),
        "signed_amount": float(Decimal(row.quantity) * Decimal(row.delta)) if row.discrepancy_type == "RATE"
        else float(row.claimable_amount) if row.discrepancy_type == "QUALITY" else 0,
        "claimable_amount": float(row.claimable_amount), "assignee": row.assignee,
        "resolution_reason": row.resolution_reason, "evidence": row.evidence_json or {},
        "created_at": row.created_at.isoformat()}


@router.get("/discrepancies")
def list_discrepancies(
    status: Optional[str] = Query(default=None), limit: int = Query(default=250, ge=1, le=1000),
    db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant), current_user: dict = Depends(get_current_user),
):
    query = db.query(PurchaseDiscrepancy).filter(PurchaseDiscrepancy.plant_id == plant_id)
    if status:
        query = query.filter(PurchaseDiscrepancy.status == status.strip().upper())
    rows = query.order_by(PurchaseDiscrepancy.created_at.desc()).limit(limit).all()
    return {"items": [_discrepancy_payload(row, db) for row in rows],
        "summary": {"open_cases": sum(row.status in {"OPEN", "UNDER_REVIEW"} for row in rows),
                    "claimable_amount": round(sum(float(row.claimable_amount) for row in rows if row.status not in {"RESOLVED", "REJECTED"}), 2)}}


class DiscrepancyAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: str = Field(pattern="^(ASSIGN|ACCEPT_VARIANCE|REJECT_INVOICE|RELEASE_STOCK)$")
    expected_version: int = Field(gt=0)
    # Accept / reject / release pick an INVOICE_DIFF code from Masters › Reason codes (owner decision 4,
    # 1 Nov 2026); ASSIGN needs none.
    reason: Optional[str] = Field(default=None, max_length=1000)
    reason_code: Optional[str] = Field(default=None, max_length=80)
    reason_note: Optional[str] = Field(default=None, max_length=1000)
    assignee: Optional[str] = Field(default=None, max_length=200)


def _refresh_receipt_line_stock(db: Session, line: PurchaseReceiptLine) -> None:
    refresh_receipt_stock(db, line)


def _refresh_receipt_commercial_status(db: Session, line: PurchaseReceiptLine) -> None:
    if line.receipt.receipt_kind == "MANUAL" and not any(event.get("action") == "MANUAL_RECEIPT_APPROVED" for event in (line.receipt.approval_history or [])):
        line.commercial_status = "MANUAL_REVIEW"
        line.receipt.commercial_status = "MANUAL_REVIEW"
        return
    if line.receipt is not None and line.receipt.invoice_pending:
        # Deciding a challan-rate case does not attach the invoice: the GRN still waits for it.
        return
    allocations = db.query(ReceiptInvoiceAllocation).filter(ReceiptInvoiceAllocation.receipt_line_id == line.id).all()
    allocation_ids = [row.id for row in allocations]
    # A QUALITY claim is against goods already returned to the supplier; it never
    # holds the accepted lots on the same line.
    unresolved = db.query(PurchaseDiscrepancy).filter(
        PurchaseDiscrepancy.allocation_id.in_(allocation_ids),
        PurchaseDiscrepancy.discrepancy_type != "QUALITY",
        PurchaseDiscrepancy.status.in_(["OPEN", "UNDER_REVIEW", "CLAIM_DRAFTED", "CLAIMED"]),
    ).count() if allocation_ids else 0
    if line.commercial_status != "RELEASED_WITH_CLAIM":
        line.commercial_status = "RATE_REVIEW" if unresolved else "CLEAR"
    receipt = line.receipt
    if receipt:
        states = [candidate.commercial_status for candidate in receipt.lines or []]
        receipt.commercial_status = "REVIEW_REQUIRED" if any(state == "RATE_REVIEW" for state in states) else (
            "RELEASED_WITH_CLAIM" if any(state == "RELEASED_WITH_CLAIM" for state in states) else "CLEAR"
        )


@router.post("/discrepancies/{discrepancy_id}/action")
def act_on_discrepancy(
    discrepancy_id: uuid.UUID, payload: DiscrepancyAction, db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant), current_user: dict = Depends(require_role(["PlantManager", "Accounts"])),
):
    row = db.query(PurchaseDiscrepancy).filter(PurchaseDiscrepancy.id == discrepancy_id, PurchaseDiscrepancy.plant_id == plant_id).with_for_update().first()
    if not row:
        raise HTTPException(status_code=404, detail="Discrepancy not found")
    if row.version != payload.expected_version:
        raise HTTPException(status_code=409, detail="Discrepancy changed; reload before deciding")
    allocation = db.query(ReceiptInvoiceAllocation).filter(ReceiptInvoiceAllocation.id == row.allocation_id).first()
    receipt_line = db.query(PurchaseReceiptLine).filter(PurchaseReceiptLine.id == allocation.receipt_line_id).first()
    if payload.action in {"ACCEPT_VARIANCE", "RELEASE_STOCK"} and receipt_line.receipt.created_by == _actor(current_user):
        raise HTTPException(status_code=409, detail="The receipt maker cannot approve or release their own commercial exception")
    coded: dict[str, Any] = {}
    if payload.action == "ASSIGN":
        reason_text = str(payload.reason_note or payload.reason or "").strip() or f"Assigned to {str(payload.assignee or '').strip()}"
    else:
        code, note = reason_input(payload)
        choice = resolve_reason(category="INVOICE_DIFF", code=code, note=note, plant_id=row.plant_id or plant_id,
                                token=token_of(current_user), what="this invoice difference")
        reason_text = choice.text
        coded = {"reason_code": choice.code, "reason_label": choice.label, "reason_note": choice.note}
        row.evidence_json = {**dict(row.evidence_json or {}), "resolution_reason_code": choice.code,
                             "resolution_reason_label": choice.label, "resolution_reason_note": choice.note}
    if payload.action == "ASSIGN":
        if not payload.assignee:
            raise HTTPException(status_code=422, detail="Assignee is required")
        row.assignee = payload.assignee.strip()
        row.status = "UNDER_REVIEW"
    elif payload.action == "ACCEPT_VARIANCE":
        if row.status not in {"OPEN", "UNDER_REVIEW"}:
            raise HTTPException(status_code=409, detail="Only an open commercial exception can be accepted")
        if row.discrepancy_type == "RATE":
            receipt_line.unit_cost = float(row.invoice_rate)
            for stock in db.query(ReceiptStockAllocation).filter_by(receipt_line_id=receipt_line.id).all():
                target = db.get(PaperReel, stock.reel_id) if stock.reel_id else db.get(StockBatch, stock.batch_id)
                if target:
                    target.unit_cost = float(row.invoice_rate)
        row.status = "ACCEPTED"
        row.resolution_reason = reason_text
        row.resolved_at = datetime.utcnow()
        db.flush()
        _refresh_receipt_commercial_status(db, receipt_line)
        _refresh_receipt_line_stock(db, receipt_line)
    elif payload.action == "REJECT_INVOICE":
        row.status = "UNDER_REVIEW"
        row.resolution_reason = reason_text
    elif payload.action == "RELEASE_STOCK":
        if receipt_line.receipt.receipt_kind == "MANUAL" and not any(event.get("action") == "MANUAL_RECEIPT_APPROVED" for event in (receipt_line.receipt.approval_history or [])):
            raise HTTPException(409, "Approve the manual purchase before releasing its stock")
        if row.status not in {"ACCEPTED", "CLAIMED", "RESOLVED"}:
            raise HTTPException(status_code=409, detail="Accept the variance or issue the approved claim before releasing stock")
        sibling_allocations = select(ReceiptInvoiceAllocation.id).where(
            ReceiptInvoiceAllocation.receipt_line_id == receipt_line.id,
        )
        unresolved_siblings = db.query(PurchaseDiscrepancy).filter(
            PurchaseDiscrepancy.allocation_id.in_(sibling_allocations),
            PurchaseDiscrepancy.id != row.id,
            PurchaseDiscrepancy.discrepancy_type != "QUALITY",
            PurchaseDiscrepancy.status.in_(["OPEN", "UNDER_REVIEW", "CLAIM_DRAFTED"]),
        ).count()
        if unresolved_siblings:
            raise HTTPException(status_code=409, detail="Resolve every other discrepancy on this receipt line before releasing stock")
        row.resolution_reason = reason_text
        if not receipt_line.receipt.invoice_pending:
            receipt_line.commercial_status = "RELEASED_WITH_CLAIM"
            receipt_line.receipt.commercial_status = "RELEASED_WITH_CLAIM"
        _refresh_receipt_line_stock(db, receipt_line)
    receipt_line.receipt.approval_history = [*(receipt_line.receipt.approval_history or []), {
        "action": payload.action, "discrepancy_id": str(row.id), "actor": _actor(current_user),
        "reason": reason_text, **coded, "at": datetime.utcnow().isoformat(), "invoice_rate": str(row.invoice_rate), "po_rate": str(row.po_rate),
    }]
    row.version += 1
    db.commit()
    db.refresh(row)
    return _discrepancy_payload(row, db)


class DebitNoteCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    request_id: uuid.UUID
    note_date: date
    discrepancy_ids: list[uuid.UUID] = Field(min_length=1)
    # A DEBIT_NOTE code from Masters › Reason codes (owner decision 4, 1 Nov 2026); old free text alone is refused.
    reason: Optional[str] = Field(default=None, max_length=1000)
    reason_code: Optional[str] = Field(default=None, max_length=80)
    reason_note: Optional[str] = Field(default=None, max_length=1000)


def _debit_payload(note: PurchaseDebitNote) -> dict[str, Any]:
    return {"id": str(note.id), "debit_note_no": note.debit_note_no, "supplier_id": str(note.supplier_id),
        "supplier_name": note.supplier_name_snapshot, "note_date": note.note_date.isoformat(), "reason": note.reason,
        "reason_code": note.reason_code, "reason_label": note.reason_label, "reason_note": note.reason_note,
        "void_reason": note.void_reason, "void_reason_code": note.void_reason_code, "void_reason_label": note.void_reason_label,
        "status": note.status, "version": note.version, "total_amount": float(note.total_amount),
        "settled_amount": float(note.settled_amount), "open_amount": float(note.total_amount - note.settled_amount),
        "created_by": note.created_by, "approved_by": note.approved_by,
        "lines": [{"id": str(line.id), "discrepancy_id": str(line.discrepancy_id),
                   "claimed_amount": float(line.claimed_amount), "tax_adjustment": float(line.tax_adjustment)} for line in note.lines or []]}


@router.post("/debit-notes")
def create_debit_note(
    payload: DebitNoteCreate, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Accounts", "PlantManager"])),
):
    # The rules live in services/debit_notes.py, shared with the weight check of a bill (6 Nov 2026).
    from ..services.debit_notes import create_debit_note as create_debit_note_record

    request_fingerprint = canonical_hash(payload.model_dump(mode="json", exclude={"request_id"}))
    code, note_text = reason_input(payload)
    note, created = create_debit_note_record(
        db, plant_id=plant_id, request_id=payload.request_id, request_fingerprint=request_fingerprint,
        note_date=payload.note_date, discrepancy_ids=payload.discrepancy_ids, reason_code=code, reason_note=note_text,
        actor=_actor(current_user), token=token_of(current_user),
    )
    if not created:
        return _debit_payload(note)
    db.commit()
    db.refresh(note)
    return _debit_payload(note)


@router.get("/debit-notes")
def list_debit_notes(db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant), current_user: dict = Depends(get_current_user)):
    rows = db.query(PurchaseDebitNote).filter(PurchaseDebitNote.plant_id == plant_id).order_by(PurchaseDebitNote.created_at.desc()).all()
    return {"items": [_debit_payload(row) for row in rows]}


@router.get("/debit-notes/{note_id}/pdf")
def debit_note_pdf(
    note_id: uuid.UUID,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(get_current_user),
):
    note = db.query(PurchaseDebitNote).filter(
        PurchaseDebitNote.id == note_id,
        PurchaseDebitNote.plant_id == plant_id,
    ).first()
    if not note:
        raise HTTPException(status_code=404, detail="Debit note not found")
    discrepancies = []
    for line in note.lines or []:
        row = db.query(PurchaseDiscrepancy).filter(PurchaseDiscrepancy.id == line.discrepancy_id).first()
        if row:
            discrepancies.append(_discrepancy_payload(row, db))
    pdf_bytes = render_debit_note_pdf(note, discrepancies, names=people_names(current_user.get("token", "")))
    filename = f"{note.debit_note_no.replace('/', '-')}.pdf"
    return StreamingResponse(
        BytesIO(pdf_bytes),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


class DebitNoteAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: str = Field(pattern="^(SUBMIT|APPROVE|ISSUE|VOID)$")
    expected_version: int = Field(gt=0)
    reason: Optional[str] = Field(default=None, max_length=1000)
    # VOID picks a DEBIT_NOTE code (owner decision 4, 1 Nov 2026).
    reason_code: Optional[str] = Field(default=None, max_length=80)
    reason_note: Optional[str] = Field(default=None, max_length=1000)


@router.post("/debit-notes/{note_id}/action")
def act_on_debit_note(
    note_id: uuid.UUID, payload: DebitNoteAction, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Accounts", "PlantManager"])),
):
    note = db.query(PurchaseDebitNote).filter(PurchaseDebitNote.id == note_id, PurchaseDebitNote.plant_id == plant_id).with_for_update().first()
    if not note:
        raise HTTPException(status_code=404, detail="Debit note not found")
    if note.version != payload.expected_version:
        raise HTTPException(status_code=409, detail="Debit note changed; reload before deciding")
    actor = _actor(current_user)
    if payload.action == "SUBMIT" and note.status == "DRAFT":
        note.status = "SUBMITTED"
    elif payload.action == "APPROVE" and note.status == "SUBMITTED":
        if actor.strip().lower() == note.created_by.strip().lower():
            raise HTTPException(status_code=403, detail="A different person must approve the debit note")
        note.status = "APPROVED"; note.approved_by = actor
    elif payload.action == "ISSUE" and note.status == "APPROVED":
        note.status = "ISSUED"; note.issued_at = datetime.utcnow()
        for line in note.lines or []:
            discrepancy = db.query(PurchaseDiscrepancy).filter(PurchaseDiscrepancy.id == line.discrepancy_id).first()
            if discrepancy:
                discrepancy.status = "CLAIMED"; discrepancy.version += 1
        # Doc Vault (6 Nov 2026): keep a frozen copy of the issued PDF, linked to the note. Never blocks the issue.
        from ..services.doc_vault import snapshot_debit_note
        snapshot_debit_note(db, note, actor=actor, describe=lambda row: _discrepancy_payload(row, db))
    elif payload.action == "VOID" and note.status in {"DRAFT", "SUBMITTED", "APPROVED", "ISSUED"}:
        if Decimal(note.settled_amount or 0) > 0:
            raise HTTPException(status_code=409, detail="A debit note with settlement history cannot be voided; record a controlled adjustment")
        code, note_text = reason_input(payload)
        void = resolve_reason(category="DEBIT_NOTE", code=code, note=note_text, plant_id=note.plant_id or plant_id,
                              token=token_of(current_user), what="voiding the debit note")
        note.void_reason, note.void_reason_code, note.void_reason_label, note.void_reason_note = void.text, void.code, void.label, void.note
        note.status = "VOID"
        for line in note.lines or []:
            discrepancy = db.query(PurchaseDiscrepancy).filter(PurchaseDiscrepancy.id == line.discrepancy_id).first()
            if discrepancy and discrepancy.status in {"CLAIM_DRAFTED", "CLAIMED"}:
                discrepancy.status = "OPEN"
                discrepancy.resolution_reason = f"Debit note {note.debit_note_no} voided: {void.text}"
                discrepancy.version += 1
    else:
        raise HTTPException(status_code=409, detail=f"{payload.action} is not valid from {note.status}")
    note.version += 1
    db.commit(); db.refresh(note)
    return _debit_payload(note)


class SettlementCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    amount: float = Field(gt=0)
    settlement_date: date
    reference: str = Field(min_length=1, max_length=160)


@router.post("/debit-notes/{note_id}/settlements")
def settle_debit_note(
    note_id: uuid.UUID, payload: SettlementCreate, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Accounts", "PlantManager"])),
):
    note = db.query(PurchaseDebitNote).filter(PurchaseDebitNote.id == note_id, PurchaseDebitNote.plant_id == plant_id).with_for_update().first()
    if not note or note.status not in {"ISSUED", "PARTIALLY_SETTLED"}:
        raise HTTPException(status_code=409, detail="Only issued debit notes can be settled")
    amount = Decimal(str(payload.amount))
    if Decimal(note.settled_amount) + amount > Decimal(note.total_amount):
        raise HTTPException(status_code=422, detail="Settlement exceeds the open debit-note amount")
    db.add(PurchaseDebitNoteSettlement(debit_note_id=note.id, amount=amount,
        settlement_date=payload.settlement_date, reference=payload.reference, created_by=_actor(current_user)))
    note.settled_amount = Decimal(note.settled_amount) + amount
    note.status = "SETTLED" if note.settled_amount == note.total_amount else "PARTIALLY_SETTLED"
    note.version += 1
    db.commit(); db.refresh(note)
    return _debit_payload(note)


class PlanEntryInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    id: Optional[uuid.UUID] = None
    entry_date: date
    item_id: uuid.UUID
    supplier_id: Optional[uuid.UUID] = None
    supplier_name: Optional[str] = Field(default=None, max_length=200)
    material_form: str = Field(default="REEL", pattern="^(REEL|COIL|BULK)$")
    qty_kg: float = Field(ge=0)
    expected_unit_count: Optional[int] = Field(default=None, gt=0)
    notes: Optional[str] = Field(default=None, max_length=1000)


class PlanCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: uuid.UUID
    month: date
    name: str = Field(min_length=2, max_length=160)
    target_mode: str = Field(default="ARRIVAL", pattern="^(ARRIVAL|CONSUMPTION|STOCK_TARGET)$")
    source_hash: Optional[str] = Field(default=None, max_length=64)
    working_calendar: dict[str, Any] = Field(default_factory=dict)
    entries: list[PlanEntryInput] = Field(default_factory=list)


class PlanUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(gt=0)
    entries: list[PlanEntryInput]
    source_hash: Optional[str] = Field(default=None, min_length=64, max_length=64)
    source_metadata: Optional[dict[str, Any]] = None
    # Workbook inputs that are not dated arrivals: monthly requirement per lane (item_id -> qty in
    # the item's unit), used for packing / chemical lanes that have no BOM-driven demand.
    lane_requirements: Optional[dict[str, float]] = None


def _plan_payload(plan: ProcurementPlan) -> dict[str, Any]:
    return {"id": str(plan.id), "month": plan.month.isoformat(), "name": plan.name, "status": plan.status,
        "target_mode": plan.target_mode, "source_hash": plan.source_hash, "working_calendar": plan.working_calendar or {},
        "version": plan.version, "created_by": plan.created_by,
        "entries": [{"id": str(entry.id), "entry_date": entry.entry_date.isoformat(), "item_id": str(entry.item_id),
            "item_code": entry.item.item_code if entry.item else None, "item_name": entry.item.name if entry.item else None,
            "supplier_id": str(entry.supplier_id) if entry.supplier_id else None, "supplier_name": entry.supplier_name_snapshot,
            "material_form": entry.material_form, "qty_kg": float(entry.qty_kg),
            "expected_unit_count": entry.expected_unit_count, "converted_qty_kg": float(entry.converted_qty_kg),
            "status": entry.status, "notes": entry.notes} for entry in plan.entries or []]}


def _replace_plan_entries(db: Session, plan: ProcurementPlan, entries: list[PlanEntryInput], plant_id: str) -> None:
    existing = {entry.id: entry for entry in plan.entries or []}
    touched: set[uuid.UUID] = set()
    for index, requested in enumerate(entries, start=1):
        if month_start(requested.entry_date) != plan.month:
            raise HTTPException(status_code=422, detail=f"Plan entry {index} is outside {plan.month.strftime('%B %Y')}")
        item = db.query(ItemMaster).filter(ItemMaster.id == requested.item_id, ItemMaster.plant_id == plant_id).first()
        if not item:
            raise HTTPException(status_code=404, detail=f"Material not found for plan entry {index}")
        if _enum(item.type) == "RAW_PAPER" and _enum(item.uom) != "KG":
            raise HTTPException(status_code=409, detail=f"Paper material {item.item_code} is not configured in KG")
        entry = existing.get(requested.id) if requested.id else None
        if entry and Decimal(entry.converted_qty_kg or 0) > Decimal(str(requested.qty_kg)):
            raise HTTPException(status_code=409, detail=f"Entry {index} is already converted above the requested quantity")
        if not entry:
            entry = ProcurementPlanEntry(plan_id=plan.id, entry_date=requested.entry_date, item_id=item.id, qty_kg=requested.qty_kg)
            db.add(entry); db.flush()
        entry.entry_date = requested.entry_date; entry.item_id = item.id; entry.supplier_id = requested.supplier_id
        entry.supplier_name_snapshot = requested.supplier_name; entry.material_form = requested.material_form
        entry.qty_kg = requested.qty_kg; entry.expected_unit_count = requested.expected_unit_count; entry.notes = requested.notes
        entry.status = "PLANNED" if requested.qty_kg > float(entry.converted_qty_kg or 0) else "CONVERTED"
        touched.add(entry.id)
    for entry_id, entry in existing.items():
        if entry_id not in touched:
            if Decimal(entry.converted_qty_kg or 0) > 0:
                raise HTTPException(status_code=409, detail="Converted plan entries cannot be deleted")
            db.delete(entry)


@router.get("/plans")
def list_plans(month: Optional[date] = Query(default=None), db: Session = Depends(get_db),
               plant_id: str = Depends(get_current_plant), current_user: dict = Depends(get_current_user)):
    query = db.query(ProcurementPlan).filter(ProcurementPlan.plant_id == plant_id)
    if month:
        query = query.filter(ProcurementPlan.month == month_start(month))
    return {"items": [_plan_payload(row) for row in query.order_by(ProcurementPlan.month.desc(), ProcurementPlan.created_at.desc()).all()]}


@router.post("/plans")
def create_plan(payload: PlanCreate, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                current_user: dict = Depends(require_role(["Planner", "Store", "PlantManager"]))):
    request_fingerprint = canonical_hash(payload.model_dump(mode="json", exclude={"request_id"}))
    existing = db.query(ProcurementPlan).filter(ProcurementPlan.plant_id == plant_id, ProcurementPlan.request_id == payload.request_id).first()
    if existing:
        if existing.request_fingerprint != request_fingerprint:
            raise HTTPException(status_code=409, detail="This plan request key already exists with different details")
        return _plan_payload(existing)
    plan = ProcurementPlan(plant_id=plant_id, request_id=payload.request_id, request_fingerprint=request_fingerprint, month=month_start(payload.month),
        name=payload.name.strip(), target_mode=payload.target_mode, source_hash=payload.source_hash,
        working_calendar=payload.working_calendar, created_by=_actor(current_user))
    db.add(plan)
    try:
        db.flush()
    except IntegrityError as error:
        db.rollback()
        # Two tabs can create the same month before either GET finishes.
        # Preserve idempotent replays and report a recoverable conflict.
        prior = db.query(ProcurementPlan).filter(
            ProcurementPlan.plant_id == plant_id,
            ProcurementPlan.request_id == payload.request_id,
        ).first()
        if prior and prior.request_fingerprint == request_fingerprint:
            return _plan_payload(prior)
        constraint = getattr(getattr(error.orig, "diag", None), "constraint_name", "")
        if prior or constraint == "uq_procurement_plan_month_name":
            raise HTTPException(status_code=409, detail="A plan with this name already exists for the month. Refresh and select the saved plan.") from error
        raise
    _replace_plan_entries(db, plan, payload.entries, plant_id)
    db.commit(); db.refresh(plan)
    return _plan_payload(plan)


@router.put("/plans/{plan_id}/entries")
def update_plan_entries(plan_id: uuid.UUID, payload: PlanUpdate, db: Session = Depends(get_db),
                        plant_id: str = Depends(get_current_plant), current_user: dict = Depends(require_role(["Planner", "Store", "PlantManager"]))):
    plan = db.query(ProcurementPlan).filter(ProcurementPlan.id == plan_id, ProcurementPlan.plant_id == plant_id).with_for_update().first()
    if not plan:
        raise HTTPException(status_code=404, detail="Procurement plan not found")
    if plan.version != payload.expected_version:
        raise HTTPException(status_code=409, detail="Calendar changed; reload before saving")
    if plan.status not in {"DRAFT", "REJECTED"}:
        raise HTTPException(status_code=409, detail="Only a draft plan can be edited")
    _replace_plan_entries(db, plan, payload.entries, plant_id)
    if payload.source_hash:
        plan.source_hash = payload.source_hash
    if payload.source_metadata is not None:
        plan.working_calendar = {**(plan.working_calendar or {}), "source_import": payload.source_metadata}
    if payload.lane_requirements is not None:
        cleaned = {str(key): round(float(value), 3) for key, value in payload.lane_requirements.items() if value is not None and float(value) >= 0}
        plan.working_calendar = {**(plan.working_calendar or {}), "lane_requirements": cleaned}
    plan.version += 1
    db.commit(); db.refresh(plan)
    return _plan_payload(plan)


class PlanStatusAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: str = Field(pattern="^(SUBMIT|APPROVE|REJECT|LOCK)$")
    expected_version: int = Field(gt=0)
    reason: Optional[str] = Field(default=None, max_length=1000)
    # REJECT picks a PURCHASE_REJECT code from Masters › Reason codes (owner decision 4, 1 Nov 2026).
    reason_code: Optional[str] = Field(default=None, max_length=80)
    reason_note: Optional[str] = Field(default=None, max_length=1000)


@router.post("/plans/{plan_id}/action")
def act_on_plan(plan_id: uuid.UUID, payload: PlanStatusAction, db: Session = Depends(get_db),
                plant_id: str = Depends(get_current_plant), current_user: dict = Depends(require_role(["Planner", "PlantManager"]))):
    plan = db.query(ProcurementPlan).filter(ProcurementPlan.id == plan_id, ProcurementPlan.plant_id == plant_id).with_for_update().first()
    if not plan:
        raise HTTPException(status_code=404, detail="Procurement plan not found")
    if plan.version != payload.expected_version:
        raise HTTPException(status_code=409, detail="Plan changed; reload before deciding")
    actor = _actor(current_user)
    if payload.action == "SUBMIT" and plan.status in {"DRAFT", "REJECTED"}:
        plan.status = "SUBMITTED"
    elif payload.action == "APPROVE" and plan.status == "SUBMITTED":
        # Retired month plans (spec 3): only the Owner decides RM buying; arrivals are approved on the calendar.
        if not is_actual_owner(current_user):
            raise HTTPException(status_code=403, detail="Only the Owner can approve RM buying.")
        if actor.strip().lower() == plan.created_by.strip().lower():
            raise HTTPException(status_code=403, detail="A different person must approve the procurement plan")
        plan.status = "APPROVED"
    elif payload.action == "REJECT" and plan.status == "SUBMITTED":
        code, note = reason_input(payload)
        choice = resolve_reason(category="PURCHASE_REJECT", code=code, note=note, plant_id=plan.plant_id or plant_id,
                                token=token_of(current_user), what="rejecting this plan")
        plan.working_calendar = {**dict(plan.working_calendar or {}), "rejection": {
            "reason": choice.text, "reason_code": choice.code, "reason_label": choice.label, "reason_note": choice.note,
            "by": actor, "at": datetime.utcnow().isoformat()}}
        plan.status = "REJECTED"
    elif payload.action == "LOCK" and plan.status == "APPROVED":
        plan.status = "LOCKED"
    else:
        raise HTTPException(status_code=409, detail=f"{payload.action} is not valid from {plan.status}")
    plan.version += 1
    db.commit(); db.refresh(plan)
    return _plan_payload(plan)


class PlanConversionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: uuid.UUID
    expected_plan_version: int = Field(gt=0)
    entry_ids: list[uuid.UUID] = Field(min_length=1)


def _effective_rm_cost(db: Session, sheet: Optional[RmCostSheet], as_of: date) -> Optional[RmCostVersion]:
    if not sheet:
        return None
    return db.query(RmCostVersion).filter(
        RmCostVersion.sheet_id == sheet.id,
        RmCostVersion.status.in_(["ACTIVE", "SCHEDULED"]),
        RmCostVersion.effective_from <= as_of,
        (RmCostVersion.effective_to.is_(None)) | (RmCostVersion.effective_to > as_of),
    ).order_by(RmCostVersion.effective_from.desc(), RmCostVersion.version_no.desc()).first()


@router.post("/plans/{plan_id}/convert")
def convert_plan_to_purchase_orders(plan_id: uuid.UUID, payload: PlanConversionInput, db: Session = Depends(get_db),
                                    plant_id: str = Depends(get_current_plant), current_user: dict = Depends(require_role(["Planner", "Store"]))):
    request_hash = canonical_hash(payload.model_dump(mode="json", exclude={"request_id"}))
    existing = db.query(PlanConversion).filter(PlanConversion.plant_id == plant_id, PlanConversion.request_id == payload.request_id).first()
    if existing:
        if existing.payload_hash != request_hash:
            raise HTTPException(status_code=409, detail="Conversion request key already exists with different entries")
        return {"id": str(existing.id), "purchase_order_ids": existing.purchase_order_ids, "idempotent": True}
    plan = db.query(ProcurementPlan).filter(ProcurementPlan.id == plan_id, ProcurementPlan.plant_id == plant_id).with_for_update().first()
    if not plan or plan.status not in {"APPROVED", "LOCKED"}:
        raise HTTPException(status_code=409, detail="Only an approved procurement plan can generate POs")
    if plan.version != payload.expected_plan_version:
        raise HTTPException(status_code=409, detail="Plan changed; run conversion preview again")
    entries = db.query(ProcurementPlanEntry).filter(ProcurementPlanEntry.plan_id == plan.id, ProcurementPlanEntry.id.in_(payload.entry_ids)).with_for_update().all()
    if len(entries) != len(set(payload.entry_ids)):
        raise HTTPException(status_code=404, detail="One or more plan entries were not found")
    groups: dict[tuple[str, str], list[ProcurementPlanEntry]] = {}
    for entry in entries:
        uncovered = Decimal(entry.qty_kg) - Decimal(entry.converted_qty_kg or 0)
        if uncovered <= 0:
            continue
        if not entry.supplier_id or not entry.supplier_name_snapshot:
            raise HTTPException(status_code=422, detail=f"Assign a vendor before converting {entry.item.item_code}")
        groups.setdefault((str(entry.supplier_id), entry.supplier_name_snapshot), []).append(entry)
    if not groups:
        raise HTTPException(status_code=409, detail="Selected entries are already fully converted")
    order_ids: list[str] = []
    for (supplier_id, supplier_name), grouped in groups.items():
        order = PurchaseOrder(plant_id=plant_id, request_id=uuid.uuid4(), po_no=_next_purchase_order_no(db, plant_id, "RM_PM"),
            request_fingerprint=request_hash, category="RM_PM", current_revision_no=1, version=1,
            supplier_id=uuid.UUID(supplier_id), supplier_name_snapshot=supplier_name,
            expected_date=min(entry.entry_date for entry in grouped), status="DRAFT",
            notes=f"Generated from procurement plan {plan.name}",
            metadata_json={"po_date": date.today().isoformat(), "source_plan_id": str(plan.id)}, created_by=_actor(current_user))
        db.add(order); db.flush()
        po_lines: list[PurchaseOrderLine] = []
        line_entries: list[tuple[PurchaseOrderLine, ProcurementPlanEntry, Decimal]] = []
        for entry in grouped:
            uncovered = Decimal(entry.qty_kg) - Decimal(entry.converted_qty_kg or 0)
            cost_sheet = db.query(RmCostSheet).filter(
                RmCostSheet.plant_id == plant_id,
                RmCostSheet.item_id == entry.item_id,
                RmCostSheet.currency == "INR",
            ).first()
            active_cost = _effective_rm_cost(db, cost_sheet, date.today())
            if not active_cost:
                raise HTTPException(status_code=422, detail=f"{entry.item.item_code} has no active INR planning cost; set RM costing before PO conversion")
            line = PurchaseOrderLine(purchase_order_id=order.id, logical_line_id=uuid.uuid4(), item_id=entry.item_id,
                qty_ordered=float(uncovered), qty_received=0, unit_cost=float(active_cost.landed_cost),
                uom="KG" if _enum(entry.item.type) == "RAW_PAPER" else (_enum(entry.item.uom) or "KG"),
                expected_unit_count=entry.expected_unit_count, count_basis="ESTIMATED" if entry.expected_unit_count else None,
                line_status="OPEN", incoming_qc_required=True,
                metadata_json={"description": entry.item.name, "source_plan_entry_id": str(entry.id),
                    "delivery_date": entry.entry_date.isoformat(), "draft_rate_source": "RM_STANDARD_COST",
                    "draft_cost_version_id": str(active_cost.id), "draft_cost_version": active_cost.version_no})
            db.add(line); po_lines.append(line)
            line_entries.append((line, entry, uncovered))
            entry.converted_qty_kg = Decimal(entry.converted_qty_kg or 0) + uncovered
            entry.status = "CONVERTED"
        db.flush()
        revision = _persist_revision(db, order, po_lines, revision_no=1, request_id=order.request_id, actor=_actor(current_user))
        db.flush()
        revision_line_by_source = {row.source_order_line_id: row for row in revision.lines or []}
        for line, entry, uncovered in line_entries:
            revision_line = revision_line_by_source.get(line.id)
            if not revision_line:
                raise HTTPException(status_code=500, detail="Could not create delivery allocation for generated PO line")
            db.add(PurchaseDeliverySchedule(
                revision_line_id=revision_line.id,
                purchase_order_line_id=line.id,
                plant_id=plant_id,
                created_by=_actor(current_user),
                promised_date=entry.entry_date,
                delivery_date=entry.entry_date,
                planned_qty=uncovered,
                cancelled_qty=0,
                confirmation_status="TENTATIVE",
                source_plan_entry_id=entry.id,
            ))
        order_ids.append(str(order.id))
    conversion = PlanConversion(plant_id=plant_id, request_id=payload.request_id, plan_id=plan.id,
        entry_ids=[str(value) for value in payload.entry_ids], purchase_order_ids=order_ids,
        payload_hash=request_hash, created_by=_actor(current_user))
    db.add(conversion); plan.version += 1
    db.commit()
    return {"id": str(conversion.id), "purchase_order_ids": order_ids, "idempotent": False}


# ---------------------------------------------------------------- RM inward calendar (spec 3)

CALENDAR_PROPOSERS = rm_calendar.CALENDAR_PROPOSERS
# Spec 2.8: viewing carries vendors, rates and open POs, so it is limited to the purchasing roles.
calendar_viewer = require_role(rm_calendar.CALENDAR_VIEWERS)
calendar_proposer = rm_calendar.desk_role(CALENDAR_PROPOSERS, "Only the Planner, Store, plant head or Owner can propose or move arrivals.")


class CalendarEntryInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    item_id: uuid.UUID
    entry_date: date
    qty: float = Field(gt=0)
    supplier_id: Optional[uuid.UUID] = None
    supplier_name: Optional[str] = Field(default=None, max_length=200)
    note: Optional[str] = Field(default=None, max_length=1000)
    source: str = Field(default="MANUAL", pattern="^(MANUAL|SUGGESTED)$")


class CalendarEntriesCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    entries: list[CalendarEntryInput] = Field(min_length=1, max_length=500)


class CalendarEntryUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    entry_date: Optional[date] = None
    qty: Optional[float] = Field(default=None, gt=0)
    supplier_id: Optional[uuid.UUID] = None
    supplier_name: Optional[str] = Field(default=None, max_length=200)
    note: Optional[str] = Field(default=None, max_length=1000)
    confirm_po_change: bool = False


class CalendarEntryCancel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: Optional[str] = Field(default=None, max_length=500)
    # Cancelling an arrival needs a SUPPLIER_SCHEDULE code (owner decision 4, 1 Nov 2026).
    reason_code: Optional[str] = Field(default=None, max_length=80)
    reason_note: Optional[str] = Field(default=None, max_length=500)


class CalendarApprove(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: uuid.UUID
    entry_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    # Vendor master details (address, GSTIN, contact, payment terms) the BFF adds for new drafts.
    vendor_details: dict[str, dict[str, Any]] = Field(default_factory=dict)
    # True when vendor_details is this plant's whole active vendor master (the BFF always sends it):
    # an arrival whose vendor is not in it is skipped, never put on a draft PO (checker 2026-10-29).
    vendor_master_checked: bool = False


def _calendar_window(start: Optional[date], end: Optional[date]) -> tuple[date, date]:
    from ..services.books import ist_today
    first = start or ist_today()
    last = end or (first + timedelta(days=55))
    if last < first or (last - first).days > 400:
        raise HTTPException(422, "Choose a window of at most 400 days")
    return first, last


@router.get("/schedule/supply")
def calendar_supply(start: Optional[date] = Query(default=None), end: Optional[date] = Query(default=None),
                    db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant), current_user: dict = Depends(calendar_viewer)):
    """Stock, QC pending, policies, last vendor/rate and every arrival for the RM inward calendar."""
    first, last = _calendar_window(start, end)
    return rm_calendar.supply_view(db, plant_id, first, last)


@router.get("/schedule/expected-arrivals")
def calendar_expected_arrivals(db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                               current_user: dict = Depends(calendar_viewer)):
    return rm_calendar.expected_arrivals(db, plant_id)


@router.post("/schedule/entries")
def calendar_propose(payload: CalendarEntriesCreate, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                     current_user: dict = Depends(calendar_proposer)):
    created = rm_calendar.propose_entries(db, plant_id, [row.model_dump() for row in payload.entries], _actor(current_user))
    db.commit()
    return {"plant_id": plant_id, "items": [rm_calendar.entry_payload(entry) for entry in created]}


@router.patch("/schedule/entries/{entry_id}")
def calendar_update(entry_id: uuid.UUID, payload: CalendarEntryUpdate, db: Session = Depends(get_db),
                    plant_id: str = Depends(get_current_plant), current_user: dict = Depends(calendar_proposer)):
    changes = payload.model_dump(exclude_unset=True)
    entry = rm_calendar.update_entry(db, plant_id, entry_id, changes, _actor(current_user), is_owner=is_actual_owner(current_user))
    db.commit(); db.refresh(entry)
    return {"plant_id": plant_id, **rm_calendar.entry_payload(entry)}


@router.post("/schedule/entries/{entry_id}/cancel")
def calendar_cancel(entry_id: uuid.UUID, payload: CalendarEntryCancel, db: Session = Depends(get_db),
                    plant_id: str = Depends(get_current_plant), current_user: dict = Depends(calendar_proposer)):
    code, note = reason_input(payload)
    entry = rm_calendar.cancel_entry(
        db, plant_id, entry_id, _actor(current_user), is_owner=is_actual_owner(current_user),
        choose_reason=lambda: resolve_reason(category="SUPPLIER_SCHEDULE", code=code, note=note, plant_id=plant_id,
                                             token=token_of(current_user), what="cancelling this arrival"))
    db.commit(); db.refresh(entry)
    return {"plant_id": plant_id, **rm_calendar.entry_payload(entry)}


@router.post("/schedule/approve")
def calendar_approve(payload: CalendarApprove, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                     current_user: dict = Depends(require_owner)):
    """Owner approves one or many arrivals; they become dated rows on DRAFT POs (vendor x ISO week)."""
    result = rm_calendar.approve_entries(db, plant_id, list(payload.entry_ids), _actor(current_user), request_id=payload.request_id,
                                         vendor_details=payload.vendor_details, vendor_master_checked=payload.vendor_master_checked)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        prior = db.query(PlanConversion).filter(PlanConversion.plant_id == plant_id, PlanConversion.request_id == payload.request_id).first()
        if prior:
            return rm_calendar.approve_entries(db, plant_id, list(payload.entry_ids), _actor(current_user), request_id=payload.request_id)
        raise HTTPException(409, "Arrivals changed while approving; reload the calendar") from error
    return {"plant_id": plant_id, **result}


class MrpDatedDemand(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    date: date
    qty_kg: float = Field(ge=0)


class MrpItemInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    item_id: uuid.UUID
    demand_kg: float = Field(ge=0)
    dated_demand: list[MrpDatedDemand] = Field(default_factory=list)
    target_stock_kg: Optional[float] = Field(default=None, ge=0)


class MrpRunInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    as_of_date: date
    horizon_end: date
    demand_source_version: str = Field(min_length=1, max_length=160)
    items: list[MrpItemInput] = Field(min_length=1)


@router.post("/mrp-runs")
def run_mrp(payload: MrpRunInput, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
            current_user: dict = Depends(require_role(["Planner", "Store", "PlantManager"]))):
    if payload.horizon_end < payload.as_of_date:
        raise HTTPException(status_code=422, detail="MRP horizon cannot end before the as-of date")
    results = []
    policy_versions: dict[str, int] = {}
    cost_versions: dict[str, int] = {}
    for requested in payload.items:
        item = db.query(ItemMaster).filter(ItemMaster.id == requested.item_id, ItemMaster.plant_id == plant_id).first()
        if not item:
            raise HTTPException(status_code=404, detail=f"MRP material not found: {requested.item_id}")
        opening = max(0, get_usable_item_qty(str(item.id), db))
        supply = []
        po_lines = db.query(PurchaseOrderLine).join(PurchaseOrder).filter(
            PurchaseOrder.plant_id == plant_id, PurchaseOrderLine.item_id == item.id,
            PurchaseOrder.status.in_(["APPROVED", "PARTIALLY_RECEIVED"])).all()
        undated_supply = 0.0
        unconfirmed_supply = 0.0
        overdue_supply = Decimal(0)
        for po_line in po_lines:
            remaining = max(Decimal(0), Decimal(str(po_line.qty_ordered)) - Decimal(str(po_line.qty_received)) - Decimal(str(po_line.qty_short_closed or 0)))
            schedules = db.query(PurchaseDeliverySchedule).filter(
                PurchaseDeliverySchedule.purchase_order_line_id == po_line.id,
                PurchaseDeliverySchedule.confirmation_status != "CANCELLED"
            ).order_by(PurchaseDeliverySchedule.delivery_date).all()
            for schedule in schedules:
                qty = min(remaining, max(Decimal(0), Decimal(str(schedule.planned_qty)) - Decimal(str(schedule.received_qty or 0)) - Decimal(str(schedule.cancelled_qty or 0))))
                if qty <= 0:
                    continue
                remaining -= qty
                if schedule.confirmation_status != "CONFIRMED":
                    unconfirmed_supply += float(qty)
                elif schedule.delivery_date < payload.as_of_date:
                    # A missed promise is not stock arriving today. It must be re-confirmed.
                    overdue_supply += qty
                else:
                    supply.append({"date": schedule.delivery_date, "qty": qty, "po_no": po_line.order.po_no})
            undated_supply += float(remaining)
        committed = sum((row["qty"] for row in supply if row["date"] <= payload.horizon_end), Decimal(0))
        if requested.dated_demand:
            if any(row.date < payload.as_of_date or row.date > payload.horizon_end for row in requested.dated_demand):
                raise HTTPException(422, "Dated demand must fall inside the MRP horizon")
            if abs(sum(Decimal(str(row.qty_kg)) for row in requested.dated_demand) - Decimal(str(requested.demand_kg))) > Decimal("0.001"):
                raise HTTPException(422, "Daily material requirements must reconcile to total demand")
        projection = Decimal(str(opening)); timeline = []
        daily = {}
        for row in requested.dated_demand:
            daily[row.date] = daily.get(row.date, Decimal(0)) + Decimal(str(row.qty_kg))
        supply_dates = {}
        for row in supply:
            day = max(payload.as_of_date, row["date"])
            if day <= payload.horizon_end:
                supply_dates[day] = supply_dates.get(day, Decimal(0)) + row["qty"]
        for day in sorted(set(daily) | set(supply_dates)):
            projection += supply_dates.get(day, Decimal(0)) - daily.get(day, Decimal(0))
            timeline.append({"date": day.isoformat(), "demand_kg": float(daily.get(day, 0)), "committed_arrival_kg": float(supply_dates.get(day, 0)), "projected_free_kg": float(projection), "shortfall_kg": float(max(Decimal(0), -projection))})
        policy = db.query(StockAlertPolicy).filter(StockAlertPolicy.plant_id == plant_id,
            StockAlertPolicy.item_id == item.id, StockAlertPolicy.status == "ACTIVE").order_by(StockAlertPolicy.version.desc()).first()
        target = requested.target_stock_kg if requested.target_stock_kg is not None else float(policy.target_stock_kg if policy else item.reorder_level or 0)
        calculation = mrp_suggestion(opening_stock_kg=opening, demand_kg=requested.demand_kg,
            committed_supply_kg=committed, target_stock_kg=target,
            minimum_order_kg=policy.minimum_order_kg if policy else 0,
            order_multiple_kg=policy.order_multiple_kg if policy else 0)
        cost_sheet = db.query(RmCostSheet).filter(RmCostSheet.plant_id == plant_id, RmCostSheet.item_id == item.id).first()
        cost_version = _effective_rm_cost(db, cost_sheet, payload.as_of_date)
        if policy: policy_versions[str(item.id)] = policy.version
        if cost_version: cost_versions[str(item.id)] = cost_version.version_no
        results.append({"item_id": str(item.id), "item_code": item.item_code, "item_name": item.name,
            **{key: float(value) for key, value in calculation.items()},
            "daily_projection": timeline,
            "first_shortage_date": next((row["date"] for row in timeline if row["shortfall_kg"] > 0), None),
            "peak_timing_shortfall_kg": max((row["shortfall_kg"] for row in timeline), default=0),
            "undated_open_supply_kg": undated_supply,
            "unconfirmed_supply_kg": unconfirmed_supply,
            "overdue_supply_kg": float(overdue_supply),
            "estimated_rate": float(cost_version.landed_cost) if cost_version else None,
            "estimated_value": float(Decimal(str(calculation["suggested_order_kg"])) * Decimal(cost_version.landed_cost)) if cost_version else None,
            "cost_status": "AVAILABLE" if cost_version else "MISSING",
            "cost_version": cost_version.version_no if cost_version else None,
            "explanation": "Demand + target - free stock - approved open PO, then MOQ/order multiple."})
    run = MrpRun(plant_id=plant_id, as_of_date=payload.as_of_date, horizon_end=payload.horizon_end,
        source_versions={"demand": payload.demand_source_version, "policies": policy_versions, "costs": cost_versions},
        results_json=results, created_by=_actor(current_user))
    db.add(run); db.commit(); db.refresh(run)
    return {"id": str(run.id), "as_of_date": run.as_of_date.isoformat(), "horizon_end": run.horizon_end.isoformat(),
        "status": run.status, "source_versions": run.source_versions, "results": run.results_json}


@router.get("/mrp-runs/{run_id}")
def get_mrp_run(run_id: uuid.UUID, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant), current_user: dict = Depends(get_current_user)):
    run = db.query(MrpRun).filter(MrpRun.id == run_id, MrpRun.plant_id == plant_id).first()
    if not run:
        raise HTTPException(status_code=404, detail="MRP run not found")
    return {"id": str(run.id), "as_of_date": run.as_of_date.isoformat(), "horizon_end": run.horizon_end.isoformat(),
        "status": run.status, "source_versions": run.source_versions, "results": run.results_json,
        "created_at": run.created_at.isoformat(), "created_by": run.created_by}


class StockPolicyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    request_id: uuid.UUID
    item_id: uuid.UUID
    stock_basis: str = Field(default="FREE_STOCK", pattern="^(FREE_STOCK|PHYSICAL_STOCK)$")
    safety_stock_kg: float = Field(ge=0)
    reorder_point_kg: float = Field(ge=0)
    target_stock_kg: float = Field(ge=0)
    recovery_margin_kg: float = Field(default=0, ge=0)
    lead_time_days: int = Field(default=0, ge=0)
    minimum_order_kg: float = Field(default=0, ge=0)
    order_multiple_kg: float = Field(default=0, ge=0)
    recipients: list[str] = Field(default_factory=list)
    cooldown_hours: int = Field(default=24, ge=1, le=720)
    # A STOCK_POLICY code from Masters › Reason codes (owner decision 4, 1 Nov 2026); `change_reason` is the old
    # free text, never enough on its own.
    change_reason: Optional[str] = Field(default=None, max_length=1000)
    change_reason_code: Optional[str] = Field(default=None, max_length=80)
    change_reason_note: Optional[str] = Field(default=None, max_length=1000)

    @field_validator("target_stock_kg")
    @classmethod
    def finite_target(cls, value: float) -> float:
        return value


def _policy_payload(policy: StockAlertPolicy) -> dict[str, Any]:
    return {"id": str(policy.id), "item_id": str(policy.item_id) if policy.item_id else None,
        "item_code": policy.item.item_code if getattr(policy, "item", None) else None,
        "item_name": policy.item.name if getattr(policy, "item", None) else None,
        "scope_type": policy.scope_type, "status": policy.status, "stock_basis": policy.stock_basis,
        "safety_stock_kg": float(policy.safety_stock_kg), "reorder_point_kg": float(policy.reorder_point_kg),
        "target_stock_kg": float(policy.target_stock_kg), "recovery_margin_kg": float(policy.recovery_margin_kg),
        "lead_time_days": policy.lead_time_days, "minimum_order_kg": float(policy.minimum_order_kg),
        "order_multiple_kg": float(policy.order_multiple_kg), "recipients": policy.recipients or [],
        "cooldown_hours": policy.cooldown_hours, "change_reason": policy.change_reason,
        "change_reason_code": getattr(policy, "change_reason_code", None), "change_reason_label": getattr(policy, "change_reason_label", None),
        "activation_reason": policy.activation_reason, "version": policy.version, "created_by": policy.created_by,
        "activated_by": policy.activated_by, "activated_at": policy.activated_at.isoformat() if policy.activated_at else None}


@router.get("/stock-alert-policies")
def list_stock_policies(db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant), current_user: dict = Depends(get_current_user)):
    rows = db.query(StockAlertPolicy).filter(StockAlertPolicy.plant_id == plant_id).order_by(StockAlertPolicy.item_id, StockAlertPolicy.version.desc()).all()
    return {"items": [_policy_payload(row) for row in rows]}


@router.post("/stock-alert-policies")
def create_stock_policy(payload: StockPolicyCreate, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                        current_user: dict = Depends(require_role(["PlantManager", "Store"]))):
    if not (payload.target_stock_kg >= payload.reorder_point_kg >= payload.safety_stock_kg):
        raise HTTPException(status_code=422, detail="Target stock must be at least reorder point, which must be at least safety stock")
    code, note = reason_input(payload, code_key="change_reason_code", note_keys=("change_reason_note",))
    why = resolve_reason(category="STOCK_POLICY", code=code, note=note, plant_id=plant_id, token=token_of(current_user),
                         what="this stock policy change")
    request_fingerprint = canonical_hash(payload.model_dump(mode="json", exclude={"request_id"}))
    existing_request = db.query(StockAlertPolicy).filter(StockAlertPolicy.plant_id == plant_id, StockAlertPolicy.request_id == payload.request_id).first()
    if existing_request:
        if existing_request.request_fingerprint != request_fingerprint:
            raise HTTPException(status_code=409, detail="This policy request key already exists with different details")
        return _policy_payload(existing_request)
    item = db.query(ItemMaster).filter(ItemMaster.id == payload.item_id, ItemMaster.plant_id == plant_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Material not found")
    if str(getattr(item, "active", "true")).lower() != "true":
        raise HTTPException(status_code=409, detail=f"{getattr(item, 'name', 'Material')} is disabled in masters")
    if _enum(item.type) == "RAW_PAPER" and _enum(item.uom) != "KG":
        raise HTTPException(status_code=409, detail="Paper stock policy requires a KG material master")
    latest = db.query(func.coalesce(func.max(StockAlertPolicy.version), 0)).filter(
        StockAlertPolicy.plant_id == plant_id, StockAlertPolicy.item_id == item.id).scalar() or 0
    policy = StockAlertPolicy(plant_id=plant_id, request_id=payload.request_id, request_fingerprint=request_fingerprint, item_id=item.id, scope_type="ITEM",
        status="DRAFT", stock_basis=payload.stock_basis, safety_stock_kg=payload.safety_stock_kg,
        reorder_point_kg=payload.reorder_point_kg, target_stock_kg=payload.target_stock_kg,
        recovery_margin_kg=payload.recovery_margin_kg, lead_time_days=payload.lead_time_days,
        minimum_order_kg=payload.minimum_order_kg, order_multiple_kg=payload.order_multiple_kg,
        recipients=payload.recipients, cooldown_hours=payload.cooldown_hours, version=int(latest) + 1,
        change_reason=why.text, change_reason_code=why.code, change_reason_label=why.label, change_reason_note=why.note,
        created_by=_actor(current_user))
    db.add(policy); db.commit(); db.refresh(policy)
    return _policy_payload(policy)


class VersionAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(gt=0)
    reason: str = Field(min_length=3, max_length=1000)


@router.post("/stock-alert-policies/{policy_id}/activate")
def activate_stock_policy(policy_id: uuid.UUID, payload: VersionAction, db: Session = Depends(get_db),
                          plant_id: str = Depends(get_current_plant), current_user: dict = Depends(require_role(["PlantManager"]))):
    policy = db.query(StockAlertPolicy).filter(StockAlertPolicy.id == policy_id, StockAlertPolicy.plant_id == plant_id).with_for_update().first()
    if not policy:
        raise HTTPException(status_code=404, detail="Stock alert policy not found")
    if policy.version != payload.expected_version or policy.status != "DRAFT":
        raise HTTPException(status_code=409, detail="Policy changed or is no longer a draft")
    if policy.created_by.strip().lower() == _actor(current_user).strip().lower():
        raise HTTPException(status_code=403, detail="A different person must activate the stock alert policy")
    db.query(StockAlertPolicy).filter(StockAlertPolicy.plant_id == plant_id,
        StockAlertPolicy.item_id == policy.item_id, StockAlertPolicy.status == "ACTIVE").update({"status": "INACTIVE"})
    policy.status = "ACTIVE"; policy.activation_reason = payload.reason.strip()
    policy.activated_by = _actor(current_user); policy.activated_at = datetime.utcnow()
    # Keep legacy fields aligned so old MRP readers do not disagree.
    item = db.query(ItemMaster).filter(ItemMaster.id == policy.item_id).first()
    if item:
        item.safety_stock = float(policy.safety_stock_kg); item.reorder_level = float(policy.reorder_point_kg)
        item.lead_time_days = float(policy.lead_time_days)
    db.commit(); db.refresh(policy)
    return _policy_payload(policy)


def _alert_payload(row: StockAlertEpisode, db: Session) -> dict[str, Any]:
    item = db.query(ItemMaster).filter(ItemMaster.id == row.item_id).first()
    policy = db.query(StockAlertPolicy).filter(StockAlertPolicy.id == row.policy_id).first()
    return {"id": str(row.id), "policy_id": str(row.policy_id), "policy_version": policy.version if policy else None,
        "item_id": str(row.item_id), "item_code": item.item_code if item else None, "item_name": item.name if item else None,
        "status": row.status, "severity": row.severity, "stock_qty_kg": float(row.stock_qty_kg),
        "threshold_qty_kg": float(row.threshold_qty_kg), "assignee": row.assignee,
        "acknowledged_by": row.acknowledged_by, "acknowledged_at": row.acknowledged_at.isoformat() if row.acknowledged_at else None,
        "snoozed_until": row.snoozed_until.isoformat() if row.snoozed_until else None,
        "breached_at": row.breached_at.isoformat(), "recovered_at": row.recovered_at.isoformat() if row.recovered_at else None}


@router.post("/stock-alerts/evaluate")
def evaluate_stock_alerts(db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                          current_user: dict = Depends(require_role(["PlantManager", "Store", "Planner"]))):
    policies = db.query(StockAlertPolicy).filter(StockAlertPolicy.plant_id == plant_id, StockAlertPolicy.status == "ACTIVE").all()
    changed: list[StockAlertEpisode] = []
    for policy in policies:
        stock = max(0, get_usable_item_qty(str(policy.item_id), db)) if policy.stock_basis == "FREE_STOCK" else max(0, float(get_usable_item_qty(str(policy.item_id), db)))
        severity = alert_severity(stock, safety_stock_kg=policy.safety_stock_kg, reorder_point_kg=policy.reorder_point_kg)
        open_episode = db.query(StockAlertEpisode).filter(StockAlertEpisode.plant_id == plant_id,
            StockAlertEpisode.item_id == policy.item_id, StockAlertEpisode.status.in_(["OPEN", "ACKNOWLEDGED", "SNOOZED"])).first()
        if severity and not open_episode:
            recent_recovery = db.query(StockAlertEpisode).filter(
                StockAlertEpisode.plant_id == plant_id,
                StockAlertEpisode.item_id == policy.item_id,
                StockAlertEpisode.status == "RECOVERED",
                StockAlertEpisode.recovered_at >= datetime.utcnow() - timedelta(hours=policy.cooldown_hours),
            ).first()
            if recent_recovery:
                continue
            open_episode = StockAlertEpisode(plant_id=plant_id, policy_id=policy.id, item_id=policy.item_id,
                severity=severity, stock_qty_kg=stock,
                threshold_qty_kg=policy.safety_stock_kg if severity == "CRITICAL" else policy.reorder_point_kg)
            db.add(open_episode); changed.append(open_episode)
        elif severity and open_episode:
            open_episode.severity = severity; open_episode.stock_qty_kg = stock
            open_episode.threshold_qty_kg = policy.safety_stock_kg if severity == "CRITICAL" else policy.reorder_point_kg
        elif open_episode and Decimal(str(stock)) > Decimal(policy.reorder_point_kg) + Decimal(policy.recovery_margin_kg):
            open_episode.status = "RECOVERED"; open_episode.stock_qty_kg = stock; open_episode.recovered_at = datetime.utcnow()
            changed.append(open_episode)
    db.commit()
    return {"evaluated_policies": len(policies), "changed": [_alert_payload(row, db) for row in changed]}


@router.get("/stock-alerts")
def list_stock_alerts(status: Optional[str] = Query(default=None), db: Session = Depends(get_db),
                      plant_id: str = Depends(get_current_plant), current_user: dict = Depends(get_current_user)):
    query = db.query(StockAlertEpisode).filter(StockAlertEpisode.plant_id == plant_id)
    if status: query = query.filter(StockAlertEpisode.status == status.strip().upper())
    rows = query.order_by(StockAlertEpisode.breached_at.desc()).all()
    return {"items": [_alert_payload(row, db) for row in rows]}


class AlertAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: str = Field(pattern="^(ACKNOWLEDGE|SNOOZE|ASSIGN)$")
    assignee: Optional[str] = Field(default=None, max_length=200)
    snoozed_until: Optional[datetime] = None


@router.post("/stock-alerts/{alert_id}/action")
def act_on_alert(alert_id: uuid.UUID, payload: AlertAction, db: Session = Depends(get_db),
                 plant_id: str = Depends(get_current_plant), current_user: dict = Depends(require_role(["Planner", "Store", "PlantManager"]))):
    row = db.query(StockAlertEpisode).filter(StockAlertEpisode.id == alert_id, StockAlertEpisode.plant_id == plant_id).first()
    if not row or row.status == "RECOVERED":
        raise HTTPException(status_code=409, detail="Open stock alert not found")
    if payload.action == "ACKNOWLEDGE":
        row.status = "ACKNOWLEDGED"; row.acknowledged_by = _actor(current_user); row.acknowledged_at = datetime.utcnow()
    elif payload.action == "SNOOZE":
        if not payload.snoozed_until or payload.snoozed_until <= datetime.utcnow():
            raise HTTPException(status_code=422, detail="Snooze must end in the future")
        row.status = "SNOOZED"; row.snoozed_until = payload.snoozed_until
    elif payload.action == "ASSIGN":
        if not payload.assignee: raise HTTPException(status_code=422, detail="Assignee is required")
        row.assignee = payload.assignee.strip()
    db.commit(); db.refresh(row)
    return _alert_payload(row, db)


class CostComponentInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    component_type: str = Field(min_length=2, max_length=30)
    label: str = Field(min_length=2, max_length=120)
    calculation_mode: str = Field(pattern="^(PER_KG|PERCENT_BASE|FIXED_PER_LOT)$")
    entered_value: float = Field(ge=0)
    reference_qty_kg: Optional[float] = Field(default=None, gt=0)


class CostDraftCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    request_id: uuid.UUID
    item_id: uuid.UUID
    currency: str = Field(default="INR", pattern="^[A-Z]{3}$")
    base_cost: float = Field(ge=0)
    effective_from: date
    # An RM_COST_CHANGE code from Masters › Reason codes (owner decision 4, 1 Nov 2026); `change_reason` is the
    # old free text, never enough on its own.
    change_reason: Optional[str] = Field(default=None, max_length=1000)
    change_reason_code: Optional[str] = Field(default=None, max_length=80)
    change_reason_note: Optional[str] = Field(default=None, max_length=1000)
    source: Optional[str] = Field(default=None, max_length=80)
    expected_sheet_version: Optional[int] = Field(default=None, gt=0)
    components: list[CostComponentInput] = Field(default_factory=list)


def _cost_version_payload(version: RmCostVersion) -> dict[str, Any]:
    return {"id": str(version.id), "sheet_id": str(version.sheet_id), "version_no": version.version_no,
        "status": version.status, "base_cost": float(version.base_cost), "landed_cost": float(version.landed_cost),
        "effective_from": version.effective_from.isoformat(), "effective_to": version.effective_to.isoformat() if version.effective_to else None,
        "change_reason": version.change_reason, "activation_reason": version.activation_reason,
        "change_reason_code": getattr(version, "change_reason_code", None), "change_reason_label": getattr(version, "change_reason_label", None),
        "source": version.source, "content_hash": version.content_hash,
        "created_by": version.created_by, "activated_by": version.activated_by,
        "activated_at": version.activated_at.isoformat() if version.activated_at else None,
        "created_at": version.created_at.isoformat(), "components": [{"id": str(component.id),
            "component_type": component.component_type, "label": component.label,
            "calculation_mode": component.calculation_mode, "entered_value": float(component.entered_value),
            "normalized_per_kg": float(component.normalized_per_kg), "metadata": component.metadata_json or {}}
            for component in version.components or []]}


@router.get("/rm-costing")
def list_rm_costing(db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant), current_user: dict = Depends(get_current_user)):
    items = db.query(ItemMaster).filter(ItemMaster.plant_id == plant_id, ItemMaster.type != "FINISHED_GOOD", ItemMaster.active == "true").order_by(ItemMaster.item_code).all()
    rows = []
    for item in items:
        sheet = db.query(RmCostSheet).filter(RmCostSheet.plant_id == plant_id, RmCostSheet.item_id == item.id).first()
        current = _effective_rm_cost(db, sheet, date.today())
        latest = db.query(RmCostVersion).filter(RmCostVersion.sheet_id == sheet.id).order_by(RmCostVersion.version_no.desc()).first() if sheet else None
        rows.append({"item_id": str(item.id), "item_code": item.item_code, "item_name": item.name, "uom": _enum(item.uom),
            "sheet_id": str(sheet.id) if sheet else None, "sheet_version": sheet.version if sheet else None,
            "currency": sheet.currency if sheet else "INR", "base_cost": float(current.base_cost) if current else None,
            "landed_cost": float(current.landed_cost) if current else None, "active_version": current.version_no if current else None,
            "latest_version": latest.version_no if latest else None, "latest_status": latest.status if latest else "MISSING",
            "effective_from": current.effective_from.isoformat() if current else None})
    return {"items": rows}


@router.get("/rm-costing/{item_id}/history")
def cost_history(item_id: uuid.UUID, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant), current_user: dict = Depends(get_current_user)):
    sheet = db.query(RmCostSheet).filter(RmCostSheet.plant_id == plant_id, RmCostSheet.item_id == item_id).first()
    if not sheet: return {"item_id": str(item_id), "items": []}
    rows = db.query(RmCostVersion).filter(RmCostVersion.sheet_id == sheet.id).order_by(RmCostVersion.version_no.desc()).all()
    return {"item_id": str(item_id), "sheet_id": str(sheet.id), "sheet_version": sheet.version,
            "items": [_cost_version_payload(row) for row in rows]}


@router.post("/rm-costing/drafts")
def create_cost_draft(payload: CostDraftCreate, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                      current_user: dict = Depends(require_cost_administrator)):
    item = db.query(ItemMaster).filter(ItemMaster.id == payload.item_id, ItemMaster.plant_id == plant_id).first()
    if not item or _enum(item.type) == "FINISHED_GOOD":
        raise HTTPException(status_code=404, detail="Raw material not found")
    if str(getattr(item, "active", "true")).lower() != "true":
        raise HTTPException(status_code=409, detail=f"{getattr(item, 'name', 'Material')} is disabled in masters")
    code, note = reason_input(payload, code_key="change_reason_code", note_keys=("change_reason_note",))
    why = resolve_reason(category="RM_COST_CHANGE", code=code, note=note, plant_id=plant_id, token=token_of(current_user),
                         what="this cost change")
    request_fingerprint = canonical_hash(payload.model_dump(mode="json", exclude={"request_id", "expected_sheet_version"}))
    sheet = db.query(RmCostSheet).filter(RmCostSheet.plant_id == plant_id, RmCostSheet.item_id == item.id,
        RmCostSheet.currency == payload.currency).with_for_update().first()
    if not sheet:
        if payload.expected_sheet_version is not None:
            raise HTTPException(status_code=409, detail="Cost sheet did not exist; reload before saving")
        sheet = RmCostSheet(plant_id=plant_id, item_id=item.id, currency=payload.currency, base_uom="KG" if _enum(item.type) == "RAW_PAPER" else _enum(item.uom))
        db.add(sheet); db.flush()
    else:
        replay = db.query(RmCostVersion).filter(RmCostVersion.sheet_id == sheet.id, RmCostVersion.request_id == payload.request_id).first()
        if replay:
            if replay.request_fingerprint != request_fingerprint:
                raise HTTPException(status_code=409, detail="This cost request key already exists with different details")
            return _cost_version_payload(replay)
        if payload.expected_sheet_version != sheet.version:
            raise HTTPException(status_code=409, detail="Cost sheet changed; reload before saving")
    try:
        landed, components = calculate_landed_cost(payload.base_cost, [row.model_dump() for row in payload.components])
    except ProcurementRuleError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    latest_no = db.query(func.coalesce(func.max(RmCostVersion.version_no), 0)).filter(RmCostVersion.sheet_id == sheet.id).scalar() or 0
    snapshot = {"item_id": str(item.id), "base_cost": payload.base_cost, "landed_cost": str(landed),
        "effective_from": payload.effective_from.isoformat(), "components": components, "reason": why.text}
    version = RmCostVersion(sheet_id=sheet.id, version_no=int(latest_no) + 1, request_id=payload.request_id,
        request_fingerprint=request_fingerprint,
        status="DRAFT", base_cost=payload.base_cost, landed_cost=landed, effective_from=payload.effective_from,
        change_reason=why.text, change_reason_code=why.code, change_reason_label=why.label, change_reason_note=why.note,
        source=payload.source, content_hash=canonical_hash(snapshot), created_by=_actor(current_user))
    db.add(version); db.flush()
    for index, component in enumerate(components):
        original = payload.components[index]
        db.add(RmCostComponent(version_id=version.id, component_type=component["component_type"], label=component["label"],
            calculation_mode=component["calculation_mode"], entered_value=component["entered_value"],
            normalized_per_kg=component["normalized_per_kg"], sort_order=index,
            metadata_json={"reference_qty_kg": original.reference_qty_kg}))
    sheet.version += 1
    db.commit(); db.refresh(version)
    return _cost_version_payload(version)


@router.post("/rm-costing/versions/{version_id}/activate")
def activate_cost_version(version_id: uuid.UUID, payload: VersionAction, db: Session = Depends(get_db),
                          plant_id: str = Depends(get_current_plant), current_user: dict = Depends(require_cost_administrator)):
    version = db.query(RmCostVersion).join(RmCostSheet).filter(RmCostVersion.id == version_id, RmCostSheet.plant_id == plant_id).with_for_update().first()
    if not version:
        raise HTTPException(status_code=404, detail="RM cost version not found")
    sheet = db.query(RmCostSheet).filter(RmCostSheet.id == version.sheet_id).with_for_update().first()
    if sheet.version != payload.expected_version or version.status not in {"DRAFT", "SCHEDULED"}:
        raise HTTPException(status_code=409, detail="Cost version changed; reload before activation")
    version.activation_reason = payload.reason.strip()
    if version.effective_from > date.today():
        version.status = "SCHEDULED"
    else:
        prior_effective = db.query(RmCostVersion).filter(
            RmCostVersion.sheet_id == sheet.id,
            RmCostVersion.id != version.id,
            RmCostVersion.status.in_(["ACTIVE", "SCHEDULED"]),
            RmCostVersion.effective_from <= version.effective_from,
        ).all()
        for previous in prior_effective:
            previous.status = "SUPERSEDED"; previous.effective_to = version.effective_from
        version.status = "ACTIVE"; sheet.current_version_id = version.id

    version.activated_by = _actor(current_user); version.activated_at = datetime.utcnow(); sheet.version += 1
    db.commit(); db.refresh(version)
    return _cost_version_payload(version)


class CostRestore(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: uuid.UUID
    expected_sheet_version: int = Field(gt=0)
    effective_from: date
    reason: str = Field(min_length=3, max_length=1000)


@router.post("/rm-costing/versions/{version_id}/restore-as-draft")
def restore_cost_as_draft(version_id: uuid.UUID, payload: CostRestore, db: Session = Depends(get_db),
                          plant_id: str = Depends(get_current_plant), current_user: dict = Depends(require_cost_administrator)):
    source = db.query(RmCostVersion).join(RmCostSheet).filter(RmCostVersion.id == version_id, RmCostSheet.plant_id == plant_id).first()
    if not source: raise HTTPException(status_code=404, detail="RM cost version not found")
    request_fingerprint = canonical_hash({"source_version_id": str(source.id), **payload.model_dump(mode="json", exclude={"request_id", "expected_sheet_version"})})
    sheet = db.query(RmCostSheet).filter(RmCostSheet.id == source.sheet_id).with_for_update().first()
    replay = db.query(RmCostVersion).filter(RmCostVersion.sheet_id == sheet.id, RmCostVersion.request_id == payload.request_id).first()
    if replay:
        if replay.request_fingerprint != request_fingerprint:
            raise HTTPException(status_code=409, detail="This restore request key already exists with different details")
        return _cost_version_payload(replay)
    if sheet.version != payload.expected_sheet_version:
        raise HTTPException(status_code=409, detail="Cost sheet changed; reload before restoring")
    latest = db.query(func.max(RmCostVersion.version_no)).filter(RmCostVersion.sheet_id == sheet.id).scalar() or 0
    restored = RmCostVersion(sheet_id=sheet.id, version_no=int(latest) + 1, request_id=payload.request_id,
        request_fingerprint=request_fingerprint,
        status="DRAFT", base_cost=source.base_cost, landed_cost=source.landed_cost, effective_from=payload.effective_from,
        change_reason=payload.reason, source=f"RESTORE_FROM_V{source.version_no}",
        content_hash=canonical_hash({"source_version_id": str(source.id), "effective_from": payload.effective_from, "reason": payload.reason}),
        created_by=_actor(current_user))
    db.add(restored); db.flush()
    for component in source.components or []:
        db.add(RmCostComponent(version_id=restored.id, component_type=component.component_type, label=component.label,
            calculation_mode=component.calculation_mode, entered_value=component.entered_value,
            normalized_per_kg=component.normalized_per_kg, sort_order=component.sort_order,
            metadata_json=dict(component.metadata_json or {})))
    sheet.version += 1; db.commit(); db.refresh(restored)
    return _cost_version_payload(restored)


class LabelJobCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: uuid.UUID
    lot_ids: list[uuid.UUID] = Field(min_length=1)
    copies: int = Field(default=1, gt=0, le=20)
    profile: str = Field(default="PAPER_LOT_4X2", pattern="^(PAPER_LOT_4X2|PAPER_LOT_A4)$")
    # A reprint picks a LABEL_REPRINT code from Masters › Reason codes (owner decision 4, 1 Nov 2026);
    # `reprint_reason` is the old free text, never enough on its own.
    reprint_reason: Optional[str] = Field(default=None, max_length=1000)
    reprint_reason_code: Optional[str] = Field(default=None, max_length=80)
    reprint_reason_note: Optional[str] = Field(default=None, max_length=1000)


def _saved_lot_labels(db, plant_id, lot_ids):
    labels = {str(row.reel_id): row.content_snapshot for row in db.query(LotLabelRecord).filter(
        LotLabelRecord.plant_id == plant_id, LotLabelRecord.reel_id.in_(lot_ids)).all()}
    for batch in db.query(StockBatch).filter(StockBatch.plant_id == plant_id, StockBatch.id.in_(lot_ids)).all():
        if (batch.inward_metadata or {}).get("saved_label"):
            labels[str(batch.id)] = batch.inward_metadata["saved_label"]
    return labels


def _coil_counts(db, plant_id, lot_ids) -> dict[str, int]:
    """Coils per parchment lot, read live from the batch (labels saved before 4 Dec 2026 do not carry it)."""
    ids = []
    for value in lot_ids:
        try:
            ids.append(uuid.UUID(str(value)))
        except ValueError:
            continue
    out: dict[str, int] = {}
    if not ids:
        return out
    for batch in db.query(StockBatch).filter(StockBatch.plant_id == plant_id, StockBatch.id.in_(ids)).all():
        try:
            count = int((batch.inward_metadata or {}).get("coil_count") or 0)
        except (TypeError, ValueError):
            count = 0
        if count > 1:
            out[str(batch.id)] = min(count, 500)
    return out


def _one_label_per_coil(db, plant_id, lot_ids, labels):
    """A parchment lot of N coils prints N labels, "COIL 1 OF N" ... (client 4 Dec 2026); same QR on each."""
    counts = _coil_counts(db, plant_id, lot_ids)
    out = []
    for lot_id, label in zip(lot_ids, labels):
        total = counts.get(str(lot_id))
        if not total:
            out.append(label)
            continue
        out.extend({**label, "coil_index": index, "coil_total": total} for index in range(1, total + 1))
    return out


@router.post("/label-jobs")
def create_label_job(payload: LabelJobCreate, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                     current_user: dict = Depends(require_role(["Store", "PlantManager", "GRN"]))):
    request_fingerprint = canonical_hash(payload.model_dump(mode="json", exclude={"request_id"}))
    replay = db.query(LabelPrintJob).filter(LabelPrintJob.plant_id == plant_id, LabelPrintJob.request_id == payload.request_id).first()
    if replay:
        if replay.request_fingerprint != request_fingerprint:
            raise HTTPException(status_code=409, detail="This label request key already exists with different details")
        return {"id": str(replay.id), "lot_ids": replay.lot_ids, "copies": replay.copies,
                "profile": replay.profile, "status": replay.status, "idempotent": True}
    records = _saved_lot_labels(db, plant_id, payload.lot_ids)
    if len(records) != len(set(payload.lot_ids)):
        raise HTTPException(status_code=404, detail="One or more saved lot labels were not found")
    prior = db.query(LabelPrintJob).filter(LabelPrintJob.plant_id == plant_id).all()
    previously_printed = any(set(row.lot_ids or []) & {str(value) for value in payload.lot_ids} for row in prior)
    code, note = reason_input(payload, code_key="reprint_reason_code", note_keys=("reprint_reason_note",))
    reprint = resolve_reason(category="LABEL_REPRINT", code=code, note=note, plant_id=plant_id, token=token_of(current_user),
                             required=previously_printed, what="printing these labels again")
    job = LabelPrintJob(plant_id=plant_id, request_id=payload.request_id, request_fingerprint=request_fingerprint, profile=payload.profile,
        lot_ids=[str(value) for value in payload.lot_ids], copies=payload.copies, status="GENERATED",
        reprint_reason=reprint.text if reprint else None, reprint_reason_code=reprint.code if reprint else None,
        reprint_reason_label=reprint.label if reprint else None, reprint_reason_note=reprint.note if reprint else None,
        created_by=_actor(current_user))
    db.add(job); db.commit(); db.refresh(job)
    coils = _coil_counts(db, plant_id, job.lot_ids)
    return {"id": str(job.id), "lot_ids": job.lot_ids, "copies": job.copies, "profile": job.profile,
        "status": job.status, "labels": list(records.values()), "idempotent": False,
        "label_count": sum(coils.get(str(lot_id), 1) for lot_id in job.lot_ids) * job.copies}


@router.get("/label-jobs/{job_id}/pdf")
def label_job_pdf(job_id: uuid.UUID, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant), current_user: dict = Depends(get_current_user)):
    from ..services.procurement_documents import build_lot_label_pdf
    job = db.query(LabelPrintJob).filter_by(id=job_id, plant_id=plant_id).first()
    if not job:
        raise HTTPException(404, "Label job not found in this plant")
    records = _saved_lot_labels(db, plant_id, [uuid.UUID(value) for value in job.lot_ids])
    labels = []
    for lot_id in job.lot_ids:
        record = records.get(lot_id)
        if not record:
            raise HTTPException(409, "A saved label is unavailable; printing stopped")
        label = dict(record)
        # Old snapshots predate width/form fields; preserve their QR and original weight.
        reel = db.get(PaperReel, uuid.UUID(lot_id))
        if reel:
            for key, value in {"width_mm": reel.width_mm, "physical_form": reel.physical_form, "source_reel_no": reel.source_reel_no}.items():
                if not label.get(key): label[key] = value
            # Every reel / coil label printed from now on (new or reprint) carries the readable lines
            # worked out at print time: QC averages, else the spec marked "(spec)" (client 2026-10-30).
            label = with_reel_facts(db, label, reel)
        labels.append(label)
    # The plant's label heading (plant master, owner decision 6); best effort like the PO print's buyer block.
    from .purchase import _plant_master
    plant = _plant_master(current_user.get("token", ""), plant_id) if any(label.get("facts") for label in labels) else {}
    heading = str(plant.get("label_heading") or plant.get("legal_name") or plant.get("name") or "").strip()
    pdf = build_lot_label_pdf(_one_label_per_coil(db, plant_id, job.lot_ids, labels), job.copies, job.profile, heading=heading)
    return StreamingResponse(BytesIO(pdf), media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="lot-labels-{job.id}.pdf"'})


@router.get("/lots/{lot_id}")
def get_lot(lot_id: uuid.UUID, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant), current_user: dict = Depends(get_current_user)):
    reel = db.query(PaperReel).filter(PaperReel.id == lot_id, PaperReel.plant_id == _plant_uuid(plant_id)).first()
    if not reel: raise HTTPException(status_code=404, detail="Paper lot not found")
    label = db.query(LotLabelRecord).filter(LotLabelRecord.reel_id == reel.id).first()
    receipt_line = db.query(PurchaseReceiptLine).filter(PurchaseReceiptLine.id == reel.purchase_receipt_line_id).first() if reel.purchase_receipt_line_id else None
    receipt = db.query(PurchaseReceipt).filter(PurchaseReceipt.id == receipt_line.receipt_id).first() if receipt_line else None
    return {"id": str(reel.id), "at_no": reel.reel_code, "source_reel_no": reel.source_reel_no,
        "physical_form": reel.physical_form, "original_received_kg": float(reel.inward_weight_kg),
        "current_kg": float(reel.current_weight_kg), "width_mm": reel.width_mm, "stock_status": reel.stock_status,
        "commercial_status": reel.commercial_status, "po_no": receipt.order.po_no if receipt and receipt.order else None,
        "receipt_id": str(receipt.id) if receipt else None, "grn_no": receipt.grn_no if receipt else None,
        "label": label.content_snapshot if label else None, "genealogy": reel.genealogy_metadata or {}}


def _csv_response(filename: str, rows: list[dict[str, Any]]) -> StreamingResponse:
    output = io.StringIO()
    columns = list(rows[0].keys()) if rows else ["message"]
    writer = csv.DictWriter(output, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    if rows:
        writer.writerows([{key: _export_cell(value) for key, value in row.items()} for row in rows])
    else:
        writer.writerow({"message": "No rows match the selected filter"})
    content = output.getvalue().encode("utf-8-sig")
    return StreamingResponse(iter([content]), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "X-Row-Count": str(len(rows))})


def _export_cell(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, (dict, list, tuple, set)):
        return json.dumps(value, sort_keys=True, default=str)
    if isinstance(value, (uuid.UUID, Decimal)):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def _xlsx_cell(value: Any) -> Any:
    """Preserve useful Excel types while preventing imported text formulas."""
    if value is None:
        return ""
    if isinstance(value, (dict, list, tuple, set)):
        value = json.dumps(value, sort_keys=True, default=str)
    if isinstance(value, uuid.UUID):
        value = str(value)
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def _xlsx_response(filename: str, rows: list[dict[str, Any]]) -> StreamingResponse:
    workbook = Workbook(write_only=False)
    sheet = workbook.active
    sheet.title = "Register"
    columns = list(rows[0].keys()) if rows else ["message"]
    sheet.append(columns)
    header_fill = PatternFill("solid", fgColor="0F172A")
    for cell in sheet[1]:
        cell.font = Font(color="FFFFFF", bold=True)
        cell.fill = header_fill
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    if rows:
        for row in rows:
            sheet.append([_xlsx_cell(row.get(column)) for column in columns])
    else:
        sheet.append(["No rows match the selected filter"])
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    for index, column in enumerate(columns, start=1):
        samples = [str(column), *[str(_export_cell(row.get(column))) for row in rows[:200]]]
        sheet.column_dimensions[sheet.cell(1, index).column_letter].width = min(max(max(map(len, samples)) + 2, 11), 42)
    output = io.BytesIO()
    workbook.save(output)
    output.seek(0)
    return StreamingResponse(output, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "X-Row-Count": str(len(rows))})


def _register_rows(register_name: str, db: Session, plant_id: str, current_user: dict) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if register_name == "po-lines":
        for order in db.query(PurchaseOrder).filter(PurchaseOrder.plant_id == plant_id).order_by(PurchaseOrder.created_at.desc()).all():
            for line in order.lines or []:
                rows.append({"plant_id": plant_id, "po_no": order.po_no, "category": order.category,
                    "revision": order.current_revision_no, "expected_date": order.expected_date, "po_date": (order.metadata_json or {}).get("po_date"),
                    "supplier": order.supplier_name_snapshot, "supplier_gstin": (order.metadata_json or {}).get("supplier_gst_no"),
                    "item_code": line.item.item_code if line.item else None,
                    "item_name": line.item.name if line.item else None, "ordered_qty": line.qty_ordered,
                    "received_qty": line.qty_received, "open_qty": float(line.qty_ordered)-float(line.qty_received)-float(line.qty_short_closed or 0),
                    # Review N-D: kg moved into another dated PO (pull next) are no order value and no short close.
                    "moved_qty": float(moved_out_kg(line)),
                    "uom": line.uom, "expected_unit_count": line.expected_unit_count, "count_basis": line.count_basis,
                    "received_unit_count": line.received_unit_count,
                    "rate": line.unit_cost, "amount": (float(line.qty_ordered) - float(moved_out_kg(line)))*float(line.unit_cost or 0),
                    "status": po_status_words(order) or order.status,
                    "line_status": line.line_status, "specification": line.metadata_json, "document_terms": order.metadata_json, "created_by": order.created_by, "approved_by": order.approved_by})
    elif register_name == "receipts":
        for receipt in db.query(PurchaseReceipt).filter(PurchaseReceipt.plant_id == plant_id).order_by(PurchaseReceipt.created_at.desc()).all():
            payload = _receipt_payload(receipt, db)
            for line in payload["lines"]:
                rows.append({**{key: payload[key] for key in ("grn_no", "received_date", "receipt_kind", "po_no", "supplier_name", "supplier_gst_no", "supplier_challan_no", "invoice_no", "invoice_date", "commercial_status", "manual_reason")}, **line})
    elif register_name == "inward-lots":
        reels = db.query(PaperReel).filter(PaperReel.plant_id == _plant_uuid(plant_id)).order_by(PaperReel.created_at.desc()).all()
        for reel in reels:
            metadata = reel.inward_metadata or {}
            rows.append({"plant_id": plant_id, "inward_date": reel.inward_date, "at_no": reel.reel_code,
                "source_reel_no": reel.source_reel_no, "physical_form": reel.physical_form,
                "paper_id": reel.paper_id, "supplier": reel.supplier_name_snapshot, "po_no": metadata.get("po_no"),
                "po_revision": metadata.get("po_revision"), "grn_no": metadata.get("grn_no"),
                "challan_no": metadata.get("challan_no"), "invoice_no": metadata.get("invoice_no"), "width_mm": reel.width_mm,
                "original_kg": reel.inward_weight_kg, "current_kg": reel.current_weight_kg,
                "po_rate": metadata.get("po_rate"), "invoice_rate": metadata.get("invoice_rate"),
                "stock_status": reel.stock_status, "commercial_status": reel.commercial_status})
    elif register_name == "discrepancies":
        rows = [_discrepancy_payload(row, db) for row in db.query(PurchaseDiscrepancy).filter(PurchaseDiscrepancy.plant_id == plant_id).all()]
    elif register_name == "debit-notes":
        rows = [{key: value for key, value in _debit_payload(row).items() if key != "lines"}
                for row in db.query(PurchaseDebitNote).filter(PurchaseDebitNote.plant_id == plant_id).all()]
    elif register_name == "stock-policies":
        rows = [_policy_payload(row) for row in db.query(StockAlertPolicy).filter(StockAlertPolicy.plant_id == plant_id).all()]
    elif register_name == "rm-costing":
        costing = list_rm_costing(db=db, plant_id=plant_id, current_user=current_user)["items"]
        rows = costing
    elif register_name == "schedule":
        for plan in db.query(ProcurementPlan).filter(ProcurementPlan.plant_id == plant_id).all():
            for entry in plan.entries or []:
                rows.append({"plan": plan.name, "month": plan.month, "status": plan.status, "date": entry.entry_date,
                    "item_code": entry.item.item_code if entry.item else None, "item_name": entry.item.name if entry.item else None,
                    "supplier": entry.supplier_name_snapshot, "form": entry.material_form, "qty_kg": entry.qty_kg,
                    "expected_unit_count": entry.expected_unit_count, "converted_qty_kg": entry.converted_qty_kg})
    else:
        raise HTTPException(status_code=404, detail="Unknown procurement register")
    return rows


@router.get("/registers/{register_name}")
def view_register(register_name: str, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                  current_user: dict = Depends(get_current_user)):
    rows = _register_rows(register_name, db, plant_id, current_user)
    return {"register": register_name, "row_count": len(rows),
            "columns": list(rows[0].keys()) if rows else [], "items": rows}


@router.get("/registers/{register_name}/export.csv")
def export_register_csv(register_name: str, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                        current_user: dict = Depends(get_current_user)):
    rows = _register_rows(register_name, db, plant_id, current_user)
    return _csv_response(f"{register_name}-{plant_id}-{date.today().isoformat()}.csv", rows)


@router.get("/registers/{register_name}/export.xlsx")
def export_register_xlsx(register_name: str, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                         current_user: dict = Depends(get_current_user)):
    rows = _register_rows(register_name, db, plant_id, current_user)
    return _xlsx_response(f"{register_name}-{plant_id}-{date.today().isoformat()}.xlsx", rows)


@router.get("/registers/{register_name}/pdf")
def register_pdf(register_name: str, paper: str = Query(default="A3", pattern="^(A3|A4)$"), db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant), current_user: dict = Depends(get_current_user)):
    from ..services.procurement_documents import build_register_pdf
    rows = _register_rows(register_name, db, plant_id, current_user)
    return StreamingResponse(BytesIO(build_register_pdf(register_name.replace("-", " ").title(), rows, paper)), media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{register_name}-{paper}.pdf"', "X-Row-Count": str(len(rows))})
