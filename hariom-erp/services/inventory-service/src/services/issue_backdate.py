"""Back-dated issue (client 29 Nov 2026): one "Issued on" date and shift for the whole batch.

Issue is not always typed in at the moment it happens. Each issue desk may send ``issued_for`` (a business
date plus Shift A / B, or a moment); every reel, coil and lot in that batch is then dated to that shift.
Nothing chosen keeps the 30 Oct rule: the server dates the issue now.

Rules (checked here, on every issue endpoint):

* the shift is resolved with the shift rule (A 08:00-20:00, B 20:00-08:00 IST, business date = the day the
  shift began);
* a shift that has not started yet is refused (422);
* more than ``STORE_DAYS_BACK`` business days back needs PlantManager or Owner / Admin (409);
* a closed month is refused by the caller (``assert_books_open`` with the chosen business date);
* a reel or lot can't be dated before it came in or passed incoming QC (``ready_slot`` / ``not_ready_detail``).

Both times are kept, in separate columns (review M2, 29 Nov 2026):

* the business effect is dated by the chosen shift: ``reel_issues.issue_date`` / ``shift``, and on the ledger
  ``stock_transactions.effective_date`` plus ``effective_at`` (a moment inside that shift, ``shift_slot``);
* ``created_at`` (reel issue and ledger row) stays the REAL entry time, as ``entered_at`` / the metadata's
  ``entered_at`` with ``backdated`` and ``backdated_by``. Every "entered after X" check (changes after an
  approved count, rack done, waiting adjustments) reads ``created_at``, so a back-dated issue typed in after a
  count is flagged. Readers of the business day use ``issue_date`` / ``effective_date`` / ``business_moment``.
"""
from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Iterable, Optional

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, field_validator

from ..utils.people import actor_name
from .shift_rule import IST, MONTHS, FloorShift, shift_at

STORE_DAYS_BACK = 3
FURTHER_BACK_ROLES = {"PlantManager", "Owner", "Admin"}


class IssuedFor(BaseModel):
    """The desk's "Issued on" choice: a business date and shift, or a moment (both optional = now)."""

    model_config = ConfigDict(extra="forbid")

    date: Optional[_dt.date] = None
    shift: Optional[str] = None
    at: Optional[_dt.datetime] = None

    @field_validator("shift")
    @classmethod
    def _shift(cls, value: Optional[str]) -> Optional[str]:
        if value in (None, ""):
            return None
        code = str(value).strip().upper().replace("SHIFT_", "").replace("SHIFT ", "")
        if code not in {"A", "B"}:
            raise ValueError("Choose Shift A or Shift B")
        return code

    def is_empty(self) -> bool:
        return self.date is None and self.shift is None and self.at is None


@dataclass(frozen=True)
class IssueMoment:
    """When a batch of issues counts (``floor``) and when it was really typed in (``entered_at``)."""

    floor: FloorShift
    entered_at: datetime  # naive UTC, the real clock
    backdated: bool
    backdated_by: Optional[str]
    backdated_by_name: Optional[str] = None  # the person's name at write time (the login stays in backdated_by)

    def metadata(self) -> dict[str, Any]:
        """Keys a stock transaction / scan event carries so history can tag it."""
        return {
            "entered_at": self.entered_at.isoformat(),
            "backdated": self.backdated,
            "backdated_by": self.backdated_by,
            "backdated_by_name": self.backdated_by_name,
        }


def day_words(day: date) -> str:
    return f"{day.day} {MONTHS[day.month - 1]}"


def slot_key(floor: FloorShift) -> tuple[date, int]:
    """Order of shifts: Shift A of a day, then Shift B of the same day, then Shift A of the next."""
    return floor.business_date, 0 if floor.shift == "A" else 1


