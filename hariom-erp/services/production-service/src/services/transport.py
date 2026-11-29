"""Transport & vehicle maintenance rules (R3, 29 Nov 2026; API contract orchestration/TRANSPORT_CONTRACT.md).

Masters (vehicles, drivers, transporters, fuel stations), trips (joined at challan seal), fuel, maintenance with the
tyre / battery register, driver pay, the cost reports and the daily reminders. Every row carries ``plant_id``; nothing
is deleted (void instead). Messages are plain sentences; 409 is a business refusal, 422 a validation error.

Cost formulas (contract "Reports"), per vehicle v and calendar month m:

- month_km(v,m)  = Σ actual_km of its CLOSED trips dated in m + Σ unlogged_km_before of those trips;
- fuel_cost(v,m) = Σ amount of its fuel entries dated in m; fuel_qty the Σ qty;
- fuel_rate_km   = fuel_cost ÷ month_km; when month_km = 0 the latest earlier month with both is used, else 0 + a note;
- fixed_cost     = Σ maintenance total_cost (every type) in m; fixed_rate_km = fixed_cost ÷ month_km, same fallback;
- company / 2-4 wheeler trip: running = actual_km × fuel_rate_km + expenses_total; full = running + actual_km × fixed_rate_km;
- transporter trip: running = full = freight + typed expenses; customer pickup: 0;
- a trip's cost is shared over its challans by net kg; a trip with 0 kg stays on the vehicle.

Decimals all the way; rounding to 2 places happens only when a number leaves this module.
"""
from __future__ import annotations

import re
import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Iterable, Optional
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import func, or_, text
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from ..models_transport import (
    DOC_TYPES,
    DRIVER_PAYMENT_KINDS,
    EXPENSE_CATEGORIES,
    FUEL_TYPES,
    MAINTENANCE_TYPES,
    PAID_BY,
    SPARE_TYPES,
    TRIP_MODES,
    TRIP_PURPOSES,
    VEHICLE_TYPES,
    TransportDriver,
    TransportDriverPayment,
    TransportFuelEntry,
    TransportFuelStation,
    TransportFuelStationPayment,
    TransportMaintenanceEvent,
    TransportMaintenancePart,
    TransportNoticeLog,
    TransportTransporter,
    TransportTrip,
    TransportTripChallan,
    TransportTyreFitment,
    TransportVehicle,
)

IST = ZoneInfo("Asia/Kolkata")
UTC = ZoneInfo("UTC")
ZERO = Decimal("0")
CENT = Decimal("0.01")
TENTH = Decimal("0.1")
LONG_TRIP_KM = Decimal("1500")
ROUTE_SLACK = Decimal("1.25")
OPEN_TRIP_HOURS = 24
EXPIRY_WARN_DAYS = 15

# ── Roles (contract "Roles"; Owner / Admin always pass in require_role) ───────────────────────
MASTER_WRITE_ROLES = ["PlantManager", "Transport"]
TRIP_ROLES = ["Transport", "Dispatch", "PlantManager"]
CLOSED_TRIP_EDIT_ROLES = {"Owner", "Admin", "PlantManager"}
COST_ROLES = ["Transport", "PlantManager"]
REPORT_ROLES = ["PlantManager", "Transport", "Accounts"]
MASTER_READ_ROLES = sorted({*MASTER_WRITE_ROLES, *TRIP_ROLES, *REPORT_ROLES, "Dispatch", "Store", "Watchman"})
TRIP_READ_ROLES = sorted({*TRIP_ROLES, *REPORT_ROLES, "Store"})
MATCH_ROLES = sorted({*TRIP_READ_ROLES, "Watchman"})
COST_READ_ROLES = sorted({*COST_ROLES, *REPORT_ROLES})

KM_TRACKED_MODES = ("COMPANY", "TWO_FOUR_WHEELER")
TRIP_CAPABLE = {"TEMPO", "TRUCK", "TWO_WHEELER", "FOUR_WHEELER", "OTHER"}
DEFAULT_POSITIONS = {
    "TEMPO": ["FL", "FR", "RLO", "RLI", "RRO", "RRI", "STEPNEY"],
    "TRUCK": ["FL", "FR", "RLO", "RLI", "RRO", "RRI", "STEPNEY"],
    "OTHER": ["FL", "FR", "RLO", "RLI", "RRO", "RRI", "STEPNEY"],
    "FOUR_WHEELER": ["FL", "FR", "RL", "RR", "STEPNEY"],
    "TWO_WHEELER": ["FRONT", "REAR"],
    "FORKLIFT": ["FL", "FR", "RL", "RR"],
}
FUEL_UNITS = {"DIESEL": "L", "PETROL": "L", "CNG": "kg", "ELECTRIC": "kWh", "NONE": None}
MODE_WORDS = {"COMPANY": "company vehicle", "TRANSPORTER": "transporter", "TWO_FOUR_WHEELER": "2/4-wheeler", "CUSTOMER_PICKUP": "customer pickup"}
DOC_WORDS = {"INSURANCE": "insurance", "PUC": "PUC", "FITNESS": "fitness certificate", "PERMIT": "permit", "ROAD_TAX": "road tax", "RC": "RC"}


# ── Small helpers ───────────────────────────────────────────────────────────────────────────────
def refuse(status: int, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail=message)


def now_utc() -> datetime:
    return datetime.utcnow()


def ist_today(now: Optional[datetime] = None) -> date:
    moment = now or datetime.utcnow()
    return moment.replace(tzinfo=UTC).astimezone(IST).date()


def ist_date_of(moment: Optional[datetime]) -> Optional[date]:
    if moment is None:
        return None
    return moment.replace(tzinfo=UTC).astimezone(IST).date() if moment.tzinfo is None else moment.astimezone(IST).date()


def fy_start_year(on: date) -> int:
    return on.year if on.month >= 4 else on.year - 1


def month_key(on: date) -> str:
    return on.strftime("%Y-%m")


def month_words(key: str) -> str:
    return datetime.strptime(key + "-01", "%Y-%m-%d").strftime("%b %Y")


def month_bounds(key: str) -> tuple[date, date]:
    try:
        first = datetime.strptime(str(key).strip() + "-01", "%Y-%m-%d").date()
    except ValueError as exc:
        raise refuse(422, "Month must look like 2026-11.") from exc
    following = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
    return first, following - timedelta(days=1)


def default_range(start: Optional[date], end: Optional[date]) -> tuple[date, date]:
    today = ist_today()
    first, last = month_bounds(month_key(today))
    start = start or first
    end = end or (last if start == first else max(start, last))
    if end < start:
        raise refuse(422, "The 'to' date is before the 'from' date.")
    return start, end


def dec(value: Any) -> Optional[Decimal]:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def money_out(value: Any) -> Optional[float]:
    number = dec(value)
    return None if number is None else float(number.quantize(CENT, rounding=ROUND_HALF_UP))


def km_out(value: Any) -> Optional[float]:
    number = dec(value)
    return None if number is None else float(number.quantize(TENTH, rounding=ROUND_HALF_UP))


def qty_out(value: Any) -> Optional[float]:
    number = dec(value)
    return None if number is None else float(number.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP))


def ratio_out(value: Optional[Decimal], places: str = "0.01") -> Optional[float]:
    return None if value is None else float(value.quantize(Decimal(places), rounding=ROUND_HALF_UP))


def fmt_km(value: Any) -> str:
    number = dec(value) or ZERO
    text_value = f"{number.quantize(TENTH, rounding=ROUND_HALF_UP):,.1f}"
    return text_value[:-2] if text_value.endswith(".0") else text_value


def iso(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(microsecond=0).isoformat() + ("Z" if value.tzinfo is None else "")
    return value.isoformat()


def clean_text(value: Any, limit: int = 500) -> Optional[str]:
    if value is None:
        return None
    text_value = str(value).strip()
    return text_value[:limit] if text_value else None


def parse_number(body: dict, key: str, label: str, *, minimum: Optional[Decimal] = ZERO, places: Decimal = CENT,
                 required: bool = False, strict_positive: bool = False) -> Optional[Decimal]:
    raw = body.get(key)
    if raw in (None, ""):
        if required:
            raise refuse(422, f"Type the {label}.")
        return None
    if isinstance(raw, bool):
        raise refuse(422, f"The {label} must be a number.")
    number = dec(raw)
    if number is None or not number.is_finite():
        raise refuse(422, f"The {label} must be a number.")
    if strict_positive and number <= 0:
        raise refuse(422, f"The {label} must be more than 0.")
    if minimum is not None and number < minimum:
        raise refuse(422, f"The {label} cannot be negative." if minimum == 0 else f"The {label} must be at least {minimum}.")
    return number.quantize(places, rounding=ROUND_HALF_UP)


def touch(instance: Any, key: str) -> None:
    """Mark a JSONB column changed (only needed on rows already in the database)."""
    try:
        flag_modified(instance, key)
    except Exception:  # noqa: BLE001 - a new row has nothing to flag
        pass


def parse_int(body: dict, key: str, label: str, *, minimum: int = 0, default: Optional[int] = None) -> Optional[int]:
    raw = body.get(key)
    if raw in (None, ""):
        return default
    try:
        number = int(str(raw))
    except ValueError as exc:
        raise refuse(422, f"The {label} must be a whole number.") from exc
    if number < minimum:
        raise refuse(422, f"The {label} cannot be less than {minimum}.")
    return number


def parse_date(value: Any, label: str, *, required: bool = False) -> Optional[date]:
    if value in (None, ""):
        if required:
            raise refuse(422, f"Pick the {label}.")
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError as exc:
        raise refuse(422, f"The {label} must be a date like 2026-11-28.") from exc


def parse_uuid(value: Any, label: str, *, required: bool = False) -> Optional[uuid.UUID]:
    if value in (None, ""):
        if required:
            raise refuse(422, f"Pick the {label}.")
        return None
    try:
        return uuid.UUID(str(value))
    except ValueError as exc:
        raise refuse(422, f"The {label} is not valid; pick it again from the list.") from exc


def parse_choice(value: Any, allowed: Iterable[str], label: str, *, default: Optional[str] = None) -> Optional[str]:
    if value in (None, ""):
        return default
    choice = str(value).strip().upper()
    allowed = tuple(allowed)
    if choice not in allowed:
        raise refuse(422, f"The {label} must be one of: " + ", ".join(item.replace("_", " ").lower() for item in allowed) + ".")
    return choice


def parse_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "y", "on"}


def actor(user: dict) -> Optional[str]:
    return str(user.get("sub") or user.get("email") or "") or None


def actor_name(user: dict) -> Optional[str]:
    """The person's display name from the sign-in token, stored beside the login (None on older tokens)."""
    return str(user.get("name") or "").strip()[:200] or None


def user_roles(user: dict) -> set[str]:
    return {str(role) for role in (user.get("roles") or [])}


def scope_plants(scope: dict) -> list[str]:
    if scope.get("scope_all"):
        plants = [str(plant) for plant in scope.get("allowed_plants") or []]
        if not plants:
            raise refuse(400, "Select a plant.")
        return plants
    selected = scope.get("selected_plant_id")
    if not selected:
        raise refuse(400, "Select a plant.")
    return [str(selected)]


# ── Vehicle numbers ─────────────────────────────────────────────────────────────────────────────
_INDIAN_NO = re.compile(r"^([A-Z]{2})(\d{1,2})([A-Z]{0,3})(\d{1,4})$")


def normalise_vehicle_no(raw: Any) -> tuple[str, str]:
    """``"gj15av7527"`` / ``"GJ 15 AV 7527"`` / ``"GJ-15AV-7527"`` → (``"GJ-15AV-7527"``, ``"GJ15AV7527"``).

    Indian numbers (state, district, series, number) get the dashed form with a 4-digit number; anything else
    (a forklift's own code, a BH number) is kept in capitals with single dashes. The key (letters and digits only)
    decides uniqueness and matching, so two spellings of one number are the same vehicle.
    """
    text_value = str(raw or "").strip().upper()
    key = re.sub(r"[^A-Z0-9]", "", text_value)
    if not key:
        raise refuse(422, "Type the vehicle number.")
    if len(key) > 20:
        raise refuse(422, "The vehicle number is too long.")
    match = _INDIAN_NO.match(key)
    if match:
        state, district, series, number = match.groups()
        display = f"{state}-{district.zfill(2)}{series}-{number.zfill(4)}"
        return display, re.sub(r"[^A-Z0-9]", "", display)
    display = re.sub(r"[^A-Z0-9]+", "-", text_value).strip("-")
    return display, key


def vehicle_key_of(raw: Any) -> Optional[str]:
    try:
        return normalise_vehicle_no(raw)[1]
    except HTTPException:
        return None


# ── Trip numbers ────────────────────────────────────────────────────────────────────────────────
def allocate_trip_no(db: Session, plant_id: str, on: date) -> str:
    """TR/YY/NNNN per plant; YY is the financial year that starts on 1 April (TR/26/0001 from 1 Apr 2026).
    One atomic upsert, so two seals at the same moment never get the same number."""
    fy = fy_start_year(on)
    seq = db.execute(
        text(
            "INSERT INTO transport_number_counters (plant_id, series, fy, last_seq) VALUES (:plant, 'TR', :fy, 1) "
            "ON CONFLICT (plant_id, series, fy) DO UPDATE SET last_seq = transport_number_counters.last_seq + 1 "
            "RETURNING last_seq"
        ),
        {"plant": str(plant_id), "fy": fy},
    ).scalar_one()
    return f"TR/{fy % 100:02d}/{int(seq):04d}"


# ── Masters ─────────────────────────────────────────────────────────────────────────────────────
def _vehicle_in(db: Session, plants: list[str], vehicle_id: Any, *, lock: bool = False) -> TransportVehicle:
    key = parse_uuid(vehicle_id, "vehicle", required=True)
    query = db.query(TransportVehicle).filter(TransportVehicle.id == key, TransportVehicle.plant_id.in_(plants))
    if lock:
        query = query.with_for_update()
    vehicle = query.first()
    if not vehicle:
        raise refuse(404, "This vehicle is not in this plant's vehicle list.")
    return vehicle


def _driver_in(db: Session, plants: list[str], driver_id: Any) -> TransportDriver:
    key = parse_uuid(driver_id, "driver", required=True)
    driver = db.query(TransportDriver).filter(TransportDriver.id == key, TransportDriver.plant_id.in_(plants)).first()
    if not driver:
        raise refuse(404, "This driver is not in this plant's driver list.")
    return driver


def _positions(value: Any, vehicle_type: str) -> list[str]:
    if value in (None, ""):
        return list(DEFAULT_POSITIONS.get(vehicle_type, DEFAULT_POSITIONS["TEMPO"]))
    if not isinstance(value, list):
        raise refuse(422, "Tyre positions must be a list such as FL, FR, RLO, RLI, RRO, RRI, STEPNEY.")
    out: list[str] = []
    for item in value:
        name = re.sub(r"\s+", "", str(item or "")).upper()
        if not name:
            continue
        if len(name) > 20:
            raise refuse(422, f"The tyre position {name} is too long (20 characters at most).")
        if name == "BATTERY":
            raise refuse(422, "BATTERY is not a tyre position; batteries have their own register.")
        if name not in out:
            out.append(name)
    if len(out) > 24:
        raise refuse(422, "A vehicle can have at most 24 tyre positions.")
    return out


def _documents(value: Any) -> list[dict]:
    if value in (None, ""):
        return []
    if not isinstance(value, list):
        raise refuse(422, "Vehicle documents must be a list.")
    out = []
    for row in value:
        if not isinstance(row, dict):
            raise refuse(422, "Each vehicle document needs a type, a number and a valid-till date.")
        doc_type = parse_choice(row.get("doc_type"), DOC_TYPES, "document type")
        if not doc_type:
            raise refuse(422, "Pick the document type (insurance, PUC, fitness, permit, road tax or RC).")
        valid_till = parse_date(row.get("valid_till"), f"{DOC_WORDS[doc_type]} valid-till date")
        out.append({"doc_type": doc_type, "number": clean_text(row.get("number"), 80),
                    "valid_till": valid_till.isoformat() if valid_till else None})
    return out


