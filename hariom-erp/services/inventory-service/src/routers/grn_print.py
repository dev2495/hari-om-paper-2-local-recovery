"""Print each GRN with its reels (30 Nov 2026, plan section 4).

    GET /inventory/procurement/receipts/{receipt_id}/pdf?mode=GRN|GRN_LABELS[&reprint_reason_code=&reprint_reason_note=]
    GET /inventory/procurement/grn-print/pdf?ids=<id>,<id>…&mode=GRN|GRN_LABELS   ("Print selected": one GRN per page)
    GET /inventory/procurement/receipts/{receipt_id}/prints                         the GRN's print history

GRN with reels (A4) is open to anyone who can read the GRN register; no reason is asked and each print is logged
(``grn_print_log``: who and when). GRN + reel labels also prints every reel's label after the GRN, so it follows the
label rule: the label roles only, and a LABEL_REPRINT reason when a reel was printed before; the labels get their
own ``label_print_jobs`` row like a reprint from the register. "Reel labels only" stays the existing label job.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime
from io import BytesIO
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import (
    InventoryLocation,
    LabelPrintJob,
    LotLabelRecord,
    PaperReel,
    PurchaseReceipt,
    PurchaseReceiptLine,
    ReceiptInvoiceAllocation,
    ReceiptStockAllocation,
    StockBatch,
    SupplierInvoice,
)
from ..models_gate import GateEntry
from ..models_grn_print import GrnPrintLog
from ..models_open_po import PurchaseOpenOrder
from ..reasons import resolve_reason, token_of
from ..services.grn_print import grn_document, render_grn_pdf, stamp_text
from ..services.labels import _number_text, _positive, grade_gsm, with_reel_facts
from ..services.procurement import canonical_hash
from ..utils.auth import get_current_plant, get_current_user
from ..utils.people import actor_name, people_names, person_name

router = APIRouter(prefix="/inventory/procurement", tags=["grn-print"])

# The label desks (same as POST /label-jobs); Owner and Admin pass as super roles.
LABEL_ROLES = {"Store", "PlantManager", "GRN", "Owner", "Admin"}
MAX_SELECTED = 50


def _actor(user: dict) -> str:
    return str(user.get("actor_identity") or user.get("actual_sub") or user.get("sub") or "system")


def _location_names(db: Session, ids: set) -> dict[str, str]:
    if not ids:
        return {}
    rows = db.query(InventoryLocation).filter(InventoryLocation.id.in_(list(ids))).all()
    return {str(row.id): (str(getattr(row, "name", "") or "").strip() or row.code) for row in rows}


def _receipt(db: Session, receipt_id: uuid.UUID, plant_id: str) -> PurchaseReceipt:
    receipt = db.query(PurchaseReceipt).filter(PurchaseReceipt.id == receipt_id, PurchaseReceipt.plant_id == plant_id).first()
    if not receipt:
        raise HTTPException(status_code=404, detail="GRN not found in this plant")
    return receipt


def _vendor_gstin(receipt: PurchaseReceipt, token: str) -> str:
    """The PO's saved GSTIN (vendor master snapshot); a manual GRN reads the vendor master (best effort)."""
    if receipt.order is not None:
        saved = str((receipt.order.metadata_json or {}).get("supplier_gst_no") or "").strip()
        if saved:
            return saved
    supplier_id = receipt.supplier_id or (receipt.order.supplier_id if receipt.order else None)
    if not supplier_id or not token:
        return ""
    try:
        from ..services.vendor_master import fetch_vendors

        vendor = next((row for row in fetch_vendors(token, str(receipt.plant_id)) if str(row.get("id")) == str(supplier_id)), None) or {}
        return str(vendor.get("gst_no") or "").strip()
    except Exception:  # the GSTIN is a nicety on the print, never a failure
        return ""