def shift_slot(day: date, shift: str) -> FloorShift:
    """The shift of a business date, with a moment inside it: its last minute (19:59 / 07:59 next day IST).

    The moment is a back-dated row's business moment (the ledger's ``effective_at``, the issue's
    ``business_moment``), so readers that date by time put it in that shift. ``created_at`` is never set to
    it: that stays the real entry time. It is always in the past for a shift that has ended.
    """
    if shift == "A":
        local = datetime.combine(day, time(19, 59), tzinfo=IST)
    else:
        local = datetime.combine(day + timedelta(days=1), time(7, 59), tzinfo=IST)
    at_utc = local.astimezone(timezone.utc).replace(tzinfo=None)
    return FloorShift(shift=shift, business_date=day, at_utc=at_utc, at_ist=local)


SHIFT_ORDER = {"A": 0, "B": 1}


def shift_rank(shift: Optional[str]) -> int:
    """Order of shifts within a business date: Shift A, then Shift B (no shift first)."""
    return SHIFT_ORDER.get(str(shift or "").strip().upper(), -1) + 1


def business_moment(issue_date: Optional[date], shift: Optional[str], created_at: Optional[datetime], backdated: bool) -> Optional[datetime]:
    """When an issue counts (naive UTC): the chosen shift's moment for a back-dated issue, else when it was entered."""
    if backdated and issue_date is not None and str(shift or "").upper() in SHIFT_ORDER:
        return shift_slot(issue_date, str(shift).upper()).at_utc
    return created_at


def issue_business_moment(issue: Any) -> Optional[datetime]:
    """``business_moment`` of a reel issue row."""
    return business_moment(getattr(issue, "issue_date", None), getattr(issue, "shift", None), getattr(issue, "created_at", None),
                           bool(getattr(issue, "backdated", False)))


def _roles(current_user: dict) -> set[str]:
    return set(current_user.get("roles") or []) | set(current_user.get("actual_roles") or [])


def can_go_further_back(current_user: dict) -> bool:
    return bool(_roles(current_user) & FURTHER_BACK_ROLES)


def resolve_issue_moment(issued_for: Optional[IssuedFor], current_user: dict, *, now: Optional[FloorShift] = None) -> IssueMoment:
    """The shift a batch of issues counts in. None / empty = now (the 30 Oct rule)."""
    current = now or shift_at(None)
    if issued_for is None or issued_for.is_empty():
        return IssueMoment(floor=current, entered_at=current.at_utc, backdated=False, backdated_by=None)
    if issued_for.at is not None:
        chosen = shift_at(issued_for.at)
        if chosen.at_utc > current.at_utc:
            raise HTTPException(status_code=422, detail=f"{chosen.label} at {chosen.at_ist:%H:%M} is still ahead. An issue can't be dated in the future.")
    else:
        if issued_for.date is None:
            raise HTTPException(status_code=422, detail="Choose the date the material went to the floor.")
        if issued_for.shift is None:
            raise HTTPException(status_code=422, detail="Choose Shift A or Shift B for the issue.")
        chosen = shift_slot(issued_for.date, issued_for.shift)
    if slot_key(chosen) > slot_key(current):
        raise HTTPException(status_code=422, detail=f"{chosen.label} has not started yet. An issue can't be dated in a future shift.")
    if slot_key(chosen) == slot_key(current):
        # The running shift is "now": nothing is back-dated.
        return IssueMoment(floor=current, entered_at=current.at_utc, backdated=False, backdated_by=None)
    days_back = (current.business_date - chosen.business_date).days
    if days_back > STORE_DAYS_BACK and not can_go_further_back(current_user):
        raise HTTPException(
            status_code=409,
            detail=(f"{chosen.label} is {days_back} days back. Store can date an issue up to {STORE_DAYS_BACK} days back; "
                    "ask the plant manager or the owner to enter it."),
        )
    return IssueMoment(floor=chosen, entered_at=current.at_utc, backdated=True, backdated_by=str(current_user.get("sub") or "") or None,
                       backdated_by_name=actor_name(current_user))


# ── Not before the lot came in or passed incoming QC ──────────────────────────────────────────────

@dataclass(frozen=True)
class ReadySlot:
    """The first shift a lot could go to the floor in, and why (``"came in"`` / ``"passed QC"``)."""

    floor: FloorShift
    why: str


