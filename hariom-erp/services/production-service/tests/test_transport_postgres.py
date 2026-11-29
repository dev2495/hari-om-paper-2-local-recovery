"""Transport module (R3, 29 Nov 2026) against an isolated PostgreSQL database.

Trips joined at seal, close checks, idempotent attach, a seal that survives an attach failure, spare change and the
tyre register, the report maths of the plan's worked example and the PDF's 10 km/L case, role refusals and plant
isolation.
"""
import os
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import jwt
import pytest
from fastapi import HTTPException

if "hardening_test" not in os.environ.get("DATABASE_URL", ""):
    pytest.skip("Requires isolated hardening_test PostgreSQL database", allow_module_level=True)

from src.database import Base, SessionLocal, engine  # noqa: E402
from src.services import transport as svc  # noqa: E402
import src.routers.dispatch  # noqa: E402,F401  loaded first so conftest can stand in for the plant / customer masters

A = "00000000-0000-0000-0000-0000000000a1"
B = "00000000-0000-0000-0000-0000000000b2"
OWNER = {"roles": ["Owner"], "sub": "owner.test", "allowed_plants": [A, B]}
TRANSPORT = {"roles": ["Transport"], "sub": "transport.test", "allowed_plants": [A]}
MANAGER = {"roles": ["PlantManager"], "sub": "pm.test", "allowed_plants": [A]}


@pytest.fixture
def db():
    from src import models_transport  # noqa: F401
    Base.metadata.create_all(engine)
    connection = engine.connect()
    transaction = connection.begin()
    session = SessionLocal(bind=connection, join_transaction_mode="create_savepoint")
    yield session
    session.close()
    transaction.rollback()
    connection.close()


def vehicle(db, number="GJ15AV7527", plant=A, **extra):
    body = {"vehicle_no": number, "vehicle_type": "TEMPO", "fuel_type": "CNG", "make": "Eicher", "opening_odometer_km": 67971,
            "opening_odometer_date": "2026-10-01", **extra}
    return svc.create_vehicle(db, plant, body, OWNER)


def driver(db, name="Anil Kumar", plant=A, **extra):
    from src.models_transport import TransportDriver
    row = TransportDriver(plant_id=plant)
    svc.apply_driver_fields(row, {"name": name, **extra}, creating=True)
    db.add(row)
    db.commit()
    return row


def challan(db, block, *, kg=1200, customer="Garden Silk Mills", on="2026-10-15", route_km=None, plant=A):
    dispatch = SimpleNamespace(id=uuid.uuid4())
    job = SimpleNamespace(id=uuid.uuid4(), plant_id=uuid.UUID(plant), sales_order_id=None, spec_snapshot={})
    snapshot = {"transport": block, "date": on, "challan_no": f"SO/26/10/{uuid.uuid4().hex[:4]}",
                "items": [{"net_weight": kg}], "customer": {"id": str(uuid.uuid4()), "name": customer, **({"route_km": route_km} if route_km else {})}}
    link = svc.attach_dispatch(db, dispatch=dispatch, job_card=job, snapshot=snapshot, user=OWNER)
    db.commit()
    return link, dispatch, job, snapshot


# ── Masters ─────────────────────────────────────────────────────────────────────────────────────
def test_vehicle_number_is_unique_per_plant_whatever_the_spelling(db):
    first = vehicle(db, "GJ-15AV-7527")
    assert first["vehicle_no"] == "GJ-15AV-7527" and first["fuel_unit"] == "kg"
    assert first["tyre_positions"] == ["FL", "FR", "RLO", "RLI", "RRO", "RRI", "STEPNEY"]
    with pytest.raises(HTTPException) as error:
        vehicle(db, "gj15av7527")
    assert error.value.status_code == 409 and error.value.detail == "GJ-15AV-7527 is already in this plant's vehicle list."
    assert vehicle(db, "GJ15AV7527", plant=B)["plant_id"] == B  # the other plant may hold the same number
    forklift = vehicle(db, "Forklift 1", vehicle_type="FORKLIFT", fuel_type="DIESEL")
    assert forklift["tyre_positions"] == ["FL", "FR", "RL", "RR"] and forklift["trip_capable"] is False


def test_plant_isolation_on_masters_and_trips(db):
    own = vehicle(db, "GJ15AX0621")
    other = vehicle(db, "GJ15AX1877", plant=B)
    assert [row["vehicle_no"] for row in svc.list_vehicles(db, [A], active=None, vehicle_type=None, q=None)["items"]] == ["GJ-15AX-0621"]
    with pytest.raises(HTTPException) as error:
        svc.get_vehicle(db, [A], other["id"])
    assert error.value.status_code == 404
    link, *_ = challan(db, {"mode": "COMPANY", "vehicle_id": other["id"], "driver_name": "Gorelal"}, plant=B)
    with pytest.raises(HTTPException):
        svc.get_trip(db, [A], link["trip_id"])
    assert svc.list_trips(db, [A], status="ALL", vehicle_id=None, mode=None, purpose=None, start=None, end=None, q=None, awaiting_km=False)["total"] == 0
    both = svc.list_vehicles(db, svc.scope_plants({"scope_all": True, "allowed_plants": [A, B]}), active=None, vehicle_type=None, q=None)
    assert both["total"] == 2
    # A challan of plant A cannot attach to plant B's vehicle.
    with pytest.raises(ValueError):
        challan(db, {"mode": "COMPANY", "vehicle_id": other["id"], "driver_name": "x"}, plant=A)
    assert own["plant_id"] == A