def receipt_facts(db: Session, receipt: PurchaseReceipt, *, names: dict[str, str], token: str) -> tuple[dict[str, Any], list[PaperReel]]:
    """Plain facts of one GRN for ``grn_document`` and the reels on it (for their labels)."""
    invoice = db.get(SupplierInvoice, receipt.supplier_invoice_id) if receipt.supplier_invoice_id else None
    invoice_real = invoice is not None and str(invoice.status or "").upper() != "PENDING" and not receipt.invoice_pending
    gate = db.query(GateEntry).filter(GateEntry.receipt_id == receipt.id).order_by(GateEntry.created_at.asc()).first()
    open_po_no = None
    if receipt.order is not None and receipt.order.open_order_id:
        open_order = db.get(PurchaseOpenOrder, receipt.order.open_order_id)
        open_po_no = open_order.open_po_no if open_order else None

    lines = list(receipt.lines or [])
    line_ids = [line.id for line in lines]
    allocations = db.query(ReceiptStockAllocation).filter(ReceiptStockAllocation.receipt_line_id.in_(line_ids)).all() if line_ids else []
    invoice_qty: dict[Any, float] = {}
    if invoice_real and line_ids:
        for line_id, total in db.query(ReceiptInvoiceAllocation.receipt_line_id, func.sum(ReceiptInvoiceAllocation.allocated_qty)).filter(
                ReceiptInvoiceAllocation.receipt_line_id.in_(line_ids)).group_by(ReceiptInvoiceAllocation.receipt_line_id).all():
            invoice_qty[line_id] = float(total or 0)
    reel_ids = [row.reel_id for row in allocations if row.reel_id]
    batch_ids = [row.batch_id for row in allocations if row.batch_id]
    reels = {row.id: row for row in db.query(PaperReel).filter(PaperReel.id.in_(reel_ids)).all()} if reel_ids else {}
    batches = {row.id: row for row in db.query(StockBatch).filter(StockBatch.id.in_(batch_ids)).all()} if batch_ids else {}
    locations = _location_names(db, {row.location_id for row in list(reels.values()) + list(batches.values()) if getattr(row, "location_id", None)})

    by_line: dict[Any, list[ReceiptStockAllocation]] = {}
    for allocation in allocations:
        by_line.setdefault(allocation.receipt_line_id, []).append(allocation)
    printed_reels: list[PaperReel] = []
    out_lines = []
    for line in lines:
        item = line.item
        uom = line.order_line.uom if line.order_line else getattr(getattr(item, "uom", None), "value", getattr(item, "uom", "KG"))
        rate = line.invoice_rate if line.invoice_rate is not None else line.po_rate
        try:
            rate_value = float(rate) if rate is not None and float(rate) > 0 else None
        except (TypeError, ValueError):
            rate_value = None
        line_reels, line_lots = [], []
        for allocation in sorted(by_line.get(line.id, []), key=lambda row: str(row.created_at or "")):
            if allocation.reel_id and allocation.reel_id in reels:
                reel = reels[allocation.reel_id]
                printed_reels.append(reel)
                line_reels.append({
                    "ait": (reel.inward_metadata or {}).get("amigo_no") or reel.reel_code, "roll": reel.source_reel_no,
                    "gsm": grade_gsm(reel, item), "width_mm": reel.width_mm,
                    "weight_kg": reel.inward_weight_kg, "qc": reel.stock_status, "location": locations.get(str(reel.location_id or ""), ""),
                })
            elif allocation.batch_id and allocation.batch_id in batches:
                batch = batches[allocation.batch_id]
                line_lots.append({"lot": batch.batch_no, "qty": float(allocation.allocated_qty or batch.received_qty or 0),
                                  "qc": batch.stock_status, "location": locations.get(str(batch.location_id or ""), "")})
        line_reels.sort(key=lambda row: str(row["ait"]))
        nominal = _positive((getattr(item, "qc_nominals", None) or {}).get("gsm")) if item is not None else None
        is_paper = str(getattr(getattr(item, "type", None), "value", getattr(item, "type", ""))) == "RAW_PAPER"
        out_lines.append({
            "item_code": getattr(item, "item_code", None), "item_name": getattr(item, "name", None), "uom": uom,
            "gsm": _number_text(nominal) if is_paper and nominal is not None else "",
            "ordered": float(line.order_line.qty_ordered) if line.order_line else None,
            "invoice_qty": invoice_qty.get(line.id), "received": float(line.qty_received or 0), "rate": rate_value,
            "reels": line_reels, "lots": line_lots,
        })

    origin = os.getenv("PUBLIC_APP_ORIGIN", "").strip().rstrip("/")
    qr_value = f"{origin}/purchase/receipts/{receipt.id}" if origin else f"HARIOM|GRN|{receipt.plant_id}|{receipt.id}|{receipt.grn_no}"
    created = receipt.created_at
    facts = {
        "grn_no": receipt.grn_no, "received_date": receipt.received_date, "received_time": stamp_text(created)[11:] if created else "",
        "gate_entry_no": gate.entry_no if gate else None, "vehicle_no": gate.vehicle_no if gate else None,
        "vendor_name": receipt.supplier_name_snapshot or (receipt.order.supplier_name_snapshot if receipt.order else None),
        "vendor_gstin": _vendor_gstin(receipt, token),
        "challan_no": receipt.supplier_challan_no, "challan_date": None,
        "invoice_no": invoice.invoice_no if invoice_real else None, "invoice_date": invoice.invoice_date if invoice_real else None,
        "invoice_pending": not invoice_real,
        "po_no": receipt.order.po_no if receipt.order else None, "open_po_no": open_po_no,
        "received_by": person_name(receipt.created_by, names), "commercial_status": receipt.commercial_status,
        "manual_reason": receipt.manual_reason if receipt.receipt_kind == "MANUAL" else None,
        "lines": out_lines, "qr_value": qr_value,
    }
    return facts, printed_reels


