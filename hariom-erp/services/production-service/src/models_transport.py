"""Transport & vehicle maintenance (R3, 29 Nov 2026).

Tables (all additive; ``create_all`` makes them at startup, alembic ``011_transport`` mirrors them):

- ``transport_vehicles``: the plant's own vehicles (tempo, truck, 2/4-wheeler, forklift), unique number per plant;
- ``transport_drivers``, ``transport_transporters``, ``transport_fuel_stations`` (+ ``transport_fuel_station_payments``);
- ``transport_trips`` with ``transport_trip_challans`` (one row per sealed challan, ``dispatch_id`` unique, so
  attaching a challan twice is impossible);
- ``transport_fuel_entries``, ``transport_maintenance_events`` + ``transport_maintenance_parts``,
  ``transport_tyre_fitments`` (tyre and battery register), ``transport_driver_payments``;
- ``transport_notice_log``: once-a-day reminder dedupe; ``transport_number_counters``: TR/YY/NNNN series;
- ``transport_gate_sightings``: a vehicle the gate saw go out with no open trip (review 29 Nov 2026).

Every table carries ``plant_id`` (String(50), the plant UUID as text). Money is Numeric(12,2), km Numeric(10,1),
fuel quantity Numeric(10,3). Nothing is deleted: rows are voided (``status = 'VOID'``).
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID

from .database import Base

VEHICLE_TYPES = ("TEMPO", "TRUCK", "TWO_WHEELER", "FOUR_WHEELER", "FORKLIFT", "OTHER")
FUEL_TYPES = ("DIESEL", "CNG", "PETROL", "ELECTRIC", "NONE")
TRIP_MODES = ("COMPANY", "TRANSPORTER", "TWO_FOUR_WHEELER", "CUSTOMER_PICKUP")
TRIP_PURPOSES = ("DELIVERY", "PICKUP", "RETURN", "SERVICE", "OTHER")
TRIP_STATUSES = ("OPEN", "CLOSED", "VOID")
ROW_STATUSES = ("ACTIVE", "VOID")
PAID_BY = ("CASH", "ACCOUNT", "OTHER")
MAINTENANCE_TYPES = ("REGULAR_SERVICE", "SPARE_CHANGE", "BREAKDOWN", "OTHER", "EXPENSE")
EXPENSE_CATEGORIES = ("FASTAG", "INSURANCE", "ROAD_TAX", "PERMIT", "PUC", "FINE", "WASHING", "OTHER")
SPARE_TYPES = ("TYRE", "BATTERY", "OTHER")
DRIVER_PAYMENT_KINDS = ("ADVANCE", "ALLOWANCE", "FIXED_PAY", "OTHER")
DOC_TYPES = ("INSURANCE", "PUC", "FITNESS", "PERMIT", "ROAD_TAX", "RC")
FITMENT_KINDS = ("TYRE", "BATTERY")

MONEY = Numeric(12, 2)
KM = Numeric(10, 1)
QTY = Numeric(10, 3)


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ",".join(f"'{value}'" for value in values) + ")"


def _id():
    return Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


class TransportVehicle(Base):
    __tablename__ = "transport_vehicles"

    id = _id()
    plant_id = Column(String(50), nullable=False)
    vehicle_no = Column(String(30), nullable=False)          # normalised "GJ-15AV-7527"
    vehicle_key = Column(String(30), nullable=False)         # letters and digits only "GJ15AV7527" (unique per plant)
    vehicle_type = Column(String(20), nullable=False, default="TEMPO")
    make = Column(String(80), nullable=True)
    model = Column(String(80), nullable=True)
    body_size = Column(String(40), nullable=True)
    capacity_kg = Column(Numeric(10, 1), nullable=True)
    fuel_type = Column(String(10), nullable=False, default="DIESEL")
    default_driver_id = Column(UUID(as_uuid=True), nullable=True)
    opening_odometer_km = Column(KM, nullable=True)
    opening_odometer_date = Column(Date, nullable=True)
    service_interval_km = Column(KM, nullable=True)
    service_interval_months = Column(Integer, nullable=True)
    tyre_positions = Column(JSONB, nullable=False, default=list)
    documents = Column(JSONB, nullable=False, default=list)
    notes = Column(Text, nullable=True)
    active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    created_by = Column(String(200), nullable=True)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (
        UniqueConstraint("plant_id", "vehicle_key", name="uq_transport_vehicles_plant_key"),
        CheckConstraint(_in("vehicle_type", VEHICLE_TYPES), name="ck_transport_vehicles_type"),
        CheckConstraint(_in("fuel_type", FUEL_TYPES), name="ck_transport_vehicles_fuel"),
        Index("ix_transport_vehicles_plant", "plant_id", "active"),
    )


class TransportDriver(Base):
    __tablename__ = "transport_drivers"

    id = _id()
    plant_id = Column(String(50), nullable=False)
    name = Column(String(120), nullable=False)
    phone = Column(String(30), nullable=True)
    licence_no = Column(String(40), nullable=True)
    licence_valid_till = Column(Date, nullable=True)
    employee_code = Column(String(40), nullable=True)
    default_incentive = Column(MONEY, nullable=True)
    active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (Index("ix_transport_drivers_plant", "plant_id", "active"),)


class TransportTransporter(Base):
    __tablename__ = "transport_transporters"

    id = _id()
    plant_id = Column(String(50), nullable=False)
    name = Column(String(160), nullable=False)
    phone = Column(String(30), nullable=True)
    contact_person = Column(String(120), nullable=True)
    gstin = Column(String(15), nullable=True)
    usual_rate_note = Column(String(200), nullable=True)
    active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (Index("ix_transport_transporters_plant", "plant_id", "active"),)


class TransportFuelStation(Base):
    __tablename__ = "transport_fuel_stations"

    id = _id()
    plant_id = Column(String(50), nullable=False)
    name = Column(String(160), nullable=False)
    has_account = Column(Boolean, nullable=False, default=False)
    opening_balance = Column(MONEY, nullable=False, default=0)
    active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (Index("ix_transport_fuel_stations_plant", "plant_id", "active"),)


class TransportFuelStationPayment(Base):
    __tablename__ = "transport_fuel_station_payments"

    id = _id()
    plant_id = Column(String(50), nullable=False)
    station_id = Column(UUID(as_uuid=True), ForeignKey("transport_fuel_stations.id"), nullable=False)
    date = Column(Date, nullable=False)
    amount = Column(MONEY, nullable=False)
    ref = Column(String(80), nullable=True)
    note = Column(Text, nullable=True)
    status = Column(String(10), nullable=False, default="ACTIVE")
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    created_by = Column(String(200), nullable=True)

    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_transport_station_payments_amount"),
        CheckConstraint(_in("status", ROW_STATUSES), name="ck_transport_station_payments_status"),
        Index("ix_transport_station_payments_plant_date", "plant_id", "date"),
        Index("ix_transport_station_payments_station", "station_id", "date"),
    )


class TransportTrip(Base):
    __tablename__ = "transport_trips"

    id = _id()
    plant_id = Column(String(50), nullable=False)
    trip_no = Column(String(20), nullable=False)
    mode = Column(String(20), nullable=False)
    purpose = Column(String(20), nullable=False, default="DELIVERY")
    status = Column(String(10), nullable=False, default="OPEN")
    vehicle_id = Column(UUID(as_uuid=True), ForeignKey("transport_vehicles.id"), nullable=True)
    vehicle_no = Column(String(30), nullable=True)
    vehicle_key = Column(String(30), nullable=True)
    driver_id = Column(UUID(as_uuid=True), nullable=True)
    driver_name = Column(String(120), nullable=True)
    driver_phone = Column(String(30), nullable=True)
    helpers = Column(Integer, nullable=False, default=0)
    transporter_id = Column(UUID(as_uuid=True), nullable=True)
    transporter_name = Column(String(160), nullable=True)
    transporter_phone = Column(String(30), nullable=True)
    lr_no = Column(String(60), nullable=True)
    trip_date = Column(Date, nullable=False)
    opened_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    closed_at = Column(DateTime, nullable=True)
    closed_by = Column(String(200), nullable=True)
    opening_km = Column(KM, nullable=True)
    closing_km = Column(KM, nullable=True)
    unlogged_km_before = Column(KM, nullable=True)
    toll = Column(MONEY, nullable=False, default=0)
    road_tax = Column(MONEY, nullable=False, default=0)
    unloading = Column(MONEY, nullable=False, default=0)
    food = Column(MONEY, nullable=False, default=0)
    misc = Column(MONEY, nullable=False, default=0)
    incentive = Column(MONEY, nullable=False, default=0)
    helper_pay = Column(MONEY, nullable=False, default=0)
    freight_amount = Column(MONEY, nullable=True)
    transporter_bill_no = Column(String(60), nullable=True)
    flags = Column(JSONB, nullable=False, default=list)
    notes = Column(Text, nullable=True)
    history = Column(JSONB, nullable=False, default=list)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    created_by = Column(String(200), nullable=True)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
    version = Column(Integer, nullable=False, default=1)

    __table_args__ = (
        UniqueConstraint("plant_id", "trip_no", name="uq_transport_trips_plant_no"),
        CheckConstraint(_in("mode", TRIP_MODES), name="ck_transport_trips_mode"),
        CheckConstraint(_in("purpose", TRIP_PURPOSES), name="ck_transport_trips_purpose"),
        CheckConstraint(_in("status", TRIP_STATUSES), name="ck_transport_trips_status"),
        Index("ix_transport_trips_plant_date", "plant_id", "trip_date"),
        Index("ix_transport_trips_plant_vehicle", "plant_id", "vehicle_id", "status"),
        Index("ix_transport_trips_plant_key_status", "plant_id", "vehicle_key", "status"),
    )


class TransportTripChallan(Base):
    __tablename__ = "transport_trip_challans"

    id = _id()
    plant_id = Column(String(50), nullable=False)
    trip_id = Column(UUID(as_uuid=True), ForeignKey("transport_trips.id"), nullable=False)
    dispatch_id = Column(UUID(as_uuid=True), nullable=False)
    dispatch_ref = Column(String(120), nullable=True)
    job_card_id = Column(UUID(as_uuid=True), nullable=True)
    customer_id = Column(String(50), nullable=True)
    customer_name = Column(String(200), nullable=True)
    route_km = Column(KM, nullable=True)     # one way, from the customer master at seal time
    net_kg = Column(Numeric(12, 3), nullable=False, default=0)
    sealed_at = Column(DateTime, nullable=True)
    # Hired truck (review 29 Nov 2026, M6): each challan's own LR no. and freight; the trip freight is their sum.
    # Added by startup ADD COLUMN IF NOT EXISTS (src/transport_schema.py) and alembic 012_transport_challan_freight.
    lr_no = Column(String(60), nullable=True)
    freight_amount = Column(MONEY, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        UniqueConstraint("dispatch_id", name="uq_transport_trip_challans_dispatch"),
        Index("ix_transport_trip_challans_trip", "trip_id"),
        Index("ix_transport_trip_challans_plant_customer", "plant_id", "customer_id"),
    )


class TransportFuelEntry(Base):
    __tablename__ = "transport_fuel_entries"

    id = _id()
    plant_id = Column(String(50), nullable=False)
    date = Column(Date, nullable=False)
    vehicle_id = Column(UUID(as_uuid=True), ForeignKey("transport_vehicles.id"), nullable=False)
    fuel_type = Column(String(10), nullable=False)
    qty = Column(QTY, nullable=False)
    rate = Column(Numeric(12, 3), nullable=False)
    amount = Column(MONEY, nullable=False)
    station_id = Column(UUID(as_uuid=True), ForeignKey("transport_fuel_stations.id"), nullable=True)
    bill_no = Column(String(60), nullable=True)
    odometer_km = Column(KM, nullable=True)
    paid_by = Column(String(10), nullable=False, default="CASH")
    flags = Column(JSONB, nullable=False, default=list)
    notes = Column(Text, nullable=True)
    status = Column(String(10), nullable=False, default="ACTIVE")
    void_reason = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    created_by = Column(String(200), nullable=True)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (
        CheckConstraint("qty > 0", name="ck_transport_fuel_qty"),
        CheckConstraint("rate > 0", name="ck_transport_fuel_rate"),
        CheckConstraint(_in("paid_by", PAID_BY), name="ck_transport_fuel_paid_by"),
        CheckConstraint(_in("status", ROW_STATUSES), name="ck_transport_fuel_status"),
        Index("ix_transport_fuel_plant_date", "plant_id", "date"),
        Index("ix_transport_fuel_plant_vehicle", "plant_id", "vehicle_id", "date"),
    )


class TransportMaintenanceEvent(Base):
    __tablename__ = "transport_maintenance_events"

    id = _id()
    plant_id = Column(String(50), nullable=False)
    date = Column(Date, nullable=False)
    vehicle_id = Column(UUID(as_uuid=True), ForeignKey("transport_vehicles.id"), nullable=False)
    driver_id = Column(UUID(as_uuid=True), nullable=True)
    driver_name = Column(String(120), nullable=True)
    type = Column(String(20), nullable=False)
    expense_category = Column(String(20), nullable=True)
    garage = Column(String(160), nullable=True)
    bill_no = Column(String(60), nullable=True)
    odometer_km = Column(KM, nullable=True)
    description = Column(Text, nullable=True)
    total_cost = Column(MONEY, nullable=False, default=0)
    downtime_days = Column(Numeric(6, 1), nullable=True)
    document_ids = Column(JSONB, nullable=False, default=list)
    # ODOMETER_BELOW_PREVIOUS when the reading is under the last known one (saved, flagged; next service skips it).
    flags = Column(JSONB, nullable=False, default=list)
    status = Column(String(10), nullable=False, default="ACTIVE")
    void_reason = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    created_by = Column(String(200), nullable=True)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (
        CheckConstraint(_in("type", MAINTENANCE_TYPES), name="ck_transport_maintenance_type"),
        CheckConstraint("total_cost >= 0", name="ck_transport_maintenance_cost"),
        CheckConstraint(_in("status", ROW_STATUSES), name="ck_transport_maintenance_status"),
        Index("ix_transport_maintenance_plant_date", "plant_id", "date"),
        Index("ix_transport_maintenance_plant_vehicle", "plant_id", "vehicle_id", "date"),
    )


class TransportMaintenancePart(Base):
    __tablename__ = "transport_maintenance_parts"

    id = _id()
    plant_id = Column(String(50), nullable=False)
    event_id = Column(UUID(as_uuid=True), ForeignKey("transport_maintenance_events.id"), nullable=False)
    spare_type = Column(String(10), nullable=False)
    position = Column(String(20), nullable=True)
    serial_no = Column(String(80), nullable=True)            # text, exactly as typed ("00B17" stays "00B17")
    make = Column(String(160), nullable=True)
    qty = Column(Numeric(10, 2), nullable=False, default=1)
    rate = Column(MONEY, nullable=True)
    removed_serial_no = Column(String(80), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        CheckConstraint(_in("spare_type", SPARE_TYPES), name="ck_transport_parts_spare_type"),
        Index("ix_transport_parts_event", "event_id"),
    )


class TransportTyreFitment(Base):
    """What is fitted where, since when; a replacement closes the previous one with its km run."""
    __tablename__ = "transport_tyre_fitments"

    id = _id()
    plant_id = Column(String(50), nullable=False)
    vehicle_id = Column(UUID(as_uuid=True), ForeignKey("transport_vehicles.id"), nullable=False)
    kind = Column(String(10), nullable=False, default="TYRE")
    position = Column(String(20), nullable=False)             # tyre position, or "BATTERY"
    serial_no = Column(String(80), nullable=True)
    make = Column(String(160), nullable=True)
    rate = Column(MONEY, nullable=True)
    fitted_on = Column(Date, nullable=True)
    fitted_km = Column(KM, nullable=True)
    removed_on = Column(Date, nullable=True)
    removed_km = Column(KM, nullable=True)
    km_run = Column(KM, nullable=True)
    source = Column(String(10), nullable=False, default="EVENT")   # EVENT | OPENING
    part_id = Column(UUID(as_uuid=True), nullable=True)            # the maintenance part that fitted it
    removed_by_part_id = Column(UUID(as_uuid=True), nullable=True)
    status = Column(String(10), nullable=False, default="ACTIVE")
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        CheckConstraint(_in("kind", FITMENT_KINDS), name="ck_transport_fitments_kind"),
        CheckConstraint(_in("status", ROW_STATUSES), name="ck_transport_fitments_status"),
        Index("ix_transport_fitments_plant_vehicle", "plant_id", "vehicle_id", "position"),
    )


class TransportDriverPayment(Base):
    __tablename__ = "transport_driver_payments"

    id = _id()
    plant_id = Column(String(50), nullable=False)
    driver_id = Column(UUID(as_uuid=True), ForeignKey("transport_drivers.id"), nullable=False)
    date = Column(Date, nullable=False)
    kind = Column(String(12), nullable=False)
    amount = Column(MONEY, nullable=False)
    note = Column(Text, nullable=True)
    status = Column(String(10), nullable=False, default="ACTIVE")
    void_reason = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    created_by = Column(String(200), nullable=True)

    __table_args__ = (
        CheckConstraint(_in("kind", DRIVER_PAYMENT_KINDS), name="ck_transport_driver_payments_kind"),
        CheckConstraint("amount > 0", name="ck_transport_driver_payments_amount"),
        CheckConstraint(_in("status", ROW_STATUSES), name="ck_transport_driver_payments_status"),
        Index("ix_transport_driver_payments_plant_date", "plant_id", "date"),
        Index("ix_transport_driver_payments_driver", "plant_id", "driver_id", "date"),
    )


class TransportNoticeLog(Base):
    """One row per once-a-day reminder sent, so a restarted worker never sends it twice."""
    __tablename__ = "transport_notice_log"

    id = _id()
    plant_id = Column(String(50), nullable=False)
    kind = Column(String(30), nullable=False)
    day = Column(Date, nullable=False)
    key = Column(String(100), nullable=False, default="")
    sent_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (UniqueConstraint("plant_id", "kind", "day", "key", name="uq_transport_notice_log"),)


class TransportGateSighting(Base):
    """The gate saw a vehicle go out with no open trip (and no customer pickup that day): one row per vehicle per day.

    Transport and the plant head are told once; the Trips desk lists the day's rows that still have no trip.
    The truck is never held."""
    __tablename__ = "transport_gate_sightings"

    id = _id()
    plant_id = Column(String(50), nullable=False)
    vehicle_no = Column(String(30), nullable=False)
    vehicle_key = Column(String(30), nullable=False)
    day = Column(Date, nullable=False)
    seen_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    gate_entry_id = Column(String(60), nullable=True)
    seen_by = Column(String(200), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        UniqueConstraint("plant_id", "vehicle_key", "day", name="uq_transport_gate_sightings_day"),
        Index("ix_transport_gate_sightings_plant_day", "plant_id", "day"),
    )


class TransportNumberCounter(Base):
    """Trip number series per plant and financial year (TR/26/0001 …); bumped atomically."""
    __tablename__ = "transport_number_counters"

    plant_id = Column(String(50), primary_key=True)
    series = Column(String(10), primary_key=True)
    fy = Column(Integer, primary_key=True)
    last_seq = Column(Integer, nullable=False, default=0)


TRANSPORT_TABLES = [
    TransportVehicle.__table__, TransportDriver.__table__, TransportTransporter.__table__, TransportFuelStation.__table__,
    TransportFuelStationPayment.__table__, TransportTrip.__table__, TransportTripChallan.__table__, TransportFuelEntry.__table__,
    TransportMaintenanceEvent.__table__, TransportMaintenancePart.__table__, TransportTyreFitment.__table__,
    TransportDriverPayment.__table__, TransportNoticeLog.__table__, TransportNumberCounter.__table__, TransportGateSighting.__table__,
]
