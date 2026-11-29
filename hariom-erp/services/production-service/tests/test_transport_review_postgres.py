"""Transport review fixes (29 Nov 2026) against an isolated PostgreSQL database.

M4 a company vehicle not in the master seals PENDING_VEHICLE and is linked later; M5 one open trip per vehicle
(also under two desks at once) and no overlapping odometer km; M6 a hired truck keeps every challan's LR no. and
freight; number and date bounds are plain 422s; a back-dated spare change cannot rewrite the tyre register; an
expired paper is reminded weekly; the gate's goods-out with no open trip is recorded once a day.
"""
import json
import os
import threading
import uuid
from datetime import date, datetime, timedelta

import pytest
from fastapi import HTTPException

if "hardening_test" not in os.environ.get("DATABASE_URL", ""):
    pytest.skip("Requires isolated hardening_test PostgreSQL database", allow_module_level=True)

from sqlalchemy import text  # noqa: E402

from src.database import SessionLocal, engine  # noqa: E402
from src.services import transport as svc  # noqa: E402
from tests.test_transport_postgres import (  # noqa: E402,F401  shared fixture and builders
    A, MANAGER, OWNER, TRANSPORT, _seal, _sealable_job, challan, client, db, driver, vehicle,
)

C = "00000000-0000-0000-0000-0000000000c3"   # the concurrency test commits for real, in a plant no other test reads


@pytest.fixture(scope="module", autouse=True)
def startup_schema():
    from src import models_transport  # noqa: F401
    from src.database import Base
    from src.transport_schema import ensure_transport_schema
    Base.metadata.create_all(engine)
    ensure_transport_schema(engine)
    ensure_transport_schema(engine)  # a second start changes nothing
    yield


def _error(call, *args, **kwargs) -> HTTPException:
    with pytest.raises(HTTPException) as error:
        call(*args, **kwargs)
    return error.value


# ── M5: one open trip per vehicle ───────────────────────────────────────────────────────────────
def test_a_manual_trip_on_a_vehicle_with_an_open_trip_is_refused_naming_it(db):
    tempo = vehicle(db)
    first = svc.create_manual_trip(db, A, {"purpose": "PICKUP", "mode": "COMPANY", "vehicle_id": tempo["id"], "driver_name": "Anil"}, TRANSPORT)
    refused = _error(svc.create_manual_trip, db, A, {"purpose": "SERVICE", "mode": "COMPANY", "vehicle_id": tempo["id"], "driver_name": "Anil"}, TRANSPORT)
    assert refused.status_code == 409 and f"already has open trip {first['trip_no']}" in refused.detail and "close that trip" in refused.detail
    db.rollback()
    # A challan joins the open trip instead of opening a second one.
    link, *_ = challan(db, {"mode": "COMPANY", "vehicle_id": tempo["id"], "driver_name": "Anil"})
    assert link["trip_id"] == first["id"]


def test_the_partial_unique_index_backs_up_the_lock(db):
    from sqlalchemy.exc import IntegrityError
    from src.models_transport import TransportTrip
    tempo = vehicle(db)
    svc.create_manual_trip(db, A, {"purpose": "PICKUP", "mode": "COMPANY", "vehicle_id": tempo["id"], "driver_name": "Anil"}, TRANSPORT)
    db.add(TransportTrip(plant_id=A, trip_no="TR/26/9999", mode="COMPANY", purpose="OTHER", status="OPEN", vehicle_id=uuid.UUID(tempo["id"]),
                         vehicle_no=tempo["vehicle_no"], trip_date=date(2026, 11, 1), flags=[], history=[]))
    with pytest.raises(IntegrityError, match="uq_transport_trips_one_open_per_vehicle"):
        db.flush()
    db.rollback()


