"""Transport review fixes (29 Nov 2026): per-challan LR no. and freight, maintenance flags, one open trip per
vehicle, gate sightings.

Parity only: on live, production-service runs the same idempotent DDL at startup (``src/transport_schema.py``)
and makes ``transport_gate_sightings`` with ``create_all``. Nothing existing changes; every column is nullable or
has a default.

Revision ID: 012_transport_challan_freight
Revises: 011_transport
Create Date: 2026-11-29
"""
from alembic import op

revision = "012_transport_challan_freight"
down_revision = "011_transport"
branch_labels = None
depends_on = None

STATEMENTS = (
    "ALTER TABLE transport_trip_challans ADD COLUMN IF NOT EXISTS lr_no VARCHAR(60)",
    "ALTER TABLE transport_trip_challans ADD COLUMN IF NOT EXISTS freight_amount NUMERIC(12, 2)",
    "ALTER TABLE transport_maintenance_events ADD COLUMN IF NOT EXISTS flags JSONB NOT NULL DEFAULT '[]'::jsonb",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_transport_trips_one_open_per_vehicle ON transport_trips (vehicle_id) "
    "WHERE status = 'OPEN' AND vehicle_id IS NOT NULL",
    """
CREATE TABLE IF NOT EXISTS transport_gate_sightings (
    id UUID NOT NULL,
    plant_id VARCHAR(50) NOT NULL,
    vehicle_no VARCHAR(30) NOT NULL,
    vehicle_key VARCHAR(30) NOT NULL,
    day DATE NOT NULL,
    seen_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    gate_entry_id VARCHAR(60),
    seen_by VARCHAR(200),
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_transport_gate_sightings_day UNIQUE (plant_id, vehicle_key, day)
)""",
    "CREATE INDEX IF NOT EXISTS ix_transport_gate_sightings_plant_day ON transport_gate_sightings (plant_id, day)",
)


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    op.execute("DROP TABLE IF EXISTS transport_gate_sightings")
    op.execute("DROP INDEX IF EXISTS uq_transport_trips_one_open_per_vehicle")
    op.execute("ALTER TABLE transport_maintenance_events DROP COLUMN IF EXISTS flags")
    op.execute("ALTER TABLE transport_trip_challans DROP COLUMN IF EXISTS freight_amount")
    op.execute("ALTER TABLE transport_trip_challans DROP COLUMN IF EXISTS lr_no")