# ── Trips at seal ───────────────────────────────────────────────────────────────────────────────
def test_two_challans_on_one_vehicle_join_one_trip_and_new_starts_another(db):
    tempo = vehicle(db)
    anil = driver(db, phone="9800000012", default_incentive=150)
    first, *_ = challan(db, {"mode": "COMPANY", "vehicle_id": tempo["id"], "driver_id": str(anil.id), "helpers": 1})
    second, *_ = challan(db, {"mode": "COMPANY", "vehicle_id": tempo["id"], "driver_id": str(anil.id)}, kg=800, customer="Dodhia")
    assert first["status"] == "LINKED" and first["joined"] is False and second["joined"] is True
    assert first["trip_id"] == second["trip_id"]
    trip = svc.get_trip(db, [A], first["trip_id"])
    assert trip["trip_no"].startswith("TR/26/") and len(trip["trip_no"]) == 10
    assert trip["opening_km"] == 67971 and trip["driver_name"] == "Anil Kumar" and trip["driver_phone"] == "9800000012"
    assert trip["total_kg"] == 2000 and [c["net_kg"] for c in trip["challans"]] == [1200, 800]
    assert svc.vehicle_open_trip(db, [A], tempo["id"])["id"] == first["trip_id"]
    assert svc.get_vehicle(db, [A], tempo["id"])["open_trip"]["challan_count"] == 2
    # "Start a new trip instead" closes the open trip with the closing km typed on the challan (one open trip per
    # vehicle, review 29 Nov 2026) and opens the next one from that reading.
    third, *_ = challan(db, {"mode": "COMPANY", "vehicle_id": tempo["id"], "driver_id": str(anil.id), "trip_action": "NEW",
                             "previous_closing_km": 68246})
    assert third["trip_id"] != first["trip_id"] and third["joined"] is False and third["closed_trip_no"] == trip["trip_no"]
    closed = svc.get_trip(db, [A], first["trip_id"])
    assert closed["status"] == "CLOSED" and closed["closing_km"] == 68246 and "EXPENSES_PENDING" in closed["flags"]
    assert closed["incentive"] == 150  # pre-filled from the driver, as on the close form
    assert svc.get_trip(db, [A], third["trip_id"])["opening_km"] == 68246
    assert svc.match_trips(db, [A], "gj15av7527")["total"] == 1


def test_a_new_trip_from_the_challan_needs_the_closing_km_and_then_takes_expenses_without_a_reason(db):
    tempo = vehicle(db)
    first, *_ = challan(db, {"mode": "COMPANY", "vehicle_id": tempo["id"], "driver_name": "Anil"})
    with pytest.raises(ValueError, match="Type the closing km of"):
        challan(db, {"mode": "COMPANY", "vehicle_id": tempo["id"], "driver_name": "Anil", "trip_action": "NEW"})
    db.rollback()
    with pytest.raises(HTTPException) as error:
        challan(db, {"mode": "COMPANY", "vehicle_id": tempo["id"], "driver_name": "Anil", "trip_action": "NEW", "previous_closing_km": 67000})
    assert error.value.status_code == 422 and error.value.detail.startswith("Closing km 67,000 is less than opening km 67,971")
    db.rollback()
    second, *_ = challan(db, {"mode": "COMPANY", "vehicle_id": tempo["id"], "driver_name": "Anil", "trip_action": "NEW", "previous_closing_km": 68031})
    assert svc.get_trip(db, [A], second["trip_id"])["opening_km"] == 68031
    # Transport adds the expenses of the trip closed from the challan, once, without a reason; km stay the plant head's.
    with pytest.raises(HTTPException) as error:
        svc.patch_trip(db, [A], first["trip_id"], {"closing_km": 68040}, TRANSPORT)
    assert error.value.status_code == 403
    db.rollback()
    added = svc.patch_trip(db, [A], first["trip_id"], {"toll": 80, "food": 150}, TRANSPORT)
    assert added["toll"] == 80 and "EXPENSES_PENDING" not in added["flags"] and added["history"][-1]["action"] == "EXPENSES_ADDED"
    with pytest.raises(HTTPException) as error:
        svc.patch_trip(db, [A], first["trip_id"], {"toll": 90}, TRANSPORT)
    assert error.value.status_code == 403


def test_joining_a_trip_opened_yesterday_flags_it(db):
    from src.models_transport import TransportTrip
    tempo = vehicle(db)
    link, *_ = challan(db, {"mode": "COMPANY", "vehicle_id": tempo["id"], "driver_name": "Anil Kumar"})
    trip = db.get(TransportTrip, uuid.UUID(link["trip_id"]))
    trip.opened_at = datetime.utcnow() - timedelta(days=1, hours=2)
    db.commit()
    again, *_ = challan(db, {"mode": "COMPANY", "vehicle_id": tempo["id"], "driver_name": "Anil Kumar"})
    payload = svc.get_trip(db, [A], again["trip_id"])
    assert again["trip_id"] == link["trip_id"]
    assert "PREVIOUS_DAY_OPEN" in payload["flags"] and "AWAITING_KM_24H" in payload["flags"]
    assert svc.list_trips(db, [A], status="OPEN", vehicle_id=None, mode=None, purpose=None, start=None, end=None, q=None,
                          awaiting_km=True)["total"] == 1
    # Awaiting km = open company / 2-4 wheeler trips without closing km; a transporter trip is not one of them.
    challan(db, {"mode": "TRANSPORTER", "transporter_name": "Shree", "vehicle_no": "GJ05AB1234", "driver_name": "Ramesh"})
    listing = svc.list_trips(db, [A], status="OPEN", vehicle_id=None, mode=None, purpose=None, start=None, end=None, q=None, awaiting_km=True)
    assert listing["total"] == 1 and listing["counts"] == {"open": 2, "awaiting_km": 1, "over_24h": 1, "expenses_pending": 0}