def test_two_desks_opening_a_trip_on_one_vehicle_at_once_get_one_trip_and_one_409():
    setup = SessionLocal()
    try:
        tempo = svc.create_vehicle(setup, C, {"vehicle_no": "GJ15CC0001", "vehicle_type": "TEMPO", "fuel_type": "CNG", "opening_odometer_km": 1000,
                                              "opening_odometer_date": "2026-10-01"}, OWNER)
    finally:
        setup.close()
    barrier = threading.Barrier(2)
    results: list = []

    def desk():
        session = SessionLocal()
        try:
            barrier.wait(timeout=10)
            trip = svc.create_manual_trip(session, C, {"purpose": "PICKUP", "mode": "COMPANY", "vehicle_id": tempo["id"], "driver_name": "Anil"}, OWNER)
            results.append(("ok", trip["trip_no"]))
        except HTTPException as exc:
            results.append((exc.status_code, exc.detail))
        finally:
            session.close()

    threads = [threading.Thread(target=desk) for _ in range(2)]
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        assert sorted(str(row[0]) for row in results) == ["409", "ok"], results
        assert "already has open trip" in next(row[1] for row in results if row[0] == 409)
        check = SessionLocal()
        try:
            assert check.execute(text("SELECT count(*) FROM transport_trips WHERE plant_id = :p AND status = 'OPEN'"), {"p": C}).scalar() == 1
        finally:
            check.close()
    finally:
        cleanup = SessionLocal()
        cleanup.execute(text("DELETE FROM transport_trips WHERE plant_id = :p"), {"p": C})
        cleanup.execute(text("DELETE FROM transport_vehicles WHERE plant_id = :p"), {"p": C})
        cleanup.execute(text("DELETE FROM transport_number_counters WHERE plant_id = :p"), {"p": C})
        cleanup.commit()
        cleanup.close()


def test_out_of_order_and_overlapping_km_are_refused_and_a_gap_is_allowed(db):
    tempo = vehicle(db, "GJ15AV1000", opening_odometer_km=10000)
    first = svc.create_manual_trip(db, A, {"purpose": "PICKUP", "mode": "COMPANY", "vehicle_id": tempo["id"], "driver_name": "Anil"}, TRANSPORT)
    svc.close_trip(db, [A], first["id"], {"opening_km": 10000, "closing_km": 10200}, TRANSPORT)
    second = svc.create_manual_trip(db, A, {"purpose": "PICKUP", "mode": "COMPANY", "vehicle_id": tempo["id"], "driver_name": "Anil"}, TRANSPORT)
    assert second["opening_km"] == 10200
    # The reviewer's case: closing the later trip with a reading inside the first trip's km.
    refused = _error(svc.close_trip, db, [A], second["id"], {"opening_km": 10100, "closing_km": 10250}, TRANSPORT)
    assert refused.status_code == 422 and refused.detail.startswith("Opening km 10,100 is below the last reading, 10,200 km")
    db.rollback()
    # A gap is fine: unlogged km.
    closed = svc.close_trip(db, [A], second["id"], {"opening_km": 10230, "closing_km": 10300}, TRANSPORT)
    assert closed["unlogged_km_before"] == 30 and "OPENING_GAP" in closed["flags"]
    # The plant head stretching the first trip into the second one's km is refused, in words.
    overlap = _error(svc.patch_trip, db, [A], first["id"], {"closing_km": 10260, "reason": "odometer re-read"}, MANAGER)
    assert overlap.status_code == 422 and f"overlaps trip {second['trip_no']}" in overlap.detail and "10,230–10,300" in overlap.detail
    db.rollback()
    # An open trip runs on from its opening km: no closed trip may reach past it.
    third = svc.create_manual_trip(db, A, {"purpose": "PICKUP", "mode": "COMPANY", "vehicle_id": tempo["id"], "driver_name": "Anil"}, TRANSPORT)
    assert third["opening_km"] == 10300
    later = _error(svc.patch_trip, db, [A], second["id"], {"closing_km": 10350, "reason": "odometer re-read"}, MANAGER)
    assert later.status_code == 422 and f"overlaps trip {third['trip_no']}" in later.detail
    db.rollback()
    # Km report: trip km = what was driven on trips, the gap separately (no double counting).
    report = svc.report_km(db, [A], date(2026, 1, 1), svc.ist_today())
    row = next(item for item in report["rows"] if item["vehicle_no"] == "GJ-15AV-1000")
    assert row["trip_km"] == 270 and row["unlogged_km"] == 30