def _reel_labels(db: Session, plant_id: str, reels: list[PaperReel]) -> list[dict[str, Any]]:
    """Each reel's label as the label job prints it: the saved snapshot (its QR) plus the lines worked out now."""
    if not reels:
        return []
    saved = {row.reel_id: row.content_snapshot for row in db.query(LotLabelRecord).filter(
        LotLabelRecord.plant_id == plant_id, LotLabelRecord.reel_id.in_([reel.id for reel in reels])).all()}
    labels = []
    for reel in reels:
        snapshot = saved.get(reel.id)
        if not snapshot:
            continue
        label = dict(snapshot)
        for key, value in {"width_mm": reel.width_mm, "physical_form": reel.physical_form, "source_reel_no": reel.source_reel_no}.items():
            if not label.get(key):
                label[key] = value
        labels.append(with_reel_facts(db, label, reel))
    return labels


def _letterhead(token: str, plant_id: str, db: Session) -> tuple[dict[str, Any], str]:
    from ..services.open_orders import plant_settings
    from ..services.po_print import letterhead
    from .purchase import _plant_master

    plant = _plant_master(token, plant_id)
    head = letterhead(plant, plant_settings(db, plant_id))
    heading = str(plant.get("label_heading") or plant.get("legal_name") or plant.get("name") or "").strip()
    return head, heading


def _print(db: Session, receipts: list[PurchaseReceipt], *, mode: str, plant_id: str, current_user: dict,
           reprint_reason_code: Optional[str], reprint_reason_note: Optional[str]) -> tuple[bytes, list[GrnPrintLog]]:
    mode = str(mode or "GRN").upper()
    if mode not in ("GRN", "GRN_LABELS"):
        raise HTTPException(status_code=422, detail="Choose GRN with reels or GRN + reel labels")
    roles = set(current_user.get("roles") or [])
    if mode == "GRN_LABELS" and not roles & LABEL_ROLES:
        raise HTTPException(status_code=403, detail="Reel labels are printed by Store, the GRN desk or the plant head")
    token = str(current_user.get("token") or "")
    names = people_names(token)
    actor = _actor(current_user)
    printer = actor_name(current_user) or person_name(actor, names)
    now = datetime.utcnow()
    printed_text = f"Printed {stamp_text(now)} by {printer}"
    documents, label_lists, all_reels = [], [], []
    for receipt in receipts:
        facts, reels = receipt_facts(db, receipt, names=names, token=token)
        facts["printed_text"] = printed_text
        documents.append(grn_document(facts))
        all_reels.extend(reels)
        label_lists.append(_reel_labels(db, plant_id, reels) if mode == "GRN_LABELS" else [])

    label_job_id = None
    if mode == "GRN_LABELS" and all_reels:
        lot_ids = sorted({str(reel.id) for reel in all_reels})
        prior = db.query(LabelPrintJob).filter(LabelPrintJob.plant_id == plant_id).all()
        printed_before = any(set(row.lot_ids or []) & set(lot_ids) for row in prior)
        reprint = resolve_reason(category="LABEL_REPRINT", code=str(reprint_reason_code or "").strip().upper() or None,
                                 note=reprint_reason_note, plant_id=plant_id, token=token_of(current_user),
                                 required=printed_before, what="printing these reel labels again")
        request_id = uuid.uuid4()
        job = LabelPrintJob(plant_id=plant_id, request_id=request_id,
                            request_fingerprint=canonical_hash({"lot_ids": lot_ids, "profile": "PAPER_LOT_A4", "source": "GRN_PRINT", "at": now.isoformat()}),
                            profile="PAPER_LOT_A4", lot_ids=lot_ids, copies=1, status="GENERATED",
                            reprint_reason=reprint.text if reprint else None, reprint_reason_code=reprint.code if reprint else None,
                            reprint_reason_label=reprint.label if reprint else None, reprint_reason_note=reprint.note if reprint else None,
                            created_by=actor)
        db.add(job)
        db.flush()
        label_job_id = job.id

    head, heading = _letterhead(token, plant_id, db)
    pdf = render_grn_pdf(documents, letterhead=head, labels=label_lists if mode == "GRN_LABELS" else None, label_heading=heading,
                         title=f"GRN {documents[0]['grn_no']}" if len(documents) == 1 else f"{len(documents)} GRNs")
    print_ref = uuid.uuid4()
    logs = []
    for receipt in receipts:
        row = GrnPrintLog(plant_id=plant_id, receipt_id=receipt.id, grn_no=receipt.grn_no, mode=mode, print_ref=print_ref,
                          grn_count=len(receipts), label_job_id=label_job_id, printed_by=actor, printed_by_name=printer, printed_at=now)
        db.add(row)
        logs.append(row)
    db.commit()
    return pdf, logs