def test_transporter_challans_same_day_share_a_trip_and_customer_pickup_closes_at_zero(db):
    today = svc.ist_today().isoformat()
    block = {"mode": "TRANSPORTER", "transporter_name": "Shree Logistics", "vehicle_no": "GJ05AB1234", "driver_name": "Ramesh", "lr_no": "LR-77"}
    one, *_ = challan(db, block, on=today)
    two, *_ = challan(db, {**block, "vehicle_no": "gj-05-ab-1234"}, on=today, kg=300)
    assert one["trip_id"] == two["trip_id"]
    pickup, *_ = challan(db, {"mode": "CUSTOMER_PICKUP", "vehicle_no": "MH04XY9999"}, on=today, kg=500, customer="Wellknown")
    trip = svc.get_trip(db, [A], pickup["trip_id"])
    assert trip["status"] == "CLOSED" and trip["mode"] == "CUSTOMER_PICKUP"
    assert trip["cost"]["running"] == 0 and trip["cost"]["full"] == 0 and trip["cost"]["per_kg_running"] == 0
    # The gate finds a pickup that left today.
    assert svc.match_trips(db, [A], "MH04XY9999")["total"] == 1
    report = svc.report_customer_cost(db, [A], date.fromisoformat(today), date.fromisoformat(today))
    wellknown = next(row for row in report["rows"] if row["customer_name"] == "Wellknown")
    assert wellknown["kg"] == 500 and wellknown["cost"] == 0 and wellknown["by_mode"]["pickup"]["kg"] == 500


def test_attach_is_idempotent_per_challan(db):
    from src.models_transport import TransportTripChallan
    tempo = vehicle(db)
    link, dispatch, job, snapshot = challan(db, {"mode": "COMPANY", "vehicle_id": tempo["id"], "driver_name": "Anil"})
    again = svc.attach_dispatch(db, dispatch=dispatch, job_card=job, snapshot=snapshot, user=OWNER)
    safe = svc.attach_safely(db, dispatch=dispatch, job_card=job, snapshot={**snapshot, "transport_link": link}, user=OWNER)
    db.commit()
    assert again["trip_id"] == link["trip_id"] and safe["transport_link"] == link
    assert db.query(TransportTripChallan).filter(TransportTripChallan.dispatch_id == dispatch.id).count() == 1


# ── Close ───────────────────────────────────────────────────────────────────────────────────────
def test_close_checks_km_and_flags_a_detour(db):
    tempo = vehicle(db)
    anil = driver(db, default_incentive=150)
    link, *_ = challan(db, {"mode": "COMPANY", "vehicle_id": tempo["id"], "driver_id": str(anil.id)}, route_km=100)
    trip_id = link["trip_id"]
    with pytest.raises(HTTPException) as error:
        svc.close_trip(db, [A], trip_id, {"opening_km": 67971, "closing_km": 67000}, TRANSPORT)
    assert error.value.status_code == 422 and error.value.detail.startswith("Closing km 67,000 is less than opening km 67,971")
    db.rollback()
    with pytest.raises(HTTPException) as error:
        svc.close_trip(db, [A], trip_id, {"opening_km": 67971, "closing_km": 69571}, TRANSPORT)
    assert error.value.status_code == 422 and "1,600" in error.value.detail and "Long trip" in error.value.detail
    db.rollback()
    closed = svc.close_trip(db, [A], trip_id, {"opening_km": 67971, "closing_km": 68246, "unloading": 200, "food": 200}, TRANSPORT)
    assert closed["status"] == "CLOSED" and closed["actual_km"] == 275 and closed["route_km"] == 200
    assert "KM_OVER_ROUTE" in closed["flags"] and closed["incentive"] == 150  # pre-filled from the driver
    assert closed["expenses_total"] == 550
    assert svc.get_vehicle(db, [A], tempo["id"])["last_odometer_km"] == 68246
    # The next trip opens where this one closed; a long trip passes once confirmed.
    nxt, *_ = challan(db, {"mode": "COMPANY", "vehicle_id": tempo["id"], "driver_id": str(anil.id)})
    assert svc.get_trip(db, [A], nxt["trip_id"])["opening_km"] == 68246
    long = svc.close_trip(db, [A], nxt["trip_id"], {"opening_km": 68300, "closing_km": 69900, "confirm_long": True}, TRANSPORT)
    assert long["actual_km"] == 1600 and long["unlogged_km_before"] == 54 and "OPENING_GAP" in long["flags"]