# ── M6: a hired truck with two challans ─────────────────────────────────────────────────────────
def test_second_challan_on_a_hired_truck_keeps_its_lr_and_freight(db):
    today = svc.ist_today().isoformat()
    block = {"mode": "TRANSPORTER", "transporter_name": "Shree Logistics", "vehicle_no": "gj05ab1234", "driver_name": "Ramesh"}
    one, *_ = challan(db, {**block, "lr_no": "LR-101", "freight_amount": 2000}, on=today, kg=1000)
    two, *_ = challan(db, {**block, "lr_no": "LR-102", "freight_amount": 1500}, on=today, kg=500, customer="Dodhia")
    assert one["trip_id"] == two["trip_id"]
    trip = svc.get_trip(db, [A], one["trip_id"])
    assert trip["vehicle_no"] == "GJ-05AB-1234" and trip["freight_amount"] == 3500 and trip["lr_nos"] == ["LR-101", "LR-102"]
    assert [(row["lr_no"], row["freight_amount"]) for row in trip["challans"]] == [("LR-101", 2000), ("LR-102", 1500)]
    assert svc.list_trips(db, [A], status="ALL", vehicle_id=None, mode=None, purpose=None, start=None, end=None, q="LR-102", awaiting_km=False)["total"] == 1
    # Closing: the per-challan lines are kept (one changed), the trip freight is their sum; ₹/kg uses the total.
    lines = [{"dispatch_id": trip["challans"][0]["dispatch_id"], "freight_amount": 2100}, {"dispatch_id": trip["challans"][1]["dispatch_id"], "freight_amount": 1500}]
    closed = svc.close_trip(db, [A], one["trip_id"], {"challans": lines, "transporter_bill_no": "SL/120"}, TRANSPORT)
    assert closed["freight_amount"] == 3600 and closed["cost"]["running"] == 3600 and closed["cost"]["per_kg_running"] == 2.4
    payable = svc.report_transporter_payable(db, [A], today[:7])
    row = next(item for item in payable["rows"] if item["transporter_name"] == "Shree Logistics")
    assert row["freight"] == 3600 and [(bill["lr_no"], bill["freight"], bill["bill_no"]) for bill in row["bills"]] == [("LR-101", 2100, "SL/120"), ("LR-102", 1500, "SL/120")]


# ── M4: a company vehicle that is not in the master ─────────────────────────────────────────────
def test_company_vehicle_not_in_the_master_seals_pending_and_transport_links_it(db):
    job = _sealable_job(db)
    block = {"mode": "COMPANY", "vehicle_no": "gj05zz42", "driver_name": "Ramesh", "driver_phone": "9800000099"}
    sealed = _seal(db, job, block, "pending-" + str(job.id))
    link = sealed.dispatch_snapshot["transport_link"]
    assert sealed.status == "SEALED" and link["status"] == "PENDING_VEHICLE" and link["vehicle_no"] == "GJ-05ZZ-0042"
    assert sealed.dispatch_snapshot["transport"]["vehicle_no"] == "GJ-05ZZ-0042"   # typed numbers are stored normalised
    again = _seal(db, job, block, "pending-" + str(job.id))   # the seal stays idempotent
    assert again.id == sealed.id
    unlinked = svc.list_unlinked(db, [A])
    item = next(row for row in unlinked["items"] if row["dispatch_id"] == str(sealed.id))
    assert item["status"] == "PENDING_VEHICLE" and item["vehicle_no"] == "GJ-05ZZ-0042" and item["driver_name"] == "Ramesh"
    # Retry before the vehicle is in the master: a plain 409, nothing saved.
    refused = _error(svc.retry_attach, db, [A], sealed.id, TRANSPORT, {})
    assert refused.status_code == 409 and "GJ-05ZZ-0042 is not in the vehicle master yet" in refused.detail
    db.rollback()
    # Transport adds the vehicle; a plain Retry now finds it by number and opens its trip.
    tempo = vehicle(db, "GJ05ZZ0042", opening_odometer_km=5000)
    done = svc.retry_attach(db, [A], sealed.id, TRANSPORT, {})
    assert done["transport_link"]["status"] == "LINKED" and done["transport_link"]["vehicle_id"] == tempo["id"]
    assert done["trip"]["opening_km"] == 5000 and done["trip"]["driver_name"] == "Ramesh" and done["trip"]["challan_count"] == 1
    assert not any(row["dispatch_id"] == str(sealed.id) for row in svc.list_unlinked(db, [A])["items"])