def apply_vehicle_fields(db: Session, vehicle: TransportVehicle, body: dict, plant_id: str, *, creating: bool) -> None:
    if creating or "vehicle_no" in body:
        display, key = normalise_vehicle_no(body.get("vehicle_no"))
        clash = db.query(TransportVehicle.id).filter(TransportVehicle.plant_id == plant_id, TransportVehicle.vehicle_key == key,
                                                     TransportVehicle.id != vehicle.id).first()
        if clash:
            raise refuse(409, f"{display} is already in this plant's vehicle list.")
        vehicle.vehicle_no, vehicle.vehicle_key = display, key
    if creating or "vehicle_type" in body:
        vehicle.vehicle_type = parse_choice(body.get("vehicle_type"), VEHICLE_TYPES, "vehicle type", default="TEMPO")
    if creating or "fuel_type" in body:
        vehicle.fuel_type = parse_choice(body.get("fuel_type"), FUEL_TYPES, "fuel", default="DIESEL")
    for key, limit in (("make", 80), ("model", 80), ("body_size", 40), ("notes", 2000)):
        if key in body:
            setattr(vehicle, key, clean_text(body.get(key), limit))
    if "capacity_kg" in body:
        vehicle.capacity_kg = parse_number(body, "capacity_kg", "capacity (kg)", places=TENTH)
    if "opening_odometer_km" in body:
        vehicle.opening_odometer_km = parse_number(body, "opening_odometer_km", "odometer at go-live", places=TENTH)
    if "opening_odometer_date" in body:
        vehicle.opening_odometer_date = parse_date(body.get("opening_odometer_date"), "odometer reading date")
    if "service_interval_km" in body:
        vehicle.service_interval_km = parse_number(body, "service_interval_km", "service interval (km)", places=TENTH)
    if "service_interval_months" in body:
        vehicle.service_interval_months = parse_int(body, "service_interval_months", "service interval (months)", minimum=1)
    if "default_driver_id" in body:
        vehicle.default_driver_id = _driver_in(db, [plant_id], body["default_driver_id"]).id if body.get("default_driver_id") else None
    if creating or "tyre_positions" in body:
        vehicle.tyre_positions = _positions(body.get("tyre_positions"), vehicle.vehicle_type)
        touch(vehicle, "tyre_positions")
    if creating or "documents" in body:
        vehicle.documents = _documents(body.get("documents"))
        touch(vehicle, "documents")
    if "active" in body:
        vehicle.active = parse_bool(body.get("active"), True)
    elif creating:
        vehicle.active = True


def last_odometers(db: Session, vehicle_ids: list[uuid.UUID]) -> dict[uuid.UUID, Optional[Decimal]]:
    """The vehicle's last known odometer: the highest closing km of its closed trips, else the go-live reading."""
    if not vehicle_ids:
        return {}
    closing = dict(db.query(TransportTrip.vehicle_id, func.max(TransportTrip.closing_km))
                   .filter(TransportTrip.vehicle_id.in_(vehicle_ids), TransportTrip.status == "CLOSED",
                           TransportTrip.closing_km.isnot(None)).group_by(TransportTrip.vehicle_id).all())
    opening = dict(db.query(TransportVehicle.id, TransportVehicle.opening_odometer_km).filter(TransportVehicle.id.in_(vehicle_ids)).all())
    out = {}
    for vehicle_id in vehicle_ids:
        values = [value for value in (closing.get(vehicle_id), opening.get(vehicle_id)) if value is not None]
        out[vehicle_id] = max(values) if values else None
    return out


def last_odometer(db: Session, vehicle_id: uuid.UUID) -> Optional[Decimal]:
    return last_odometers(db, [vehicle_id]).get(vehicle_id)


def _open_trips_by_vehicle(db: Session, vehicle_ids: list[uuid.UUID]) -> dict[uuid.UUID, TransportTrip]:
    if not vehicle_ids:
        return {}
    rows = (db.query(TransportTrip).filter(TransportTrip.vehicle_id.in_(vehicle_ids), TransportTrip.status == "OPEN")
            .order_by(TransportTrip.opened_at.asc()).all())
    return {row.vehicle_id: row for row in rows}  # the latest open trip wins


