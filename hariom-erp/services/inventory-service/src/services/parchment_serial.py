"""The plant's own parchment lot serial (default ``AIT-P 00001``; editable in Settings › Number Series).

Each parchment lot / batch (in kg for a Colour + Vendor item) carries its own serial in
``inward_metadata.amigo_no`` and ``batch_no`` (with ``serial_kind = "PARCHMENT"``).

Two ways a number is given:
  1. Auto-assigned (goods inward or opening stock left blank): takes the next running number from
     ``DocumentSeries(PARCHMENT_SERIAL)`` formatted with the plant's configured prefix / separator /
     padding in ``NumberSeriesConfig`` (default ``AIT-P 00001``, restarting 1 April).
  2. Opening stock manual entry (not compulsory to use AIT):
     - A bare number (``12``, ``00012``) or a value matching the plant's configured prefix / ``AIT-P`` /
       ``AIT`` + digits normalizes to the configured series format (e.g. ``AIT-P 00012``) and advances
       the running counter past it so future lots never repeat that number.
     - Any other clean manual series/batch code already on current parchment stock (e.g. ``P-101``,
       ``GREEN-01``, ``B/26/05``) is accepted as-is (trimmed, uppercased), kept uniquely as its own
       batch number & QR label without disturbing the running numeric counter.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any, Optional

from fastapi import HTTPException
from sqlalchemy import Integer, cast, func, or_, text
from sqlalchemy.orm import Session

from ..models import DocumentSeries, ItemMaster, ItemType, ReelSerialSetting, StockBatch
from .reel_serial import MAX_NUMBER, financial_year, kept_serial_number, serial_text, year_label

PREFIX = "AIT-P"
DOCUMENT_TYPE = "PARCHMENT_SERIAL"
KIND = "PARCHMENT"
_MANUAL_SERIES_RE = re.compile(r"^[A-Z0-9][A-Z0-9\s\-/._]{0,39}$")


def is_parchment_item(item: Any) -> bool:
    """Parchment colour-vendor bulk lots carry their own lot serial and QR label."""
    value = getattr(getattr(item, "type", None), "value", getattr(item, "type", None))
    return str(value or "").upper() == ItemType.PARCHMENT.value


def _category(fy: int) -> str:
    return f"P-{fy % 100:02d}"


def _plant_key(plant_id: Any) -> str:
    return str(plant_id)


def _lock(db: Session, plant_id: Any, fy: int) -> None:
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"parchment-serial:{plant_id}:{fy}"},
    )


def format_for_plant(db: Session, plant_id: Any) -> tuple[str, str, int]:
    """Plant's configured (prefix, separator, padding) for Parchment lot serials."""
    try:
        from ..number_series import NumberSeriesConfig

        cfg = (
            db.query(NumberSeriesConfig)
            .filter(
                NumberSeriesConfig.plant_id == _plant_key(plant_id),
                NumberSeriesConfig.series_key == "PARCHMENT_SERIAL",
            )
            .first()
        )
        if cfg is not None:
            return (
                (cfg.prefix or PREFIX).strip().upper() or PREFIX,
                cfg.separator if cfg.separator is not None else " ",
                max(1, min(6, int(cfg.padding or 5))),
            )
    except Exception:
        pass
    return (PREFIX, " ", 5)


def _counter(db: Session, plant_id: Any, fy: int, *, create: bool) -> Optional[DocumentSeries]:
    query = db.query(DocumentSeries).filter(
        DocumentSeries.plant_id == _plant_key(plant_id),
        DocumentSeries.document_type == DOCUMENT_TYPE,
        DocumentSeries.category == _category(fy),
    )
    counter = query.with_for_update().first()
    if counter is None and create:
        pfx, _, _ = format_for_plant(db, plant_id)
        counter = DocumentSeries(
            plant_id=_plant_key(plant_id),
            document_type=DOCUMENT_TYPE,
            category=_category(fy),
            prefix=pfx[:30],
            next_value=1,
        )
        db.add(counter)
        db.flush()
    return counter


def _parchments(db: Session, plant_id: Any, fy: int, *columns):
    """Parchment lots of the series in that year in this plant."""
    return db.query(*columns).join(ItemMaster, ItemMaster.id == StockBatch.item_id).filter(
        StockBatch.plant_id == _plant_key(plant_id),
        ItemMaster.type == ItemType.PARCHMENT,
        StockBatch.inward_metadata["serial_fy"].as_string() == str(fy),
    )


def highest_issued(db: Session, plant_id: Any, fy: int) -> int:
    """The highest numeric parchment serial given in this plant in that year (0 when none yet)."""
    serial_no_text = StockBatch.inward_metadata["serial_no"].as_string()
    value = _parchments(db, plant_id, fy, func.max(cast(serial_no_text, Integer))).filter(
        serial_no_text.isnot(None),
        serial_no_text != "",
    ).scalar()
    return int(value or 0)