def test_an_unlinked_challan_can_be_linked_to_a_picked_vehicle_starting_a_new_trip(db):
    tempo = vehicle(db)
    first, *_ = challan(db, {"mode": "COMPANY", "vehicle_id": tempo["id"], "driver_name": "Anil"})
    job = _sealable_job(db)
    sealed = _seal(db, job, {"mode": "COMPANY", "vehicle_no": "GJ01XX9999", "driver_name": "Anil"}, "pick-" + str(job.id))
    assert sealed.dispatch_snapshot["transport_link"]["status"] == "PENDING_VEHICLE"
    # The typed number was wrong: Transport picks the real tempo, which came back, so its open trip closes first.
    needs_km = _error(svc.retry_attach, db, [A], sealed.id, TRANSPORT, {"vehicle_id": tempo["id"], "trip_action": "NEW"})
    assert needs_km.status_code == 409 and "Type the closing km of" in needs_km.detail
    db.rollback()
    done = svc.retry_attach(db, [A], sealed.id, TRANSPORT, {"vehicle_id": tempo["id"], "trip_action": "NEW", "previous_closing_km": 68100})
    assert done["trip"]["opening_km"] == 68100 and done["transport_link"]["closed_trip_no"] == svc.get_trip(db, [A], first["trip_id"])["trip_no"]
    assert svc.get_trip(db, [A], first["trip_id"])["status"] == "CLOSED"