def test_closed_trip_edit_needs_plant_manager_and_a_reason(db):
    tempo = vehicle(db)
    link, *_ = challan(db, {"mode": "COMPANY", "vehicle_id": tempo["id"], "driver_name": "Anil"})
    svc.close_trip(db, [A], link["trip_id"], {"opening_km": 67971, "closing_km": 68000}, TRANSPORT)
    with pytest.raises(HTTPException) as error:
        svc.patch_trip(db, [A], link["trip_id"], {"toll": 120, "reason": "Fastag missed"}, TRANSPORT)
    assert error.value.status_code == 403
    db.rollback()
    with pytest.raises(HTTPException) as error:
        svc.patch_trip(db, [A], link["trip_id"], {"toll": 120}, MANAGER)
    assert error.value.status_code == 422
    db.rollback()
    edited = svc.patch_trip(db, [A], link["trip_id"], {"toll": 120, "reason": "Fastag missed"}, MANAGER)
    assert edited["toll"] == 120 and edited["history"][-1]["action"] == "EDITED_AFTER_CLOSE"
    with pytest.raises(HTTPException) as error:
        svc.void_trip(db, [A], link["trip_id"], {"reason": "mistake"}, MANAGER)
    assert error.value.status_code == 409  # it carries a challan


def test_transporter_trip_needs_freight_and_manual_trip_can_be_voided(db):
    trip = svc.create_manual_trip(db, A, {"purpose": "PICKUP", "mode": "TRANSPORTER", "vehicle_no": "GJ05AB1234",
                                          "transporter_name": "Shree Logistics", "driver_name": "Ramesh", "trip_date": "2026-10-20"}, TRANSPORT)
    with pytest.raises(HTTPException) as error:
        svc.close_trip(db, [A], trip["id"], {}, TRANSPORT)
    assert error.value.status_code == 422 and "freight" in error.value.detail
    db.rollback()
    closed = svc.close_trip(db, [A], trip["id"], {"freight_amount": 2500, "transporter_bill_no": "SL/118"}, TRANSPORT)
    assert closed["cost"]["running"] == 2500
    payable = svc.report_transporter_payable(db, [A], "2026-10")
    assert payable["rows"][0]["freight"] == 2500 and payable["rows"][0]["bills"][0]["bill_no"] == "SL/118"
    assert payable["rows"][0]["transporter_name"] == "Shree Logistics"
    other = svc.create_manual_trip(db, A, {"purpose": "SERVICE", "mode": "COMPANY", "vehicle_id": vehicle(db)["id"]}, TRANSPORT)
    assert svc.void_trip(db, [A], other["id"], {"reason": "Entered twice"}, TRANSPORT)["status"] == "VOID"


# ── Seal through dispatch ───────────────────────────────────────────────────────────────────────
def _sealable_job(db):
    from src.models import JobCard, PackingRecord, QualityInspection, SalesOrder, PLANT_A_UUID
    order = SalesOrder(customer_id=uuid.uuid4(), spec_id=uuid.uuid4(), order_qty=100, due_date=date.today())
    db.add(order); db.flush()
    job = JobCard(sales_order_id=order.id, spec_id=order.spec_id, planned_qty=100, released_qty=100, status="IN_PROGRESS",
                  current_stage="PACKING", plant_id=PLANT_A_UUID)
    db.add(job); db.flush()
    db.add(PackingRecord(job_card_id=job.id, total_packed_qty=100, fg_item_id=uuid.uuid4()))
    db.add(QualityInspection(plant_id=PLANT_A_UUID, job_card_id=job.id, stage_type="QC", status="PASS", readings={}))
    db.commit()
    return job


def _seal(db, job, block, request_id):
    from src.routers.dispatch import DispatchPayload, create_or_update_dispatch
    payload = DispatchPayload(job_card_id=job.id, status="SEALED", dispatch_qty=40, dispatch_request_id=request_id,
                              dispatch_snapshot={"items": [{"total_pcs": 40, "net_weight": 640}], "date": "2026-10-15",
                                                 "transport": block, "transporter": {"vehicle_no": "GJ-15AV-7527", "name": "Own vehicle"},
                                                 "customer": {"name": "Garden Silk Mills", "route_km": 135}})

    def inventory(**kwargs):
        return {**kwargs["snapshot"], "inventory_dispatch_transaction_id": str(uuid.uuid4()), "inventory_dispatch_status": "POSTED"}

    with patch("src.routers.dispatch._post_inventory_dispatch_if_needed", side_effect=inventory):
        return create_or_update_dispatch(payload, db, A, {"roles": ["Dispatch"], "token": "t", "sub": "dispatch.test"})


def test_seal_attaches_in_the_same_transaction_and_a_resend_does_not_attach_twice(db):
    from src.models_transport import TransportTripChallan
    tempo = vehicle(db)
    job = _sealable_job(db)
    block = {"mode": "COMPANY", "vehicle_id": tempo["id"], "driver_name": "Anil Kumar"}
    sealed = _seal(db, job, block, "seal-" + str(job.id))
    assert sealed.status == "SEALED"
    link = sealed.dispatch_snapshot["transport_link"]
    assert link["status"] == "LINKED"
    trip = svc.get_trip(db, [A], link["trip_id"])
    assert trip["route_km"] == 270 and trip["challans"][0]["net_kg"] == 640
    again = _seal(db, job, block, "seal-" + str(job.id))
    assert again.id == sealed.id
    assert db.query(TransportTripChallan).filter(TransportTripChallan.dispatch_id == sealed.id).count() == 1