def _challan_counts(db: Session, trip_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    if not trip_ids:
        return {}
    return dict(db.query(TransportTripChallan.trip_id, func.count(TransportTripChallan.id))
                .filter(TransportTripChallan.trip_id.in_(trip_ids)).group_by(TransportTripChallan.trip_id).all())


def _last_services(db: Session, vehicle_ids: list[uuid.UUID]) -> dict[uuid.UUID, TransportMaintenanceEvent]:
    if not vehicle_ids:
        return {}
    rows = (db.query(TransportMaintenanceEvent).filter(TransportMaintenanceEvent.vehicle_id.in_(vehicle_ids),
                                                       TransportMaintenanceEvent.type == "REGULAR_SERVICE",
                                                       TransportMaintenanceEvent.status == "ACTIVE")
            .order_by(TransportMaintenanceEvent.date.asc(), TransportMaintenanceEvent.created_at.asc()).all())
    return {row.vehicle_id: row for row in rows}


def add_months(on: date, months: int) -> date:
    month = on.month - 1 + months
    year = on.year + month // 12
    month = month % 12 + 1
    last_day = (date(year + (month // 12), month % 12 + 1, 1) - timedelta(days=1)).day
    return date(year, month, min(on.day, last_day))


def next_service(vehicle: TransportVehicle, last_service: Optional[TransportMaintenanceEvent], odometer: Optional[Decimal],
                 today: Optional[date] = None) -> Optional[dict]:
    if not vehicle.service_interval_km and not vehicle.service_interval_months:
        return None
    today = today or ist_today()
    base_km = last_service.odometer_km if last_service and last_service.odometer_km is not None else vehicle.opening_odometer_km
    base_date = last_service.date if last_service else vehicle.opening_odometer_date
    due_km = (base_km + vehicle.service_interval_km) if (vehicle.service_interval_km and base_km is not None) else None
    due_date = add_months(base_date, int(vehicle.service_interval_months)) if (vehicle.service_interval_months and base_date) else None
    overdue = bool((due_km is not None and odometer is not None and odometer >= due_km) or (due_date is not None and today >= due_date))
    return {"due_km": km_out(due_km), "due_date": iso(due_date), "overdue": overdue,
            "last_service_date": iso(last_service.date) if last_service else None,
            "last_service_km": km_out(last_service.odometer_km) if last_service else None}


def expiring_documents(documents: list[dict], today: Optional[date] = None) -> list[dict]:
    today = today or ist_today()
    out = []
    for row in documents or []:
        till = parse_date(row.get("valid_till"), "valid-till date") if row.get("valid_till") else None
        if till and (till - today).days <= EXPIRY_WARN_DAYS:
            out.append({"doc_type": row.get("doc_type"), "valid_till": till.isoformat(), "days_left": (till - today).days})
    return out


def vehicle_payloads(db: Session, vehicles: list[TransportVehicle]) -> list[dict]:
    ids = [vehicle.id for vehicle in vehicles]
    odometers = last_odometers(db, ids)
    open_trips = _open_trips_by_vehicle(db, ids)
    counts = _challan_counts(db, [trip.id for trip in open_trips.values()])
    services = _last_services(db, ids)
    driver_ids = [vehicle.default_driver_id for vehicle in vehicles if vehicle.default_driver_id]
    drivers = dict(db.query(TransportDriver.id, TransportDriver.name).filter(TransportDriver.id.in_(driver_ids)).all()) if driver_ids else {}
    out = []
    for vehicle in vehicles:
        trip = open_trips.get(vehicle.id)
        out.append({
            "id": str(vehicle.id), "plant_id": vehicle.plant_id, "vehicle_no": vehicle.vehicle_no, "vehicle_type": vehicle.vehicle_type,
            "make": vehicle.make, "model": vehicle.model, "body_size": vehicle.body_size, "capacity_kg": km_out(vehicle.capacity_kg),
            "fuel_type": vehicle.fuel_type, "fuel_unit": FUEL_UNITS.get(vehicle.fuel_type),
            "default_driver_id": str(vehicle.default_driver_id) if vehicle.default_driver_id else None,
            "default_driver_name": drivers.get(vehicle.default_driver_id),
            "opening_odometer_km": km_out(vehicle.opening_odometer_km), "opening_odometer_date": iso(vehicle.opening_odometer_date),
            "service_interval_km": km_out(vehicle.service_interval_km), "service_interval_months": vehicle.service_interval_months,
            "tyre_positions": list(vehicle.tyre_positions or []), "documents": list(vehicle.documents or []),
            "notes": vehicle.notes, "active": bool(vehicle.active), "trip_capable": vehicle.vehicle_type in TRIP_CAPABLE,
            "last_odometer_km": km_out(odometers.get(vehicle.id)),
            "open_trip": ({"id": str(trip.id), "trip_no": trip.trip_no, "opened_at": iso(trip.opened_at),
                           "challan_count": int(counts.get(trip.id, 0))} if trip else None),
            "next_service": next_service(vehicle, services.get(vehicle.id), odometers.get(vehicle.id)),
            "expiring_documents": expiring_documents(vehicle.documents or []),
        })
    return out


def list_vehicles(db: Session, plants: list[str], *, active: Optional[bool], vehicle_type: Optional[str], q: Optional[str]) -> dict:
    query = db.query(TransportVehicle).filter(TransportVehicle.plant_id.in_(plants))
    if active is not None:
        query = query.filter(TransportVehicle.active.is_(active))
    if vehicle_type:
        query = query.filter(TransportVehicle.vehicle_type == parse_choice(vehicle_type, VEHICLE_TYPES, "vehicle type"))
    if q and q.strip():
        needle = f"%{q.strip()}%"
        key = re.sub(r"[^A-Za-z0-9]", "", q).upper()
        query = query.filter(or_(TransportVehicle.vehicle_no.ilike(needle), TransportVehicle.make.ilike(needle),
                                 TransportVehicle.model.ilike(needle), *( [TransportVehicle.vehicle_key.ilike(f"%{key}%")] if key else [])))
    rows = query.order_by(TransportVehicle.active.desc(), TransportVehicle.vehicle_no.asc()).all()
    return {"items": vehicle_payloads(db, rows), "total": len(rows)}


def create_vehicle(db: Session, plant_id: str, body: dict, user: dict) -> dict:
    vehicle = TransportVehicle(plant_id=plant_id, created_by=actor(user))
    vehicle.id = uuid.uuid4()
    apply_vehicle_fields(db, vehicle, body, plant_id, creating=True)
    db.add(vehicle)
    db.commit()
    return vehicle_payloads(db, [vehicle])[0]


def update_vehicle(db: Session, plants: list[str], vehicle_id: Any, body: dict) -> dict:
    vehicle = _vehicle_in(db, plants, vehicle_id, lock=True)
    apply_vehicle_fields(db, vehicle, body, vehicle.plant_id, creating=False)
    db.commit()
    return vehicle_payloads(db, [vehicle])[0]


def get_vehicle(db: Session, plants: list[str], vehicle_id: Any) -> dict:
    return vehicle_payloads(db, [_vehicle_in(db, plants, vehicle_id)])[0]


def _simple_payload(row: Any, fields: Iterable[str]) -> dict:
    out = {"id": str(row.id), "plant_id": row.plant_id}
    for key in fields:
        value = getattr(row, key)
        if isinstance(value, Decimal):
            value = money_out(value)
        elif isinstance(value, (date, datetime)):
            value = iso(value)
        out[key] = value
    return out


DRIVER_FIELDS = ("name", "phone", "licence_no", "licence_valid_till", "employee_code", "default_incentive", "active")
TRANSPORTER_FIELDS = ("name", "phone", "contact_person", "gstin", "usual_rate_note", "active")
_GSTIN = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z][0-9A-Z][0-9A-Z]$")


def driver_payload(driver: TransportDriver) -> dict:
    out = _simple_payload(driver, DRIVER_FIELDS)
    till = driver.licence_valid_till
    out["licence_days_left"] = (till - ist_today()).days if till else None
    return out


def apply_driver_fields(driver: TransportDriver, body: dict, *, creating: bool) -> None:
    if creating or "name" in body:
        name = clean_text(body.get("name"), 120)
        if not name:
            raise refuse(422, "Type the driver's name.")
        driver.name = name
    for key, limit in (("phone", 30), ("licence_no", 40), ("employee_code", 40)):
        if key in body:
            setattr(driver, key, clean_text(body.get(key), limit))
    if "licence_valid_till" in body:
        driver.licence_valid_till = parse_date(body.get("licence_valid_till"), "licence valid-till date")
    if "default_incentive" in body:
        driver.default_incentive = parse_number(body, "default_incentive", "default incentive")
    if "active" in body:
        driver.active = parse_bool(body.get("active"), True)
    elif creating:
        driver.active = True


def apply_transporter_fields(row: TransportTransporter, body: dict, *, creating: bool) -> None:
    if creating or "name" in body:
        name = clean_text(body.get("name"), 160)
        if not name:
            raise refuse(422, "Type the transporter's name.")
        row.name = name
    for key, limit in (("phone", 30), ("contact_person", 120), ("usual_rate_note", 200)):
        if key in body:
            setattr(row, key, clean_text(body.get(key), limit))
    if "gstin" in body:
        gstin = (clean_text(body.get("gstin"), 20) or "").upper().replace(" ", "")
        if gstin and not _GSTIN.match(gstin):
            raise refuse(422, "The GSTIN must be 15 characters like 24ABCDE1234F1Z5.")
        row.gstin = gstin or None
    if "active" in body:
        row.active = parse_bool(body.get("active"), True)
    elif creating:
        row.active = True


def station_balances(db: Session, stations: list[TransportFuelStation]) -> dict[uuid.UUID, Decimal]:
    ids = [station.id for station in stations if station.has_account]
    if not ids:
        return {}
    fills = dict(db.query(TransportFuelEntry.station_id, func.coalesce(func.sum(TransportFuelEntry.amount), 0))
                 .filter(TransportFuelEntry.station_id.in_(ids), TransportFuelEntry.paid_by == "ACCOUNT", TransportFuelEntry.status == "ACTIVE")
                 .group_by(TransportFuelEntry.station_id).all())
    paid = dict(db.query(TransportFuelStationPayment.station_id, func.coalesce(func.sum(TransportFuelStationPayment.amount), 0))
                .filter(TransportFuelStationPayment.station_id.in_(ids), TransportFuelStationPayment.status == "ACTIVE")
                .group_by(TransportFuelStationPayment.station_id).all())
    return {station.id: (station.opening_balance or ZERO) + dec(fills.get(station.id, 0)) - dec(paid.get(station.id, 0))
            for station in stations if station.has_account}


def station_payloads(db: Session, stations: list[TransportFuelStation]) -> list[dict]:
    balances = station_balances(db, stations)
    return [{"id": str(row.id), "plant_id": row.plant_id, "name": row.name, "has_account": bool(row.has_account),
             "opening_balance": money_out(row.opening_balance or 0), "active": bool(row.active),
             "balance": money_out(balances.get(row.id)) if row.has_account else None} for row in stations]


def apply_station_fields(row: TransportFuelStation, body: dict, *, creating: bool) -> None:
    if creating or "name" in body:
        name = clean_text(body.get("name"), 160)
        if not name:
            raise refuse(422, "Type the fuel station's name.")
        row.name = name
    if "has_account" in body:
        row.has_account = parse_bool(body.get("has_account"))
    elif creating:
        row.has_account = False
    if "opening_balance" in body or creating:
        row.opening_balance = parse_number(body, "opening_balance", "opening balance", minimum=None) or ZERO
    if "active" in body:
        row.active = parse_bool(body.get("active"), True)
    elif creating:
        row.active = True


def station_ledger(db: Session, station: TransportFuelStation, start: Optional[date], end: Optional[date]) -> dict:
    if not station.has_account:
        raise refuse(409, f"{station.name} has no credit account, so it has no ledger. Tick 'Has account' on the station first.")
    fills = (db.query(TransportFuelEntry, TransportVehicle.vehicle_no).join(TransportVehicle, TransportVehicle.id == TransportFuelEntry.vehicle_id)
             .filter(TransportFuelEntry.station_id == station.id, TransportFuelEntry.paid_by == "ACCOUNT", TransportFuelEntry.status == "ACTIVE").all())
    payments = (db.query(TransportFuelStationPayment).filter(TransportFuelStationPayment.station_id == station.id,
                                                             TransportFuelStationPayment.status == "ACTIVE").all())
    events = [(entry.date, 0, entry.created_at, {"id": str(entry.id), "date": entry.date, "kind": "FILL",
                                                 "ref": entry.bill_no or vehicle_no, "vehicle_no": vehicle_no,
                                                 "qty": qty_out(entry.qty), "amount": entry.amount}) for entry, vehicle_no in fills]
    events += [(row.date, 1, row.created_at, {"id": str(row.id), "date": row.date, "kind": "PAYMENT", "ref": row.ref, "note": row.note,
                                              "qty": None, "amount": row.amount}) for row in payments]
    events.sort(key=lambda item: (item[0], item[1], item[2] or datetime.min))
    balance = station.opening_balance or ZERO
    opening = balance
    rows = []
    for on, _, _, row in events:
        delta = row["amount"] if row["kind"] == "FILL" else -row["amount"]
        if start and on < start:
            balance += delta
            opening = balance
            continue
        if end and on > end:
            continue
        balance += delta
        rows.append({**row, "date": iso(on), "amount": money_out(row["amount"]), "balance": money_out(balance)})
    return {"station": station_payloads(db, [station])[0], "opening_balance": money_out(opening), "rows": rows,
            "closing_balance": money_out(balance), "total": len(rows)}


# ── Trips ───────────────────────────────────────────────────────────────────────────────────────
def actual_km(trip: TransportTrip) -> Optional[Decimal]:
    if trip.opening_km is None or trip.closing_km is None:
        return None
    return trip.closing_km - trip.opening_km


def expenses_total(trip: TransportTrip) -> Decimal:
    return sum((dec(getattr(trip, key)) or ZERO for key in ("toll", "road_tax", "unloading", "food", "misc", "incentive", "helper_pay")), ZERO)


def trip_route_km(challans: list[TransportTripChallan]) -> Optional[Decimal]:
    known = [row.route_km for row in challans if row.route_km is not None]
    return (max(known) * 2) if known else None


def history(trip: TransportTrip, action: str, user: Optional[dict], note: Optional[str] = None) -> None:
    trip.history = [*(trip.history or []), {"at": iso(now_utc()), "by": actor(user or {}) or "system", "by_name": actor_name(user or {}), "action": action, "note": note}]
    touch(trip, "history")


def add_flag(trip: TransportTrip, flag: str) -> None:
    if flag not in (trip.flags or []):
        trip.flags = [*(trip.flags or []), flag]
        touch(trip, "flags")


def drop_flag(trip: TransportTrip, flag: str) -> None:
    if flag in (trip.flags or []):
        trip.flags = [item for item in trip.flags if item != flag]
        touch(trip, "flags")


def computed_flags(trip: TransportTrip, now: Optional[datetime] = None) -> list[str]:
    flags = [flag for flag in (trip.flags or []) if flag not in {"AWAITING_KM_24H", "OPENING_GAP"}]
    if trip.status == "OPEN" and trip.opened_at and (now or now_utc()) - trip.opened_at > timedelta(hours=OPEN_TRIP_HOURS):
        flags.append("AWAITING_KM_24H")
    if trip.unlogged_km_before is not None and trip.unlogged_km_before > 0:
        flags.append("OPENING_GAP")
    return flags


class RateBook:
    """Month figures per vehicle (km, fuel, fixed cost) with the contract's fallback rule; one per request."""

    def __init__(self, db: Session):
        self.db = db
        self._months: dict[uuid.UUID, dict[str, dict[str, Decimal]]] = {}
        self.notes: list[str] = []
        self._noted: set[str] = set()
        self._vehicle_nos: dict[uuid.UUID, str] = {}

    def note(self, message: str) -> None:
        if message not in self._noted:
            self._noted.add(message)
            self.notes.append(message)

    def vehicle_no(self, vehicle_id: uuid.UUID) -> str:
        if vehicle_id not in self._vehicle_nos:
            self._vehicle_nos[vehicle_id] = self.db.query(TransportVehicle.vehicle_no).filter(TransportVehicle.id == vehicle_id).scalar() or "A vehicle"
        return self._vehicle_nos[vehicle_id]

    def months(self, vehicle_id: uuid.UUID) -> dict[str, dict[str, Decimal]]:
        if vehicle_id in self._months:
            return self._months[vehicle_id]
        data: dict[str, dict[str, Decimal]] = defaultdict(lambda: {"km": ZERO, "trip_km": ZERO, "unlogged_km": ZERO, "fuel_cost": ZERO,
                                                                    "fuel_qty": ZERO, "fixed_cost": ZERO})
        trips = (self.db.query(TransportTrip.trip_date, TransportTrip.opening_km, TransportTrip.closing_km, TransportTrip.unlogged_km_before)
                 .filter(TransportTrip.vehicle_id == vehicle_id, TransportTrip.status == "CLOSED").all())
        for trip_date, opening, closing, unlogged in trips:
            bucket = data[month_key(trip_date)]
            run = (closing - opening) if (opening is not None and closing is not None) else ZERO
            bucket["trip_km"] += run
            bucket["unlogged_km"] += unlogged or ZERO
            bucket["km"] += run + (unlogged or ZERO)
        for on, amount, qty in (self.db.query(TransportFuelEntry.date, TransportFuelEntry.amount, TransportFuelEntry.qty)
                                .filter(TransportFuelEntry.vehicle_id == vehicle_id, TransportFuelEntry.status == "ACTIVE").all()):
            data[month_key(on)]["fuel_cost"] += amount or ZERO
            data[month_key(on)]["fuel_qty"] += qty or ZERO
        for on, cost in (self.db.query(TransportMaintenanceEvent.date, TransportMaintenanceEvent.total_cost)
                         .filter(TransportMaintenanceEvent.vehicle_id == vehicle_id, TransportMaintenanceEvent.status == "ACTIVE").all()):
            data[month_key(on)]["fixed_cost"] += cost or ZERO
        self._months[vehicle_id] = data
        return data

    def stats(self, vehicle_id: uuid.UUID, key: str) -> dict[str, Decimal]:
        return self.months(vehicle_id).get(key) or {"km": ZERO, "trip_km": ZERO, "unlogged_km": ZERO, "fuel_cost": ZERO, "fuel_qty": ZERO, "fixed_cost": ZERO}

    def _rate(self, vehicle_id: uuid.UUID, key: str, cost_key: str, words: str) -> Decimal:
        month = self.stats(vehicle_id, key)
        if month["km"] > 0:
            if month[cost_key] <= 0 and cost_key == "fuel_cost":
                self.note(f"{self.vehicle_no(vehicle_id)} has no fuel entries in {month_words(key)}; its fuel cost is 0.")
            return month[cost_key] / month["km"]
        earlier = sorted((other for other, values in self.months(vehicle_id).items()
                          if other < key and values["km"] > 0 and values[cost_key] > 0), reverse=True)
        if earlier:
            self.note(f"{self.vehicle_no(vehicle_id)} has no km in {month_words(key)}; its {words} ₹/km comes from {month_words(earlier[0])}.")
            source = self.stats(vehicle_id, earlier[0])
            return source[cost_key] / source["km"]
        self.note(f"{self.vehicle_no(vehicle_id)} has no km and {words} figures to work out a ₹/km for {month_words(key)}; its {words} cost is 0.")
        return ZERO

    def fuel_rate(self, vehicle_id: uuid.UUID, key: str) -> Decimal:
        return self._rate(vehicle_id, key, "fuel_cost", "fuel")

    def fixed_rate(self, vehicle_id: uuid.UUID, key: str) -> Decimal:
        return self._rate(vehicle_id, key, "fixed_cost", "maintenance")


def trip_cost(trip: TransportTrip, total_kg: Decimal, book: RateBook) -> Optional[dict[str, Any]]:
    """Exact (unrounded) cost of a CLOSED trip; None while it is open or void."""
    if trip.status != "CLOSED":
        return None
    extras = expenses_total(trip)
    fuel_rate = fixed_rate = None
    if trip.mode == "CUSTOMER_PICKUP":
        running = full = ZERO
    elif trip.mode == "TRANSPORTER":
        running = full = (trip.freight_amount or ZERO) + extras
    else:
        run = actual_km(trip) or ZERO
        if trip.vehicle_id:
            key = month_key(trip.trip_date)
            fuel_rate, fixed_rate = book.fuel_rate(trip.vehicle_id, key), book.fixed_rate(trip.vehicle_id, key)
        else:
            fuel_rate = fixed_rate = ZERO
            if run > 0:
                book.note(f"{trip.trip_no} ({trip.vehicle_no or 'no vehicle'}) is not a vehicle from the master, so only its typed expenses are counted.")
        running = run * fuel_rate + extras
        full = running + run * fixed_rate
    return {"running": running, "full": full, "per_kg_running": (running / total_kg) if total_kg > 0 else None,
            "per_kg_full": (full / total_kg) if total_kg > 0 else None, "fuel_rate_km": fuel_rate, "fixed_rate_km": fixed_rate}


def cost_out(cost: Optional[dict]) -> Optional[dict]:
    if cost is None:
        return None
    return {"running": money_out(cost["running"]), "full": money_out(cost["full"]),
            "per_kg_running": ratio_out(cost["per_kg_running"]), "per_kg_full": ratio_out(cost["per_kg_full"]),
            "fuel_rate_km": ratio_out(cost["fuel_rate_km"]), "fixed_rate_km": ratio_out(cost["fixed_rate_km"])}


def _challans_by_trip(db: Session, trip_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[TransportTripChallan]]:
    out: dict[uuid.UUID, list[TransportTripChallan]] = defaultdict(list)
    if trip_ids:
        for row in (db.query(TransportTripChallan).filter(TransportTripChallan.trip_id.in_(trip_ids))
                    .order_by(TransportTripChallan.sealed_at.asc(), TransportTripChallan.created_at.asc()).all()):
            out[row.trip_id].append(row)
    return out


def trip_payloads(db: Session, trips: list[TransportTrip], book: Optional[RateBook] = None, *, full: bool = True) -> list[dict]:
    book = book or RateBook(db)
    challans = _challans_by_trip(db, [trip.id for trip in trips])
    vehicles = {row.id: row for row in db.query(TransportVehicle).filter(TransportVehicle.id.in_([t.vehicle_id for t in trips if t.vehicle_id])).all()} if trips else {}
    out = []
    for trip in trips:
        rows = challans.get(trip.id, [])
        total_kg = sum((row.net_kg or ZERO for row in rows), ZERO)
        vehicle = vehicles.get(trip.vehicle_id)
        run = actual_km(trip)
        payload = {
            "id": str(trip.id), "trip_no": trip.trip_no, "plant_id": trip.plant_id, "mode": trip.mode, "purpose": trip.purpose,
            "status": trip.status, "vehicle_id": str(trip.vehicle_id) if trip.vehicle_id else None, "vehicle_no": trip.vehicle_no,
            "vehicle_type": vehicle.vehicle_type if vehicle else None, "fuel_type": vehicle.fuel_type if vehicle else None,
            "driver_id": str(trip.driver_id) if trip.driver_id else None, "driver_name": trip.driver_name, "driver_phone": trip.driver_phone,
            "helpers": int(trip.helpers or 0), "transporter_id": str(trip.transporter_id) if trip.transporter_id else None,
            "transporter_name": trip.transporter_name, "transporter_phone": trip.transporter_phone, "lr_no": trip.lr_no,
            "trip_date": iso(trip.trip_date), "opened_at": iso(trip.opened_at), "closed_at": iso(trip.closed_at), "closed_by": trip.closed_by,
            "opening_km": km_out(trip.opening_km), "closing_km": km_out(trip.closing_km), "actual_km": km_out(run),
            "route_km": km_out(trip_route_km(rows)), "unlogged_km_before": km_out(trip.unlogged_km_before),
            **{key: money_out(getattr(trip, key) or 0) for key in ("toll", "road_tax", "unloading", "food", "misc", "incentive", "helper_pay")},
            "freight_amount": money_out(trip.freight_amount), "transporter_bill_no": trip.transporter_bill_no,
            "expenses_total": money_out(expenses_total(trip)),
            "challans": [{"dispatch_id": str(row.dispatch_id), "dispatch_ref": row.dispatch_ref, "job_card_id": str(row.job_card_id) if row.job_card_id else None,
                          "customer_id": row.customer_id, "customer_name": row.customer_name, "net_kg": qty_out(row.net_kg),
                          "route_km": km_out(row.route_km), "sealed_at": iso(row.sealed_at)} for row in rows],
            "challan_count": len(rows), "total_kg": qty_out(total_kg),
            "flags": computed_flags(trip), "cost": None, "notes": trip.notes,
            "version": int(trip.version or 1),
        }
        if full:
            # One trip: its own rate book, so the caveats behind its cost come back with it ("no fuel entries in …").
            own = RateBook(db)
            payload["cost"] = cost_out(trip_cost(trip, total_kg, own))
            payload["cost_notes"] = own.notes
            payload["history"] = list(trip.history or [])
        else:
            payload["cost"] = cost_out(trip_cost(trip, total_kg, book))
        out.append(payload)
    return out


def _trip_in(db: Session, plants: list[str], trip_id: Any, *, lock: bool = False) -> TransportTrip:
    key = parse_uuid(trip_id, "trip", required=True)
    query = db.query(TransportTrip).filter(TransportTrip.id == key, TransportTrip.plant_id.in_(plants))
    if lock:
        query = query.with_for_update()
    trip = query.first()
    if not trip:
        raise refuse(404, "This trip is not in this plant.")
    return trip


def get_trip(db: Session, plants: list[str], trip_id: Any) -> dict:
    return trip_payloads(db, [_trip_in(db, plants, trip_id)])[0]


def list_trips(db: Session, plants: list[str], *, status: Optional[str], vehicle_id: Optional[str], mode: Optional[str],
               purpose: Optional[str], start: Optional[date], end: Optional[date], q: Optional[str], awaiting_km: bool,
               limit: int = 200, offset: int = 0) -> dict:
    base = db.query(TransportTrip).filter(TransportTrip.plant_id.in_(plants))
    query = base
    wanted = (status or "ALL").strip().upper()
    if wanted not in {"OPEN", "CLOSED", "VOID", "ALL"}:
        raise refuse(422, "Status must be open, closed, void or all.")
    if wanted != "ALL":
        query = query.filter(TransportTrip.status == wanted)
    if vehicle_id:
        query = query.filter(TransportTrip.vehicle_id == parse_uuid(vehicle_id, "vehicle"))
    if mode:
        query = query.filter(TransportTrip.mode == parse_choice(mode, TRIP_MODES, "mode"))
    if purpose:
        query = query.filter(TransportTrip.purpose == parse_choice(purpose, TRIP_PURPOSES, "purpose"))
    if start:
        query = query.filter(TransportTrip.trip_date >= start)
    if end:
        query = query.filter(TransportTrip.trip_date <= end)
    cutoff = now_utc() - timedelta(hours=OPEN_TRIP_HOURS)
    # Awaiting km: an open trip of a mode that tracks km (company vehicle, 2/4-wheeler) with no closing km yet.
    # The "over 24 h" count is the AWAITING_KM_24H flag (any trip open for more than 24 h).
    awaiting = (TransportTrip.status == "OPEN") & TransportTrip.mode.in_(KM_TRACKED_MODES) & TransportTrip.closing_km.is_(None)
    if awaiting_km:
        query = query.filter(awaiting)
    if q and q.strip():
        needle = f"%{q.strip()}%"
        key = re.sub(r"[^A-Za-z0-9]", "", q).upper()
        in_challans = db.query(TransportTripChallan.trip_id).filter(or_(TransportTripChallan.dispatch_ref.ilike(needle),
                                                                        TransportTripChallan.customer_name.ilike(needle)))
        query = query.filter(or_(TransportTrip.trip_no.ilike(needle), TransportTrip.vehicle_no.ilike(needle),
                                 TransportTrip.driver_name.ilike(needle), TransportTrip.transporter_name.ilike(needle),
                                 TransportTrip.lr_no.ilike(needle), TransportTrip.id.in_(in_challans),
                                 *([TransportTrip.vehicle_key.ilike(f"%{key}%")] if key else [])))
    total = query.count()
    rows = query.order_by(TransportTrip.trip_date.desc(), TransportTrip.opened_at.desc()).offset(max(offset, 0)).limit(min(max(limit, 1), 1000)).all()
    counts = {"open": base.filter(TransportTrip.status == "OPEN").count(),
              "awaiting_km": base.filter(awaiting).count(),
              "over_24h": base.filter(TransportTrip.status == "OPEN", TransportTrip.opened_at < cutoff).count()}
    return {"items": trip_payloads(db, rows, full=False), "total": total, "counts": counts}


def open_trip_summary(db: Session, trip: Optional[TransportTrip]) -> Optional[dict]:
    if trip is None:
        return None
    payload = trip_payloads(db, [trip], full=False)[0]
    today = ist_today()
    payload["opened_before_today"] = bool(ist_date_of(trip.opened_at) and ist_date_of(trip.opened_at) < today)
    return payload


def vehicle_open_trip(db: Session, plants: list[str], vehicle_id: Any) -> Optional[dict]:
    vehicle = _vehicle_in(db, plants, vehicle_id)
    trip = _open_trips_by_vehicle(db, [vehicle.id]).get(vehicle.id)
    return open_trip_summary(db, trip)


def match_trips(db: Session, plants: list[str], vehicle_no: Optional[str]) -> dict:
    key = vehicle_key_of(vehicle_no)
    if not key:
        raise refuse(422, "Type the vehicle number to look up its trip.")
    today = ist_today()
    rows = (db.query(TransportTrip).filter(TransportTrip.plant_id.in_(plants), TransportTrip.vehicle_key == key,
                                           or_(TransportTrip.status == "OPEN",
                                               (TransportTrip.mode == "CUSTOMER_PICKUP") & (TransportTrip.status == "CLOSED") & (TransportTrip.trip_date == today)))
            .order_by(TransportTrip.opened_at.desc()).all())
    items = trip_payloads(db, rows, full=False)
    return {"items": items, "total": len(items), "vehicle_no": normalise_vehicle_no(vehicle_no)[0]}


def _previous_closing(db: Session, trip: TransportTrip) -> Optional[Decimal]:
    """The odometer just before this trip: the highest closing km of the vehicle's other closed trips that is not above
    this trip's opening km, else the go-live reading."""
    if not trip.vehicle_id or trip.opening_km is None:
        return None
    previous = (db.query(func.max(TransportTrip.closing_km)).filter(
        TransportTrip.vehicle_id == trip.vehicle_id, TransportTrip.status == "CLOSED", TransportTrip.closing_km.isnot(None),
        TransportTrip.id != trip.id, TransportTrip.closing_km <= trip.opening_km).scalar())
    if previous is not None:
        return previous
    vehicle = db.query(TransportVehicle).filter(TransportVehicle.id == trip.vehicle_id).first()
    if vehicle and vehicle.opening_odometer_km is not None and vehicle.opening_odometer_km <= trip.opening_km:
        return vehicle.opening_odometer_km
    return None


def _resolve_driver(db: Session, plant_id: str, body: dict, trip: TransportTrip) -> None:
    if body.get("driver_id"):
        driver = _driver_in(db, [plant_id], body.get("driver_id"))
        trip.driver_id, trip.driver_name = driver.id, driver.name
        trip.driver_phone = clean_text(body.get("driver_phone"), 30) or driver.phone
    elif "driver_name" in body or "driver_id" in body:
        trip.driver_id = None
        trip.driver_name = clean_text(body.get("driver_name"), 120)
        if "driver_phone" in body:
            trip.driver_phone = clean_text(body.get("driver_phone"), 30)
    elif "driver_phone" in body:
        trip.driver_phone = clean_text(body.get("driver_phone"), 30)


def create_manual_trip(db: Session, plant_id: str, body: dict, user: dict) -> dict:
    purpose = parse_choice(body.get("purpose"), TRIP_PURPOSES, "purpose", default="OTHER")
    mode = parse_choice(body.get("mode"), TRIP_MODES, "mode", default="COMPANY")
    if mode == "CUSTOMER_PICKUP":
        raise refuse(422, "A customer pickup trip is made by sealing its challan, not here.")
    trip_date = parse_date(body.get("trip_date"), "trip date") or ist_today()
    trip = TransportTrip(plant_id=plant_id, mode=mode, purpose=purpose, status="OPEN", trip_date=trip_date, opened_at=now_utc(),
                         created_by=actor(user), helpers=parse_int(body, "helpers", "number of helpers", default=0), flags=[], history=[])
    trip.id = uuid.uuid4()
    if body.get("vehicle_id"):
        vehicle = _vehicle_in(db, [plant_id], body["vehicle_id"], lock=True)
        if vehicle.vehicle_type not in TRIP_CAPABLE:
            raise refuse(409, f"{vehicle.vehicle_no} is a forklift; it gets fuel and maintenance entries, not trips.")
        if not vehicle.active:
            raise refuse(409, f"{vehicle.vehicle_no} is marked inactive. Mark it active in Masters › Transport first.")
        trip.vehicle_id, trip.vehicle_no, trip.vehicle_key = vehicle.id, vehicle.vehicle_no, vehicle.vehicle_key
        if not body.get("driver_id") and not body.get("driver_name") and vehicle.default_driver_id:
            body = {**body, "driver_id": str(vehicle.default_driver_id)}
        opening = parse_number(body, "opening_km", "opening km", places=TENTH)
        trip.opening_km = opening if opening is not None else last_odometer(db, vehicle.id)
    else:
        if mode == "COMPANY":
            raise refuse(422, "Pick the company vehicle from the list.")
        trip.vehicle_no, trip.vehicle_key = normalise_vehicle_no(body.get("vehicle_no"))
        trip.opening_km = parse_number(body, "opening_km", "opening km", places=TENTH)
    if mode == "TRANSPORTER":
        if body.get("transporter_id"):
            transporter = db.query(TransportTransporter).filter(TransportTransporter.id == parse_uuid(body["transporter_id"], "transporter"),
                                                                TransportTransporter.plant_id == plant_id).first()
            if not transporter:
                raise refuse(404, "This transporter is not in this plant's list.")
            trip.transporter_id, trip.transporter_name = transporter.id, transporter.name
            trip.transporter_phone = clean_text(body.get("transporter_phone"), 30) or transporter.phone
        else:
            trip.transporter_name = clean_text(body.get("transporter_name"), 160)
            trip.transporter_phone = clean_text(body.get("transporter_phone"), 30)
        trip.lr_no = clean_text(body.get("lr_no"), 60)
    _resolve_driver(db, plant_id, body, trip)
    trip.notes = clean_text(body.get("notes"), 2000)
    trip.trip_no = allocate_trip_no(db, plant_id, trip_date)
    history(trip, "OPENED", user, f"Manual {purpose.lower()} trip")
    db.add(trip)
    db.commit()
    return trip_payloads(db, [trip])[0]


def _apply_close_numbers(db: Session, trip: TransportTrip, body: dict, *, confirm_long: bool) -> list[str]:
    """Write km and expenses; returns warnings. Raises 422 on the hard checks."""
    warnings: list[str] = []
    for key, label in (("toll", "toll / Fastag"), ("road_tax", "road tax"), ("unloading", "unloading"), ("food", "lunch / dinner"),
                       ("misc", "misc"), ("incentive", "driver incentive"), ("helper_pay", "helper pay")):
        if key in body:
            setattr(trip, key, parse_number(body, key, label) or ZERO)
    if "helpers" in body:
        trip.helpers = parse_int(body, "helpers", "number of helpers", default=0)
    if "opening_km" in body:
        trip.opening_km = parse_number(body, "opening_km", "opening km", places=TENTH)
    if "closing_km" in body:
        trip.closing_km = parse_number(body, "closing_km", "closing km", places=TENTH)
    if "freight_amount" in body:
        trip.freight_amount = parse_number(body, "freight_amount", "freight")
    for key, limit in (("transporter_bill_no", 60), ("lr_no", 60), ("notes", 2000)):
        if key in body:
            setattr(trip, key, clean_text(body.get(key), limit))
    needs_km = trip.mode in {"COMPANY", "TWO_FOUR_WHEELER"} and trip.vehicle_id is not None
    if trip.mode == "TRANSPORTER" and trip.freight_amount is None:
        raise refuse(422, "Type the freight ₹ for this transporter trip (0 if there is none).")
    if needs_km and (trip.opening_km is None or trip.closing_km is None):
        raise refuse(422, "Type the opening and closing km from the odometer.")
    if trip.opening_km is not None and trip.closing_km is not None:
        if trip.closing_km < trip.opening_km:
            raise refuse(422, f"Closing km {fmt_km(trip.closing_km)} is less than opening km {fmt_km(trip.opening_km)}. Check the odometer reading.")
        run = trip.closing_km - trip.opening_km
        if run > LONG_TRIP_KM and not confirm_long:
            raise refuse(422, f"Actual km {fmt_km(run)} is more than {fmt_km(LONG_TRIP_KM)} for one trip. Check the readings, or tick 'Long trip' to confirm.")
        route = trip_route_km(db.query(TransportTripChallan).filter(TransportTripChallan.trip_id == trip.id).all())
        if route is not None and route > 0 and run > route * ROUTE_SLACK:
            add_flag(trip, "KM_OVER_ROUTE")
            warnings.append(f"Actual km {fmt_km(run)} is more than the route's {fmt_km(route)} km by over 25%. The trip is flagged.")
        else:
            drop_flag(trip, "KM_OVER_ROUTE")
    elif trip.closing_km is not None and trip.opening_km is None:
        raise refuse(422, "Type the opening km as well as the closing km.")
    previous = _previous_closing(db, trip) if trip.opening_km is not None else None
    gap = (trip.opening_km - previous) if (previous is not None and trip.opening_km is not None) else None
    trip.unlogged_km_before = gap if (gap is not None and gap > 0) else None
    if gap is not None and gap > 0:
        warnings.append(f"{fmt_km(gap)} km between the last closing km and this opening km are not on any trip.")
    return warnings


def close_trip(db: Session, plants: list[str], trip_id: Any, body: dict, user: dict) -> dict:
    trip = _trip_in(db, plants, trip_id, lock=True)
    if trip.status != "OPEN":
        raise refuse(409, f"{trip.trip_no} is {trip.status.lower()}, so it cannot be closed again.")
    if "incentive" not in body and trip.driver_id:
        driver = db.query(TransportDriver).filter(TransportDriver.id == trip.driver_id).first()
        if driver and driver.default_incentive is not None and not trip.incentive:
            trip.incentive = driver.default_incentive
    opened_with = trip.opening_km
    warnings = _apply_close_numbers(db, trip, body, confirm_long=parse_bool(body.get("confirm_long")))
    trip.status, trip.closed_at, trip.closed_by = "CLOSED", now_utc(), actor(user)
    trip.version = int(trip.version or 1) + 1
    history(trip, "CLOSED", user, "; ".join(warnings) or None)
    _carry_closing_km(db, trip, opened_with, user)
    db.commit()
    payload = trip_payloads(db, [trip])[0]
    payload["warnings"] = warnings
    return payload


def _carry_closing_km(db: Session, trip: TransportTrip, opened_with: Optional[Decimal], user: dict) -> None:
    """"Start a new trip instead" (challan) opens a second trip while this one is still out, with the last reading
    known then, which is this trip's opening km. Once this trip closes, that later open trip starts from this
    closing km, so the odometer chain has no overlap (e2e 29 Nov 2026). A later opening km typed by hand is kept."""
    if trip.vehicle_id is None or trip.closing_km is None or opened_with is None:
        return
    later = (db.query(TransportTrip).filter(TransportTrip.vehicle_id == trip.vehicle_id, TransportTrip.status == "OPEN",
                                            TransportTrip.id != trip.id, TransportTrip.opened_at > trip.opened_at,
                                            TransportTrip.opening_km == opened_with, TransportTrip.opening_km < trip.closing_km)
             .with_for_update().all())
    for row in later:
        row.opening_km = trip.closing_km
        row.version = int(row.version or 1) + 1
        history(row, "EDITED", user, f"Opening km set to {fmt_km(trip.closing_km)}: {trip.trip_no} closed at that reading")


TRIP_EDIT_FIELDS = {"purpose", "driver_id", "driver_name", "driver_phone", "helpers", "notes", "trip_date", "opening_km", "closing_km",
                    "lr_no", "transporter_id", "transporter_name", "transporter_phone", "freight_amount", "transporter_bill_no", "toll",
                    "road_tax", "unloading", "food", "misc", "incentive", "helper_pay", "confirm_long", "reason", "version"}


def patch_trip(db: Session, plants: list[str], trip_id: Any, body: dict, user: dict) -> dict:
    trip = _trip_in(db, plants, trip_id, lock=True)
    unknown = sorted(set(body) - TRIP_EDIT_FIELDS)
    if unknown:
        raise refuse(422, "These trip fields cannot be changed here: " + ", ".join(unknown) + ".")
    if body.get("version") not in (None, "") and str(body["version"]).strip() != str(int(trip.version or 1)):
        raise refuse(409, f"{trip.trip_no} was changed by someone else just now. Refresh and try again.")
    reason = clean_text(body.get("reason"), 500)
    if trip.status == "VOID":
        raise refuse(409, f"{trip.trip_no} is void and cannot be changed.")
    if trip.status == "CLOSED":
        if not user_roles(user) & CLOSED_TRIP_EDIT_ROLES:
            raise refuse(403, "Only the plant manager can change a closed trip.")
        if not reason:
            raise refuse(422, "Give a reason for changing a closed trip.")
    before = trip_payloads(db, [trip], full=False)[0]
    if "purpose" in body:
        trip.purpose = parse_choice(body.get("purpose"), TRIP_PURPOSES, "purpose", default=trip.purpose)
    if "trip_date" in body:
        trip.trip_date = parse_date(body.get("trip_date"), "trip date", required=True)
    _resolve_driver(db, trip.plant_id, body, trip)
    if "transporter_id" in body or "transporter_name" in body:
        if body.get("transporter_id"):
            transporter = db.query(TransportTransporter).filter(TransportTransporter.id == parse_uuid(body["transporter_id"], "transporter"),
                                                                TransportTransporter.plant_id == trip.plant_id).first()
            if not transporter:
                raise refuse(404, "This transporter is not in this plant's list.")
            trip.transporter_id, trip.transporter_name = transporter.id, transporter.name
        else:
            trip.transporter_id, trip.transporter_name = None, clean_text(body.get("transporter_name"), 160)
    if "transporter_phone" in body:
        trip.transporter_phone = clean_text(body.get("transporter_phone"), 30)
    warnings: list[str] = []
    if trip.status == "CLOSED":
        warnings = _apply_close_numbers(db, trip, body, confirm_long=parse_bool(body.get("confirm_long")))
    else:
        for key, label in (("toll", "toll / Fastag"), ("road_tax", "road tax"), ("unloading", "unloading"), ("food", "lunch / dinner"),
                           ("misc", "misc"), ("incentive", "driver incentive"), ("helper_pay", "helper pay")):
            if key in body:
                setattr(trip, key, parse_number(body, key, label) or ZERO)
        if "helpers" in body:
            trip.helpers = parse_int(body, "helpers", "number of helpers", default=0)
        if "opening_km" in body:
            trip.opening_km = parse_number(body, "opening_km", "opening km", places=TENTH)
        if "closing_km" in body and body.get("closing_km") not in (None, ""):
            raise refuse(422, "Use Close trip to enter the closing km.")
        if "freight_amount" in body:
            trip.freight_amount = parse_number(body, "freight_amount", "freight")
        for key, limit in (("transporter_bill_no", 60), ("lr_no", 60), ("notes", 2000)):
            if key in body:
                setattr(trip, key, clean_text(body.get(key), limit))
    after = trip_payloads(db, [trip], full=False)[0]
    changed = [key for key in after if key not in {"flags", "cost", "version"} and before.get(key) != after.get(key)]
    trip.version = int(trip.version or 1) + 1
    history(trip, "EDITED" if trip.status == "OPEN" else "EDITED_AFTER_CLOSE", user,
            (f"{reason} · " if reason else "") + ("changed " + ", ".join(changed) if changed else "no change"))
    db.commit()
    payload = trip_payloads(db, [trip])[0]
    payload["warnings"] = warnings
    return payload


def void_trip(db: Session, plants: list[str], trip_id: Any, body: dict, user: dict) -> dict:
    trip = _trip_in(db, plants, trip_id, lock=True)
    reason = clean_text(body.get("reason"), 500)
    if not reason:
        raise refuse(422, "Give a reason for voiding this trip.")
    if trip.status == "VOID":
        return trip_payloads(db, [trip])[0]
    if db.query(TransportTripChallan.id).filter(TransportTripChallan.trip_id == trip.id).first():
        raise refuse(409, f"{trip.trip_no} carries challans, so it cannot be voided. Close it instead.")
    if trip.status == "CLOSED" and not user_roles(user) & CLOSED_TRIP_EDIT_ROLES:
        raise refuse(403, "Only the plant manager can void a closed trip.")
    trip.status = "VOID"
    trip.version = int(trip.version or 1) + 1
    history(trip, "VOIDED", user, reason)
    db.commit()
    return trip_payloads(db, [trip])[0]


# ── Challan seal: validation and attach ─────────────────────────────────────────────────────────
def transport_block(snapshot: dict) -> Optional[dict]:
    block = snapshot.get("transport") if isinstance(snapshot, dict) else None
    return block if isinstance(block, dict) else None


def transport_seal_gaps(snapshot: dict) -> list[str]:
    """What stops a seal, in words. New challans carry ``snapshot.transport`` (mode-aware rule); older snapshots
    keep the old rule (vehicle number and transporter name in ``snapshot.transporter``)."""
    block = transport_block(snapshot)
    if block is None:
        legacy = snapshot.get("transporter") if isinstance(snapshot.get("transporter"), dict) else {}
        gaps = []
        if not clean_text(legacy.get("vehicle_no")):
            gaps.append("the vehicle number is empty")
        if not clean_text(legacy.get("name")):
            gaps.append("the transporter name is empty")
        return gaps
    mode = str(block.get("mode") or "").strip().upper()
    if mode not in TRIP_MODES:
        return ["pick how the goods go (company vehicle, transporter, 2/4-wheeler or customer pickup)"]
    gaps = []
    if mode == "COMPANY":
        if not clean_text(block.get("vehicle_id")):
            gaps.append("pick the company vehicle")
        if not (clean_text(block.get("driver_id")) or clean_text(block.get("driver_name"))):
            gaps.append("pick the driver")
    elif mode == "TRANSPORTER":
        if not clean_text(block.get("transporter_name")):
            gaps.append("the transporter name is empty")
        if not clean_text(block.get("vehicle_no")):
            gaps.append("the vehicle number is empty")
        if not clean_text(block.get("driver_name")):
            gaps.append("the driver name is empty")
    elif mode == "TWO_FOUR_WHEELER":
        if not (clean_text(block.get("vehicle_id")) or clean_text(block.get("vehicle_no"))):
            gaps.append("pick the vehicle or type its number")
    elif mode == "CUSTOMER_PICKUP":
        if not clean_text(block.get("vehicle_no")):
            gaps.append("the customer's vehicle number is empty")
    return gaps


def challan_net_kg(snapshot: dict) -> Decimal:
    total = ZERO
    for item in snapshot.get("items") or []:
        if isinstance(item, dict):
            value = dec(item.get("net_weight"))
            if value is not None and value.is_finite() and value > 0:
                total += value
    return total


def _customer_of(db: Session, job_card: Any, snapshot: dict) -> tuple[Optional[str], Optional[str], Optional[Decimal]]:
    from ..models import SalesOrder
    customer = snapshot.get("customer") if isinstance(snapshot.get("customer"), dict) else {}
    customer_id = clean_text(customer.get("id"), 50)
    if not customer_id and getattr(job_card, "sales_order_id", None):
        customer_id = db.query(SalesOrder.customer_id).filter(SalesOrder.id == job_card.sales_order_id).scalar()
        customer_id = str(customer_id) if customer_id else None
    spec = getattr(job_card, "spec_snapshot", None) or {}
    name = clean_text(customer.get("name"), 200) or clean_text(spec.get("customer_name_snapshot") or spec.get("customer_name"), 200)
    route = dec(customer.get("route_km"))
    return customer_id, name, (route if route is not None and route > 0 else None)


def attach_dispatch(db: Session, *, dispatch: Any, job_card: Any, snapshot: dict, user: Optional[dict]) -> Optional[dict]:
    """Put a sealed challan on its trip (contract "At seal"). Idempotent: a challan already on a trip returns that link.

    Runs inside the caller's transaction (the seal), so the trip and the sealed challan commit together.
    Returns None for a challan without a transport block (older challans).
    """
    block = transport_block(snapshot)
    if block is None:
        return None
    existing = db.query(TransportTripChallan).filter(TransportTripChallan.dispatch_id == dispatch.id).first()
    if existing:
        trip = db.query(TransportTrip).filter(TransportTrip.id == existing.trip_id).first()
        return {"status": "LINKED", "trip_id": str(existing.trip_id), "trip_no": trip.trip_no if trip else None, "joined": True, "at": iso(now_utc())}
    plant_id = str(job_card.plant_id)
    mode = str(block.get("mode") or "").strip().upper()
    if mode not in TRIP_MODES:
        raise ValueError("The challan's transport mode is not known.")
    trip_date = parse_date(snapshot.get("date"), "challan date") or ist_today()
    today = ist_today()
    action = str(block.get("trip_action") or "JOIN").strip().upper()
    trip: Optional[TransportTrip] = None
    joined = False
    vehicle = None
    if mode in {"COMPANY", "TWO_FOUR_WHEELER"} and block.get("vehicle_id"):
        vehicle = (db.query(TransportVehicle).filter(TransportVehicle.id == parse_uuid(block.get("vehicle_id"), "vehicle"),
                                                     TransportVehicle.plant_id == plant_id).with_for_update().first())
        if not vehicle:
            raise ValueError("The vehicle on this challan is not in this plant's vehicle list.")
        if vehicle.vehicle_type not in TRIP_CAPABLE:
            raise ValueError(f"{vehicle.vehicle_no} is a forklift and cannot carry a challan trip.")
        if action != "NEW":
            trip = (db.query(TransportTrip).filter(TransportTrip.vehicle_id == vehicle.id, TransportTrip.status == "OPEN")
                    .order_by(TransportTrip.opened_at.desc()).with_for_update().first())
    elif mode in {"TRANSPORTER", "TWO_FOUR_WHEELER"}:
        key = vehicle_key_of(block.get("vehicle_no"))
        if not key:
            raise ValueError("The challan has no vehicle number.")
        db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"transport-trip:{plant_id}:{key}"})
        if action != "NEW":
            trip = (db.query(TransportTrip).filter(TransportTrip.plant_id == plant_id, TransportTrip.vehicle_key == key,
                                                   TransportTrip.mode == mode, TransportTrip.status == "OPEN",
                                                   TransportTrip.vehicle_id.is_(None), TransportTrip.trip_date == trip_date)
                    .order_by(TransportTrip.opened_at.desc()).with_for_update().first())
    if trip is not None:
        joined = True
        if ist_date_of(trip.opened_at) and ist_date_of(trip.opened_at) < today:
            add_flag(trip, "PREVIOUS_DAY_OPEN")
        if not trip.driver_name and (block.get("driver_id") or block.get("driver_name")):
            _driver_from_block(db, plant_id, block, trip)
        trip.version = int(trip.version or 1) + 1
    else:
        trip = TransportTrip(plant_id=plant_id, mode=mode, purpose="DELIVERY", status="OPEN", trip_date=trip_date, opened_at=now_utc(),
                             created_by=actor(user or {}), helpers=max(0, int(dec(block.get("helpers")) or 0)), flags=[], history=[])
        trip.id = uuid.uuid4()
        if vehicle is not None:
            trip.vehicle_id, trip.vehicle_no, trip.vehicle_key = vehicle.id, vehicle.vehicle_no, vehicle.vehicle_key
            trip.opening_km = last_odometer(db, vehicle.id)
        else:
            trip.vehicle_no, trip.vehicle_key = normalise_vehicle_no(block.get("vehicle_no"))
        _driver_from_block(db, plant_id, block, trip)
        if mode == "TRANSPORTER":
            trip.transporter_id = parse_uuid(block.get("transporter_id"), "transporter") if block.get("transporter_id") else None
            trip.transporter_name = clean_text(block.get("transporter_name"), 160)
            trip.transporter_phone = clean_text(block.get("transporter_phone"), 30)
            trip.lr_no = clean_text(block.get("lr_no"), 60)
            freight = dec(block.get("freight_amount"))
            trip.freight_amount = freight.quantize(CENT) if freight is not None and freight >= 0 else None
        trip.trip_no = allocate_trip_no(db, plant_id, trip_date)
        history(trip, "OPENED", user, f"Opened by challan {snapshot.get('challan_no') or snapshot.get('dispatch_ref') or ''}".strip())
        if mode == "CUSTOMER_PICKUP":
            trip.status, trip.closed_at, trip.closed_by = "CLOSED", now_utc(), actor(user or {}) or "system"
            history(trip, "CLOSED", user, "Customer pickup: closed at once at ₹0")
        db.add(trip)
        db.flush()
    customer_id, customer_name, route_km = _customer_of(db, job_card, snapshot)
    db.add(TransportTripChallan(plant_id=plant_id, trip_id=trip.id, dispatch_id=dispatch.id,
                                dispatch_ref=clean_text(snapshot.get("challan_no") or snapshot.get("dispatch_ref"), 120),
                                job_card_id=getattr(job_card, "id", None), customer_id=customer_id, customer_name=customer_name,
                                route_km=route_km, net_kg=challan_net_kg(snapshot), sealed_at=now_utc()))
    if joined:
        history(trip, "CHALLAN_ADDED", user, f"Challan {snapshot.get('challan_no') or snapshot.get('dispatch_ref') or dispatch.id} joined")
    db.flush()
    return {"status": "LINKED", "trip_id": str(trip.id), "trip_no": trip.trip_no, "joined": joined, "at": iso(now_utc())}


def _driver_from_block(db: Session, plant_id: str, block: dict, trip: TransportTrip) -> None:
    driver = None
    if block.get("driver_id"):
        driver = db.query(TransportDriver).filter(TransportDriver.id == parse_uuid(block.get("driver_id"), "driver"),
                                                  TransportDriver.plant_id == plant_id).first()
    trip.driver_id = driver.id if driver else None
    trip.driver_name = (driver.name if driver else None) or clean_text(block.get("driver_name"), 120)
    trip.driver_phone = clean_text(block.get("driver_phone"), 30) or (driver.phone if driver else None)


def attach_safely(db: Session, *, dispatch: Any, job_card: Any, snapshot: dict, user: Optional[dict]) -> dict:
    """The seal's call: attach inside a SAVEPOINT; any failure is recorded on the snapshot, never raised."""
    if transport_block(snapshot) is None:
        return snapshot
    if (snapshot.get("transport_link") or {}).get("status") == "LINKED":
        return snapshot
    try:
        with db.begin_nested():
            link = attach_dispatch(db, dispatch=dispatch, job_card=job_card, snapshot=snapshot, user=user)
    except Exception as exc:  # noqa: BLE001 - a transport problem must never stop the seal
        message = exc.detail if isinstance(exc, HTTPException) else str(exc)
        link = {"status": "FAILED", "error": (str(message) or exc.__class__.__name__)[:500], "at": iso(now_utc()),
                "retry": f"/transport/trips/attach-dispatch/{dispatch.id}"}
    return {**snapshot, "transport_link": link} if link else snapshot


def retry_attach(db: Session, plants: list[str], dispatch_id: Any, user: dict) -> dict:
    from ..models import Dispatch, JobCard
    key = parse_uuid(dispatch_id, "challan", required=True)
    row = (db.query(Dispatch, JobCard).join(JobCard, JobCard.id == Dispatch.job_card_id)
           .filter(Dispatch.id == key, JobCard.plant_id.in_([uuid.UUID(plant) for plant in plants])).first())
    if not row:
        raise refuse(404, "This challan is not in this plant.")
    dispatch, job_card = row
    if dispatch.status != "SEALED":
        raise refuse(409, "This challan is not sealed yet; it joins its trip when it is sealed.")
    snapshot = dict(dispatch.dispatch_snapshot or {})
    if transport_block(snapshot) is None:
        raise refuse(409, "This challan was made before the transport section, so it has no trip to join.")
    db.query(Dispatch).filter(Dispatch.id == dispatch.id).with_for_update().first()
    try:
        link = attach_dispatch(db, dispatch=dispatch, job_card=job_card, snapshot=snapshot, user=user)
    except HTTPException:
        db.rollback()
        raise
    except ValueError as exc:
        db.rollback()
        raise refuse(409, str(exc)) from exc
    dispatch.dispatch_snapshot = {**snapshot, "transport_link": link}
    flag_modified(dispatch, "dispatch_snapshot")
    db.commit()
    trip = db.query(TransportTrip).filter(TransportTrip.id == uuid.UUID(link["trip_id"])).first()
    return {"transport_link": link, "trip": trip_payloads(db, [trip])[0] if trip else None}


# ── Fuel ────────────────────────────────────────────────────────────────────────────────────────
def fuel_payloads(db: Session, rows: list[TransportFuelEntry]) -> list[dict]:
    vehicles = dict(db.query(TransportVehicle.id, TransportVehicle.vehicle_no).filter(TransportVehicle.id.in_([r.vehicle_id for r in rows])).all()) if rows else {}
    station_ids = [r.station_id for r in rows if r.station_id]
    stations = dict(db.query(TransportFuelStation.id, TransportFuelStation.name).filter(TransportFuelStation.id.in_(station_ids)).all()) if station_ids else {}
    return [{"id": str(r.id), "plant_id": r.plant_id, "date": iso(r.date), "vehicle_id": str(r.vehicle_id), "vehicle_no": vehicles.get(r.vehicle_id),
             "fuel_type": r.fuel_type, "unit": FUEL_UNITS.get(r.fuel_type), "qty": qty_out(r.qty), "rate": ratio_out(r.rate, "0.001"),
             "amount": money_out(r.amount), "station_id": str(r.station_id) if r.station_id else None, "station_name": stations.get(r.station_id),
             "bill_no": r.bill_no, "odometer_km": km_out(r.odometer_km), "paid_by": r.paid_by, "notes": r.notes, "status": r.status,
             "flags": list(r.flags or []), "void_reason": r.void_reason} for r in rows]


def _apply_fuel(db: Session, entry: TransportFuelEntry, body: dict, plant_id: str, *, creating: bool) -> list[str]:
    if creating or "vehicle_id" in body:
        vehicle = _vehicle_in(db, [plant_id], body.get("vehicle_id"))
        if vehicle.fuel_type == "NONE":
            raise refuse(422, f"{vehicle.vehicle_no} is set to no fuel. Change its fuel in Masters › Transport first.")
        entry.vehicle_id, entry.fuel_type = vehicle.id, vehicle.fuel_type
    if creating or "date" in body:
        entry.date = parse_date(body.get("date"), "date", required=True)
    if creating or "qty" in body:
        entry.qty = parse_number(body, "qty", "quantity", places=Decimal("0.001"), required=True, strict_positive=True)
    if creating or "rate" in body:
        entry.rate = parse_number(body, "rate", "rate", places=Decimal("0.001"), required=True, strict_positive=True)
    typed = parse_number(body, "amount", "amount") if body.get("amount") not in (None, "") else None
    if typed is not None:
        entry.amount = typed
    elif creating or "qty" in body or "rate" in body:
        entry.amount = (entry.qty * entry.rate).quantize(CENT, rounding=ROUND_HALF_UP)
    if creating or "station_id" in body:
        entry.station_id = None
        if body.get("station_id"):
            station = db.query(TransportFuelStation).filter(TransportFuelStation.id == parse_uuid(body["station_id"], "fuel station"),
                                                            TransportFuelStation.plant_id == plant_id).first()
            if not station:
                raise refuse(404, "This fuel station is not in this plant's list.")
            entry.station_id = station.id
    if creating or "paid_by" in body:
        entry.paid_by = parse_choice(body.get("paid_by"), PAID_BY, "paid by", default="CASH")
    if entry.paid_by == "ACCOUNT":
        station = db.query(TransportFuelStation).filter(TransportFuelStation.id == entry.station_id).first() if entry.station_id else None
        if not station or not station.has_account:
            raise refuse(422, "Paid by station account needs a fuel station that keeps an account. Pick that station, or choose cash.")
    for key, limit in (("bill_no", 60), ("notes", 2000)):
        if key in body:
            setattr(entry, key, clean_text(body.get(key), limit))
    if creating or "odometer_km" in body:
        entry.odometer_km = parse_number(body, "odometer_km", "odometer", places=TENTH)
    warnings: list[str] = []
    flags = [flag for flag in (entry.flags or []) if flag != "ODOMETER_BELOW_PREVIOUS"]
    if entry.odometer_km is not None:
        previous = (db.query(func.max(TransportFuelEntry.odometer_km)).filter(
            TransportFuelEntry.vehicle_id == entry.vehicle_id, TransportFuelEntry.status == "ACTIVE", TransportFuelEntry.date <= entry.date,
            TransportFuelEntry.odometer_km.isnot(None), TransportFuelEntry.id != entry.id).scalar())
        if previous is not None and entry.odometer_km < previous:
            flags.append("ODOMETER_BELOW_PREVIOUS")
            warnings.append(f"The odometer {fmt_km(entry.odometer_km)} is lower than the last fill's {fmt_km(previous)}. Saved and flagged; check the reading.")
    entry.flags = flags
    touch(entry, "flags")
    return warnings


def list_fuel(db: Session, plants: list[str], *, vehicle_id: Optional[str], station_id: Optional[str], start: Optional[date], end: Optional[date],
              include_void: bool = True) -> dict:
    query = db.query(TransportFuelEntry).filter(TransportFuelEntry.plant_id.in_(plants))
    if vehicle_id:
        query = query.filter(TransportFuelEntry.vehicle_id == parse_uuid(vehicle_id, "vehicle"))
    if station_id:
        query = query.filter(TransportFuelEntry.station_id == parse_uuid(station_id, "fuel station"))
    if start:
        query = query.filter(TransportFuelEntry.date >= start)
    if end:
        query = query.filter(TransportFuelEntry.date <= end)
    if not include_void:
        query = query.filter(TransportFuelEntry.status == "ACTIVE")
    rows = query.order_by(TransportFuelEntry.date.desc(), TransportFuelEntry.created_at.desc()).limit(2000).all()
    active = [row for row in rows if row.status == "ACTIVE"]
    return {"items": fuel_payloads(db, rows), "total": len(rows),
            "totals": {"amount": money_out(sum((row.amount for row in active), ZERO)), "entries": len(active)}}


def create_fuel(db: Session, plant_id: str, body: dict, user: dict) -> dict:
    entry = TransportFuelEntry(plant_id=plant_id, created_by=actor(user), flags=[], status="ACTIVE")
    entry.id = uuid.uuid4()
    warnings = _apply_fuel(db, entry, body, plant_id, creating=True)
    db.add(entry)
    db.commit()
    return {**fuel_payloads(db, [entry])[0], "warnings": warnings}


def _fuel_in(db: Session, plants: list[str], entry_id: Any) -> TransportFuelEntry:
    entry = (db.query(TransportFuelEntry).filter(TransportFuelEntry.id == parse_uuid(entry_id, "fuel entry", required=True),
                                                 TransportFuelEntry.plant_id.in_(plants)).with_for_update().first())
    if not entry:
        raise refuse(404, "This fuel entry is not in this plant.")
    return entry


def update_fuel(db: Session, plants: list[str], entry_id: Any, body: dict) -> dict:
    entry = _fuel_in(db, plants, entry_id)
    if entry.status == "VOID":
        raise refuse(409, "This fuel entry is void and cannot be changed.")
    warnings = _apply_fuel(db, entry, body, entry.plant_id, creating=False)
    db.commit()
    return {**fuel_payloads(db, [entry])[0], "warnings": warnings}


def void_row(db: Session, row: Any, body: dict, what: str) -> None:
    reason = clean_text(body.get("reason"), 500)
    if not reason:
        raise refuse(422, f"Give a reason for voiding this {what}.")
    if row.status == "VOID":
        return
    row.status = "VOID"
    if hasattr(row, "void_reason"):
        row.void_reason = reason
    elif hasattr(row, "note"):
        row.note = ((row.note + " · ") if row.note else "") + f"Void: {reason}"


def void_fuel(db: Session, plants: list[str], entry_id: Any, body: dict) -> dict:
    entry = _fuel_in(db, plants, entry_id)
    void_row(db, entry, body, "fuel entry")
    db.commit()
    return fuel_payloads(db, [entry])[0]


def create_station_payment(db: Session, plants: list[str], station_id: Any, body: dict, user: dict) -> dict:
    station = (db.query(TransportFuelStation).filter(TransportFuelStation.id == parse_uuid(station_id, "fuel station", required=True),
                                                     TransportFuelStation.plant_id.in_(plants)).first())
    if not station:
        raise refuse(404, "This fuel station is not in this plant's list.")
    if not station.has_account:
        raise refuse(409, f"{station.name} has no credit account, so payments to it are not kept here.")
    payment = TransportFuelStationPayment(plant_id=station.plant_id, station_id=station.id, status="ACTIVE", created_by=actor(user),
                                          date=parse_date(body.get("date"), "payment date", required=True),
                                          amount=parse_number(body, "amount", "amount", required=True, strict_positive=True),
                                          ref=clean_text(body.get("ref"), 80), note=clean_text(body.get("note"), 1000))
    db.add(payment)
    db.commit()
    return {"id": str(payment.id), "station_id": str(station.id), "date": iso(payment.date), "amount": money_out(payment.amount),
            "ref": payment.ref, "note": payment.note, "status": payment.status, "balance": money_out(station_balances(db, [station]).get(station.id))}


# ── Maintenance, tyres, batteries ───────────────────────────────────────────────────────────────
def maintenance_payloads(db: Session, events: list[TransportMaintenanceEvent]) -> list[dict]:
    ids = [event.id for event in events]
    parts: dict[uuid.UUID, list[TransportMaintenancePart]] = defaultdict(list)
    if ids:
        for part in db.query(TransportMaintenancePart).filter(TransportMaintenancePart.event_id.in_(ids)).order_by(TransportMaintenancePart.created_at.asc()).all():
            parts[part.event_id].append(part)
    vehicles = dict(db.query(TransportVehicle.id, TransportVehicle.vehicle_no).filter(TransportVehicle.id.in_([e.vehicle_id for e in events])).all()) if events else {}
    return [{"id": str(e.id), "plant_id": e.plant_id, "date": iso(e.date), "vehicle_id": str(e.vehicle_id), "vehicle_no": vehicles.get(e.vehicle_id),
             "driver_id": str(e.driver_id) if e.driver_id else None, "driver_name": e.driver_name, "type": e.type,
             "expense_category": e.expense_category, "garage": e.garage, "bill_no": e.bill_no, "odometer_km": km_out(e.odometer_km),
             "description": e.description, "total_cost": money_out(e.total_cost), "downtime_days": km_out(e.downtime_days),
             "parts": [{"id": str(p.id), "spare_type": p.spare_type, "position": p.position, "serial_no": p.serial_no, "make": p.make,
                        "qty": km_out(p.qty) if p.qty is not None else None, "rate": money_out(p.rate), "removed_serial_no": p.removed_serial_no}
                       for p in parts.get(e.id, [])],
             "document_ids": list(e.document_ids or []), "status": e.status, "void_reason": e.void_reason} for e in events]


def _serial(value: Any) -> Optional[str]:
    """Serial numbers are text, kept as typed (only outer spaces trimmed): "00B17" stays "00B17"."""
    if value is None:
        return None
    text_value = str(value).strip()
    return text_value[:80] if text_value else None


def _parse_parts(body: dict, vehicle: TransportVehicle, event_type: str) -> list[dict]:
    raw = body.get("parts") or []
    if not isinstance(raw, list):
        raise refuse(422, "Parts must be a list.")
    parts = []
    positions = [str(item).upper() for item in (vehicle.tyre_positions or [])]
    for index, row in enumerate(raw, start=1):
        if not isinstance(row, dict):
            raise refuse(422, f"Spare {index} is not filled in properly.")
        spare_type = parse_choice(row.get("spare_type"), SPARE_TYPES, f"type of spare {index}")
        if not spare_type:
            raise refuse(422, f"Pick the type of spare {index} (tyre, battery or other).")
        serial = _serial(row.get("serial_no"))
        if event_type == "SPARE_CHANGE" and not serial:
            raise refuse(422, f"Type the serial number printed on spare {index}.")
        position = re.sub(r"\s+", "", str(row.get("position") or "")).upper() or None
        if position and spare_type != "TYRE":
            raise refuse(422, f"Spare {index} has a position, but only tyres have positions.")
        if position and position not in positions:
            raise refuse(422, f"{position} is not a tyre position on {vehicle.vehicle_no} (" + ", ".join(positions) + ").")
        qty = parse_number(row, "qty", f"quantity of spare {index}", places=CENT, strict_positive=True) or Decimal("1")
        parts.append({"spare_type": spare_type, "position": position, "serial_no": serial, "make": clean_text(row.get("make"), 160),
                      "qty": qty, "rate": parse_number(row, "rate", f"rate of spare {index}"),
                      "removed_serial_no": _serial(row.get("removed_serial_no")), "id": row.get("id")})
    if event_type == "SPARE_CHANGE" and not parts:
        raise refuse(422, "A spare change needs at least one spare with its type and serial number.")
    taken = [part["position"] for part in parts if part["position"]]
    if len(taken) != len(set(taken)):
        raise refuse(422, "Two spares are on the same tyre position in one entry.")
    return parts


def _fit(db: Session, event: TransportMaintenanceEvent, part: TransportMaintenancePart) -> None:
    """Write the register: close what was at that position (km run = odometer now − odometer at fit), fit the new one."""
    kind = "BATTERY" if part.spare_type == "BATTERY" else "TYRE"
    position = "BATTERY" if kind == "BATTERY" else part.position
    if not position:
        return
    current = (db.query(TransportTyreFitment).filter(TransportTyreFitment.vehicle_id == event.vehicle_id, TransportTyreFitment.kind == kind,
                                                     TransportTyreFitment.position == position, TransportTyreFitment.status == "ACTIVE",
                                                     TransportTyreFitment.removed_on.is_(None)).with_for_update().first())
    if current is not None:
        current.removed_on = event.date
        current.removed_km = event.odometer_km
        current.km_run = (event.odometer_km - current.fitted_km) if (event.odometer_km is not None and current.fitted_km is not None) else None
        current.removed_by_part_id = part.id
    db.add(TransportTyreFitment(plant_id=event.plant_id, vehicle_id=event.vehicle_id, kind=kind, position=position, serial_no=part.serial_no,
                                make=part.make, rate=part.rate, fitted_on=event.date, fitted_km=event.odometer_km, source="EVENT",
                                part_id=part.id, status="ACTIVE"))


def _apply_maintenance_header(db: Session, event: TransportMaintenanceEvent, body: dict, *, creating: bool) -> None:
    if creating or "type" in body:
        event.type = parse_choice(body.get("type"), MAINTENANCE_TYPES, "type")
        if not event.type:
            raise refuse(422, "Pick the type: regular service, spare change, breakdown, other or expense.")
    if creating or "expense_category" in body or "type" in body:
        category = parse_choice(body.get("expense_category"), EXPENSE_CATEGORIES, "expense category") if event.type == "EXPENSE" else None
        event.expense_category = (category or (event.expense_category if not creating else None) or "OTHER") if event.type == "EXPENSE" else None
    if creating or "date" in body:
        event.date = parse_date(body.get("date"), "date", required=True)
    if creating or "total_cost" in body:
        event.total_cost = parse_number(body, "total_cost", "total cost", required=False) or ZERO
    if "odometer_km" in body or creating:
        event.odometer_km = parse_number(body, "odometer_km", "odometer", places=TENTH)
    if "downtime_days" in body:
        event.downtime_days = parse_number(body, "downtime_days", "days off-road", places=TENTH)
    for key, limit in (("garage", 160), ("bill_no", 60), ("description", 4000)):
        if key in body:
            setattr(event, key, clean_text(body.get(key), limit))
    if "driver_id" in body or "driver_name" in body:
        if body.get("driver_id"):
            driver = _driver_in(db, [event.plant_id], body["driver_id"])
            event.driver_id, event.driver_name = driver.id, driver.name
        else:
            event.driver_id, event.driver_name = None, clean_text(body.get("driver_name"), 120)
    if "document_ids" in body:
        ids = body.get("document_ids") or []
        if not isinstance(ids, list):
            raise refuse(422, "Document ids must be a list.")
        event.document_ids = [str(parse_uuid(value, "document")) for value in ids]
        touch(event, "document_ids")


def create_maintenance(db: Session, plant_id: str, body: dict, user: dict) -> dict:
    vehicle = _vehicle_in(db, [plant_id], body.get("vehicle_id"), lock=True)
    event = TransportMaintenanceEvent(plant_id=plant_id, vehicle_id=vehicle.id, status="ACTIVE", created_by=actor(user), document_ids=[])
    event.id = uuid.uuid4()
    _apply_maintenance_header(db, event, body, creating=True)
    parts = _parse_parts(body, vehicle, event.type)
    db.add(event)
    db.flush()
    for row in parts:
        part = TransportMaintenancePart(plant_id=plant_id, event_id=event.id, spare_type=row["spare_type"], position=row["position"],
                                        serial_no=row["serial_no"], make=row["make"], qty=row["qty"], rate=row["rate"],
                                        removed_serial_no=row["removed_serial_no"])
        part.id = uuid.uuid4()
        db.add(part)
        db.flush()
        if row["position"] or (row["spare_type"] == "BATTERY" and row["serial_no"]):
            _fit(db, event, part)
    db.commit()
    return maintenance_payloads(db, [event])[0]


def _event_in(db: Session, plants: list[str], event_id: Any) -> TransportMaintenanceEvent:
    event = (db.query(TransportMaintenanceEvent).filter(TransportMaintenanceEvent.id == parse_uuid(event_id, "maintenance entry", required=True),
                                                        TransportMaintenanceEvent.plant_id.in_(plants)).with_for_update().first())
    if not event:
        raise refuse(404, "This maintenance entry is not in this plant.")
    return event


def update_maintenance(db: Session, plants: list[str], event_id: Any, body: dict) -> dict:
    """Header fields change freely; on parts only make, qty, rate, serial and removed serial (the register follows).
    A different spare type or position means void the entry and enter it again."""
    event = _event_in(db, plants, event_id)
    if event.status == "VOID":
        raise refuse(409, "This maintenance entry is void and cannot be changed.")
    if "vehicle_id" in body and str(body.get("vehicle_id")) != str(event.vehicle_id):
        raise refuse(422, "The vehicle of an entry cannot be changed. Void it and enter it again on the right vehicle.")
    before_type = event.type
    _apply_maintenance_header(db, event, body, creating=False)
    if before_type != event.type and "SPARE_CHANGE" in (before_type, event.type):
        raise refuse(422, "A spare change cannot be turned into another type (or back). Void it and enter it again.")
    if "parts" in body:
        current = {str(part.id): part for part in db.query(TransportMaintenancePart).filter(TransportMaintenancePart.event_id == event.id).all()}
        for index, row in enumerate(body.get("parts") or [], start=1):
            part = current.get(str((row or {}).get("id")))
            if part is None:
                raise refuse(422, f"Spare {index} is new; add new spares as a new entry.")
            if "spare_type" in row and str(row["spare_type"]).upper() != part.spare_type or \
                    "position" in row and (str(row.get("position") or "").upper() or None) != part.position:
                raise refuse(422, "A spare's type or tyre position cannot be changed. Void the entry and enter it again.")
            if "serial_no" in row:
                serial = _serial(row.get("serial_no"))
                if event.type == "SPARE_CHANGE" and not serial:
                    raise refuse(422, f"Type the serial number printed on spare {index}.")
                part.serial_no = serial
            if "make" in row:
                part.make = clean_text(row.get("make"), 160)
            if "qty" in row:
                part.qty = parse_number(row, "qty", f"quantity of spare {index}", strict_positive=True) or Decimal("1")
            if "rate" in row:
                part.rate = parse_number(row, "rate", f"rate of spare {index}")
            if "removed_serial_no" in row:
                part.removed_serial_no = _serial(row.get("removed_serial_no"))
            for fitment in db.query(TransportTyreFitment).filter(TransportTyreFitment.part_id == part.id).all():
                fitment.serial_no, fitment.make, fitment.rate = part.serial_no, part.make, part.rate
    if "odometer_km" in body or "date" in body:
        for part_id, in db.query(TransportMaintenancePart.id).filter(TransportMaintenancePart.event_id == event.id).all():
            for fitment in db.query(TransportTyreFitment).filter(TransportTyreFitment.part_id == part_id).all():
                fitment.fitted_on, fitment.fitted_km = event.date, event.odometer_km
            for fitment in db.query(TransportTyreFitment).filter(TransportTyreFitment.removed_by_part_id == part_id).all():
                fitment.removed_on, fitment.removed_km = event.date, event.odometer_km
                fitment.km_run = (event.odometer_km - fitment.fitted_km) if (event.odometer_km is not None and fitment.fitted_km is not None) else None
    db.commit()
    return maintenance_payloads(db, [event])[0]


def void_maintenance(db: Session, plants: list[str], event_id: Any, body: dict) -> dict:
    event = _event_in(db, plants, event_id)
    if event.status == "VOID":
        return maintenance_payloads(db, [event])[0]
    part_ids = [row[0] for row in db.query(TransportMaintenancePart.id).filter(TransportMaintenancePart.event_id == event.id).all()]
    fitted = db.query(TransportTyreFitment).filter(TransportTyreFitment.part_id.in_(part_ids), TransportTyreFitment.status == "ACTIVE").all() if part_ids else []
    if any(row.removed_on is not None for row in fitted):
        raise refuse(409, "A later entry already replaced a tyre or battery fitted here. Void that later entry first.")
    void_row(db, event, body, "maintenance entry")
    for row in fitted:
        row.status = "VOID"
    if part_ids:
        for row in db.query(TransportTyreFitment).filter(TransportTyreFitment.removed_by_part_id.in_(part_ids)).all():
            row.removed_on = row.removed_km = row.km_run = row.removed_by_part_id = None
    db.commit()
    return maintenance_payloads(db, [event])[0]


def list_maintenance(db: Session, plants: list[str], *, vehicle_id: Optional[str], event_type: Optional[str], start: Optional[date],
                     end: Optional[date], include_void: bool = True) -> dict:
    query = db.query(TransportMaintenanceEvent).filter(TransportMaintenanceEvent.plant_id.in_(plants))
    if vehicle_id:
        query = query.filter(TransportMaintenanceEvent.vehicle_id == parse_uuid(vehicle_id, "vehicle"))
    if event_type:
        query = query.filter(TransportMaintenanceEvent.type == parse_choice(event_type, MAINTENANCE_TYPES, "type"))
    if start:
        query = query.filter(TransportMaintenanceEvent.date >= start)
    if end:
        query = query.filter(TransportMaintenanceEvent.date <= end)
    if not include_void:
        query = query.filter(TransportMaintenanceEvent.status == "ACTIVE")
    rows = query.order_by(TransportMaintenanceEvent.date.desc(), TransportMaintenanceEvent.created_at.desc()).limit(2000).all()
    active = [row for row in rows if row.status == "ACTIVE"]
    return {"items": maintenance_payloads(db, rows), "total": len(rows),
            "totals": {"total_cost": money_out(sum((row.total_cost for row in active), ZERO)), "entries": len(active)}}


def _fitment_out(row: TransportTyreFitment, odometer: Optional[Decimal]) -> dict:
    run = row.km_run
    if row.removed_on is None and row.fitted_km is not None and odometer is not None:
        run = max(ZERO, odometer - row.fitted_km)
    return {"id": str(row.id), "position": row.position, "serial_no": row.serial_no, "make": row.make, "rate": money_out(row.rate),
            "fitted_on": iso(row.fitted_on), "fitted_km": km_out(row.fitted_km), "removed_on": iso(row.removed_on),
            "removed_km": km_out(row.removed_km), "km_run": km_out(run), "source": row.source}


def vehicle_tyres(db: Session, plants: list[str], vehicle_id: Any) -> dict:
    vehicle = _vehicle_in(db, plants, vehicle_id)
    odometer = last_odometer(db, vehicle.id)
    rows = (db.query(TransportTyreFitment).filter(TransportTyreFitment.vehicle_id == vehicle.id, TransportTyreFitment.status == "ACTIVE")
            .order_by(TransportTyreFitment.fitted_on.asc().nullsfirst(), TransportTyreFitment.created_at.asc()).all())
    current = {(row.kind, row.position): row for row in rows if row.removed_on is None}
    positions = []
    for position in vehicle.tyre_positions or []:
        row = current.get(("TYRE", position))
        positions.append(_fitment_out(row, odometer) if row else {"position": position, "serial_no": None, "make": None, "fitted_on": None,
                                                                   "fitted_km": None, "km_run": None, "rate": None})
    extra = [_fitment_out(row, odometer) for (kind, position), row in current.items() if kind == "TYRE" and position not in (vehicle.tyre_positions or [])]
    battery = current.get(("BATTERY", "BATTERY"))
    return {"vehicle_id": str(vehicle.id), "vehicle_no": vehicle.vehicle_no, "last_odometer_km": km_out(odometer),
            "positions": positions + extra, "battery": _fitment_out(battery, odometer) if battery else None,
            "history": [{**_fitment_out(row, odometer), "kind": row.kind} for row in sorted(rows, key=lambda r: (r.removed_on or date.max), reverse=True)
                        if row.removed_on is not None]}


def load_opening_tyres(db: Session, plants: list[str], vehicle_id: Any, items: Any) -> dict:
    vehicle = _vehicle_in(db, plants, vehicle_id, lock=True)
    if db.query(TransportTyreFitment.id).filter(TransportTyreFitment.vehicle_id == vehicle.id, TransportTyreFitment.status == "ACTIVE").first():
        raise refuse(409, f"{vehicle.vehicle_no} already has tyre history; enter changes as a spare change instead.")
    if not isinstance(items, list) or not items:
        raise refuse(422, "Send the tyres fitted today: position, serial number, make, fitted on and rate.")
    positions = [str(item).upper() for item in (vehicle.tyre_positions or [])]
    seen = set()
    for index, row in enumerate(items, start=1):
        if not isinstance(row, dict):
            raise refuse(422, f"Row {index} is not filled in properly.")
        position = re.sub(r"\s+", "", str(row.get("position") or "")).upper()
        kind = "BATTERY" if position == "BATTERY" else "TYRE"
        if kind == "TYRE" and position not in positions:
            raise refuse(422, f"{position or 'A blank position'} is not a tyre position on {vehicle.vehicle_no} (" + ", ".join(positions) + ").")
        if position in seen:
            raise refuse(422, f"{position} is listed twice.")
        seen.add(position)
        serial = _serial(row.get("serial_no"))
        if not serial:
            raise refuse(422, f"Type the serial number of the {position} {'battery' if kind == 'BATTERY' else 'tyre'}.")
        fitted_km = parse_number(row, "fitted_km", f"{position} fitted km", places=TENTH)
        db.add(TransportTyreFitment(plant_id=vehicle.plant_id, vehicle_id=vehicle.id, kind=kind, position=position, serial_no=serial,
                                    make=clean_text(row.get("make"), 160), rate=parse_number(row, "rate", f"{position} rate"),
                                    fitted_on=parse_date(row.get("fitted_on"), f"{position} fitted-on date"),
                                    fitted_km=fitted_km if fitted_km is not None else vehicle.opening_odometer_km, source="OPENING", status="ACTIVE"))
    db.commit()
    return vehicle_tyres(db, plants, vehicle.id)


# ── Driver pay ──────────────────────────────────────────────────────────────────────────────────
def payment_payloads(db: Session, rows: list[TransportDriverPayment]) -> list[dict]:
    names = dict(db.query(TransportDriver.id, TransportDriver.name).filter(TransportDriver.id.in_([r.driver_id for r in rows])).all()) if rows else {}
    return [{"id": str(r.id), "plant_id": r.plant_id, "driver_id": str(r.driver_id), "driver_name": names.get(r.driver_id), "date": iso(r.date),
             "kind": r.kind, "amount": money_out(r.amount), "note": r.note, "status": r.status, "void_reason": r.void_reason} for r in rows]


def create_driver_payment(db: Session, plant_id: str, body: dict, user: dict) -> dict:
    driver = _driver_in(db, [plant_id], body.get("driver_id"))
    kind = parse_choice(body.get("kind"), DRIVER_PAYMENT_KINDS, "kind")
    if not kind:
        raise refuse(422, "Pick the kind: advance, allowance, fixed pay or other.")
    row = TransportDriverPayment(plant_id=plant_id, driver_id=driver.id, kind=kind, status="ACTIVE", created_by=actor(user),
                                 date=parse_date(body.get("date"), "date", required=True),
                                 amount=parse_number(body, "amount", "amount", required=True, strict_positive=True), note=clean_text(body.get("note"), 1000))
    db.add(row)
    db.commit()
    return payment_payloads(db, [row])[0]


def list_driver_payments(db: Session, plants: list[str], *, driver_id: Optional[str], month: Optional[str]) -> dict:
    query = db.query(TransportDriverPayment).filter(TransportDriverPayment.plant_id.in_(plants))
    if driver_id:
        query = query.filter(TransportDriverPayment.driver_id == parse_uuid(driver_id, "driver"))
    if month:
        first, last = month_bounds(month)
        query = query.filter(TransportDriverPayment.date >= first, TransportDriverPayment.date <= last)
    rows = query.order_by(TransportDriverPayment.date.desc(), TransportDriverPayment.created_at.desc()).limit(2000).all()
    return {"items": payment_payloads(db, rows), "total": len(rows)}


def void_driver_payment(db: Session, plants: list[str], payment_id: Any, body: dict) -> dict:
    row = (db.query(TransportDriverPayment).filter(TransportDriverPayment.id == parse_uuid(payment_id, "payment", required=True),
                                                   TransportDriverPayment.plant_id.in_(plants)).with_for_update().first())
    if not row:
        raise refuse(404, "This payment is not in this plant.")
    void_row(db, row, body, "payment")
    db.commit()
    return payment_payloads(db, [row])[0]


def driver_pay(db: Session, plants: list[str], month: Optional[str]) -> dict:
    """Per driver and month: trips, km, incentive, helper pay, food and the payments typed for the month.
    total = incentive + helper pay + food + allowance + fixed pay + other; an advance is shown, and net_payable = total − advance."""
    key = month or month_key(ist_today())
    first, last = month_bounds(key)
    drivers = {row.id: row for row in db.query(TransportDriver).filter(TransportDriver.plant_id.in_(plants)).all()}
    rows: dict[uuid.UUID, dict] = {}

    def row_for(driver_id: uuid.UUID) -> dict:
        if driver_id not in rows:
            driver = drivers.get(driver_id)
            rows[driver_id] = {"driver_id": str(driver_id), "driver_name": driver.name if driver else None, "trips": 0, "km": ZERO,
                               "incentive": ZERO, "helper_pay": ZERO, "food": ZERO, "payments": {kind: ZERO for kind in DRIVER_PAYMENT_KINDS}}
        return rows[driver_id]

    unlinked = 0
    for trip in (db.query(TransportTrip).filter(TransportTrip.plant_id.in_(plants), TransportTrip.status == "CLOSED",
                                                TransportTrip.trip_date >= first, TransportTrip.trip_date <= last).all()):
        if not trip.driver_id:
            if trip.mode in {"COMPANY", "TWO_FOUR_WHEELER"} and trip.driver_name:
                unlinked += 1
            continue
        row = row_for(trip.driver_id)
        row["trips"] += 1
        row["km"] += actual_km(trip) or ZERO
        row["incentive"] += trip.incentive or ZERO
        row["helper_pay"] += trip.helper_pay or ZERO
        row["food"] += trip.food or ZERO
    for payment in (db.query(TransportDriverPayment).filter(TransportDriverPayment.plant_id.in_(plants), TransportDriverPayment.status == "ACTIVE",
                                                            TransportDriverPayment.date >= first, TransportDriverPayment.date <= last).all()):
        row_for(payment.driver_id)["payments"][payment.kind] += payment.amount
    for driver in drivers.values():
        if driver.active:
            row_for(driver.id)
    out = []
    totals = {"trips": 0, "km": ZERO, "incentive": ZERO, "helper_pay": ZERO, "food": ZERO, "advance": ZERO, "total": ZERO}
    for row in sorted(rows.values(), key=lambda item: (item["driver_name"] or "").lower()):
        payments = row["payments"]
        total = row["incentive"] + row["helper_pay"] + row["food"] + payments["ALLOWANCE"] + payments["FIXED_PAY"] + payments["OTHER"]
        for name in ("trips", "km", "incentive", "helper_pay", "food"):
            totals[name] += row[name]
        totals["advance"] += payments["ADVANCE"]
        totals["total"] += total
        out.append({**row, "km": km_out(row["km"]), "incentive": money_out(row["incentive"]), "helper_pay": money_out(row["helper_pay"]),
                    "food": money_out(row["food"]), "payments": {kind: money_out(value) for kind, value in payments.items()},
                    "total": money_out(total), "net_payable": money_out(total - payments["ADVANCE"])})
    notes = [f"{unlinked} company trip(s) this month have a typed driver name instead of a driver from the list; they are not counted here."] if unlinked else []
    return {"month": key, "items": out, "total": len(out),
            "totals": {key_: (km_out(value) if key_ == "km" else value if key_ == "trips" else money_out(value)) for key_, value in totals.items()},
            "notes": notes}


# ── Reports ─────────────────────────────────────────────────────────────────────────────────────
def _closed_trips(db: Session, plants: list[str], start: date, end: date, vehicle_id: Optional[str] = None) -> list[TransportTrip]:
    query = db.query(TransportTrip).filter(TransportTrip.plant_id.in_(plants), TransportTrip.status == "CLOSED",
                                           TransportTrip.trip_date >= start, TransportTrip.trip_date <= end)
    if vehicle_id:
        query = query.filter(TransportTrip.vehicle_id == parse_uuid(vehicle_id, "vehicle"))
    return query.order_by(TransportTrip.trip_date.asc(), TransportTrip.opened_at.asc()).all()


def _open_note(db: Session, plants: list[str], start: date, end: date, book: RateBook) -> None:
    count = db.query(TransportTrip.id).filter(TransportTrip.plant_id.in_(plants), TransportTrip.status == "OPEN",
                                              TransportTrip.trip_date >= start, TransportTrip.trip_date <= end).count()
    if count:
        book.note(f"{count} trip(s) in this period are still open; they are costed once closed.")


def report_customer_cost(db: Session, plants: list[str], start: date, end: date, basis: str = "running") -> dict:
    basis = (basis or "running").strip().lower()
    if basis not in {"running", "full"}:
        raise refuse(422, "Basis must be running or full.")
    book = RateBook(db)
    trips = _closed_trips(db, plants, start, end)
    challans = _challans_by_trip(db, [trip.id for trip in trips])
    customers: dict[str, dict] = {}
    unshared = 0
    for trip in trips:
        rows = challans.get(trip.id, [])
        total_kg = sum((row.net_kg or ZERO for row in rows), ZERO)
        cost = trip_cost(trip, total_kg, book)
        if total_kg <= 0:
            if cost and cost[basis] > 0:
                unshared += 1
            continue
        mode = "pickup" if trip.mode == "CUSTOMER_PICKUP" else "transporter" if trip.mode == "TRANSPORTER" else "company"
        for row in rows:
            share = (row.net_kg or ZERO) / total_kg * cost[basis]
            key = row.customer_id or f"name:{row.customer_name or '?'}"
            agg = customers.setdefault(key, {"customer_id": row.customer_id, "customer_name": row.customer_name, "trips": set(), "kg": ZERO, "cost": ZERO,
                                             "by_mode": {name: {"kg": ZERO, "cost": ZERO, "trips": set()} for name in ("company", "transporter", "pickup")}})
            agg["trips"].add(trip.id)
            agg["kg"] += row.net_kg or ZERO
            agg["cost"] += share
            agg["by_mode"][mode]["kg"] += row.net_kg or ZERO
            agg["by_mode"][mode]["cost"] += share
            agg["by_mode"][mode]["trips"].add(trip.id)
    _open_note(db, plants, start, end, book)
    if unshared:
        book.note(f"{unshared} trip(s) carried no challan kg; their cost stays on the vehicle and is not charged to any customer.")
    out = []
    all_trips: set = set()
    kg_total = cost_total = ZERO
    for agg in sorted(customers.values(), key=lambda item: -item["cost"]):
        all_trips |= agg["trips"]
        kg_total += agg["kg"]
        cost_total += agg["cost"]
        out.append({"customer_id": agg["customer_id"], "customer_name": agg["customer_name"], "trips": len(agg["trips"]), "kg": qty_out(agg["kg"]),
                    "cost": money_out(agg["cost"]), "cost_per_kg": ratio_out(agg["cost"] / agg["kg"]) if agg["kg"] > 0 else None,
                    "by_mode": {name: {"trips": len(value["trips"]), "kg": qty_out(value["kg"]), "cost": money_out(value["cost"]),
                                       "cost_per_kg": ratio_out(value["cost"] / value["kg"]) if value["kg"] > 0 else None}
                                for name, value in agg["by_mode"].items()}})
    return {"from": iso(start), "to": iso(end), "basis": basis, "rows": out,
            "totals": {"trips": len(all_trips), "kg": qty_out(kg_total), "cost": money_out(cost_total),
                       "cost_per_kg": ratio_out(cost_total / kg_total) if kg_total > 0 else None}, "notes": book.notes}


def _vehicles(db: Session, plants: list[str], vehicle_id: Optional[str] = None) -> list[TransportVehicle]:
    query = db.query(TransportVehicle).filter(TransportVehicle.plant_id.in_(plants))
    if vehicle_id:
        query = query.filter(TransportVehicle.id == parse_uuid(vehicle_id, "vehicle"))
    return query.order_by(TransportVehicle.vehicle_no.asc()).all()


def report_vehicle_monthly(db: Session, plants: list[str], month: Optional[str]) -> dict:
    key = month or month_key(ist_today())
    first, last = month_bounds(key)
    book = RateBook(db)
    trips = _closed_trips(db, plants, first, last)
    challans = _challans_by_trip(db, [trip.id for trip in trips])
    by_vehicle: dict[uuid.UUID, list[TransportTrip]] = defaultdict(list)
    for trip in trips:
        if trip.vehicle_id:
            by_vehicle[trip.vehicle_id].append(trip)
    events = (db.query(TransportMaintenanceEvent).filter(TransportMaintenanceEvent.plant_id.in_(plants), TransportMaintenanceEvent.status == "ACTIVE",
                                                         TransportMaintenanceEvent.date >= first, TransportMaintenanceEvent.date <= last).all())
    costs: dict[uuid.UUID, dict[str, Decimal]] = defaultdict(lambda: {"maintenance": ZERO, "spares": ZERO, "expenses": ZERO})
    for event in events:
        bucket = "spares" if event.type == "SPARE_CHANGE" else "expenses" if event.type == "EXPENSE" else "maintenance"
        costs[event.vehicle_id][bucket] += event.total_cost or ZERO
    rows = []
    totals = defaultdict(lambda: ZERO)
    for vehicle in _vehicles(db, plants):
        stats = book.stats(vehicle.id, key)
        own = by_vehicle.get(vehicle.id, [])
        trip_expenses = sum((sum((getattr(t, name) or ZERO for name in ("toll", "road_tax", "unloading", "food", "misc")), ZERO) for t in own), ZERO)
        incentives = sum(((t.incentive or ZERO) + (t.helper_pay or ZERO) for t in own), ZERO)
        kg = sum((sum((row.net_kg or ZERO for row in challans.get(t.id, [])), ZERO) for t in own), ZERO)
        money = costs.get(vehicle.id, {"maintenance": ZERO, "spares": ZERO, "expenses": ZERO})
        total = stats["fuel_cost"] + money["maintenance"] + money["spares"] + money["expenses"] + trip_expenses + incentives
        if not vehicle.active and total == 0 and stats["km"] == 0:
            continue
        if stats["km"] > 0 and stats["fuel_qty"] == 0 and vehicle.fuel_type not in {"NONE"}:
            book.note(f"{vehicle.vehicle_no} has no fuel entries in {month_words(key)}; its fuel cost is 0.")
        rows.append({"vehicle_id": str(vehicle.id), "vehicle_no": vehicle.vehicle_no, "type": vehicle.vehicle_type, "fuel_type": vehicle.fuel_type,
                     "km": km_out(stats["km"]), "trips": len(own), "fuel_qty": qty_out(stats["fuel_qty"]), "unit": FUEL_UNITS.get(vehicle.fuel_type),
                     "mileage": ratio_out(stats["km"] / stats["fuel_qty"]) if stats["fuel_qty"] > 0 else None,
                     "fuel_cost": money_out(stats["fuel_cost"]), "maintenance": money_out(money["maintenance"]), "spares": money_out(money["spares"]),
                     "expenses": money_out(money["expenses"]), "trip_expenses": money_out(trip_expenses), "incentives": money_out(incentives),
                     "total": money_out(total), "cost_per_km": ratio_out(total / stats["km"]) if stats["km"] > 0 else None,
                     "kg": qty_out(kg), "cost_per_kg": ratio_out(total / kg) if kg > 0 else None})
        for name, value in (("km", stats["km"]), ("fuel_cost", stats["fuel_cost"]), ("maintenance", money["maintenance"]), ("spares", money["spares"]),
                            ("expenses", money["expenses"]), ("trip_expenses", trip_expenses), ("incentives", incentives), ("total", total), ("kg", kg)):
            totals[name] += value
    _open_note(db, plants, first, last, book)
    out_totals = {name: (km_out(value) if name == "km" else qty_out(value) if name == "kg" else money_out(value)) for name, value in totals.items()}
    out_totals["cost_per_km"] = ratio_out(totals["total"] / totals["km"]) if totals["km"] > 0 else None
    out_totals["cost_per_kg"] = ratio_out(totals["total"] / totals["kg"]) if totals["kg"] > 0 else None
    return {"month": key, "from": iso(first), "to": iso(last), "rows": rows, "totals": out_totals, "notes": book.notes}


def _months_between(start: date, end: date) -> list[str]:
    keys, cursor = [], start.replace(day=1)
    while cursor <= end:
        keys.append(month_key(cursor))
        cursor = (cursor.replace(day=28) + timedelta(days=4)).replace(day=1)
    return keys


def report_mileage(db: Session, plants: list[str], start: date, end: date, vehicle_id: Optional[str] = None) -> dict:
    book = RateBook(db)
    rows = []
    for vehicle in _vehicles(db, plants, vehicle_id):
        for key in _months_between(start, end):
            stats = book.stats(vehicle.id, key)
            if stats["km"] == 0 and stats["fuel_qty"] == 0:
                continue
            if stats["fuel_qty"] == 0:
                book.note(f"{vehicle.vehicle_no} has no fuel entries in {month_words(key)}; its mileage is left blank.")
            rows.append({"vehicle_id": str(vehicle.id), "vehicle_no": vehicle.vehicle_no, "month": key, "km": km_out(stats["km"]),
                         "fuel_qty": qty_out(stats["fuel_qty"]), "unit": FUEL_UNITS.get(vehicle.fuel_type),
                         "mileage": ratio_out(stats["km"] / stats["fuel_qty"]) if stats["fuel_qty"] > 0 else None})
    km_total = sum((dec(row["km"]) for row in rows), ZERO)
    return {"from": iso(start), "to": iso(end), "rows": rows, "totals": {"km": km_out(km_total), "rows": len(rows)}, "notes": book.notes}


def report_km(db: Session, plants: list[str], start: date, end: date) -> dict:
    trips = _closed_trips(db, plants, start, end)
    challans = _challans_by_trip(db, [trip.id for trip in trips])
    rows: dict[str, dict] = {}
    for trip in trips:
        if not trip.vehicle_id:
            continue
        row = rows.setdefault(str(trip.vehicle_id), {"vehicle_id": str(trip.vehicle_id), "vehicle_no": trip.vehicle_no, "trips": 0, "trip_km": ZERO,
                                                     "unlogged_km": ZERO, "route_km_total": ZERO, "over_route_trips": 0})
        row["trips"] += 1
        row["trip_km"] += actual_km(trip) or ZERO
        row["unlogged_km"] += trip.unlogged_km_before or ZERO
        row["route_km_total"] += trip_route_km(challans.get(trip.id, [])) or ZERO
        row["over_route_trips"] += 1 if "KM_OVER_ROUTE" in (trip.flags or []) else 0
    out = [{**row, "trip_km": km_out(row["trip_km"]), "unlogged_km": km_out(row["unlogged_km"]), "route_km_total": km_out(row["route_km_total"])}
           for row in sorted(rows.values(), key=lambda item: item["vehicle_no"] or "")]
    notes = []
    if any(row["unlogged_km"] > 0 for row in rows.values()):
        notes.append("Unlogged km are odometer km between one trip's closing and the next trip's opening that are on no trip.")
    return {"from": iso(start), "to": iso(end), "rows": out,
            "totals": {"trips": sum(row["trips"] for row in rows.values()), "trip_km": km_out(sum((r["trip_km"] for r in rows.values()), ZERO)),
                       "unlogged_km": km_out(sum((r["unlogged_km"] for r in rows.values()), ZERO)),
                       "over_route_trips": sum(row["over_route_trips"] for row in rows.values())}, "notes": notes}


def report_driver_benefit(db: Session, plants: list[str], start: date, end: date) -> dict:
    rows: dict[tuple, dict] = {}
    for trip in _closed_trips(db, plants, start, end):
        if not trip.vehicle_id:
            continue
        key = (str(trip.vehicle_id), str(trip.driver_id or trip.driver_name or ""))
        row = rows.setdefault(key, {"vehicle_id": str(trip.vehicle_id), "vehicle_no": trip.vehicle_no,
                                    "driver_id": str(trip.driver_id) if trip.driver_id else None, "driver_name": trip.driver_name,
                                    "trips": 0, "incentive": ZERO, "helper_pay": ZERO, "food": ZERO})
        row["trips"] += 1
        row["incentive"] += trip.incentive or ZERO
        row["helper_pay"] += trip.helper_pay or ZERO
        row["food"] += trip.food or ZERO
    out = []
    totals = {"trips": 0, "incentive": ZERO, "helper_pay": ZERO, "food": ZERO, "total": ZERO}
    for row in sorted(rows.values(), key=lambda item: (item["vehicle_no"] or "", item["driver_name"] or "")):
        total = row["incentive"] + row["helper_pay"] + row["food"]
        for name in ("trips", "incentive", "helper_pay", "food"):
            totals[name] += row[name]
        totals["total"] += total
        out.append({**row, "incentive": money_out(row["incentive"]), "helper_pay": money_out(row["helper_pay"]), "food": money_out(row["food"]),
                    "total": money_out(total)})
    return {"from": iso(start), "to": iso(end), "rows": out,
            "totals": {name: (value if name == "trips" else money_out(value)) for name, value in totals.items()}, "notes": []}


def report_maintenance_history(db: Session, plants: list[str], start: date, end: date, vehicle_id: Optional[str] = None) -> dict:
    data = list_maintenance(db, plants, vehicle_id=vehicle_id, event_type=None, start=start, end=end, include_void=False)
    by_type: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for row in data["items"]:
        by_type[row["type"]] += dec(row["total_cost"]) or ZERO
    return {"from": iso(start), "to": iso(end), "rows": data["items"],
            "totals": {"events": data["totals"]["entries"], "total_cost": data["totals"]["total_cost"],
                       "by_type": {name: money_out(value) for name, value in by_type.items()}}, "notes": []}


def report_tyre_life(db: Session, plants: list[str], start: Optional[date], end: Optional[date], vehicle_id: Optional[str] = None) -> dict:
    query = (db.query(TransportTyreFitment, TransportVehicle.vehicle_no).join(TransportVehicle, TransportVehicle.id == TransportTyreFitment.vehicle_id)
             .filter(TransportTyreFitment.plant_id.in_(plants), TransportTyreFitment.status == "ACTIVE", TransportTyreFitment.kind == "TYRE"))
    if vehicle_id:
        query = query.filter(TransportTyreFitment.vehicle_id == parse_uuid(vehicle_id, "vehicle"))
    if end:
        query = query.filter(or_(TransportTyreFitment.fitted_on.is_(None), TransportTyreFitment.fitted_on <= end))
    if start:
        query = query.filter(or_(TransportTyreFitment.removed_on.is_(None), TransportTyreFitment.removed_on >= start))
    fitments = query.all()
    odometers = last_odometers(db, list({row.vehicle_id for row, _ in fitments}))
    rows = []
    notes = []
    for row, vehicle_no in sorted(fitments, key=lambda item: (item[1] or "", item[0].position, item[0].fitted_on or date.min)):
        payload = _fitment_out(row, odometers.get(row.vehicle_id))
        run = dec(payload["km_run"])
        rows.append({"vehicle_id": str(row.vehicle_id), "vehicle_no": vehicle_no, "position": row.position, "serial_no": row.serial_no, "make": row.make,
                     "fitted_on": payload["fitted_on"], "removed_on": payload["removed_on"], "km_run": payload["km_run"], "rate": payload["rate"],
                     "still_fitted": row.removed_on is None,
                     "cost_per_1000km": ratio_out(row.rate / run * 1000) if (row.rate and run and run > 0) else None})
    if any(row["km_run"] is None for row in rows):
        notes.append("Some tyres have no km run yet: the odometer at fitting or now is not known.")
    return {"from": iso(start), "to": iso(end), "rows": rows, "totals": {"tyres": len(rows)}, "notes": notes}


def report_transporter_payable(db: Session, plants: list[str], month: Optional[str]) -> dict:
    key = month or month_key(ist_today())
    first, last = month_bounds(key)
    trips = [trip for trip in _closed_trips(db, plants, first, last) if trip.mode == "TRANSPORTER"]
    challans = _challans_by_trip(db, [trip.id for trip in trips])
    rows: dict[str, dict] = {}
    for trip in trips:
        name_key = str(trip.transporter_id) if trip.transporter_id else f"name:{(trip.transporter_name or '').strip().lower()}"
        row = rows.setdefault(name_key, {"transporter_id": str(trip.transporter_id) if trip.transporter_id else None,
                                         "transporter": trip.transporter_name, "transporter_name": trip.transporter_name, "trips": 0, "kg": ZERO, "freight": ZERO, "expenses": ZERO, "bills": []})
        row["trips"] += 1
        row["kg"] += sum((c.net_kg or ZERO for c in challans.get(trip.id, [])), ZERO)
        row["freight"] += trip.freight_amount or ZERO
        row["expenses"] += expenses_total(trip)
        row["bills"].append({"trip_id": str(trip.id), "trip_no": trip.trip_no, "trip_date": iso(trip.trip_date), "lr_no": trip.lr_no,
                             "bill_no": trip.transporter_bill_no, "vehicle_no": trip.vehicle_no, "freight": money_out(trip.freight_amount)})
    out = [{**row, "kg": qty_out(row["kg"]), "freight": money_out(row["freight"]), "expenses": money_out(row["expenses"]),
            "total": money_out(row["freight"] + row["expenses"])} for row in sorted(rows.values(), key=lambda item: (item["transporter"] or "").lower())]
    notes = []
    missing = sum(1 for trip in trips if not trip.transporter_bill_no)
    if missing:
        notes.append(f"{missing} transporter trip(s) have no bill number yet.")
    return {"month": key, "from": iso(first), "to": iso(last), "rows": out,
            "totals": {"trips": len(trips), "freight": money_out(sum((r["freight"] for r in rows.values()), ZERO)),
                       "kg": qty_out(sum((r["kg"] for r in rows.values()), ZERO))}, "notes": notes}


# ── Reminders (worker) ──────────────────────────────────────────────────────────────────────────
def _once(db: Session, plant_id: str, kind: str, day: date, key: str) -> bool:
    if db.query(TransportNoticeLog.id).filter(TransportNoticeLog.plant_id == plant_id, TransportNoticeLog.kind == kind,
                                              TransportNoticeLog.day == day, TransportNoticeLog.key == key).first():
        return False
    db.add(TransportNoticeLog(plant_id=plant_id, kind=kind, day=day, key=key[:100]))
    db.flush()
    return True


def transport_plants(db: Session) -> list[str]:
    plants = {row[0] for row in db.query(TransportVehicle.plant_id).distinct().all()}
    plants |= {row[0] for row in db.query(TransportDriver.plant_id).distinct().all()}
    plants |= {row[0] for row in db.query(TransportTrip.plant_id).filter(TransportTrip.status == "OPEN").distinct().all()}
    return sorted(plants)


def send_reminders(db: Session, plant_id: str, now: Optional[datetime] = None) -> int:
    """Once a day per item: trips open over 24 h, documents / licences within 15 days of expiry, services due."""
    from ..notify_outbox import enqueue_notification

    now = now or now_utc()
    today = ist_today(now)
    roles = ["Transport", "PlantManager"]
    sent = 0
    cutoff = now - timedelta(hours=OPEN_TRIP_HOURS)
    for trip in (db.query(TransportTrip).filter(TransportTrip.plant_id == plant_id, TransportTrip.status == "OPEN", TransportTrip.opened_at < cutoff)
                 .order_by(TransportTrip.opened_at.asc()).limit(200).all()):
        if not _once(db, plant_id, "TRIP_OPEN_24H", today, str(trip.id)):
            continue
        hours = int((now - trip.opened_at).total_seconds() // 3600)
        enqueue_notification(db, plant_id=plant_id, event_type="TRANSPORT_TRIP_OPEN_24H", entity_type="transport_trip", entity_id=str(trip.id),
                             title=f"Trip {trip.trip_no} ({trip.vehicle_no or 'no vehicle'}) has been open for {hours} h",
                             message="Its closing km is not entered yet. Type the closing km and the trip expenses to close it.",
                             href=f"/transport/trips?trip={trip.id}", recipient_roles=roles)
        sent += 1
    vehicles = db.query(TransportVehicle).filter(TransportVehicle.plant_id == plant_id, TransportVehicle.active.is_(True)).all()
    odometers = last_odometers(db, [vehicle.id for vehicle in vehicles])
    services = _last_services(db, [vehicle.id for vehicle in vehicles])
    for vehicle in vehicles:
        for doc in expiring_documents(vehicle.documents or [], today):
            if not _once(db, plant_id, "VEHICLE_DOC_EXPIRY", today, f"{vehicle.id}:{doc['doc_type']}"):
                continue
            days = doc["days_left"]
            when = "has expired" if days < 0 else "expires today" if days == 0 else f"expires in {days} day{'s' if days != 1 else ''}"
            enqueue_notification(db, plant_id=plant_id, event_type="TRANSPORT_DOCUMENT_EXPIRY", entity_type="transport_vehicle", entity_id=str(vehicle.id),
                                 title=f"{vehicle.vehicle_no}: {DOC_WORDS.get(doc['doc_type'], doc['doc_type'])} {when}",
                                 message=f"Valid till {date.fromisoformat(doc['valid_till']).strftime('%d %b %Y')}. Renew it and update the date on the vehicle.",
                                 href=f"/masters/transport/vehicles/{vehicle.id}", recipient_roles=roles)
            sent += 1
        due = next_service(vehicle, services.get(vehicle.id), odometers.get(vehicle.id), today)
        if due and due["overdue"] and _once(db, plant_id, "SERVICE_DUE", today, str(vehicle.id)):
            parts = []
            if due["due_km"] is not None:
                parts.append(f"due at {fmt_km(due['due_km'])} km (now {fmt_km(odometers.get(vehicle.id))} km)")
            if due["due_date"]:
                parts.append(f"due on {date.fromisoformat(due['due_date']).strftime('%d %b %Y')}")
            enqueue_notification(db, plant_id=plant_id, event_type="TRANSPORT_SERVICE_DUE", entity_type="transport_vehicle", entity_id=str(vehicle.id),
                                 title=f"{vehicle.vehicle_no}: service is due", message="Service " + " and ".join(parts) + ". Enter it under Transport › Maintenance when done.",
                                 href=f"/masters/transport/vehicles/{vehicle.id}", recipient_roles=roles)
            sent += 1
    for driver in db.query(TransportDriver).filter(TransportDriver.plant_id == plant_id, TransportDriver.active.is_(True),
                                                   TransportDriver.licence_valid_till.isnot(None)).all():
        days = (driver.licence_valid_till - today).days
        if days > EXPIRY_WARN_DAYS or not _once(db, plant_id, "DRIVER_LICENCE_EXPIRY", today, str(driver.id)):
            continue
        when = "has expired" if days < 0 else "expires today" if days == 0 else f"expires in {days} day{'s' if days != 1 else ''}"
        enqueue_notification(db, plant_id=plant_id, event_type="TRANSPORT_LICENCE_EXPIRY", entity_type="transport_driver", entity_id=str(driver.id),
                             title=f"Driving licence of {driver.name} {when}",
                             message=f"Valid till {driver.licence_valid_till.strftime('%d %b %Y')}. Update the date in Masters › Transport › Drivers once renewed.",
                             href="/masters/transport?tab=drivers", recipient_roles=roles)
        sent += 1
    return sent