# ── Bounds: plain 422s, never a database overflow ───────────────────────────────────────────────
def test_oversized_numbers_and_impossible_dates_are_plain_422s(db, client):
    tempo = vehicle(db)
    trip = svc.create_manual_trip(db, A, {"purpose": "PICKUP", "mode": "COMPANY", "vehicle_id": tempo["id"], "driver_name": "Anil"}, TRANSPORT)
    checks = [
        ("POST", f"/transport/trips/{trip['id']}/close", {"opening_km": 67971, "closing_km": 1e12}, "closing km is too large"),
        ("POST", f"/transport/trips/{trip['id']}/close", {"opening_km": 67971, "closing_km": 68000, "toll": 1e15}, "toll / Fastag is too large"),
        ("POST", f"/transport/trips/{trip['id']}/close", {"opening_km": 67971, "closing_km": 68000, "helpers": 1e12}, "helpers"),
        ("POST", f"/transport/trips/{trip['id']}/close", {"opening_km": 67971, "closing_km": 79000, "confirm_long": True}, "more than 10,000"),
        ("POST", "/transport/fuel", {"vehicle_id": tempo["id"], "date": "2026-11-01", "qty": 1e9, "rate": 80}, "quantity is too large"),
        ("POST", "/transport/fuel", {"vehicle_id": tempo["id"], "date": "2999-11-01", "qty": 10, "rate": 80}, "Check the year"),
        ("POST", "/transport/fuel", {"vehicle_id": tempo["id"], "date": (svc.ist_today() + timedelta(days=3)).isoformat(), "qty": 10, "rate": 80}, "in the future"),
        ("POST", "/transport/fuel", {"vehicle_id": tempo["id"], "date": (svc.ist_today() - timedelta(days=800)).isoformat(), "qty": 10, "rate": 80}, "more than 2 years back"),
        ("POST", "/transport/vehicles", {"vehicle_no": "GJ01AA2222", "capacity_kg": 1e12}, "capacity is too large"),
        ("POST", "/transport/trips", {"purpose": "PICKUP", "mode": "TRANSPORTER", "vehicle_no": "GJ01AA3333", "driver_name": "X", "trip_date": "2999-01-01"}, "Check the year"),
        ("POST", "/transport/maintenance", {"vehicle_id": tempo["id"], "date": "2026-11-01", "type": "OTHER", "total_cost": 1e12}, "total cost is too large"),
        ("POST", "/transport/driver-payments", {"driver_id": str(driver(db).id), "date": "2026-11-01", "kind": "ADVANCE", "amount": 1e12}, "amount is too large"),
    ]
    for method, path, body, words in checks:
        response = client(method, path, ["Transport"], json=body)
        assert response.status_code == 422 and words in response.json()["detail"], (path, body, response.status_code, response.text)
    # A trip may not be dated before the vehicle's go-live reading.
    early = _error(svc.patch_trip, db, [A], trip["id"], {"trip_date": "2026-09-01"}, TRANSPORT)
    assert early.status_code == 422 and "before GJ-15AV-7527's go-live odometer reading on 1 Oct 2026" in early.detail
    db.rollback()
    # A challan typed with a far-off date still seals: its trip takes today.
    link, *_ = challan(db, {"mode": "TRANSPORTER", "transporter_name": "Shree", "vehicle_no": "GJ05AB7777", "driver_name": "R"}, on="2999-01-01")
    assert svc.get_trip(db, [A], link["trip_id"])["trip_date"] == svc.ist_today().isoformat()


# ── Tyres, service odometer, forklift days ──────────────────────────────────────────────────────
def test_a_back_dated_spare_change_cannot_rewrite_the_tyre_register(db):
    tempo = vehicle(db, "GJ15AV2020", opening_odometer_km=10000)
    svc.load_opening_tyres(db, [A], tempo["id"], [{"position": "FL", "serial_no": "OLD-FL", "fitted_on": "2026-11-01"}])
    base = {"vehicle_id": tempo["id"], "type": "SPARE_CHANGE", "total_cost": 6500}
    svc.create_maintenance(db, A, {**base, "date": "2026-11-20", "odometer_km": 12000, "parts": [{"spare_type": "TYRE", "position": "FL", "serial_no": "NEW-20"}]}, TRANSPORT)
    refused = _error(svc.create_maintenance, db, A, {**base, "date": "2026-11-10", "odometer_km": 11000,
                                                     "parts": [{"spare_type": "TYRE", "position": "FL", "serial_no": "MID-10"}]}, TRANSPORT)
    assert refused.status_code == 422 and refused.detail.startswith("Tyre position FL already has NEW-20 fitted since 20 Nov 2026 at 12,000 km")
    db.rollback()
    register = svc.vehicle_tyres(db, [A], tempo["id"])
    assert register["positions"][0]["serial_no"] == "NEW-20"
    assert [(row["serial_no"], row["removed_on"], row["km_run"]) for row in register["history"]] == [("OLD-FL", "2026-11-20", 2000)]


def test_a_low_service_odometer_is_flagged_and_next_service_counts_from_the_last_valid_one(db):
    tempo = vehicle(db, "GJ15AV3030", opening_odometer_km=60000, service_interval_km=5000)
    good = svc.create_maintenance(db, A, {"vehicle_id": tempo["id"], "type": "REGULAR_SERVICE", "date": "2026-11-05", "odometer_km": 61000, "total_cost": 1200}, TRANSPORT)
    assert good["flags"] == [] and not good["warnings"]
    typo = svc.create_maintenance(db, A, {"vehicle_id": tempo["id"], "type": "REGULAR_SERVICE", "date": "2026-11-20", "odometer_km": 5, "total_cost": 900}, TRANSPORT)
    assert typo["flags"] == ["ODOMETER_BELOW_PREVIOUS"] and "below the last known reading, 61,000 km" in typo["warnings"][0]
    due = svc.get_vehicle(db, [A], tempo["id"])["next_service"]
    assert due["due_km"] == 66000 and due["last_service_km"] == 61000 and due["last_service_date"] == "2026-11-20"