def test_seal_never_fails_when_the_trip_cannot_be_attached_and_retry_links_it(db):
    tempo = vehicle(db)
    job = _sealable_job(db)
    with patch("src.services.transport.attach_dispatch", side_effect=RuntimeError("database hiccup")):
        sealed = _seal(db, job, {"mode": "COMPANY", "vehicle_id": tempo["id"], "driver_name": "Anil Kumar"}, "fail-" + str(job.id))
    assert sealed.status == "SEALED"
    assert sealed.dispatch_snapshot["transport_link"]["status"] == "FAILED"
    assert "database hiccup" in sealed.dispatch_snapshot["transport_link"]["error"]
    result = svc.retry_attach(db, [A], sealed.id, TRANSPORT)
    assert result["transport_link"]["status"] == "LINKED" and result["trip"]["challan_count"] == 1
    # A second retry finds the link and adds nothing.
    assert svc.retry_attach(db, [A], sealed.id, TRANSPORT)["trip"]["challan_count"] == 1


def test_seal_with_an_unknown_vehicle_still_seals(db):
    job = _sealable_job(db)
    sealed = _seal(db, job, {"mode": "COMPANY", "vehicle_id": str(uuid.uuid4()), "driver_name": "Anil"}, "ghost-" + str(job.id))
    assert sealed.status == "SEALED" and sealed.dispatch_snapshot["transport_link"]["status"] == "FAILED"
    assert "not in this plant's vehicle list" in sealed.dispatch_snapshot["transport_link"]["error"]


# ── Maintenance, tyres ──────────────────────────────────────────────────────────────────────────
def test_spare_change_needs_parts_with_serials_and_keeps_serials_as_typed(db):
    forklift = vehicle(db, "Forklift 1", vehicle_type="FORKLIFT", fuel_type="DIESEL", opening_odometer_km=None)
    base = {"vehicle_id": forklift["id"], "date": "2026-10-31", "type": "SPARE_CHANGE", "total_cost": 50593.22}
    with pytest.raises(HTTPException) as error:
        svc.create_maintenance(db, A, base, TRANSPORT)
    assert error.value.status_code == 422 and "at least one spare" in error.value.detail
    db.rollback()
    with pytest.raises(HTTPException) as error:
        svc.create_maintenance(db, A, {**base, "parts": [{"spare_type": "TYRE", "position": "FL"}]}, TRANSPORT)
    assert error.value.status_code == 422 and error.value.detail == "Type the serial number printed on spare 1."
    db.rollback()
    with pytest.raises(HTTPException) as error:
        svc.create_maintenance(db, A, {**base, "parts": [{"spare_type": "TYRE", "position": "RLO", "serial_no": "X"}]}, TRANSPORT)
    assert error.value.status_code == 422 and "not a tyre position" in error.value.detail
    db.rollback()
    event = svc.create_maintenance(db, A, {**base, "parts": [
        {"spare_type": "TYRE", "position": "FL", "serial_no": "00B17", "make": "HP", "qty": 1, "rate": 10889.83},
        {"spare_type": "TYRE", "position": "FR", "serial_no": "HP000058741", "qty": 1, "rate": 10889.83},
        {"spare_type": "TYRE", "position": "RL", "serial_no": "SP000078806", "rate": 14406.78},
        {"spare_type": "TYRE", "position": "RR", "serial_no": "SP000043754", "rate": 14406.78}]}, TRANSPORT)
    assert [part["serial_no"] for part in event["parts"]][0] == "00B17" and len(event["parts"]) == 4
    assert event["total_cost"] == 50593.22
    tyres = svc.vehicle_tyres(db, [A], forklift["id"])
    assert {row["position"]: row["serial_no"] for row in tyres["positions"]}["FL"] == "00B17"


def test_new_tyre_closes_the_old_one_with_its_km_run(db):
    tempo = vehicle(db, "GJ15AV2011", fuel_type="DIESEL", opening_odometer_km=60000)
    svc.load_opening_tyres(db, [A], tempo["id"], [{"position": "FL", "serial_no": "6015694424", "make": "Meena Tyre - MRF",
                                                  "fitted_on": "2024-11-09", "rate": 11050}])
    with pytest.raises(HTTPException) as error:
        svc.load_opening_tyres(db, [A], tempo["id"], [{"position": "FR", "serial_no": "1"}])
    assert error.value.status_code == 409
    db.rollback()
    svc.create_maintenance(db, A, {"vehicle_id": tempo["id"], "date": "2026-11-20", "type": "SPARE_CHANGE", "odometer_km": 68000,
                                   "total_cost": 11500, "parts": [{"spare_type": "TYRE", "position": "FL", "serial_no": "6099990001",
                                                                   "make": "Meena Tyre (MRF)", "rate": 11500, "removed_serial_no": "6015694424"}]}, TRANSPORT)
    tyres = svc.vehicle_tyres(db, [A], tempo["id"])
    assert tyres["positions"][0]["serial_no"] == "6099990001" and tyres["positions"][0]["fitted_km"] == 68000
    old = tyres["history"][0]
    assert old["serial_no"] == "6015694424" and old["removed_on"] == "2026-11-20" and old["km_run"] == 8000
    life = svc.report_tyre_life(db, [A], None, None)
    retired = next(row for row in life["rows"] if row["serial_no"] == "6015694424")
    assert retired["cost_per_1000km"] == 1381.25  # 11,050 / 8,000 km × 1000


