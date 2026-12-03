"""Editable plant-scoped number series configuration for inventory-service (PO, Open PO, GRN, Reels, Barrels, Gate, Counts, Vault)."""
from __future__ import annotations

import re
import uuid
from datetime import date, datetime
from typing import Any, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Boolean, CheckConstraint, Column, DateTime, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Session

from .database import Base, get_db
from .models import DocumentSeries
from .models_weight import PlantSetting
from .services.books import ist_today
from .utils.auth import get_current_plant, require_role

IST = ZoneInfo("Asia/Kolkata")
VALID_RESET_PERIODS = ("MONTHLY", "FINANCIAL_YEAR", "YEARLY", "DAILY", "CONTINUOUS")
VALID_SEPARATORS = ("/", "-", " ", "")

INVENTORY_SERIES_DEFAULTS: dict[str, dict[str, Any]] = {
    "PO_RM_PM": {
        "label": "Purchase Order (RM / PM)",
        "group_name": "Purchase & Inward",
        "description": "Raw material and packing purchase orders (e.g. RP-PM-001).",
        "prefix": "RP-PM",
        "separator": "-",
        "reset_period": "CONTINUOUS",
        "include_year": False,
        "include_month": False,
        "include_day": False,
        "padding": 3,
    },
    "PO_OTHER": {
        "label": "Purchase Order (Other / Spares)",
        "group_name": "Purchase & Inward",
        "description": "Other / consumable / tool purchase orders (e.g. OT-001).",
        "prefix": "OT",
        "separator": "-",
        "reset_period": "CONTINUOUS",
        "include_year": False,
        "include_month": False,
        "include_day": False,
        "padding": 3,
    },
    "OPEN_PO": {
        "label": "Open Purchase Order",
        "group_name": "Purchase & Inward",
        "description": "Blanket rate-contract Open POs (e.g. OPO/01; call-offs append /01, /02).",
        "prefix": "OPO",
        "separator": "/",
        "reset_period": "CONTINUOUS",
        "include_year": False,
        "include_month": False,
        "include_day": False,
        "padding": 2,
    },
    "GRN_PAPER": {
        "label": "GRN — Paper Inward",
        "group_name": "Purchase & Inward",
        "description": "Paper goods inward numbers (e.g. P/26/001). Restarts every 1 April by default.",
        "prefix": "P",
        "separator": "/",
        "reset_period": "FINANCIAL_YEAR",
        "include_year": True,
        "include_month": False,
        "include_day": False,
        "padding": 3,
    },
    "GRN_ADHESIVE": {
        "label": "GRN — Adhesive Inward",
        "group_name": "Purchase & Inward",
        "description": "Adhesive goods inward numbers (e.g. A/26/001). Restarts every 1 April by default.",
        "prefix": "A",
        "separator": "/",
        "reset_period": "FINANCIAL_YEAR",
        "include_year": True,
        "include_month": False,
        "include_day": False,
        "padding": 3,
    },
    "GRN_GENERAL": {
        "label": "GRN — Parchment / Packing / Other",
        "group_name": "Purchase & Inward",
        "description": "General goods inward numbers (e.g. IN/26/001). Restarts every 1 April by default.",
        "prefix": "IN",
        "separator": "/",
        "reset_period": "FINANCIAL_YEAR",
        "include_year": True,
        "include_month": False,
        "include_day": False,
        "padding": 3,
    },
    "REEL_SERIAL": {
        "label": "Paper Reel Serial",
        "group_name": "Labels & Tracking",
        "description": "Paper reel sticker serial (e.g. AIT 00001; slit coils add -1, -2). Restarts 1 April.",
        "prefix": "AIT",
        "separator": " ",
        "reset_period": "FINANCIAL_YEAR",
        "include_year": False,
        "include_month": False,
        "include_day": False,
        "padding": 5,
    },
    "TANK_SERIAL": {
        "label": "Adhesive Barrel / Tank Serial",
        "group_name": "Labels & Tracking",
        "description": "Adhesive barrel / glue tank sticker serial (e.g. AIT 00001). Own running counter.",
        "prefix": "AIT",
        "separator": " ",
        "reset_period": "FINANCIAL_YEAR",
        "include_year": False,
        "include_month": False,
        "include_day": False,
        "padding": 5,
    },
    "PARCHMENT_SERIAL": {
        "label": "Parchment Lot Serial",
        "group_name": "Labels & Tracking",
        "description": "Parchment lot sticker serial (e.g. AIT-P 00001). Own running counter; editable prefix & start number.",
        "prefix": "AIT-P",
        "separator": " ",
        "reset_period": "FINANCIAL_YEAR",
        "include_year": False,
        "include_month": False,
        "include_day": False,
        "padding": 5,
    },
    "PURCHASE_REQUISITION": {
        "label": "Purchase Requisition",
        "group_name": "Purchase & Inward",
        "description": "Internal material / tool purchase requests (e.g. PR-261203-001).",
        "prefix": "PR",
        "separator": "-",
        "reset_period": "DAILY",
        "include_year": True,
        "include_month": True,
        "include_day": True,
        "padding": 3,
    },
    "DEBIT_NOTE": {
        "label": "Debit Note",
        "group_name": "Purchase & Inward",
        "description": "Supplier weight / rate claim debit notes (e.g. DN-261203-001).",
        "prefix": "DN",
        "separator": "-",
        "reset_period": "DAILY",
        "include_year": True,
        "include_month": True,
        "include_day": True,
        "padding": 3,
    },
    "STOCK_COUNT": {
        "label": "Stock Count Session",
        "group_name": "Stores & Gate",
        "description": "Physical store stock count sessions (e.g. CNT-261203-001).",
        "prefix": "CNT",
        "separator": "-",
        "reset_period": "DAILY",
        "include_year": True,
        "include_month": True,
        "include_day": True,
        "padding": 3,
    },
    "STOCK_ADJUSTMENT": {
        "label": "Stock Adjustment Voucher",
        "group_name": "Stores & Gate",
        "description": "Manual stock adjustment vouchers (e.g. ADJ-261203-001).",
        "prefix": "ADJ",
        "separator": "-",
        "reset_period": "DAILY",
        "include_year": True,
        "include_month": True,
        "include_day": True,
        "padding": 3,
    },
    "STOCK_VARIANCE": {
        "label": "Stock Count Variance Voucher",
        "group_name": "Stores & Gate",
        "description": "Vouchers posted when approving a stock count (e.g. VAR-261203-001).",
        "prefix": "VAR",
        "separator": "-",
        "reset_period": "DAILY",
        "include_year": True,
        "include_month": True,
        "include_day": True,
        "padding": 3,
    },
    "GATE_ENTRY": {
        "label": "Gate Entry",
        "group_name": "Stores & Gate",
        "description": "Watchman gate bills / goods-out entries (e.g. GE-2612-001). Restarts monthly by default.",
        "prefix": "GE",
        "separator": "-",
        "reset_period": "MONTHLY",
        "include_year": True,
        "include_month": True,
        "include_day": False,
        "padding": 3,
    },
    "GATE_VISIT": {
        "label": "Gate Visitor Pass",
        "group_name": "Stores & Gate",
        "description": "Visitor entry passes at the plant gate (e.g. V-2612-001). Restarts monthly by default.",
        "prefix": "V",
        "separator": "-",
        "reset_period": "MONTHLY",
        "include_year": True,
        "include_month": True,
        "include_day": False,
        "padding": 3,
    },
    "DOC_VAULT": {
        "label": "Doc Vault Reference",
        "group_name": "Stores & Gate",
        "description": "Archived bills, challans and QC documents (e.g. DV-2612-0001). Restarts monthly by default.",
        "prefix": "DV",
        "separator": "-",
        "reset_period": "MONTHLY",
        "include_year": True,
        "include_month": True,
        "include_day": False,
        "padding": 4,
    },
}