def test_forklift_tyres_show_days_fitted_and_use_the_meter_reading(db):
    forklift = vehicle(db, "Forklift 7", vehicle_type="FORKLIFT", fuel_type="DIESEL", opening_odometer_km=100)
    svc.create_maintenance(db, A, {"vehicle_id": forklift["id"], "type": "SPARE_CHANGE", "date": "2026-11-01", "odometer_km": 120, "total_cost": 100,
                                   "parts": [{"spare_type": "TYRE", "position": "FL", "serial_no": "FK-1"}]}, TRANSPORT)
    svc.create_fuel(db, A, {"vehicle_id": forklift["id"], "date": "2026-11-10", "qty": 5, "rate": 90, "odometer_km": 180}, TRANSPORT)
    register = svc.vehicle_tyres(db, [A], forklift["id"])
    fl = register["positions"][0]
    assert register["trip_capable"] is False and register["last_odometer_km"] == 180 and fl["km_run"] == 60
    assert fl["days_fitted"] == (svc.ist_today() - date(2026, 11, 1)).days
    life = svc.report_tyre_life(db, [A], None, None, forklift["id"])
    assert life["rows"][0]["days_fitted"] == fl["days_fitted"] and len({row["id"] for row in life["rows"]}) == len(life["rows"])


# ── Reminders: daily until expiry, weekly after ─────────────────────────────────────────────────
def test_an_expired_licence_is_reminded_weekly_not_daily(db):
    today = svc.ist_today()
    driver(db, "Dharmendra", licence_valid_till=(today - timedelta(days=2)).isoformat())
    driver(db, "Nathulal", licence_valid_till=(today + timedelta(days=5)).isoformat())

    def sent_on(days_later: int) -> list[str]:
        now = datetime.utcnow() + timedelta(days=days_later)
        before = {row[0] for row in db.execute(text("SELECT id FROM audit_outbox")).all()}
        svc.send_reminders(db, A, now)
        db.commit()
        rows = db.execute(text("SELECT id, body FROM audit_outbox")).all()
        return sorted(json.loads(body)["notify"]["title"].split(" of ")[1].split(" ")[0] for row_id, body in rows
                      if row_id not in before and "TRANSPORT_LICENCE_EXPIRY" in body)

    assert sent_on(0) == ["Dharmendra", "Nathulal"]
    assert sent_on(1) == ["Nathulal"]          # expired: not again the next day; still in time: daily
    assert sent_on(3) == ["Nathulal"]
    assert sent_on(7) == ["Dharmendra"]   # a week after its last one; Nathulal (expired on day 5) was last told on day 3
    assert sent_on(8) == []
    assert sent_on(10) == ["Nathulal"]


