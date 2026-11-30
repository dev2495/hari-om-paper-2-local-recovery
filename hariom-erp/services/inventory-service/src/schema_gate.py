"""Goods out: the watchman only photographs, Store links (owner correction, 8 Nov 2026; alembic 016).

Run at every inventory-service start (``src/main.py``) after ``create_all``. Idempotent and safe on a
populated database:

- one goods-out gate entry may now cover several challans, so ``dispatch_gate_out`` loses its unique key on
  ``gate_entry_id`` (a plain index replaces it); ``dispatch_ref`` stays unique per plant;
- ``dispatch_gate_out`` gains ``linked_by`` / ``linked_at`` (the Store user who linked the photos);
- rows made by the 7 Nov release (the watchman picked the challan and typed the Tally no.) are already
  linked: their gate entries move from status OUT to LINKED and their link fields are filled from the
  entry. Nothing else changes; a second run finds nothing to do.
"""
from __future__ import annotations

GATE_GOODS_OUT_SCHEMA_STATEMENTS = (
    "ALTER TABLE IF EXISTS dispatch_gate_out ADD COLUMN IF NOT EXISTS linked_by VARCHAR(200)",
    "ALTER TABLE IF EXISTS dispatch_gate_out ADD COLUMN IF NOT EXISTS linked_at TIMESTAMP",
    "ALTER TABLE IF EXISTS dispatch_gate_out DROP CONSTRAINT IF EXISTS uq_dispatch_gate_out_entry",
    "DROP INDEX IF EXISTS uq_dispatch_gate_out_entry",
    "CREATE INDEX IF NOT EXISTS ix_dispatch_gate_out_gate_entry_id ON dispatch_gate_out (gate_entry_id)",
    # 7 Nov rows: linked by the watchman at the gate when the truck left.
    "UPDATE dispatch_gate_out SET linked_at = out_at, linked_by = out_by "
    "WHERE linked_at IS NULL AND out_at IS NOT NULL AND gate_entry_id IS NOT NULL",
    "UPDATE gate_entries SET status = 'LINKED', linked_at = COALESCE(linked_at, created_at), "
    "linked_by = COALESCE(linked_by, created_by), version = version + 1 "
    "WHERE kind = 'GOODS_OUT' AND status = 'OUT'",
)