class NumberSeriesConfig(Base):
    __tablename__ = "number_series_configs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(String(50), nullable=False, index=True)
    series_key = Column(String(40), nullable=False)
    label = Column(String(120), nullable=False)
    group_name = Column(String(60), nullable=False, default="Purchase & Inward")
    prefix = Column(String(30), nullable=False, default="")
    separator = Column(String(5), nullable=False, default="/")
    reset_period = Column(String(20), nullable=False, default="FINANCIAL_YEAR")
    include_year = Column(Boolean, nullable=False, default=True)
    include_month = Column(Boolean, nullable=False, default=False)
    include_day = Column(Boolean, nullable=False, default=False)
    padding = Column(Integer, nullable=False, default=3)
    next_number = Column(Integer, nullable=False, default=1)
    updated_by = Column(String(200), nullable=True)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    version = Column(Integer, nullable=False, default=1)

    __table_args__ = (
        UniqueConstraint("plant_id", "series_key", name="uq_inv_number_series_plant_key"),
        CheckConstraint("padding >= 1 AND padding <= 6", name="ck_inv_number_series_padding"),
        CheckConstraint("next_number >= 1", name="ck_inv_number_series_next_pos"),
    )


def financial_year_of(on_date: date) -> int:
    return on_date.year if on_date.month >= 4 else on_date.year - 1