def _pdf_response(pdf: bytes, filename: str, logs: list[GrnPrintLog]) -> StreamingResponse:
    return StreamingResponse(BytesIO(pdf), media_type="application/pdf", headers={
        "Content-Disposition": f'inline; filename="{filename}"', "X-Print-Ref": str(logs[0].print_ref) if logs else "",
        "X-Grn-Count": str(len(logs)),
    })


@router.get("/receipts/{receipt_id}/pdf")
def grn_pdf(
    receipt_id: uuid.UUID,
    mode: str = Query(default="GRN", pattern="^(GRN|GRN_LABELS)$"),
    reprint_reason_code: Optional[str] = Query(default=None, max_length=80),
    reprint_reason_note: Optional[str] = Query(default=None, max_length=1000),
    db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant), current_user: dict = Depends(get_current_user),
):
    receipt = _receipt(db, receipt_id, plant_id)
    pdf, logs = _print(db, [receipt], mode=mode, plant_id=plant_id, current_user=current_user,
                       reprint_reason_code=reprint_reason_code, reprint_reason_note=reprint_reason_note)
    suffix = "-with-labels" if mode == "GRN_LABELS" else ""
    return _pdf_response(pdf, f"GRN-{str(receipt.grn_no).replace('/', '-')}{suffix}.pdf", logs)


@router.get("/grn-print/pdf")
def selected_grns_pdf(
    ids: str = Query(..., min_length=1, max_length=40 * MAX_SELECTED, description="GRN ids, comma separated"),
    mode: str = Query(default="GRN", pattern="^(GRN|GRN_LABELS)$"),
    reprint_reason_code: Optional[str] = Query(default=None, max_length=80),
    reprint_reason_note: Optional[str] = Query(default=None, max_length=1000),
    db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant), current_user: dict = Depends(get_current_user),
):
    wanted: list[uuid.UUID] = []
    for part in ids.split(","):
        text = part.strip()
        if not text:
            continue
        try:
            value = uuid.UUID(text)
        except ValueError:
            raise HTTPException(status_code=422, detail="A selected GRN id is not valid; refresh the register and tick again")
        if value not in wanted:
            wanted.append(value)
    if not wanted:
        raise HTTPException(status_code=422, detail="Tick at least one GRN to print")
    if len(wanted) > MAX_SELECTED:
        raise HTTPException(status_code=422, detail=f"Print at most {MAX_SELECTED} GRNs at once")
    found = {row.id: row for row in db.query(PurchaseReceipt).filter(PurchaseReceipt.id.in_(wanted), PurchaseReceipt.plant_id == plant_id).all()}
    missing = [value for value in wanted if value not in found]
    if missing:
        raise HTTPException(status_code=404, detail=f"{len(missing)} of the ticked GRNs are not in this plant")
    # The register order (newest first) is the tick order the page sends.
    receipts = [found[value] for value in wanted]
    pdf, logs = _print(db, receipts, mode=mode, plant_id=plant_id, current_user=current_user,
                       reprint_reason_code=reprint_reason_code, reprint_reason_note=reprint_reason_note)
    return _pdf_response(pdf, f"GRNs-{len(receipts)}-{datetime.utcnow():%Y%m%d-%H%M}.pdf", logs)


@router.get("/receipts/{receipt_id}/prints")
def grn_print_history(receipt_id: uuid.UUID, db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                      current_user: dict = Depends(get_current_user)):
    receipt = _receipt(db, receipt_id, plant_id)
    rows = db.query(GrnPrintLog).filter(GrnPrintLog.receipt_id == receipt.id, GrnPrintLog.plant_id == plant_id).order_by(GrnPrintLog.printed_at.desc()).limit(200).all()
    names = people_names(str(current_user.get("token") or ""))
    return {"receipt_id": str(receipt.id), "grn_no": receipt.grn_no, "count": len(rows), "items": [{
        "id": str(row.id), "mode": row.mode, "mode_label": "GRN + reel labels" if row.mode == "GRN_LABELS" else "GRN with reels",
        "printed_by": row.printed_by, "printed_by_name": row.printed_by_name or person_name(row.printed_by, names),
        "printed_at": row.printed_at.isoformat() + "Z" if row.printed_at else None, "grn_count": row.grn_count,
        "with_other_grns": max(0, int(row.grn_count or 1) - 1), "label_job_id": str(row.label_job_id) if row.label_job_id else None,
    } for row in rows]}