# ── Host approval first (30 Nov 2026, alembic 021_gate_host_approval) ─────────────────────────────
# Run at every start after create_all. Every column is nullable or has a default, so live rows stay valid:
# a visit made before this release is flow 1 (the 7 Nov flow, no approval needed) and Let in keeps working
# for it. The CHECK constraints are swapped for wider ones (a superset of the old values), which every
# existing row already meets. Idempotent: a second run changes nothing.
GATE_HOST_APPROVAL_SCHEMA_STATEMENTS = (
    "ALTER TABLE IF EXISTS gate_visits ADD COLUMN IF NOT EXISTS flow INTEGER NOT NULL DEFAULT 1",
    "ALTER TABLE IF EXISTS gate_visits ADD COLUMN IF NOT EXISTS needs_approval BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE IF EXISTS gate_visits ADD COLUMN IF NOT EXISTS approval_status VARCHAR(10)",
    "ALTER TABLE IF EXISTS gate_visits ADD COLUMN IF NOT EXISTS approval_how VARCHAR(10)",
    "ALTER TABLE IF EXISTS gate_visits ADD COLUMN IF NOT EXISTS approval_channel VARCHAR(10)",
    "ALTER TABLE IF EXISTS gate_visits ADD COLUMN IF NOT EXISTS approved_by VARCHAR(200)",
    "ALTER TABLE IF EXISTS gate_visits ADD COLUMN IF NOT EXISTS approved_by_name VARCHAR(160)",
    "ALTER TABLE IF EXISTS gate_visits ADD COLUMN IF NOT EXISTS approved_at TIMESTAMP",
    "ALTER TABLE IF EXISTS gate_visits ADD COLUMN IF NOT EXISTS override_reason VARCHAR(300)",
    "ALTER TABLE IF EXISTS gate_visits ADD COLUMN IF NOT EXISTS wait_minutes INTEGER",
    "ALTER TABLE IF EXISTS gate_visits ADD COLUMN IF NOT EXISTS wait_until TIMESTAMP",
    "ALTER TABLE IF EXISTS gate_visits ADD COLUMN IF NOT EXISTS decline_code VARCHAR(60)",
    "ALTER TABLE IF EXISTS gate_visits ADD COLUMN IF NOT EXISTS decline_label VARCHAR(200)",
    "ALTER TABLE IF EXISTS gate_visits ADD COLUMN IF NOT EXISTS decline_note TEXT",
    "ALTER TABLE IF EXISTS gate_visits ADD COLUMN IF NOT EXISTS declined_by VARCHAR(200)",
    "ALTER TABLE IF EXISTS gate_visits ADD COLUMN IF NOT EXISTS declined_by_name VARCHAR(160)",
    "ALTER TABLE IF EXISTS gate_visits ADD COLUMN IF NOT EXISTS declined_at TIMESTAMP",
    "ALTER TABLE IF EXISTS gate_visits ADD COLUMN IF NOT EXISTS escort VARCHAR(10)",
    "ALTER TABLE IF EXISTS gate_visits ADD COLUMN IF NOT EXISTS with_host_at TIMESTAMP",
    "ALTER TABLE IF EXISTS gate_visits ADD COLUMN IF NOT EXISTS with_host_by VARCHAR(200)",
    "ALTER TABLE IF EXISTS gate_visits ADD COLUMN IF NOT EXISTS meeting_over_at TIMESTAMP",
    "ALTER TABLE IF EXISTS gate_visits ADD COLUMN IF NOT EXISTS meeting_over_by VARCHAR(200)",
    "ALTER TABLE IF EXISTS gate_visits ADD COLUMN IF NOT EXISTS safety_ack_at TIMESTAMP",
    "ALTER TABLE IF EXISTS gate_visits ADD COLUMN IF NOT EXISTS expected_date DATE",
    "ALTER TABLE IF EXISTS gate_visits ADD COLUMN IF NOT EXISTS window_start TIME",
    "ALTER TABLE IF EXISTS gate_visits ADD COLUMN IF NOT EXISTS window_end TIME",
    "ALTER TABLE IF EXISTS gate_visits ADD COLUMN IF NOT EXISTS invited_by VARCHAR(200)",
    "ALTER TABLE IF EXISTS gate_visits ADD COLUMN IF NOT EXISTS invited_by_name VARCHAR(160)",
    "ALTER TABLE IF EXISTS gate_visits ADD COLUMN IF NOT EXISTS events JSONB NOT NULL DEFAULT '[]'::jsonb",
    # An invite has no arrival time until its pass is scanned at the gate.
    "ALTER TABLE IF EXISTS gate_visits ALTER COLUMN arrived_at DROP NOT NULL",
    "ALTER TABLE IF EXISTS gate_visits DROP CONSTRAINT IF EXISTS ck_gate_visits_status",
    "ALTER TABLE IF EXISTS gate_visits ADD CONSTRAINT ck_gate_visits_status "
    "CHECK (status IN ('EXPECTED','ARRIVED','IN','OUT','DENIED','NO_SHOW','CANCELLED'))",
    "ALTER TABLE IF EXISTS gate_visits DROP CONSTRAINT IF EXISTS ck_gate_visits_source",
    "ALTER TABLE IF EXISTS gate_visits ADD CONSTRAINT ck_gate_visits_source CHECK (source IN ('SELF','DESK','INVITE'))",
    "ALTER TABLE IF EXISTS gate_visits DROP CONSTRAINT IF EXISTS ck_gate_visits_approval",
    "ALTER TABLE IF EXISTS gate_visits ADD CONSTRAINT ck_gate_visits_approval "
    "CHECK (approval_status IS NULL OR approval_status IN ('PENDING','WAITING','APPROVED','DECLINED'))",
    "ALTER TABLE IF EXISTS gate_visits DROP CONSTRAINT IF EXISTS ck_gate_visits_escort",
    "ALTER TABLE IF EXISTS gate_visits ADD CONSTRAINT ck_gate_visits_escort CHECK (escort IS NULL OR escort IN ('GUARD','HOST','ALONE'))",
    "ALTER TABLE IF EXISTS gate_visits DROP CONSTRAINT IF EXISTS ck_gate_visits_arrived",
    "ALTER TABLE IF EXISTS gate_visits ADD CONSTRAINT ck_gate_visits_arrived "
    "CHECK (arrived_at IS NOT NULL OR status IN ('EXPECTED','CANCELLED','NO_SHOW'))",
    "CREATE INDEX IF NOT EXISTS ix_gate_visits_plant_expected ON gate_visits (plant_id, expected_date)",
    "ALTER TABLE IF EXISTS gate_plant_settings ADD COLUMN IF NOT EXISTS approval_remind_minutes INTEGER",
    "ALTER TABLE IF EXISTS gate_plant_settings ADD COLUMN IF NOT EXISTS approval_escalate_minutes INTEGER",
    "ALTER TABLE IF EXISTS gate_plant_settings ADD COLUMN IF NOT EXISTS approval_off_purposes JSONB",
    "ALTER TABLE IF EXISTS gate_plant_settings ADD COLUMN IF NOT EXISTS safety_rules_en TEXT",
    "ALTER TABLE IF EXISTS gate_plant_settings ADD COLUMN IF NOT EXISTS safety_rules_hi TEXT",
    "ALTER TABLE IF EXISTS gate_plant_settings DROP CONSTRAINT IF EXISTS ck_gate_settings_remind",
    "ALTER TABLE IF EXISTS gate_plant_settings ADD CONSTRAINT ck_gate_settings_remind "
    "CHECK (approval_remind_minutes IS NULL OR approval_remind_minutes BETWEEN 1 AND 120)",
    "ALTER TABLE IF EXISTS gate_plant_settings DROP CONSTRAINT IF EXISTS ck_gate_settings_escalate",
    "ALTER TABLE IF EXISTS gate_plant_settings ADD CONSTRAINT ck_gate_settings_escalate "
    "CHECK (approval_escalate_minutes IS NULL OR approval_escalate_minutes BETWEEN 1 AND 240)",
)
