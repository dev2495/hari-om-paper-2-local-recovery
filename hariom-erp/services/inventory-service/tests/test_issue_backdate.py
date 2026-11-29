"""Back-dated issue rules (client 29 Nov 2026): one "Issued on" date + shift for a batch of issues.

Pure rules, no database: the shift rule resolves the choice, a future shift is refused (422), more than 3
business days back needs PlantManager or Owner / Admin (409), the running shift is "now" (not back-dated),
and a lot can't be dated before it came in or passed incoming QC (plain sentence).
"""
from datetime import date, datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from src.services.issue_backdate import (
    IssuedFor, not_ready_detail, ReadySlot, resolve_issue_moment, shift_slot, slot_key,
)
from src.services.shift_rule import shift_at

STORE = {"sub": "store@example.com", "roles": ["Store"]}
PLANT_HEAD = {"sub": "pm@example.com", "roles": ["PlantManager"]}
OWNER = {"sub": "owner@example.com", "roles": ["Owner"]}
# 10:00 IST on 29 Nov 2026 = 04:30 UTC: Shift A of 29 Nov.
NOW = shift_at(datetime(2026, 11, 29, 4, 30))


def _refused(call, status, text=None):
    with pytest.raises(HTTPException) as error:
        call()
    assert error.value.status_code == status, error.value.detail
    if text:
        assert text in error.value.detail, error.value.detail
    return error.value.detail


def test_nothing_chosen_is_now_and_not_backdated():
    for choice in (None, IssuedFor()):
        moment = resolve_issue_moment(choice, STORE, now=NOW)
        assert (moment.floor.label, moment.backdated, moment.backdated_by) == ("Shift A · 29 Nov", False, None)
        assert moment.entered_at == NOW.at_utc == moment.floor.at_utc


def test_the_running_shift_is_now():
    moment = resolve_issue_moment(IssuedFor(date=date(2026, 11, 29), shift="a"), STORE, now=NOW)
    assert moment.backdated is False and moment.floor.at_utc == NOW.at_utc


def test_two_days_back_by_store_is_dated_to_that_shift_and_keeps_the_entry_time():
    moment = resolve_issue_moment(IssuedFor(date=date(2026, 11, 27), shift="B"), STORE, now=NOW)
    assert moment.backdated is True and moment.backdated_by == "store@example.com"
    assert (moment.floor.shift, moment.floor.business_date, moment.floor.label) == ("B", date(2026, 11, 27), "Shift B · 27 Nov")
    # A moment inside Shift B of 27 Nov (07:59 IST on 28 Nov); the real entry time is kept apart.
    assert moment.floor.at_utc == datetime(2026, 11, 28, 2, 29)
    assert shift_at(moment.floor.at_utc).label == "Shift B · 27 Nov"
    assert moment.entered_at == NOW.at_utc
    assert moment.metadata() == {"entered_at": NOW.at_utc.isoformat(), "backdated": True, "backdated_by": "store@example.com",
                                 "backdated_by_name": None}


def test_a_back_dated_issue_keeps_the_typists_name_when_the_token_carries_it():
    moment = resolve_issue_moment(IssuedFor(date=date(2026, 11, 27), shift="B"), {**STORE, "name": "Store A"}, now=NOW)
    assert moment.backdated_by == "store@example.com" and moment.metadata()["backdated_by_name"] == "Store A"


def test_future_shift_is_refused():
    _refused(lambda: resolve_issue_moment(IssuedFor(date=date(2026, 11, 29), shift="B"), OWNER, now=NOW), 422, "has not started yet")
    _refused(lambda: resolve_issue_moment(IssuedFor(date=date(2026, 11, 30), shift="A"), OWNER, now=NOW), 422)
    _refused(lambda: resolve_issue_moment(IssuedFor(at=datetime(2026, 11, 29, 6, 0)), OWNER, now=NOW), 422, "still ahead")


def test_more_than_three_days_back_needs_the_plant_manager_or_owner():
    three = IssuedFor(date=date(2026, 11, 26), shift="A")
    assert resolve_issue_moment(three, STORE, now=NOW).backdated is True
    five = IssuedFor(date=date(2026, 11, 24), shift="A")
    detail = _refused(lambda: resolve_issue_moment(five, STORE, now=NOW), 409)
    assert detail == ("Shift A · 24 Nov is 5 days back. Store can date an issue up to 3 days back; "
                      "ask the plant manager or the owner to enter it.")
    assert resolve_issue_moment(five, PLANT_HEAD, now=NOW).floor.business_date == date(2026, 11, 24)
    assert resolve_issue_moment(five, OWNER, now=NOW).backdated is True


def test_a_half_choice_is_refused_in_words():
    _refused(lambda: resolve_issue_moment(IssuedFor(date=date(2026, 11, 28)), STORE, now=NOW), 422, "Choose Shift A or Shift B")
    _refused(lambda: resolve_issue_moment(IssuedFor(shift="A"), STORE, now=NOW), 422, "Choose the date")
    with pytest.raises(ValueError):
        IssuedFor(date=date(2026, 11, 28), shift="C")


def test_a_moment_resolves_with_the_shift_rule():
    # 01:30 IST on 29 Nov is Shift B of 28 Nov.
    moment = resolve_issue_moment(IssuedFor(at=datetime(2026, 11, 28, 20, 0)), STORE, now=NOW)
    assert (moment.floor.label, moment.backdated, moment.floor.at_utc) == ("Shift B · 28 Nov", True, datetime(2026, 11, 28, 20, 0))


def test_not_before_the_lot_passed_qc_or_came_in():
    passed = ReadySlot(floor=shift_at(datetime(2026, 11, 27, 12, 30)), why="passed QC")  # 18:00 IST, Shift A of 27 Nov
    assert not_ready_detail("AIT 06334", passed, shift_slot(date(2026, 11, 26), "B")) == "AIT 06334 passed QC on 27 Nov; it can't be issued on 26 Nov."
    assert not_ready_detail("AIT 06334", passed, shift_slot(date(2026, 11, 27), "A")) is None
    assert not_ready_detail("AIT 06334", passed, shift_slot(date(2026, 11, 27), "B")) is None
    late = ReadySlot(floor=shift_at(datetime(2026, 11, 27, 15, 0)), why="passed QC")  # 20:30 IST, Shift B of 27 Nov
    assert not_ready_detail("AIT 06334", late, shift_slot(date(2026, 11, 27), "A")) == (
        "AIT 06334 passed QC in Shift B of 27 Nov; it can't be issued in Shift A of 27 Nov.")
    came = ReadySlot(floor=shift_slot(date(2026, 11, 28), "A"), why="came in")
    assert not_ready_detail("Lot AM-1", came, shift_slot(date(2026, 11, 27), "B")) == "Lot AM-1 came in on 28 Nov; it can't be issued on 27 Nov."
    assert not_ready_detail("AIT 1", None, shift_slot(date(2026, 11, 1), "A")) is None


def test_shift_order():
    assert slot_key(shift_slot(date(2026, 11, 27), "A")) < slot_key(shift_slot(date(2026, 11, 27), "B")) < slot_key(shift_slot(date(2026, 11, 28), "A"))
    assert shift_at(shift_slot(date(2026, 11, 27), "A").at_utc).label == "Shift A · 27 Nov"