def _number_used(db: Session, plant_id: Any, fy: int, serial: str) -> bool:
    return (
        _parchments(db, plant_id, fy, StockBatch.id)
        .filter(
            or_(
                StockBatch.inward_metadata["amigo_no"].as_string() == serial,
                StockBatch.batch_no == serial,
            )
        )
        .first()
        is not None
    )


def _batch_no_for(db: Session, plant_id: Any, fy: int, serial: str) -> str:
    """The serial itself, or with the FY suffix if an earlier year or another batch already used it."""
    taken = db.query(StockBatch.id).filter(
        StockBatch.plant_id == _plant_key(plant_id),
        StockBatch.batch_no == serial,
    ).first()
    if taken is None:
        return serial
    with_fy = f"{serial}/{fy % 100:02d}-{(fy + 1) % 100:02d}"
    taken_fy = db.query(StockBatch.id).filter(
        StockBatch.plant_id == _plant_key(plant_id),
        StockBatch.batch_no == with_fy,
    ).first()
    if taken_fy is None:
        return with_fy
    return f"{with_fy}-P"


def normalize_opening_serial(
    typed: Any,
    *,
    prefix: str = PREFIX,
    separator: str = " ",
    padding: int = 5,
) -> tuple[Optional[str], Optional[int], bool]:
    """Normalize a manual serial typed on a Parchment opening-stock row.

    Returns ``(normalized_serial, numeric_seq_or_None, is_custom_manual)``.
    - Numeric / configured-prefix / ``AIT-P`` / ``AIT`` numbers normalize to the plant's configured
      format (e.g. ``AIT-P 00012``) and return their integer sequence so the counter moves past it.
    - Non-AIT manual codes for existing stock (e.g. ``P-101``, ``GREEN-01``, ``LOT/26/5``) are
      accepted cleanly as custom opening batch numbers (``is_custom_manual = True``).
    - Empty or invalid control-character strings return ``(None, None, False)``.
    """
    raw = re.sub(r"\s+", " ", str(typed or "").strip()).upper()
    if not raw:
        return (None, None, False)
    number = kept_serial_number(raw, prefix=prefix, extra_prefixes=(PREFIX, "P"))
    if number is not None:
        return (serial_text(number, prefix=prefix, separator=separator, padding=padding), number, False)
    if len(raw) > 40 or not _MANUAL_SERIES_RE.match(raw) or not any(ch.isalnum() for ch in raw):
        return (None, None, False)
    return (raw, None, True)


def _given(db: Session, plant_id: Any, fy: int, number: int, *, kept: bool) -> dict[str, Any]:
    pfx, sep, pad = format_for_plant(db, plant_id)
    serial = serial_text(number, prefix=pfx, separator=sep, padding=pad)
    metadata: dict[str, Any] = {"amigo_no": serial, "serial_no": number, "serial_fy": fy, "serial_kind": KIND}
    if kept:
        metadata["serial_kept"] = True
    return {"serial": serial, "batch_no": _batch_no_for(db, plant_id, fy, serial), "metadata": metadata}


def next_parchment_serial(db: Session, plant_id: Any, on_date: date) -> dict[str, Any]:
    """Allocate the next running Parchment lot serial for the plant & financial year."""
    fy = financial_year(on_date)
    _lock(db, plant_id, fy)
    pfx, sep, pad = format_for_plant(db, plant_id)
    counter = _counter(db, plant_id, fy, create=True)
    number = max(int(counter.next_value or 1), 1)
    while number <= MAX_NUMBER and _number_used(db, plant_id, fy, serial_text(number, prefix=pfx, separator=sep, padding=pad)):
        number += 1
    if number > MAX_NUMBER:
        raise HTTPException(
            status_code=409,
            detail=f"The parchment serial series of {year_label(fy)} is full ({pfx}{sep}99999)",
        )
    counter.next_value = number + 1
    counter.version = int(counter.version or 1) + 1
    return _given(db, plant_id, fy, number, kept=False)


def keep_parchment_serial(db: Session, plant_id: Any, on_date: date, typed: Any) -> dict[str, Any]:
    """Keep a manual series/number on an opening-stock Parchment lot (one entered series + kg = 1 batch).

    Accepts either a number in the plant's Parchment series (advancing the counter past it) OR any
    clean manual code already on current parchment stock (without disturbing the numeric counter).
    """
    pfx, sep, pad = format_for_plant(db, plant_id)
    serial, number, is_custom = normalize_opening_serial(typed, prefix=pfx, separator=sep, padding=pad)
    if serial is None:
        example = serial_text(1, prefix=pfx, separator=sep, padding=pad)
        raise HTTPException(
            status_code=422,
            detail=f"{typed} is not a valid parchment series/number (use letters, digits, -, / or like {example})",
        )
    fy = financial_year(on_date)
    _lock(db, plant_id, fy)
    if _number_used(db, plant_id, fy, serial):
        raise HTTPException(status_code=409, detail=f"{serial} is already a parchment lot of {year_label(fy)} in this plant")
    if is_custom or number is None:
        metadata = {
            "amigo_no": serial,
            "serial_fy": fy,
            "serial_kind": KIND,
            "serial_kept": True,
            "serial_custom": True,
        }
        return {"serial": serial, "batch_no": _batch_no_for(db, plant_id, fy, serial), "metadata": metadata}
    counter = _counter(db, plant_id, fy, create=True)
    if int(counter.next_value or 1) <= number:
        counter.next_value = number + 1
        counter.version = int(counter.version or 1) + 1
    return _given(db, plant_id, fy, number, kept=True)


