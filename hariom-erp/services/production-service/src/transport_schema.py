"""Transport startup DDL (review fixes, 29 Nov 2026; alembic parity ``012_transport_challan_freight``).

Run at every production-service start after ``create_all`` (``src/main.py``). Every statement is idempotent and
only adds: per-challan LR no. and freight on ``transport_trip_challans`` (M6), maintenance ``flags`` (odometer
below the last reading), and the one-open-trip-per-vehicle guard (M5): a partial unique index on
``transport_trips (vehicle_id) WHERE status = 'OPEN'``. ``transport_gate_sightings`` is a new table, made by
``create_all``.

The index is the backstop; the service also locks the vehicle row before it opens a trip. If a database already
holds a vehicle with two open trips (made before this fix), the index is skipped with a warning naming them, so
the service still starts; close one of the two trips and the next start adds the index.
"""
from __future__ import annotations

import logging

from sqlalchemy import text

log = logging.getLogger(__name__)

COLUMN_STATEMENTS = (
    "ALTER TABLE IF EXISTS transport_trip_challans ADD COLUMN IF NOT EXISTS lr_no VARCHAR(60)",
    "ALTER TABLE IF EXISTS transport_trip_challans ADD COLUMN IF NOT EXISTS freight_amount NUMERIC(12, 2)",
    "ALTER TABLE IF EXISTS transport_maintenance_events ADD COLUMN IF NOT EXISTS flags JSONB NOT NULL DEFAULT '[]'::jsonb",
)
ONE_OPEN_TRIP_INDEX = (
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_transport_trips_one_open_per_vehicle ON transport_trips (vehicle_id) "
    "WHERE status = 'OPEN' AND vehicle_id IS NOT NULL"
)
DUPLICATE_OPEN_TRIPS = (
    "SELECT vehicle_no, string_agg(trip_no, ', ' ORDER BY opened_at) FROM transport_trips "
    "WHERE status = 'OPEN' AND vehicle_id IS NOT NULL GROUP BY vehicle_id, vehicle_no HAVING count(*) > 1"
)


def ensure_transport_schema(engine) -> None:
    with engine.begin() as connection:
        for statement in COLUMN_STATEMENTS:
            connection.execute(text(statement))
    with engine.begin() as connection:
        duplicates = connection.execute(text(DUPLICATE_OPEN_TRIPS)).fetchall()
        if duplicates:
            log.warning("transport: one-open-trip index not added; these vehicles have more than one open trip: %s",
                        "; ".join(f"{number}: {trips}" for number, trips in duplicates))
            return
        connection.execute(text(ONE_OPEN_TRIP_INDEX))