def period_key_for(reset_period: str, on_date: date) -> str:
    mode = str(reset_period or "FINANCIAL_YEAR").upper()
    if mode == "MONTHLY":
        return f"M{on_date.strftime('%y%m')}"
    if mode == "FINANCIAL_YEAR":
        return f"FY{financial_year_of(on_date) % 100:02d}"
    if mode == "YEARLY":
        return f"Y{on_date.strftime('%y')}"
    if mode == "DAILY":
        return f"D{on_date.strftime('%Y%m%d')}"
    return "CONT"


def format_series_value(cfg: NumberSeriesConfig, seq: int, on_date: Optional[date] = None) -> str:
    day = on_date or ist_today()
    sep = cfg.separator if cfg.separator is not None else "/"
    pad = max(1, min(6, int(cfg.padding or 3)))
    parts: list[str] = []
    if (cfg.prefix or "").strip():
        parts.append(cfg.prefix.strip().upper())
    mode = str(cfg.reset_period or "FINANCIAL_YEAR").upper()
    if cfg.include_year and cfg.include_month and cfg.include_day:
        parts.append(day.strftime("%y%m%d"))
    else:
        if cfg.include_year:
            if mode == "FINANCIAL_YEAR":
                parts.append(f"{financial_year_of(day) % 100:02d}")
            else:
                parts.append(day.strftime("%y"))
        if cfg.include_month:
            parts.append(day.strftime("%m"))
        if cfg.include_day:
            parts.append(day.strftime("%d"))
    parts.append(f"{int(seq):0{pad}d}" if pad > 1 else str(int(seq)))
    return sep.join(parts)


def get_or_create_series(db: Session, plant_id: str, series_key: str) -> NumberSeriesConfig:
    key = str(series_key).upper()
    spec = INVENTORY_SERIES_DEFAULTS.get(key)
    if spec is None:
        raise HTTPException(status_code=404, detail=f"Unknown series {series_key}")
    pid = str(plant_id or "PLANT_A")
    row = (
        db.query(NumberSeriesConfig)
        .filter(NumberSeriesConfig.plant_id == pid, NumberSeriesConfig.series_key == key)
        .first()
    )
    if row is None:
        initial_prefix = spec["prefix"]
        if key == "OPEN_PO":
            ps = db.get(PlantSetting, pid)
            if ps is not None and ps.open_po_prefix:
                initial_prefix = ps.open_po_prefix
        row = NumberSeriesConfig(
            plant_id=pid,
            series_key=key,
            label=spec["label"],
            group_name=spec["group_name"],
            prefix=initial_prefix,
            separator=spec["separator"],
            reset_period=spec["reset_period"],
            include_year=spec["include_year"],
            include_month=spec["include_month"],
            include_day=spec["include_day"],
            padding=spec["padding"],
            next_number=1,
        )
        db.add(row)
        db.flush()
    return row