# ── Reports ─────────────────────────────────────────────────────────────────────────────────────
def test_mileage_120_km_on_12_litres_is_10_km_per_litre(db):
    tempo = vehicle(db, "GJ15AV2167", fuel_type="DIESEL", opening_odometer_km=184474)
    trip = svc.create_manual_trip(db, A, {"purpose": "DELIVERY", "mode": "COMPANY", "vehicle_id": tempo["id"], "driver_name": "Sunil",
                                          "trip_date": "2026-10-05"}, TRANSPORT)
    svc.close_trip(db, [A], trip["id"], {"opening_km": 184474, "closing_km": 184594}, TRANSPORT)
    fill = svc.create_fuel(db, A, {"vehicle_id": tempo["id"], "date": "2026-10-05", "qty": 12, "rate": 90.5}, TRANSPORT)
    assert fill["amount"] == 1086 and fill["unit"] == "L"
    report = svc.report_mileage(db, [A], date(2026, 10, 1), date(2026, 10, 31), tempo["id"])
    assert report["rows"] == [{"vehicle_id": tempo["id"], "vehicle_no": "GJ-15AV-2167", "month": "2026-10", "km": 120.0, "fuel_qty": 12.0,
                               "unit": "L", "mileage": 10.0}]
    monthly = svc.report_vehicle_monthly(db, [A], "2026-10")
    row = next(item for item in monthly["rows"] if item["vehicle_no"] == "GJ-15AV-2167")
    assert row["km"] == 120 and row["mileage"] == 10 and row["fuel_cost"] == 1086 and row["cost_per_km"] == 9.05


def test_worked_example_rupees_per_kg(db):
    """275 km × ₹13.78 + ₹550 = ₹4,340 over 1,200 + 800 kg → ₹2.17/kg, ₹2,604 and ₹1,736 (plan, R3)."""
    tempo = vehicle(db)
    anil = driver(db, default_incentive=150)
    garden, *_ = challan(db, {"mode": "COMPANY", "vehicle_id": tempo["id"], "driver_id": str(anil.id)}, kg=1200, customer="Garden Silk Mills")
    challan(db, {"mode": "COMPANY", "vehicle_id": tempo["id"], "driver_id": str(anil.id)}, kg=800, customer="Dodhia")
    svc.close_trip(db, [A], garden["trip_id"], {"opening_km": 67971, "closing_km": 68246, "unloading": 200, "food": 200, "incentive": 150}, TRANSPORT)
    # The rest of the month: 725 km more, so the month is 1,000 km on ₹13,780 of CNG = ₹13.78/km.
    other = svc.create_manual_trip(db, A, {"purpose": "RETURN", "mode": "COMPANY", "vehicle_id": tempo["id"], "trip_date": "2026-10-20"}, TRANSPORT)
    svc.close_trip(db, [A], other["id"], {"opening_km": 68246, "closing_km": 68971}, TRANSPORT)
    svc.create_fuel(db, A, {"vehicle_id": tempo["id"], "date": "2026-10-10", "qty": 100, "rate": 82.16, "amount": 8216}, TRANSPORT)
    svc.create_fuel(db, A, {"vehicle_id": tempo["id"], "date": "2026-10-25", "qty": 67.722, "rate": 82.16, "amount": 5564}, TRANSPORT)
    trip = svc.get_trip(db, [A], garden["trip_id"])
    assert trip["cost"]["fuel_rate_km"] == 13.78
    assert trip["cost"]["running"] == 4339.5 and round(trip["cost"]["running"]) == 4340
    assert trip["cost"]["per_kg_running"] == 2.17
    report = svc.report_customer_cost(db, [A], date(2026, 10, 1), date(2026, 10, 31))
    rows = {row["customer_name"]: row for row in report["rows"]}
    assert rows["Garden Silk Mills"]["cost"] == 2603.7 and round(rows["Garden Silk Mills"]["cost"]) == 2604
    assert rows["Dodhia"]["cost"] == 1735.8 and round(rows["Dodhia"]["cost"]) == 1736
    assert rows["Garden Silk Mills"]["cost_per_kg"] == 2.17 and rows["Dodhia"]["cost_per_kg"] == 2.17
    assert report["totals"]["kg"] == 2000 and report["totals"]["cost"] == 4339.5
    assert any("no challan kg" in note for note in report["notes"])  # the 725 km return run stays on the vehicle
    # Full cost adds maintenance at ₹/km: ₹2,000 of service on 1,000 km = ₹2/km → 275 × 2 = ₹550 more.
    svc.create_maintenance(db, A, {"vehicle_id": tempo["id"], "date": "2026-10-28", "type": "REGULAR_SERVICE", "total_cost": 2000,
                                   "odometer_km": 68971}, TRANSPORT)
    full = svc.report_customer_cost(db, [A], date(2026, 10, 1), date(2026, 10, 31), basis="full")
    assert full["totals"]["cost"] == 4889.5
    pay = svc.driver_pay(db, [A], "2026-10")
    anil_row = next(row for row in pay["items"] if row["driver_name"] == "Anil Kumar")
    assert anil_row["trips"] == 1 and anil_row["incentive"] == 150 and anil_row["food"] == 200 and anil_row["total"] == 350


