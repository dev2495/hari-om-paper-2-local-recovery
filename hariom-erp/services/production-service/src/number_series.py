"""Editable plant-scoped number series configuration for production-service (Job Card, FG Box, Transport Trip)."""
from __future__ import annotations

import re
import uuid
from datetime import date, datetime
from typing import Any, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Boolean, CheckConstraint, Column, DateTime, Integer, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Session

from .database import Base, get_db
from .utils.auth import get_current_plant, require_role

IST = ZoneInfo("Asia/Kolkata")
VALID_RESET_PERIODS = ("MONTHLY", "FINANCIAL_YEAR", "YEARLY", "DAILY", "CONTINUOUS")
VALID_SEPARATORS = ("/", "-", " ", "")

PRODUCTION_SERIES_DEFAULTS: dict[str, dict[str, Any]] = {
    "JOB_CARD": {
        "label": "Job Card",
        "group_name": "Sales & Production",
        "description": "Shop-floor job cards (e.g. 26/12/01 or JC/26/12/01; child splits add -A, -B). Defaults to monthly restart at 01.",
        "prefix": "",
        "separator": "/",
        "reset_period": "MONTHLY",
        "include_year": True,
        "include_month": True,
        "include_day": False,
        "padding": 2,
    },
    "FG_BOX": {
        "label": "FG Box Code",
        "group_name": "Sales & Production",
        "description": "Finished-good box stickers tied to each job card (e.g. B261201-001).",
        "prefix": "B",
        "separator": "-",
        "reset_period": "CONTINUOUS",
        "include_year": False,
        "include_month": False,
        "include_day": False,
        "padding": 3,
    },
    "TRANSPORT_TRIP": {
        "label": "Transport Trip",
        "group_name": "Dispatch & Transport",
        "description": "Vehicle trip register numbers (e.g. TR/26-27/0001). Restarts every financial year by default.",
        "prefix": "TR",
        "separator": "/",
        "reset_period": "FINANCIAL_YEAR",
        "include_year": True,
        "include_month": False,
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
    group_name = Column(String(60), nullable=False, default="Sales & Production")
    prefix = Column(String(30), nullable=False, default="")
    separator = Column(String(5), nullable=False, default="/")
    reset_period = Column(String(20), nullable=False, default="MONTHLY")
    include_year = Column(Boolean, nullable=False, default=True)
    include_month = Column(Boolean, nullable=False, default=True)
    include_day = Column(Boolean, nullable=False, default=False)
    padding = Column(Integer, nullable=False, default=2)
    next_number = Column(Integer, nullable=False, default=1)
    updated_by = Column(String(200), nullable=True)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    version = Column(Integer, nullable=False, default=1)

    __table_args__ = (
        UniqueConstraint("plant_id", "series_key", name="uq_prod_number_series_plant_key"),
        CheckConstraint("padding >= 1 AND padding <= 6", name="ck_prod_number_series_padding"),
        CheckConstraint("next_number >= 1", name="ck_prod_number_series_next_pos"),
    )


def ist_today(moment: Optional[datetime] = None) -> date:
    local = moment or datetime.now(IST)
    if local.tzinfo is None:
        local = local.replace(tzinfo=ZoneInfo("UTC")).astimezone(IST)
    else:
        local = local.astimezone(IST)
    return local.date()


def period_key_for(reset_period: str, on_date: date) -> str:
    mode = str(reset_period or "MONTHLY").upper()
    if mode == "MONTHLY":
        return on_date.strftime("%y%m")
    if mode == "FINANCIAL_YEAR":
        fy = on_date.year if on_date.month >= 4 else on_date.year - 1
        return f"FY{fy % 100:02d}"
    if mode == "YEARLY":
        return f"Y{on_date.strftime('%y')}"
    if mode == "DAILY":
        return f"D{on_date.strftime('%Y%m%d')}"
    return "CONT"


def transport_period_bucket(reset_period: str, on_date: date) -> int:
    """Integer period key compatible with ``transport_number_counters.fy``."""
    mode = str(reset_period or "FINANCIAL_YEAR").upper()
    if mode == "FINANCIAL_YEAR":
        return on_date.year if on_date.month >= 4 else on_date.year - 1
    if mode == "YEARLY":
        return on_date.year
    if mode == "MONTHLY":
        return int(on_date.strftime("%Y%m"))
    if mode == "DAILY":
        return int(on_date.strftime("%Y%m%d"))
    return 0


def format_series_value(cfg: NumberSeriesConfig, seq: int, on_date: Optional[date] = None) -> str:
    day = on_date or ist_today()
    sep = cfg.separator if cfg.separator is not None else "/"
    pad = max(1, min(6, int(cfg.padding or 2)))
    if cfg.series_key == "FG_BOX":
        pfx = (cfg.prefix or "B").strip().upper()
        return f"{pfx}261201{sep}{int(seq):0{pad}d}"
    parts: list[str] = []
    if (cfg.prefix or "").strip():
        parts.append(cfg.prefix.strip().upper())
    mode = str(cfg.reset_period or "MONTHLY").upper()
    if cfg.include_year and cfg.include_month and cfg.include_day:
        parts.append(day.strftime("%y%m%d"))
    else:
        if cfg.include_year:
            if mode == "FINANCIAL_YEAR":
                fy = day.year if day.month >= 4 else day.year - 1
                parts.append(f"{fy % 100:02d}")
            else:
                parts.append(day.strftime("%y"))
        if cfg.include_month:
            parts.append(day.strftime("%m"))
        if cfg.include_day:
            parts.append(day.strftime("%d"))
    parts.append(f"{int(seq):0{pad}d}")
    return sep.join(parts)


def get_or_create_series(db: Session, plant_id: str, series_key: str) -> NumberSeriesConfig:
    key = str(series_key).upper()
    spec = PRODUCTION_SERIES_DEFAULTS.get(key)
    if spec is None:
        raise HTTPException(status_code=404, detail=f"Unknown series {series_key}")
    pid = str(plant_id or "DEFAULT")
    row = (
        db.query(NumberSeriesConfig)
        .filter(NumberSeriesConfig.plant_id == pid, NumberSeriesConfig.series_key == key)
        .first()
    )
    if row is None:
        row = NumberSeriesConfig(
            plant_id=pid,
            series_key=key,
            label=spec["label"],
            group_name=spec["group_name"],
            prefix=spec["prefix"],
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


def serialize_series(row: NumberSeriesConfig, *, live_next: Optional[int] = None) -> dict[str, Any]:
    spec = PRODUCTION_SERIES_DEFAULTS.get(row.series_key, {})
    seq = int(live_next if live_next is not None else (row.next_number or 1))
    return {
        "series_key": row.series_key,
        "service": "production",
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
        "next_number": seq,
        "preview": format_series_value(row, seq),
        "updated_by": row.updated_by,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "version": int(row.version or 1),
    }


class SeriesUpdatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prefix: str = Field(default="", max_length=30)
    separator: str = Field(default="/", max_length=5)
    reset_period: str = Field(default="MONTHLY")
    include_year: bool = True
    include_month: bool = True
    include_day: bool = False
    padding: int = Field(default=2, ge=1, le=6)
    next_number: Optional[int] = Field(default=None, ge=1, le=999999)


router = APIRouter(prefix="/planning/number-series", tags=["number-series"])


@router.get("")
def list_production_series(
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin", "PlantManager", "Planner"])),
):
    out = []
    today = ist_today()
    for key in PRODUCTION_SERIES_DEFAULTS:
        row = get_or_create_series(db, plant_id, key)
        live_next = int(row.next_number or 1)
        if key == "JOB_CARD":
            pkey = period_key_for(row.reset_period, today)
            scoped = f"{str(plant_id)}:{pkey}"
            val = db.execute(
                text("SELECT MAX(last_seq) FROM job_card_number_counters WHERE month_key IN (:k1, :k2)"),
                {"k1": scoped, "k2": pkey},
            ).scalar()
            if val is not None:
                live_next = max(live_next, int(val) + 1)
        elif key == "TRANSPORT_TRIP":
            fy_bucket = transport_period_bucket(row.reset_period, today)
            val = db.execute(
                text(
                    "SELECT last_seq FROM transport_number_counters "
                    "WHERE plant_id = :p AND series = 'TR' AND fy = :fy"
                ),
                {"p": str(plant_id), "fy": fy_bucket},
            ).scalar()
            if val is not None:
                live_next = max(live_next, int(val) + 1)
        out.append(serialize_series(row, live_next=live_next))
    db.commit()
    return {"items": out}


@router.put("/{series_key}")
def update_production_series(
    series_key: str,
    payload: SeriesUpdatePayload,
    db: Session = Depends(get_db),
    plant_id: str = Depends(get_current_plant),
    current_user: dict = Depends(require_role(["Owner", "Admin"])),
):
    key = str(series_key).strip().upper()
    if key not in PRODUCTION_SERIES_DEFAULTS:
        raise HTTPException(status_code=404, detail=f"Unknown production number series: {series_key}")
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
    row.updated_by = str(current_user.get("sub") or "unknown")
    row.updated_at = datetime.utcnow()
    row.version = int(row.version or 1) + 1
    db.commit()
    db.refresh(row)
    return serialize_series(row)