# ── Gate: goods-out with no open trip ───────────────────────────────────────────────────────────
def test_gate_goods_out_with_no_open_trip_is_recorded_once_a_day_and_drops_off_once_a_trip_exists(db):
    first = svc.record_gate_sighting(db, A, {"vehicle_no": "gj 05 xy 4321", "gate_entry_id": "g-1"}, {"sub": "watchman.test", "name": "Ramu"})
    again = svc.record_gate_sighting(db, A, {"vehicle_no": "GJ05XY4321"}, {"sub": "watchman.test"})
    assert first == {"matched": False, "recorded": True, "vehicle_no": "GJ-05XY-4321"} and again["recorded"] is False
    notices = [json.loads(body) for (body,) in db.execute(text("SELECT body FROM audit_outbox WHERE body LIKE '%TRANSPORT_GATE_NO_TRIP%'")).all()]
    assert len(notices) == 1 and notices[0]["notify"]["title"] == "Gate saw GJ-05XY-4321 go out with no open trip"
    assert notices[0]["notify"]["recipient_roles"] == ["Transport", "PlantManager"]
    listed = svc.list_gate_sightings(db, [A])
    assert [row["vehicle_no"] for row in listed["items"]] == ["GJ-05XY-4321"] and listed["items"][0]["seen_by"] == "Ramu"
    # A vehicle on an open trip is a match, not a sighting; once a trip exists for the sighted number it drops off.
    tempo = vehicle(db)
    challan(db, {"mode": "COMPANY", "vehicle_id": tempo["id"], "driver_name": "Anil"})
    assert svc.record_gate_sighting(db, A, {"vehicle_no": "GJ15AV7527"}, {"sub": "w"})["matched"] is True
    svc.create_manual_trip(db, A, {"purpose": "PICKUP", "mode": "TRANSPORTER", "vehicle_no": "GJ05XY4321", "driver_name": "R", "transporter_name": "T"}, TRANSPORT)
    assert svc.list_gate_sightings(db, [A])["total"] == 0


# ── Final fix round (29 Nov 2026): N-E zero-km close, N-F legacy open trips, tyre km from any meter ──
def test_a_repeated_start_new_trip_with_the_same_km_is_refused_and_the_close_form_needs_a_tick(db):
    tempo = vehicle(db, "GJ15AV4040", opening_odometer_km=3000)
    first, *_ = challan(db, {"mode": "COMPANY", "vehicle_id": tempo["id"], "driver_name": "Anil"})
    second, *_ = challan(db, {"mode": "COMPANY", "vehicle_id": tempo["id"], "driver_name": "Anil", "trip_action": "NEW", "previous_closing_km": 3100})
    opened = svc.get_trip(db, [A], second["trip_id"])
    assert opened["opening_km"] == 3100 and len(opened["challans"]) == 1
    # The same km again from the next challan: refused in words, nothing closes.
    again = _error(challan, db, {"mode": "COMPANY", "vehicle_id": tempo["id"], "driver_name": "Anil", "trip_action": "NEW", "previous_closing_km": 3100})
    assert again.status_code == 422 and again.detail.startswith(f"Type the km the vehicle shows now; {opened['trip_no']} started at 3,100 km")
    db.rollback()
    assert svc.get_trip(db, [A], second["trip_id"])["status"] == "OPEN"
    # The close form: 0 km on a trip with a challan needs "The vehicle did not move".
    refused = _error(svc.close_trip, db, [A], second["trip_id"], {"opening_km": 3100, "closing_km": 3100}, TRANSPORT)
    assert refused.status_code == 422 and "The vehicle did not move" in refused.detail and "started at 3,100 km" in refused.detail
    db.rollback()
    closed = svc.close_trip(db, [A], second["trip_id"], {"opening_km": 3100, "closing_km": 3100, "confirm_no_move": True}, TRANSPORT)
    assert closed["status"] == "CLOSED" and closed["actual_km"] == 0
    # A manual trip with no challan may still close at 0 km without a tick.
    empty = svc.create_manual_trip(db, A, {"purpose": "OTHER", "mode": "COMPANY", "vehicle_id": tempo["id"], "driver_name": "Anil"}, TRANSPORT)
    assert svc.close_trip(db, [A], empty["id"], {"opening_km": 3100, "closing_km": 3100}, TRANSPORT)["status"] == "CLOSED"
    # A closed-trip edit that leaves the km alone does not ask again.
    edited = svc.patch_trip(db, [A], second["trip_id"], {"opening_km": 3100, "closing_km": 3100, "toll": 50, "reason": "toll slip found"}, MANAGER)
    assert edited["toll"] == 50
    assert first["trip_id"] != second["trip_id"]