def test_fuel_rate_falls_back_to_the_latest_earlier_month_and_notes_it(db):
    tempo = vehicle(db, "GJ15AV0569", fuel_type="DIESEL", opening_odometer_km=271429, opening_odometer_date="2026-09-01")
    trip = svc.create_manual_trip(db, A, {"purpose": "DELIVERY", "mode": "COMPANY", "vehicle_id": tempo["id"], "trip_date": "2026-09-10"}, TRANSPORT)
    svc.close_trip(db, [A], trip["id"], {"opening_km": 271429, "closing_km": 271929}, TRANSPORT)
    svc.create_fuel(db, A, {"vehicle_id": tempo["id"], "date": "2026-09-12", "qty": 50, "rate": 100}, TRANSPORT)   # ₹5,000 / 500 km = ₹10/km
    svc.create_fuel(db, A, {"vehicle_id": tempo["id"], "date": "2026-10-03", "qty": 20, "rate": 100}, TRANSPORT)   # October: fuel, no km
    book = svc.RateBook(db)
    vehicle_id = uuid.UUID(tempo["id"])
    assert book.fuel_rate(vehicle_id, "2026-10") == Decimal("10")
    assert book.notes == ["GJ-15AV-0569 has no km in Oct 2026; its fuel ₹/km comes from Sep 2026."]
    assert book.fuel_rate(vehicle_id, "2026-08") == 0
    assert "its fuel cost is 0" in book.notes[-1]


def test_fuel_rules_station_account_and_ledger(db):
    tempo = vehicle(db)
    from src.models_transport import TransportFuelStation
    tanu = TransportFuelStation(plant_id=A)
    svc.apply_station_fields(tanu, {"name": "Tanu Motors", "has_account": True, "opening_balance": 1000}, creating=True)
    cash_only = TransportFuelStation(plant_id=A)
    svc.apply_station_fields(cash_only, {"name": "Roadside pump"}, creating=True)
    db.add_all([tanu, cash_only]); db.commit()
    with pytest.raises(HTTPException) as error:
        svc.create_fuel(db, A, {"vehicle_id": tempo["id"], "date": "2026-10-01", "qty": 0, "rate": 80}, TRANSPORT)
    assert error.value.detail == "The quantity must be more than 0."
    db.rollback()
    with pytest.raises(HTTPException) as error:
        svc.create_fuel(db, A, {"vehicle_id": tempo["id"], "date": "2026-10-01", "qty": 10, "rate": 80, "paid_by": "ACCOUNT",
                                "station_id": str(cash_only.id)}, TRANSPORT)
    assert error.value.status_code == 422
    db.rollback()
    svc.create_fuel(db, A, {"vehicle_id": tempo["id"], "date": "2026-10-01", "qty": 10, "rate": 82.16, "paid_by": "ACCOUNT",
                            "station_id": str(tanu.id), "odometer_km": 68000}, TRANSPORT)
    low = svc.create_fuel(db, A, {"vehicle_id": tempo["id"], "date": "2026-10-02", "qty": 5, "rate": 82.16, "odometer_km": 67900}, TRANSPORT)
    assert "ODOMETER_BELOW_PREVIOUS" in low["flags"] and low["warnings"]
    svc.create_station_payment(db, [A], tanu.id, {"date": "2026-10-05", "amount": 500, "ref": "NEFT 1"}, TRANSPORT)
    ledger = svc.station_ledger(db, tanu, None, None)
    assert [row["kind"] for row in ledger["rows"]] == ["FILL", "PAYMENT"]
    assert ledger["closing_balance"] == 1321.6  # 1,000 + 821.60 − 500
    voided = svc.void_fuel(db, [A], low["id"], {"reason": "Typed twice"})
    assert voided["status"] == "VOID"


# ── HTTP: role refusals ─────────────────────────────────────────────────────────────────────────
@pytest.fixture
def client(db):
    from fastapi.testclient import TestClient
    from src.database import get_db
    from src.main import app
    from src.security.jwt_handler import ALGORITHM, SECRET_KEY

    app.dependency_overrides[get_db] = lambda: db

    def call(method, path, roles, plant=A, **kwargs):
        token = jwt.encode({"sub": f"{roles[0].lower()}.test", "roles": roles, "allowed_plants": [A]}, SECRET_KEY, algorithm=ALGORITHM)
        return TestClient(app).request(method, path, headers={"Authorization": f"Bearer {token}", "X-Plant-ID": plant}, **kwargs)

    yield call
    app.dependency_overrides.pop(get_db, None)