def _counter_key_for(row: NumberSeriesConfig, on_date: date) -> tuple[str, str]:
    """Canonical DocumentSeries (document_type, category) for any inventory series."""
    fy = financial_year_of(on_date) % 100
    mode = str(row.reset_period or "FINANCIAL_YEAR").upper()
    pkey = period_key_for(mode, on_date)
    if row.series_key == "PO_RM_PM" and mode == "CONTINUOUS":
        return ("PURCHASE_ORDER", "RM_PM")
    if row.series_key == "PO_OTHER" and mode == "CONTINUOUS":
        return ("PURCHASE_ORDER", "OTHER")
    if row.series_key == "GRN_PAPER" and mode == "FINANCIAL_YEAR":
        return ("GRN", f"PAPER-{fy:02d}")
    if row.series_key == "GRN_ADHESIVE" and mode == "FINANCIAL_YEAR":
        return ("GRN", f"ADHESIVE-{fy:02d}")
    if row.series_key == "GRN_GENERAL" and mode == "FINANCIAL_YEAR":
        return ("GRN", f"GENERAL-{fy:02d}")
    if row.series_key == "REEL_SERIAL" and mode == "FINANCIAL_YEAR":
        return ("REEL_SERIAL", f"AIT-{fy:02d}")
    if row.series_key == "TANK_SERIAL" and mode == "FINANCIAL_YEAR":
        return ("TANK_SERIAL", f"AIT-{fy:02d}")
    if row.series_key == "PARCHMENT_SERIAL" and mode == "FINANCIAL_YEAR":
        return ("PARCHMENT_SERIAL", f"P-{fy:02d}")
    if row.series_key == "GATE_ENTRY" and mode == "MONTHLY":
        return ("GATE_ENTRY", f"GE-{on_date:%y%m}")
    if row.series_key == "GATE_VISIT" and mode == "MONTHLY":
        return ("GATE_VISIT", f"V-{on_date:%y%m}")
    if row.series_key == "DOC_VAULT" and mode == "MONTHLY":
        return ("DOC_VAULT", f"DV-{on_date:%y%m}")
    return (row.series_key[:30], pkey[:20])


def allocate_series_no(
    db: Session,
    plant_id: str,
    series_key: str,
    *,
    on_date: Optional[date] = None,
    exists_fn=None,
) -> str:
    """Atomically allocate the next formatted document number using plant NumberSeriesConfig."""
    from sqlalchemy import text as sa_text

    day = on_date or ist_today()
    pid = str(plant_id or "PLANT_A")
    cfg = get_or_create_series(db, pid, series_key)
    doc_type, cat = _counter_key_for(cfg, day)
    db.execute(
        sa_text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"inv-ns:{pid}:{doc_type}:{cat}"},
    )
    counter = (
        db.query(DocumentSeries)
        .filter(
            DocumentSeries.plant_id == pid,
            DocumentSeries.document_type == doc_type,
            DocumentSeries.category == cat,
        )
        .with_for_update()
        .first()
    )
    if counter is None:
        counter = DocumentSeries(
            plant_id=pid,
            document_type=doc_type,
            category=cat,
            prefix=(cfg.prefix or "DOC")[:30],
            next_value=max(1, int(cfg.next_number or 1)),
        )
        db.add(counter)
        db.flush()
    seq = max(int(counter.next_value or 1), int(cfg.next_number or 1), 1)
    candidate = format_series_value(cfg, seq, day)
    if exists_fn is not None:
        guard = 0
        while exists_fn(candidate) and guard < 10000:
            seq += 1
            guard += 1
            candidate = format_series_value(cfg, seq, day)
    counter.next_value = seq + 1
    counter.version = int(counter.version or 1) + 1
    return candidate


def _sync_document_series_counter(db: Session, plant_id: str, row: NumberSeriesConfig, next_val: int) -> None:
    """Keep DocumentSeries counter rows in sync when Owner/Admin edits prefix or next_number."""
    today = ist_today()
    if row.series_key == "OPEN_PO":
        ps = db.get(PlantSetting, str(plant_id))
        if ps is None:
            ps = PlantSetting(plant_id=str(plant_id), open_po_prefix=row.prefix or "OPO")
            db.add(ps)
        else:
            ps.open_po_prefix = row.prefix or "OPO"
    doc_type, cat = _counter_key_for(row, today)
    counter = (
        db.query(DocumentSeries)
        .filter(
            DocumentSeries.plant_id == str(plant_id),
            DocumentSeries.document_type == doc_type,
            DocumentSeries.category == cat,
        )
        .first()
    )
    if counter is None:
        counter = DocumentSeries(
            plant_id=str(plant_id),
            document_type=doc_type,
            category=cat,
            prefix=(row.prefix or "DOC")[:30],
            next_value=max(1, int(next_val)),
        )
        db.add(counter)
    else:
        if row.prefix:
            counter.prefix = row.prefix[:30]
        counter.next_value = max(1, int(next_val))
        counter.version = int(counter.version or 1) + 1