def test_two_legacy_open_trips_on_one_vehicle_can_each_be_closed_with_real_km(db):
    from src.models_transport import TransportTrip
    tempo = vehicle(db, "GJ15AV5050", opening_odometer_km=5000)
    older = svc.create_manual_trip(db, A, {"purpose": "PICKUP", "mode": "COMPANY", "vehicle_id": tempo["id"], "driver_name": "Anil"}, TRANSPORT)
    # The pre-fix build could leave a second open trip on the vehicle; the index is dropped to recreate that data.
    db.execute(text("DROP INDEX IF EXISTS uq_transport_trips_one_open_per_vehicle"))
    newer = TransportTrip(plant_id=A, trip_no="TR/26/9998", mode="COMPANY", purpose="OTHER", status="OPEN", vehicle_id=uuid.UUID(tempo["id"]),
                          vehicle_no=tempo["vehicle_no"], vehicle_key="GJ15AV5050", trip_date=svc.ist_today(), opened_at=svc.now_utc(),
                          opening_km=5000, flags=[], history=[])
    db.add(newer)
    db.flush()
    closed = svc.close_trip(db, [A], older["id"], {"opening_km": 5000, "closing_km": 5120}, TRANSPORT)
    assert closed["status"] == "CLOSED" and closed["actual_km"] == 120
    svc.patch_trip(db, [A], str(newer.id), {"opening_km": 5120}, TRANSPORT)
    assert svc.close_trip(db, [A], str(newer.id), {"opening_km": 5120, "closing_km": 5200}, TRANSPORT)["actual_km"] == 80
    db.rollback()


def test_a_failed_one_open_trip_index_is_a_warning_not_a_failed_boot(caplog):
    from unittest.mock import MagicMock
    from src.transport_schema import ensure_transport_schema
    calls = {"n": 0}

    def execute(statement, *args, **kwargs):
        calls["n"] += 1
        if "CREATE UNIQUE INDEX" in str(statement):
            raise RuntimeError("could not create unique index: a concurrent start")
        result = MagicMock()
        result.fetchall.return_value = []
        return result

    connection = MagicMock()
    connection.execute.side_effect = execute
    engine_stub = MagicMock()
    engine_stub.begin.return_value.__enter__.return_value = connection
    with caplog.at_level("WARNING"):
        ensure_transport_schema(engine_stub)
    assert "one-open-trip index not added" in caplog.text and "locking the vehicle row" in caplog.text


def test_tyre_km_run_on_a_trip_vehicle_uses_the_service_odometer_before_trips_are_logged(db):
    tempo = vehicle(db, "GJ15AV6060", opening_odometer_km=10000)
    svc.create_maintenance(db, A, {"vehicle_id": tempo["id"], "type": "SPARE_CHANGE", "date": "2026-11-01", "odometer_km": 12000, "total_cost": 6500,
                                   "parts": [{"spare_type": "TYRE", "position": "FL", "serial_no": "T-12K"}]}, TRANSPORT)
    assert svc.vehicle_tyres(db, [A], tempo["id"])["positions"][0]["km_run"] == 0
    svc.create_fuel(db, A, {"vehicle_id": tempo["id"], "date": "2026-11-10", "qty": 10, "rate": 80, "odometer_km": 12450}, TRANSPORT)
    register = svc.vehicle_tyres(db, [A], tempo["id"])
    assert register["last_odometer_km"] == 12450 and register["positions"][0]["km_run"] == 450
    # A lower (flagged) fill does not pull it back.
    svc.create_fuel(db, A, {"vehicle_id": tempo["id"], "date": "2026-11-12", "qty": 10, "rate": 80, "odometer_km": 1245}, TRANSPORT)
    assert svc.vehicle_tyres(db, [A], tempo["id"])["positions"][0]["km_run"] == 450
    life = svc.report_tyre_life(db, [A], None, None, tempo["id"])
    assert next(row for row in life["rows"] if row["serial_no"] == "T-12K")["km_run"] == 450