def test_role_refusals_over_http(db, client):
    tempo = vehicle(db)
    assert client("POST", "/transport/vehicles", ["Dispatch"], json={"vehicle_no": "GJ01AA1111"}).status_code == 403
    assert client("POST", "/transport/vehicles", ["Transport"], json={"vehicle_no": "GJ01AA1111"}).status_code == 200
    assert client("GET", "/transport/vehicles", ["Watchman"]).status_code == 200
    assert client("GET", "/transport/fuel", ["Dispatch"]).status_code == 403
    assert client("POST", "/transport/fuel", ["Dispatch"], json={}).status_code == 403
    assert client("GET", "/transport/trips/match?vehicle_no=GJ15AV7527", ["Watchman"]).status_code == 200
    assert client("POST", "/transport/trips", ["Watchman"], json={"vehicle_id": tempo["id"]}).status_code == 403
    assert client("POST", "/transport/trips", ["Dispatch"], json={"vehicle_id": tempo["id"], "purpose": "SERVICE"}).status_code == 200
    assert client("GET", "/transport/reports/customer-cost", ["Accounts"]).status_code == 200
    assert client("GET", "/transport/vehicles", ["Accounts"]).status_code == 200  # report filter pickers
    assert client("GET", "/transport/drivers", ["Accounts"]).status_code == 200
    open_trip = client("GET", f"/transport/vehicles/{tempo['id']}/open-trip", ["Accounts"]).json()
    assert {"trip_no", "opened_at", "opening_km", "challans", "challan_count"} <= set(open_trip)
    assert client("GET", "/transport/reports/customer-cost", ["Dispatch"]).status_code == 403
    assert client("GET", "/transport/vehicles", ["Transport"], plant=B).status_code == 403  # not this user's plant
    bad = client("POST", "/transport/fuel", ["Transport"], json={"vehicle_id": tempo["id"], "date": "2026-10-01", "qty": "lots", "rate": 80})
    assert bad.status_code == 422 and bad.json() == {"detail": "The quantity must be a number."}


# ── Reminders and go-live seed ──────────────────────────────────────────────────────────────────
def test_daily_reminders_are_sent_once_per_item_per_day(db):
    import json as _json
    from sqlalchemy import text as _text
    from src.models_transport import TransportTrip
    today = svc.ist_today()
    tempo = vehicle(db, documents=[{"doc_type": "PUC", "number": "PUC-1", "valid_till": (today + timedelta(days=10)).isoformat()},
                                   {"doc_type": "INSURANCE", "number": "INS-1", "valid_till": (today + timedelta(days=200)).isoformat()}],
                    service_interval_km=5000, opening_odometer_km=60000)
    driver(db, "Nathulal", licence_valid_till=(today - timedelta(days=2)).isoformat())
    # GJ-15AV-7527's service is due: go-live 60,000 + 5,000 km, and a closed trip took it to 65,100.
    t2 = svc.create_manual_trip(db, A, {"purpose": "OTHER", "mode": "COMPANY", "vehicle_id": tempo["id"]}, TRANSPORT)
    svc.close_trip(db, [A], t2["id"], {"opening_km": 64000, "closing_km": 65100}, TRANSPORT)
    link, *_ = challan(db, {"mode": "COMPANY", "vehicle_id": tempo["id"], "driver_name": "Nathulal"})
    trip = db.get(TransportTrip, uuid.UUID(link["trip_id"]))
    trip.opened_at = datetime.utcnow() - timedelta(hours=30)
    db.commit()
    other = svc.create_manual_trip(db, A, {"purpose": "OTHER", "mode": "COMPANY", "vehicle_id": vehicle(db, "GJ15AX2916")["id"]}, TRANSPORT)
    svc.close_trip(db, [A], other["id"], {"opening_km": 67971, "closing_km": 68000}, TRANSPORT)
    sent = svc.send_reminders(db, A)
    db.commit()
    rows = [_json.loads(body) for (body,) in db.execute(_text("SELECT body FROM audit_outbox WHERE body LIKE '%TRANSPORT_%' AND body LIKE '%\"notify\"%'")).all()]
    kinds = sorted(row["event_type"] for row in rows)
    assert sent == 4 and kinds == ["TRANSPORT_DOCUMENT_EXPIRY", "TRANSPORT_LICENCE_EXPIRY", "TRANSPORT_SERVICE_DUE", "TRANSPORT_TRIP_OPEN_24H"]
    assert all(row["notify"]["recipient_roles"] == ["Transport", "PlantManager"] for row in rows)
    trip_notice = next(row for row in rows if row["event_type"] == "TRANSPORT_TRIP_OPEN_24H")
    assert trip_notice["notify"]["href"] == f"/transport/trips?trip={link['trip_id']}"
    assert svc.send_reminders(db, A) == 0  # the same day: nothing twice


def test_golive_example_previews_without_problems_and_saves_nothing(db):
    import importlib.util
    from pathlib import Path
    from src.models_transport import TransportVehicle
    tool = Path(__file__).resolve().parents[4] / "scripts" / "transport" / "seed_transport_golive.py"
    spec = importlib.util.spec_from_file_location("seed_transport_golive", tool)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    data = __import__("json").loads((tool.parent / "golive_example.json").read_text(encoding="utf-8"))
    report = module.run(data, A, apply=False)
    assert report["problems"] == [] and report["saved"] is False
    assert "vehicle GJ-15AV-7527" in report["created"] and "driver Anil Kumar" in report["created"]
    assert any("still" in line or "confirm" in line for line in module._confirm_rows(data))
    assert db.query(TransportVehicle).filter(TransportVehicle.plant_id == A).count() == 0
    # Serial numbers stay text: the leading zero of 0590282226 is kept.
    assert any(tyre["serial_no"] == "0590282226" for v in data["vehicles"] for tyre in v["tyres"])
