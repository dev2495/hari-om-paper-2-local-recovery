"""Transport & vehicle maintenance API (R3, 29 Nov 2026); contract in orchestration/TRANSPORT_CONTRACT.md.

The BFF proxies ``/api/transport/*`` here. Writes need one concrete plant (``X-Plant-ID``); reads accept the
Owner / Admin "All plants" view. The rules and the report maths live in ``src/services/transport.py``.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, Query
from sqlalchemy.orm import Session

from ..database import get_db
from ..models_transport import TransportDriver, TransportFuelStation, TransportTransporter
from ..services import transport as svc
from ..utils.auth import get_current_plant, get_current_plant_scope, require_role

router = APIRouter(prefix="/transport", tags=["transport"])

master_read = require_role(svc.MASTER_READ_ROLES)
master_write = require_role(svc.MASTER_WRITE_ROLES)
trip_read = require_role(svc.TRIP_READ_ROLES)
trip_write = require_role(svc.TRIP_ROLES)
match_read = require_role(svc.MATCH_ROLES)
cost_read = require_role(svc.COST_READ_ROLES)
cost_write = require_role(svc.COST_ROLES)
report_read = require_role(svc.REPORT_ROLES)


def _active(value: Optional[str]) -> Optional[bool]:
    if value in (None, "", "all", "ALL"):
        return None
    return svc.parse_bool(value)


def _range(start: Optional[str], end: Optional[str]) -> tuple[date, date]:
    return svc.default_range(svc.parse_date(start, "'from' date"), svc.parse_date(end, "'to' date"))


# ── Vehicles ────────────────────────────────────────────────────────────────────────────────────
@router.get("/vehicles")
def list_vehicles(active: Optional[str] = None, type: Optional[str] = None, q: Optional[str] = None, db: Session = Depends(get_db),
                  scope: dict = Depends(get_current_plant_scope), user: dict = Depends(master_read)):
    return svc.list_vehicles(db, svc.scope_plants(scope), active=_active(active), vehicle_type=type, q=q)


@router.post("/vehicles")
def create_vehicle(body: dict = Body(default_factory=dict), db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                   user: dict = Depends(master_write)):
    return svc.create_vehicle(db, plant_id, body, user)


@router.get("/vehicles/{vehicle_id}")
def get_vehicle(vehicle_id: str, db: Session = Depends(get_db), scope: dict = Depends(get_current_plant_scope), user: dict = Depends(master_read)):
    return svc.get_vehicle(db, svc.scope_plants(scope), vehicle_id)


@router.patch("/vehicles/{vehicle_id}")
def update_vehicle(vehicle_id: str, body: dict = Body(default_factory=dict), db: Session = Depends(get_db),
                   plant_id: str = Depends(get_current_plant), user: dict = Depends(master_write)):
    return svc.update_vehicle(db, [plant_id], vehicle_id, body)


@router.get("/vehicles/{vehicle_id}/open-trip")
def vehicle_open_trip(vehicle_id: str, db: Session = Depends(get_db), scope: dict = Depends(get_current_plant_scope),
                      user: dict = Depends(master_read)):
    return svc.vehicle_open_trip(db, svc.scope_plants(scope), vehicle_id)


@router.get("/vehicles/{vehicle_id}/tyres")
def vehicle_tyres(vehicle_id: str, db: Session = Depends(get_db), scope: dict = Depends(get_current_plant_scope), user: dict = Depends(master_read)):
    return svc.vehicle_tyres(db, svc.scope_plants(scope), vehicle_id)


@router.post("/vehicles/{vehicle_id}/tyres/opening")
def load_opening_tyres(vehicle_id: str, body: Any = Body(None), db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                       user: dict = Depends(master_write)):
    items = body.get("items") if isinstance(body, dict) else body
    return svc.load_opening_tyres(db, [plant_id], vehicle_id, items)


# ── Drivers, transporters, fuel stations ────────────────────────────────────────────────────────
def _simple_list(db: Session, model, plants: list[str], active: Optional[bool], q: Optional[str], payload):
    query = db.query(model).filter(model.plant_id.in_(plants))
    if active is not None:
        query = query.filter(model.active.is_(active))
    if q and q.strip():
        query = query.filter(model.name.ilike(f"%{q.strip()}%"))
    rows = query.order_by(model.active.desc(), model.name.asc()).all()
    items = payload(db, rows) if payload is svc.station_payloads else [payload(row) for row in rows]
    return {"items": items, "total": len(rows)}


def _simple_get(db: Session, model, plants: list[str], row_id: str, what: str):
    row = db.query(model).filter(model.id == svc.parse_uuid(row_id, what, required=True), model.plant_id.in_(plants)).first()
    if not row:
        raise svc.refuse(404, f"This {what} is not in this plant's list.")
    return row


@router.get("/drivers")
def list_drivers(active: Optional[str] = None, q: Optional[str] = None, db: Session = Depends(get_db),
                 scope: dict = Depends(get_current_plant_scope), user: dict = Depends(master_read)):
    return _simple_list(db, TransportDriver, svc.scope_plants(scope), _active(active), q, svc.driver_payload)


@router.post("/drivers")
def create_driver(body: dict = Body(default_factory=dict), db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                  user: dict = Depends(master_write)):
    row = TransportDriver(plant_id=plant_id)
    svc.apply_driver_fields(row, body, creating=True)
    db.add(row)
    db.commit()
    return svc.driver_payload(row)


@router.get("/drivers/{driver_id}")
def get_driver(driver_id: str, db: Session = Depends(get_db), scope: dict = Depends(get_current_plant_scope), user: dict = Depends(master_read)):
    return svc.driver_payload(_simple_get(db, TransportDriver, svc.scope_plants(scope), driver_id, "driver"))


@router.patch("/drivers/{driver_id}")
def update_driver(driver_id: str, body: dict = Body(default_factory=dict), db: Session = Depends(get_db),
                  plant_id: str = Depends(get_current_plant), user: dict = Depends(master_write)):
    row = _simple_get(db, TransportDriver, [plant_id], driver_id, "driver")
    svc.apply_driver_fields(row, body, creating=False)
    db.commit()
    return svc.driver_payload(row)


@router.get("/transporters")
def list_transporters(active: Optional[str] = None, q: Optional[str] = None, db: Session = Depends(get_db),
                      scope: dict = Depends(get_current_plant_scope), user: dict = Depends(master_read)):
    return _simple_list(db, TransportTransporter, svc.scope_plants(scope), _active(active), q,
                        lambda row: svc._simple_payload(row, svc.TRANSPORTER_FIELDS))


@router.post("/transporters")
def create_transporter(body: dict = Body(default_factory=dict), db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                       user: dict = Depends(master_write)):
    row = TransportTransporter(plant_id=plant_id)
    svc.apply_transporter_fields(row, body, creating=True)
    db.add(row)
    db.commit()
    return svc._simple_payload(row, svc.TRANSPORTER_FIELDS)


@router.patch("/transporters/{transporter_id}")
def update_transporter(transporter_id: str, body: dict = Body(default_factory=dict), db: Session = Depends(get_db),
                       plant_id: str = Depends(get_current_plant), user: dict = Depends(master_write)):
    row = _simple_get(db, TransportTransporter, [plant_id], transporter_id, "transporter")
    svc.apply_transporter_fields(row, body, creating=False)
    db.commit()
    return svc._simple_payload(row, svc.TRANSPORTER_FIELDS)


@router.get("/fuel-stations")
def list_fuel_stations(active: Optional[str] = None, q: Optional[str] = None, db: Session = Depends(get_db),
                       scope: dict = Depends(get_current_plant_scope), user: dict = Depends(master_read)):
    return _simple_list(db, TransportFuelStation, svc.scope_plants(scope), _active(active), q, svc.station_payloads)


@router.post("/fuel-stations")
def create_fuel_station(body: dict = Body(default_factory=dict), db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                        user: dict = Depends(master_write)):
    row = TransportFuelStation(plant_id=plant_id)
    svc.apply_station_fields(row, body, creating=True)
    db.add(row)
    db.commit()
    return svc.station_payloads(db, [row])[0]


@router.patch("/fuel-stations/{station_id}")
def update_fuel_station(station_id: str, body: dict = Body(default_factory=dict), db: Session = Depends(get_db),
                        plant_id: str = Depends(get_current_plant), user: dict = Depends(master_write)):
    row = _simple_get(db, TransportFuelStation, [plant_id], station_id, "fuel station")
    svc.apply_station_fields(row, body, creating=False)
    db.commit()
    return svc.station_payloads(db, [row])[0]


@router.get("/fuel-stations/{station_id}/ledger")
def fuel_station_ledger(station_id: str, start: Optional[str] = Query(None, alias="from"), end: Optional[str] = Query(None, alias="to"),
                        db: Session = Depends(get_db), scope: dict = Depends(get_current_plant_scope), user: dict = Depends(cost_read)):
    row = _simple_get(db, TransportFuelStation, svc.scope_plants(scope), station_id, "fuel station")
    return svc.station_ledger(db, row, svc.parse_date(start, "'from' date"), svc.parse_date(end, "'to' date"))


@router.post("/fuel-stations/{station_id}/payments")
def fuel_station_payment(station_id: str, body: dict = Body(default_factory=dict), db: Session = Depends(get_db),
                         plant_id: str = Depends(get_current_plant), user: dict = Depends(cost_write)):
    return svc.create_station_payment(db, [plant_id], station_id, body, user)


# ── Trips ───────────────────────────────────────────────────────────────────────────────────────
@router.get("/trips")
def list_trips(status: Optional[str] = None, vehicle_id: Optional[str] = None, mode: Optional[str] = None, purpose: Optional[str] = None,
               start: Optional[str] = Query(None, alias="from"), end: Optional[str] = Query(None, alias="to"), q: Optional[str] = None,
               awaiting_km: Optional[str] = None, expenses_pending: Optional[str] = None, limit: int = 200, offset: int = 0,
               db: Session = Depends(get_db), scope: dict = Depends(get_current_plant_scope), user: dict = Depends(trip_read)):
    return svc.list_trips(db, svc.scope_plants(scope), status=status, vehicle_id=vehicle_id, mode=mode, purpose=purpose,
                          start=svc.parse_date(start, "'from' date"), end=svc.parse_date(end, "'to' date"), q=q,
                          awaiting_km=svc.parse_bool(awaiting_km), limit=limit, offset=offset,
                          expenses_pending=svc.parse_bool(expenses_pending))


@router.get("/trips/unlinked")
def unlinked_challans(db: Session = Depends(get_db), scope: dict = Depends(get_current_plant_scope), user: dict = Depends(trip_read)):
    """Sealed challans whose trip link failed or waits for a vehicle not in the master (review 29 Nov 2026, M4)."""
    return svc.list_unlinked(db, svc.scope_plants(scope))


@router.get("/gate-sightings")
def gate_sightings(days: int = 2, db: Session = Depends(get_db), scope: dict = Depends(get_current_plant_scope), user: dict = Depends(trip_read)):
    return svc.list_gate_sightings(db, svc.scope_plants(scope), days)


@router.post("/gate-sightings")
def record_gate_sighting(body: dict = Body(default_factory=dict), db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                         user: dict = Depends(match_read)):
    """Called by the BFF after the gate saves goods-out: a vehicle with no open trip is kept and told once a day."""
    return svc.record_gate_sighting(db, plant_id, body, user)


@router.get("/trips/match")
def match_trips(vehicle_no: Optional[str] = None, db: Session = Depends(get_db), scope: dict = Depends(get_current_plant_scope),
                user: dict = Depends(match_read)):
    return svc.match_trips(db, svc.scope_plants(scope), vehicle_no)


@router.post("/trips")
def create_trip(body: dict = Body(default_factory=dict), db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                user: dict = Depends(trip_write)):
    return svc.create_manual_trip(db, plant_id, body, user)


@router.post("/trips/attach-dispatch/{dispatch_id}")
def attach_dispatch(dispatch_id: str, body: Any = Body(None), db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                    user: dict = Depends(trip_write)):
    """Retry, or link with {vehicle_id, trip_action: JOIN|NEW, previous_closing_km, previous_confirm_long} (Unlinked challans)."""
    return svc.retry_attach(db, [plant_id], dispatch_id, user, body if isinstance(body, dict) else {})


@router.get("/trips/{trip_id}")
def get_trip(trip_id: str, db: Session = Depends(get_db), scope: dict = Depends(get_current_plant_scope), user: dict = Depends(trip_read)):
    return svc.get_trip(db, svc.scope_plants(scope), trip_id)


@router.patch("/trips/{trip_id}")
def patch_trip(trip_id: str, body: dict = Body(default_factory=dict), db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
               user: dict = Depends(trip_write)):
    return svc.patch_trip(db, [plant_id], trip_id, body, user)


@router.post("/trips/{trip_id}/close")
def close_trip(trip_id: str, body: dict = Body(default_factory=dict), db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
               user: dict = Depends(trip_write)):
    return svc.close_trip(db, [plant_id], trip_id, body, user)


@router.post("/trips/{trip_id}/void")
def void_trip(trip_id: str, body: dict = Body(default_factory=dict), db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
              user: dict = Depends(trip_write)):
    return svc.void_trip(db, [plant_id], trip_id, body, user)


# ── Fuel ────────────────────────────────────────────────────────────────────────────────────────
@router.get("/fuel")
def list_fuel(vehicle_id: Optional[str] = None, station_id: Optional[str] = None, start: Optional[str] = Query(None, alias="from"),
              end: Optional[str] = Query(None, alias="to"), db: Session = Depends(get_db), scope: dict = Depends(get_current_plant_scope),
              user: dict = Depends(cost_read)):
    return svc.list_fuel(db, svc.scope_plants(scope), vehicle_id=vehicle_id, station_id=station_id,
                         start=svc.parse_date(start, "'from' date"), end=svc.parse_date(end, "'to' date"))


@router.post("/fuel")
def create_fuel(body: dict = Body(default_factory=dict), db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                user: dict = Depends(cost_write)):
    return svc.create_fuel(db, plant_id, body, user)


@router.patch("/fuel/{entry_id}")
def update_fuel(entry_id: str, body: dict = Body(default_factory=dict), db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                user: dict = Depends(cost_write)):
    return svc.update_fuel(db, [plant_id], entry_id, body)


@router.post("/fuel/{entry_id}/void")
def void_fuel(entry_id: str, body: dict = Body(default_factory=dict), db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
              user: dict = Depends(cost_write)):
    return svc.void_fuel(db, [plant_id], entry_id, body)


# ── Maintenance ─────────────────────────────────────────────────────────────────────────────────
@router.get("/maintenance")
def list_maintenance(vehicle_id: Optional[str] = None, type: Optional[str] = None, start: Optional[str] = Query(None, alias="from"),
                     end: Optional[str] = Query(None, alias="to"), db: Session = Depends(get_db), scope: dict = Depends(get_current_plant_scope),
                     user: dict = Depends(cost_read)):
    return svc.list_maintenance(db, svc.scope_plants(scope), vehicle_id=vehicle_id, event_type=type,
                                start=svc.parse_date(start, "'from' date"), end=svc.parse_date(end, "'to' date"))


@router.post("/maintenance")
def create_maintenance(body: dict = Body(default_factory=dict), db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                       user: dict = Depends(cost_write)):
    return svc.create_maintenance(db, plant_id, body, user)


@router.patch("/maintenance/{event_id}")
def update_maintenance(event_id: str, body: dict = Body(default_factory=dict), db: Session = Depends(get_db),
                       plant_id: str = Depends(get_current_plant), user: dict = Depends(cost_write)):
    return svc.update_maintenance(db, [plant_id], event_id, body)


@router.post("/maintenance/{event_id}/void")
def void_maintenance(event_id: str, body: dict = Body(default_factory=dict), db: Session = Depends(get_db),
                     plant_id: str = Depends(get_current_plant), user: dict = Depends(cost_write)):
    return svc.void_maintenance(db, [plant_id], event_id, body)


# ── Driver pay ──────────────────────────────────────────────────────────────────────────────────
@router.get("/driver-pay")
def driver_pay(month: Optional[str] = None, db: Session = Depends(get_db), scope: dict = Depends(get_current_plant_scope),
               user: dict = Depends(cost_read)):
    return svc.driver_pay(db, svc.scope_plants(scope), month)


@router.get("/driver-payments")
def list_driver_payments(driver_id: Optional[str] = None, month: Optional[str] = None, db: Session = Depends(get_db),
                         scope: dict = Depends(get_current_plant_scope), user: dict = Depends(cost_read)):
    return svc.list_driver_payments(db, svc.scope_plants(scope), driver_id=driver_id, month=month)


@router.post("/driver-payments")
def create_driver_payment(body: dict = Body(default_factory=dict), db: Session = Depends(get_db), plant_id: str = Depends(get_current_plant),
                          user: dict = Depends(cost_write)):
    return svc.create_driver_payment(db, plant_id, body, user)


@router.post("/driver-payments/{payment_id}/void")
def void_driver_payment(payment_id: str, body: dict = Body(default_factory=dict), db: Session = Depends(get_db),
                        plant_id: str = Depends(get_current_plant), user: dict = Depends(cost_write)):
    return svc.void_driver_payment(db, [plant_id], payment_id, body)


# ── Reports ─────────────────────────────────────────────────────────────────────────────────────
@router.get("/reports/customer-cost")
def report_customer_cost(basis: str = "running", start: Optional[str] = Query(None, alias="from"), end: Optional[str] = Query(None, alias="to"),
                         db: Session = Depends(get_db), scope: dict = Depends(get_current_plant_scope), user: dict = Depends(report_read)):
    first, last = _range(start, end)
    return svc.report_customer_cost(db, svc.scope_plants(scope), first, last, basis)


@router.get("/reports/vehicle-monthly")
def report_vehicle_monthly(month: Optional[str] = None, start: Optional[str] = Query(None, alias="from"), db: Session = Depends(get_db),
                           scope: dict = Depends(get_current_plant_scope), user: dict = Depends(report_read)):
    if not month and start:
        month = svc.month_key(svc.parse_date(start, "'from' date"))
    return svc.report_vehicle_monthly(db, svc.scope_plants(scope), month)


@router.get("/reports/mileage")
def report_mileage(vehicle_id: Optional[str] = None, start: Optional[str] = Query(None, alias="from"), end: Optional[str] = Query(None, alias="to"),
                   db: Session = Depends(get_db), scope: dict = Depends(get_current_plant_scope), user: dict = Depends(report_read)):
    first, last = _range(start, end)
    return svc.report_mileage(db, svc.scope_plants(scope), first, last, vehicle_id)


@router.get("/reports/km")
def report_km(start: Optional[str] = Query(None, alias="from"), end: Optional[str] = Query(None, alias="to"), db: Session = Depends(get_db),
              scope: dict = Depends(get_current_plant_scope), user: dict = Depends(report_read)):
    first, last = _range(start, end)
    return svc.report_km(db, svc.scope_plants(scope), first, last)


@router.get("/reports/driver-benefit")
def report_driver_benefit(start: Optional[str] = Query(None, alias="from"), end: Optional[str] = Query(None, alias="to"),
                          db: Session = Depends(get_db), scope: dict = Depends(get_current_plant_scope), user: dict = Depends(report_read)):
    first, last = _range(start, end)
    return svc.report_driver_benefit(db, svc.scope_plants(scope), first, last)


@router.get("/reports/maintenance-history")
def report_maintenance_history(vehicle_id: Optional[str] = None, start: Optional[str] = Query(None, alias="from"),
                               end: Optional[str] = Query(None, alias="to"), db: Session = Depends(get_db),
                               scope: dict = Depends(get_current_plant_scope), user: dict = Depends(report_read)):
    first, last = _range(start, end)
    return svc.report_maintenance_history(db, svc.scope_plants(scope), first, last, vehicle_id)


@router.get("/reports/tyre-life")
def report_tyre_life(vehicle_id: Optional[str] = None, start: Optional[str] = Query(None, alias="from"), end: Optional[str] = Query(None, alias="to"),
                     db: Session = Depends(get_db), scope: dict = Depends(get_current_plant_scope), user: dict = Depends(report_read)):
    # Tyre life spans months: with no dates every tyre is listed; with dates, tyres on the vehicle during that period.
    return svc.report_tyre_life(db, svc.scope_plants(scope), svc.parse_date(start, "'from' date"), svc.parse_date(end, "'to' date"), vehicle_id)


@router.get("/reports/transporter-payable")
def report_transporter_payable(month: Optional[str] = None, start: Optional[str] = Query(None, alias="from"), db: Session = Depends(get_db),
                               scope: dict = Depends(get_current_plant_scope), user: dict = Depends(report_read)):
    if not month and start:
        month = svc.month_key(svc.parse_date(start, "'from' date"))
    return svc.report_transporter_payable(db, svc.scope_plants(scope), month)
