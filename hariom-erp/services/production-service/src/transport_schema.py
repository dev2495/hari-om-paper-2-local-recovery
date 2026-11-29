"""Transport startup DDL (review fixes, 29 Nov 2026; alembic parity ``012_transport_challan_freight``).

Run at every production-service start after ``create_all`` (``src/main.py``). Every statement is idempotent and
only adds: per-challan LR no. and freight on ``transport_trip_challans`` (M6), maintenance ``flags`` (odometer
below the last reading), and the one-open-trip-per-vehicle guard (M5): a partial unique index on
``transport_trips (vehicle_id) WHERE status = 'OPEN'``. ``transport_gate_sightings`` is a new table, made by
``create_all``.

The index is the backstop; the service also locks the vehicle row before it opens a trip. If a database already
holds a vehicle with two open trips (made before this fix), the index is skipped with a warning naming them and
saying how to fix it, so the service still starts. If the index itself fails (e.g. two services starting at once),
that is a warning too: the row lock still keeps one open trip per vehicle.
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
        log.warning("transport: one-open-trip index not added; these vehicles have more than one open trip: %s. "
                    "To fix: on Transport › Trips (Open), close every trip in each list except the newest with the "
                    "closing km the vehicle showed when that trip ended (the other open trip does not block it), "
                    "set the newest trip's opening km to the last of those closing km (Edit on that trip), "
                    "then restart production-service; the index is added at that start.",
                    "; ".join(f"{number}: {trips}" for number, trips in duplicates))
        return
    try:
        with engine.begin() as connection:
            connection.execute(text(ONE_OPEN_TRIP_INDEX))
    except Exception as exc:  # noqa: BLE001 - never stop the boot on the backstop index
        log.warning("transport: one-open-trip index not added (%s); the service keeps one open trip per vehicle by "
                    "locking the vehicle row, and the next start tries the index again.", str(exc).splitlines()[0][:300])