def _pass_moments(db, entity_type: str, entity_id) -> list[datetime]:
    from ..models import InventoryQualityInspection

    rows = (
        db.query(InventoryQualityInspection.created_at, InventoryQualityInspection.status, InventoryQualityInspection.disposition,
                 InventoryQualityInspection.concession_approved_at)
        .filter(
            InventoryQualityInspection.entity_type == entity_type,
            InventoryQualityInspection.entity_id == entity_id,
            InventoryQualityInspection.source == "INWARD",
        )
        .all()
    )
    out: list[datetime] = []
    for created_at, status, disposition, concession_at in rows:
        verdict = str(status or "").upper()
        choice = str(disposition or "").upper()
        if created_at is not None and verdict in {"PASS", "NOT_REQUIRED"} and choice in {"", "ACCEPT"}:
            out.append(created_at)
        if concession_at is not None:
            out.append(concession_at)
    return out


def ready_slot(db, entity_type: str, entity: Any, inward_day: Optional[date]) -> Optional[ReadySlot]:
    """Latest of the inward day (from its Shift A) and the last incoming QC pass (its shift)."""
    best: Optional[ReadySlot] = None
    if inward_day is not None:
        best = ReadySlot(floor=shift_slot(inward_day, "A"), why="came in")
    passes = _pass_moments(db, entity_type, entity.id)
    if passes:
        passed = shift_at(max(passes))
        if best is None or slot_key(passed) >= slot_key(best.floor):
            best = ReadySlot(floor=passed, why="passed QC")
    return best


def not_ready_detail(code: str, ready: Optional[ReadySlot], chosen: FloorShift) -> Optional[str]:
    """The plain sentence when ``chosen`` is before the lot was ready, else None."""
    if ready is None or slot_key(chosen) >= slot_key(ready.floor):
        return None
    if ready.floor.business_date == chosen.business_date:
        return (f"{code} {ready.why} in Shift {ready.floor.shift} of {day_words(ready.floor.business_date)}; "
                f"it can't be issued in Shift {chosen.shift} of {day_words(chosen.business_date)}.")
    return f"{code} {ready.why} on {day_words(ready.floor.business_date)}; it can't be issued on {day_words(chosen.business_date)}."


def batch_inward_day(db, batch: Any) -> Optional[date]:
    from ..models import StockTransaction, TransactionType

    first = (
        db.query(StockTransaction.effective_date, StockTransaction.created_at)
        .filter(StockTransaction.batch_id == batch.id,
                StockTransaction.transaction_type.in_((TransactionType.INWARD, TransactionType.OPENING)))
        .order_by(StockTransaction.created_at.asc())
        .first()
    )
    if first is not None and first[0] is not None:
        return first[0]
    stamp = first[1] if first is not None else getattr(batch, "created_at", None)
    return shift_at(stamp).business_date if stamp is not None else None


def check_reel_ready(db, reel: Any, moment: IssueMoment) -> None:
    """Refuse a back-dated reel / coil issue dated before it came in or passed QC (409)."""
    if not moment.backdated:
        return
    detail = not_ready_detail(reel.reel_code, ready_slot(db, "REEL", reel, getattr(reel, "inward_date", None)), moment.floor)
    if detail:
        raise HTTPException(status_code=409, detail=detail)


def batch_code(batch: Any) -> str:
    return str((getattr(batch, "inward_metadata", None) or {}).get("amigo_no") or batch.batch_no)


def check_batch_ready(db, batch: Any, moment: IssueMoment) -> None:
    if not moment.backdated:
        return
    detail = not_ready_detail(f"Lot {batch_code(batch)}", ready_slot(db, "BATCH", batch, batch_inward_day(db, batch)), moment.floor)
    if detail:
        raise HTTPException(status_code=409, detail=detail)


def ready_by(db, entity_type: str, entities: Iterable[Any], moment: IssueMoment, inward_day) -> list[Any]:
    """Only the lots that were already in and cleared by the chosen shift (FIFO picks for a back-dated issue)."""
    rows = list(entities)
    if not moment.backdated:
        return rows
    return [row for row in rows if not_ready_detail("", ready_slot(db, entity_type, row, inward_day(row)), moment.floor) is None]