def serials_in_use(db: Session, plant_id: Any, on_date: date, serials: set[str]) -> set[str]:
    """Which of ``serials`` are already used by parchment lots of the plant in that financial year."""
    if not serials:
        return set()
    wanted = sorted(serials)
    amigo = StockBatch.inward_metadata["amigo_no"].as_string()
    rows = (
        _parchments(db, plant_id, financial_year(on_date), amigo, StockBatch.batch_no)
        .filter(or_(amigo.in_(wanted), StockBatch.batch_no.in_(wanted)))
        .all()
    )
    used: set[str] = set()
    for a_val, b_val in rows:
        if a_val and str(a_val) in serials:
            used.add(str(a_val))
        if b_val and str(b_val) in serials:
            used.add(str(b_val))
    return used


def _settings(db: Session):
    return db.query(ReelSerialSetting).filter(ReelSerialSetting.kind == KIND)


def series_state(db: Session, plant_id: Any, today: date) -> dict[str, Any]:
    fy = financial_year(today)
    pfx, sep, pad = format_for_plant(db, plant_id)
    counter = _counter(db, plant_id, fy, create=False)
    highest = highest_issued(db, plant_id, fy)
    next_value = max(int(counter.next_value) if counter else 1, highest + 1)
    history = _settings(db).filter(
        ReelSerialSetting.plant_id == _plant_key(plant_id),
        ReelSerialSetting.financial_year == fy,
    ).order_by(ReelSerialSetting.created_at.desc()).all()
    return {
        "plant_id": _plant_key(plant_id),
        "kind": KIND,
        "financial_year": fy,
        "year_label": year_label(fy),
        "restarts_on": date(fy + 1, 4, 1).isoformat(),
        "prefix": pfx,
        "separator": sep,
        "padding": pad,
        "next_number": next_value,
        "next_serial": serial_text(next_value, prefix=pfx, separator=sep, padding=pad),
        "highest_issued": highest,
        "last_serial": serial_text(highest, prefix=pfx, separator=sep, padding=pad) if highest else None,
        "issued": highest > 0,
        "set": bool(history),
        "history": [{
            "from_number": row.from_number, "to_number": row.to_number, "reason": row.reason,
            "reason_code": row.reason_code, "reason_label": row.reason_label,
            "set_by": row.set_by, "set_at": row.created_at.isoformat() if row.created_at else None,
        } for row in history],
    }


def set_next_number(
    db: Session,
    plant_id: Any,
    number: int,
    *,
    actor: str,
    reason: str,
    today: date,
    reason_code: Optional[str] = None,
    reason_label: Optional[str] = None,
    reason_note: Optional[str] = None,
) -> dict[str, Any]:
    fy = financial_year(today)
    pfx, sep, pad = format_for_plant(db, plant_id)
    number = int(number)
    if number < 1 or number > MAX_NUMBER:
        raise HTTPException(status_code=422, detail=f"The next parchment number must be between 1 and {MAX_NUMBER}")
    reason = str(reason or "").strip()
    if len(reason) < 3:
        raise HTTPException(status_code=422, detail="Say why the parchment number is being set (at least 3 characters)")
    _lock(db, plant_id, fy)
    counter = _counter(db, plant_id, fy, create=True)
    highest = highest_issued(db, plant_id, fy)
    current = max(int(counter.next_value or 1), highest + 1)
    if highest and number <= highest:
        raise HTTPException(
            status_code=409,
            detail=f"{serial_text(highest, prefix=pfx, separator=sep, padding=pad)} is already on a parchment lot this year. The next number can only be raised above {highest:0{pad}d}, never lowered.",
        )
    if number == current:
        raise HTTPException(
            status_code=409,
            detail=f"The next parchment lot already gets {serial_text(number, prefix=pfx, separator=sep, padding=pad)}",
        )
    counter.next_value = number
    counter.version = int(counter.version or 1) + 1
    counter.updated_at = datetime.utcnow()
    db.add(ReelSerialSetting(
        plant_id=_plant_key(plant_id),
        kind=KIND,
        financial_year=fy,
        from_number=current,
        to_number=number,
        reason=reason,
        reason_code=reason_code,
        reason_label=reason_label,
        reason_note=reason_note,
        set_by=actor,
    ))
    db.flush()
    return {"from_number": current, "to_number": number}
