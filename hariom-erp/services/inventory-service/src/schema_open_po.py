"""Open POs (R2, 29 Nov 2026; alembic 018_open_purchase_orders).

Run at every inventory-service start (``src/main.py``) after ``create_all`` (which makes the three new
``purchase_open_order*`` tables). Additive and idempotent: nullable link columns on POs and PO lines, and the
purchase print settings on ``plant_settings``. Existing POs keep NULL links and print as before.
"""
from __future__ import annotations

OPEN_PO_SCHEMA_STATEMENTS = (
    "ALTER TABLE IF EXISTS purchase_orders ADD COLUMN IF NOT EXISTS open_order_id UUID",
    "CREATE INDEX IF NOT EXISTS ix_purchase_orders_open_order_id ON purchase_orders (open_order_id)",
    "ALTER TABLE IF EXISTS purchase_order_lines ADD COLUMN IF NOT EXISTS open_order_line_id UUID",
    "CREATE INDEX IF NOT EXISTS ix_purchase_order_lines_open_order_line_id ON purchase_order_lines (open_order_line_id)",
    "ALTER TABLE IF EXISTS plant_settings ADD COLUMN IF NOT EXISTS open_po_prefix VARCHAR(30)",
    "ALTER TABLE IF EXISTS plant_settings ADD COLUMN IF NOT EXISTS po_terms JSON",
    "ALTER TABLE IF EXISTS plant_settings ADD COLUMN IF NOT EXISTS po_letterhead JSON",
    "ALTER TABLE IF EXISTS plant_settings ADD COLUMN IF NOT EXISTS purchase_settings_version INTEGER NOT NULL DEFAULT 0",
    # The person's name beside the login, stored when the event is written (29 Nov 2026 polish).
    "ALTER TABLE IF EXISTS purchase_open_order_events ADD COLUMN IF NOT EXISTS actor_name VARCHAR(200)",
)