def serialize_series(db: Session, plant_id: str, row: NumberSeriesConfig) -> dict[str, Any]:
    spec = INVENTORY_SERIES_DEFAULTS.get(row.series_key, {})
    today = ist_today()
    live_next = int(row.next_number or 1)
    doc_type, cat = _counter_key_for(row, today)
    counter = (
        db.query(DocumentSeries)
        .filter(
            DocumentSeries.plant_id == str(plant_id),
            DocumentSeries.document_type == doc_type,
            DocumentSeries.category == cat,
        )
        .first()
    )
    if counter is not None:
        live_next = max(live_next, int(counter.next_value or 1))
    return {
        "series_key": row.series_key,
        "service": "inventory",
        "label": row.label,
        "group_name": row.group_name,
        "description": spec.get("description", ""),
        "prefix": row.prefix,
        "separator": row.separator,
        "reset_period": row.reset_period,
        "include_year": bool(row.include_year),
        "include_month": bool(row.include_month),
        "include_day": bool(row.include_day),
        "padding": int(row.padding),
        "next_number": live_next,
        "preview": format_series_value(row, live_next, today),
        "updated_by": row.updated_by,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "version": int(row.version or 1),
    }


class SeriesUpdatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prefix: str = Field(default="", max_length=30)
    separator: str = Field(default="/", max_length=5)
    reset_period: str = Field(default="FINANCIAL_YEAR")
    include_year: bool = True
    include_month: bool = False
    include_day: bool = False
    padding: int = Field(default=3, ge=1, le=6)
    next_number: Optional[int] = Field(default=None, ge=1, le=999999)


router = APIRouter(prefix="/inventory/number-series", tags=["number-series"])


@router.get("")
def list_inventory_series(
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin", "PlantManager", "Store", "GRN"])),
):
    items = []
    for key in INVENTORY_SERIES_DEFAULTS:
        row = get_or_create_series(db, plant_id, key)
        items.append(serialize_series(db, plant_id, row))
    db.commit()
    return {"items": items}


@router.put("/{series_key}")
def update_inventory_series(
    series_key: str,
    payload: SeriesUpdatePayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin"])),
):
    key = str(series_key).strip().upper()
    if key not in INVENTORY_SERIES_DEFAULTS:
        raise HTTPException(status_code=404, detail=f"Unknown inventory number series: {series_key}")
    clean_prefix = payload.prefix.strip().upper()
    if clean_prefix and not re.match(r"^[A-Z0-9/_-]{1,25}$", clean_prefix):
        raise HTTPException(status_code=422, detail="Prefix may contain letters, digits, -, _ or / (max 25 chars)")
    if payload.separator not in VALID_SEPARATORS:
        raise HTTPException(status_code=422, detail="Separator must be '/', '-', space, or blank")
    reset_mode = payload.reset_period.strip().upper()
    if reset_mode not in VALID_RESET_PERIODS:
        raise HTTPException(status_code=422, detail=f"Reset period must be one of {', '.join(VALID_RESET_PERIODS)}")

    row = get_or_create_series(db, plant_id, key)
    row.prefix = clean_prefix
    row.separator = payload.separator
    row.reset_period = reset_mode
    row.include_year = payload.include_year
    row.include_month = payload.include_month
    row.include_day = payload.include_day
    row.padding = payload.padding
    if payload.next_number is not None:
        row.next_number = int(payload.next_number)
        _sync_document_series_counter(db, plant_id, row, int(payload.next_number))
    else:
        doc_type, cat = _counter_key_for(row, ist_today())
        existing_counter = (
            db.query(DocumentSeries)
            .filter(
                DocumentSeries.plant_id == str(plant_id),
                DocumentSeries.document_type == doc_type,
                DocumentSeries.category == cat,
            )
            .first()
        )
        preserved_next = max(int(row.next_number or 1), int(existing_counter.next_value or 1) if existing_counter else 1)
        _sync_document_series_counter(db, plant_id, row, preserved_next)
    row.updated_by = str(current_user.get("sub") or "unknown")
    row.updated_at = datetime.utcnow()
    row.version = int(row.version or 1) + 1
    db.commit()
    db.refresh(row)
    return serialize_series(db, plant_id, row)
