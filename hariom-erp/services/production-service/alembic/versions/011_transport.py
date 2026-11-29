"""Transport & vehicle maintenance tables (R3, 29 Nov 2026).

Parity only: on live, production-service makes these tables with ``Base.metadata.create_all`` at startup
(``src/models_transport.py`` is imported in ``src/main.py`` before it). Every statement is idempotent and only
adds tables and indexes; no existing table or row changes.

Revision ID: 011_transport
Revises: 010_plant_tolerance_setting
Create Date: 2026-11-29
"""
from alembic import op

revision = "011_transport"
down_revision = "010_plant_tolerance_setting"
branch_labels = None
depends_on = None

STATEMENTS = (
    """
CREATE TABLE IF NOT EXISTS transport_vehicles (
    id UUID NOT NULL,
    plant_id VARCHAR(50) NOT NULL,
    vehicle_no VARCHAR(30) NOT NULL,
    vehicle_key VARCHAR(30) NOT NULL,
    vehicle_type VARCHAR(20) NOT NULL,
    make VARCHAR(80),
    model VARCHAR(80),
    body_size VARCHAR(40),
    capacity_kg NUMERIC(10, 1),
    fuel_type VARCHAR(10) NOT NULL,
    default_driver_id UUID,
    opening_odometer_km NUMERIC(10, 1),
    opening_odometer_date DATE,
    service_interval_km NUMERIC(10, 1),
    service_interval_months INTEGER,
    tyre_positions JSONB NOT NULL,
    documents JSONB NOT NULL,
    notes TEXT,
    active BOOLEAN NOT NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    created_by VARCHAR(200),
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_transport_vehicles_plant_key UNIQUE (plant_id, vehicle_key),
    CONSTRAINT ck_transport_vehicles_type CHECK (vehicle_type IN ('TEMPO','TRUCK','TWO_WHEELER','FOUR_WHEELER','FORKLIFT','OTHER')),
    CONSTRAINT ck_transport_vehicles_fuel CHECK (fuel_type IN ('DIESEL','CNG','PETROL','ELECTRIC','NONE'))
)
    """,
    """
CREATE INDEX IF NOT EXISTS ix_transport_vehicles_plant ON transport_vehicles (plant_id, active)
    """,
    """
CREATE TABLE IF NOT EXISTS transport_drivers (
    id UUID NOT NULL,
    plant_id VARCHAR(50) NOT NULL,
    name VARCHAR(120) NOT NULL,
    phone VARCHAR(30),
    licence_no VARCHAR(40),
    licence_valid_till DATE,
    employee_code VARCHAR(40),
    default_incentive NUMERIC(12, 2),
    active BOOLEAN NOT NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (id)
)
    """,
    """
CREATE INDEX IF NOT EXISTS ix_transport_drivers_plant ON transport_drivers (plant_id, active)
    """,
    """
CREATE TABLE IF NOT EXISTS transport_transporters (
    id UUID NOT NULL,
    plant_id VARCHAR(50) NOT NULL,
    name VARCHAR(160) NOT NULL,
    phone VARCHAR(30),
    contact_person VARCHAR(120),
    gstin VARCHAR(15),
    usual_rate_note VARCHAR(200),
    active BOOLEAN NOT NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (id)
)
    """,
    """
CREATE INDEX IF NOT EXISTS ix_transport_transporters_plant ON transport_transporters (plant_id, active)
    """,
    """
CREATE TABLE IF NOT EXISTS transport_fuel_stations (
    id UUID NOT NULL,
    plant_id VARCHAR(50) NOT NULL,
    name VARCHAR(160) NOT NULL,
    has_account BOOLEAN NOT NULL,
    opening_balance NUMERIC(12, 2) NOT NULL,
    active BOOLEAN NOT NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (id)
)
    """,
    """
CREATE INDEX IF NOT EXISTS ix_transport_fuel_stations_plant ON transport_fuel_stations (plant_id, active)
    """,
    """
CREATE TABLE IF NOT EXISTS transport_fuel_station_payments (
    id UUID NOT NULL,
    plant_id VARCHAR(50) NOT NULL,
    station_id UUID NOT NULL,
    date DATE NOT NULL,
    amount NUMERIC(12, 2) NOT NULL,
    ref VARCHAR(80),
    note TEXT,
    status VARCHAR(10) NOT NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    created_by VARCHAR(200),
    PRIMARY KEY (id),
    CONSTRAINT ck_transport_station_payments_amount CHECK (amount > 0),
    CONSTRAINT ck_transport_station_payments_status CHECK (status IN ('ACTIVE','VOID')),
    FOREIGN KEY(station_id) REFERENCES transport_fuel_stations (id)
)
    """,
    """
CREATE INDEX IF NOT EXISTS ix_transport_station_payments_plant_date ON transport_fuel_station_payments (plant_id, date)
    """,
    """
CREATE INDEX IF NOT EXISTS ix_transport_station_payments_station ON transport_fuel_station_payments (station_id, date)
    """,
    """
CREATE TABLE IF NOT EXISTS transport_trips (
    id UUID NOT NULL,
    plant_id VARCHAR(50) NOT NULL,
    trip_no VARCHAR(20) NOT NULL,
    mode VARCHAR(20) NOT NULL,
    purpose VARCHAR(20) NOT NULL,
    status VARCHAR(10) NOT NULL,
    vehicle_id UUID,
    vehicle_no VARCHAR(30),
    vehicle_key VARCHAR(30),
    driver_id UUID,
    driver_name VARCHAR(120),
    driver_phone VARCHAR(30),
    helpers INTEGER NOT NULL,
    transporter_id UUID,
    transporter_name VARCHAR(160),
    transporter_phone VARCHAR(30),
    lr_no VARCHAR(60),
    trip_date DATE NOT NULL,
    opened_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    closed_at TIMESTAMP WITHOUT TIME ZONE,
    closed_by VARCHAR(200),
    opening_km NUMERIC(10, 1),
    closing_km NUMERIC(10, 1),
    unlogged_km_before NUMERIC(10, 1),
    toll NUMERIC(12, 2) NOT NULL,
    road_tax NUMERIC(12, 2) NOT NULL,
    unloading NUMERIC(12, 2) NOT NULL,
    food NUMERIC(12, 2) NOT NULL,
    misc NUMERIC(12, 2) NOT NULL,
    incentive NUMERIC(12, 2) NOT NULL,
    helper_pay NUMERIC(12, 2) NOT NULL,
    freight_amount NUMERIC(12, 2),
    transporter_bill_no VARCHAR(60),
    flags JSONB NOT NULL,
    notes TEXT,
    history JSONB NOT NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    created_by VARCHAR(200),
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    version INTEGER NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_transport_trips_plant_no UNIQUE (plant_id, trip_no),
    CONSTRAINT ck_transport_trips_mode CHECK (mode IN ('COMPANY','TRANSPORTER','TWO_FOUR_WHEELER','CUSTOMER_PICKUP')),
    CONSTRAINT ck_transport_trips_purpose CHECK (purpose IN ('DELIVERY','PICKUP','RETURN','SERVICE','OTHER')),
    CONSTRAINT ck_transport_trips_status CHECK (status IN ('OPEN','CLOSED','VOID')),
    FOREIGN KEY(vehicle_id) REFERENCES transport_vehicles (id)
)
    """,
    """
CREATE INDEX IF NOT EXISTS ix_transport_trips_plant_key_status ON transport_trips (plant_id, vehicle_key, status)
    """,
    """
CREATE INDEX IF NOT EXISTS ix_transport_trips_plant_vehicle ON transport_trips (plant_id, vehicle_id, status)
    """,
    """
CREATE INDEX IF NOT EXISTS ix_transport_trips_plant_date ON transport_trips (plant_id, trip_date)
    """,
    """
CREATE TABLE IF NOT EXISTS transport_trip_challans (
    id UUID NOT NULL,
    plant_id VARCHAR(50) NOT NULL,
    trip_id UUID NOT NULL,
    dispatch_id UUID NOT NULL,
    dispatch_ref VARCHAR(120),
    job_card_id UUID,
    customer_id VARCHAR(50),
    customer_name VARCHAR(200),
    route_km NUMERIC(10, 1),
    net_kg NUMERIC(12, 3) NOT NULL,
    sealed_at TIMESTAMP WITHOUT TIME ZONE,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_transport_trip_challans_dispatch UNIQUE (dispatch_id),
    FOREIGN KEY(trip_id) REFERENCES transport_trips (id)
)
    """,
    """
CREATE INDEX IF NOT EXISTS ix_transport_trip_challans_plant_customer ON transport_trip_challans (plant_id, customer_id)
    """,
    """
CREATE INDEX IF NOT EXISTS ix_transport_trip_challans_trip ON transport_trip_challans (trip_id)
    """,
    """
CREATE TABLE IF NOT EXISTS transport_fuel_entries (
    id UUID NOT NULL,
    plant_id VARCHAR(50) NOT NULL,
    date DATE NOT NULL,
    vehicle_id UUID NOT NULL,
    fuel_type VARCHAR(10) NOT NULL,
    qty NUMERIC(10, 3) NOT NULL,
    rate NUMERIC(12, 3) NOT NULL,
    amount NUMERIC(12, 2) NOT NULL,
    station_id UUID,
    bill_no VARCHAR(60),
    odometer_km NUMERIC(10, 1),
    paid_by VARCHAR(10) NOT NULL,
    flags JSONB NOT NULL,
    notes TEXT,
    status VARCHAR(10) NOT NULL,
    void_reason TEXT,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    created_by VARCHAR(200),
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT ck_transport_fuel_qty CHECK (qty > 0),
    CONSTRAINT ck_transport_fuel_rate CHECK (rate > 0),
    CONSTRAINT ck_transport_fuel_paid_by CHECK (paid_by IN ('CASH','ACCOUNT','OTHER')),
    CONSTRAINT ck_transport_fuel_status CHECK (status IN ('ACTIVE','VOID')),
    FOREIGN KEY(vehicle_id) REFERENCES transport_vehicles (id),
    FOREIGN KEY(station_id) REFERENCES transport_fuel_stations (id)
)
    """,
    """
CREATE INDEX IF NOT EXISTS ix_transport_fuel_plant_date ON transport_fuel_entries (plant_id, date)
    """,
    """
CREATE INDEX IF NOT EXISTS ix_transport_fuel_plant_vehicle ON transport_fuel_entries (plant_id, vehicle_id, date)
    """,
    """
CREATE TABLE IF NOT EXISTS transport_maintenance_events (
    id UUID NOT NULL,
    plant_id VARCHAR(50) NOT NULL,
    date DATE NOT NULL,
    vehicle_id UUID NOT NULL,
    driver_id UUID,
    driver_name VARCHAR(120),
    type VARCHAR(20) NOT NULL,
    expense_category VARCHAR(20),
    garage VARCHAR(160),
    bill_no VARCHAR(60),
    odometer_km NUMERIC(10, 1),
    description TEXT,
    total_cost NUMERIC(12, 2) NOT NULL,
    downtime_days NUMERIC(6, 1),
    document_ids JSONB NOT NULL,
    status VARCHAR(10) NOT NULL,
    void_reason TEXT,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    created_by VARCHAR(200),
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT ck_transport_maintenance_type CHECK (type IN ('REGULAR_SERVICE','SPARE_CHANGE','BREAKDOWN','OTHER','EXPENSE')),
    CONSTRAINT ck_transport_maintenance_cost CHECK (total_cost >= 0),
    CONSTRAINT ck_transport_maintenance_status CHECK (status IN ('ACTIVE','VOID')),
    FOREIGN KEY(vehicle_id) REFERENCES transport_vehicles (id)
)
    """,
    """
CREATE INDEX IF NOT EXISTS ix_transport_maintenance_plant_date ON transport_maintenance_events (plant_id, date)
    """,
    """
CREATE INDEX IF NOT EXISTS ix_transport_maintenance_plant_vehicle ON transport_maintenance_events (plant_id, vehicle_id, date)
    """,
    """
CREATE TABLE IF NOT EXISTS transport_maintenance_parts (
    id UUID NOT NULL,
    plant_id VARCHAR(50) NOT NULL,
    event_id UUID NOT NULL,
    spare_type VARCHAR(10) NOT NULL,
    position VARCHAR(20),
    serial_no VARCHAR(80),
    make VARCHAR(160),
    qty NUMERIC(10, 2) NOT NULL,
    rate NUMERIC(12, 2),
    removed_serial_no VARCHAR(80),
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT ck_transport_parts_spare_type CHECK (spare_type IN ('TYRE','BATTERY','OTHER')),
    FOREIGN KEY(event_id) REFERENCES transport_maintenance_events (id)
)
    """,
    """
CREATE INDEX IF NOT EXISTS ix_transport_parts_event ON transport_maintenance_parts (event_id)
    """,
    """
CREATE TABLE IF NOT EXISTS transport_tyre_fitments (
    id UUID NOT NULL,
    plant_id VARCHAR(50) NOT NULL,
    vehicle_id UUID NOT NULL,
    kind VARCHAR(10) NOT NULL,
    position VARCHAR(20) NOT NULL,
    serial_no VARCHAR(80),
    make VARCHAR(160),
    rate NUMERIC(12, 2),
    fitted_on DATE,
    fitted_km NUMERIC(10, 1),
    removed_on DATE,
    removed_km NUMERIC(10, 1),
    km_run NUMERIC(10, 1),
    source VARCHAR(10) NOT NULL,
    part_id UUID,
    removed_by_part_id UUID,
    status VARCHAR(10) NOT NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT ck_transport_fitments_kind CHECK (kind IN ('TYRE','BATTERY')),
    CONSTRAINT ck_transport_fitments_status CHECK (status IN ('ACTIVE','VOID')),
    FOREIGN KEY(vehicle_id) REFERENCES transport_vehicles (id)
)
    """,
    """
CREATE INDEX IF NOT EXISTS ix_transport_fitments_plant_vehicle ON transport_tyre_fitments (plant_id, vehicle_id, position)
    """,
    """
CREATE TABLE IF NOT EXISTS transport_driver_payments (
    id UUID NOT NULL,
    plant_id VARCHAR(50) NOT NULL,
    driver_id UUID NOT NULL,
    date DATE NOT NULL,
    kind VARCHAR(12) NOT NULL,
    amount NUMERIC(12, 2) NOT NULL,
    note TEXT,
    status VARCHAR(10) NOT NULL,
    void_reason TEXT,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    created_by VARCHAR(200),
    PRIMARY KEY (id),
    CONSTRAINT ck_transport_driver_payments_kind CHECK (kind IN ('ADVANCE','ALLOWANCE','FIXED_PAY','OTHER')),
    CONSTRAINT ck_transport_driver_payments_amount CHECK (amount > 0),
    CONSTRAINT ck_transport_driver_payments_status CHECK (status IN ('ACTIVE','VOID')),
    FOREIGN KEY(driver_id) REFERENCES transport_drivers (id)
)
    """,
    """
CREATE INDEX IF NOT EXISTS ix_transport_driver_payments_plant_date ON transport_driver_payments (plant_id, date)
    """,
    """
CREATE INDEX IF NOT EXISTS ix_transport_driver_payments_driver ON transport_driver_payments (plant_id, driver_id, date)
    """,
    """
CREATE TABLE IF NOT EXISTS transport_notice_log (
    id UUID NOT NULL,
    plant_id VARCHAR(50) NOT NULL,
    kind VARCHAR(30) NOT NULL,
    day DATE NOT NULL,
    key VARCHAR(100) NOT NULL,
    sent_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_transport_notice_log UNIQUE (plant_id, kind, day, key)
)
    """,
    """
CREATE TABLE IF NOT EXISTS transport_number_counters (
    plant_id VARCHAR(50) NOT NULL,
    series VARCHAR(10) NOT NULL,
    fy INTEGER NOT NULL,
    last_seq INTEGER NOT NULL,
    PRIMARY KEY (plant_id, series, fy)
)
    """,
)

TABLES = ('transport_number_counters', 'transport_notice_log', 'transport_driver_payments', 'transport_tyre_fitments', 'transport_maintenance_parts', 'transport_maintenance_events', 'transport_fuel_entries', 'transport_trip_challans', 'transport_trips', 'transport_fuel_station_payments', 'transport_fuel_stations', 'transport_transporters', 'transport_drivers', 'transport_vehicles')


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for table in TABLES:
        op.execute(f"DROP TABLE IF EXISTS {table}")
