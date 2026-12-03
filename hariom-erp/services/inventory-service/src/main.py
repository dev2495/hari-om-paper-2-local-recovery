import json
import uuid

from fastapi import FastAPI
from sqlalchemy import text

from .database import Base, engine
from . import models_adhesive  # noqa: F401 - register adhesive barrel tables with Base.metadata
from . import number_series  # noqa: F401 - register editable number series config table with Base.metadata
from .quality_templates import QC_TEMPLATE_PRESETS
from .routers import (
    balance,
    books,
    dispatch,
    fg_inward,
    health,
    inward,
    issue,
    items,
    labels,
    ledger,
    locations,
    purchase,
    requisitions,
    procurement,
    quality,
    quality_standards,
    reel_issues,
    reels,
    reservations,
    stock_control,
    stock_count,
    tool_assets,
    stock_moves,
    valuation,
)

Base.metadata.create_all(bind=engine)


def _backdated_shift_moments(connection) -> None:
  """N-C repair: a back-dated issue whose effective_at the old backfill invented (its day at 23:59:59) gets its
  shift's moment back (the last minute of the chosen shift, as the issue desk writes it now)."""
  from .services.issue_backdate import shift_slot

  rows = connection.execute(text(
    "SELECT id, effective_date, movement_metadata->>'shift' FROM stock_transaction "
    "WHERE movement_metadata IS NOT NULL AND movement_metadata->>'backdated' = 'true' AND effective_date IS NOT NULL "
    "AND effective_at = effective_date::timestamp + interval '23 hours 59 minutes 59 seconds'"
  )).fetchall()
  for row_id, day, shift in rows:
    moment = shift_slot(day, "B" if str(shift or "").upper() == "B" else "A").at_utc if str(shift or "").upper() in {"A", "B"} else None
    connection.execute(text("UPDATE stock_transaction SET effective_at = :moment WHERE id = :id"), {"moment": moment, "id": row_id})


def ensure_runtime_schema() -> None:
  with engine.begin() as connection:
    connection.execute(text("ALTER TYPE uom ADD VALUE IF NOT EXISTS 'L'"))
    connection.execute(text("ALTER TABLE item_master ADD COLUMN IF NOT EXISTS density_kg_per_litre NUMERIC(12,6)"))
    # Inward QC standards (2026-10-18): material grouping + master nominals per item,
    # QC-edited parameter rows, floor issues with slitting cards.
    for statement in (
      "ALTER TABLE item_master ADD COLUMN IF NOT EXISTS material_group VARCHAR(120)",
      "ALTER TABLE item_master ADD COLUMN IF NOT EXISTS material_subgroup VARCHAR(120)",
      "ALTER TABLE item_master ADD COLUMN IF NOT EXISTS qc_nominals JSON",
      "ALTER TABLE inventory_quality_templates ADD COLUMN IF NOT EXISTS unit VARCHAR(30)",
      "ALTER TABLE inventory_quality_templates ADD COLUMN IF NOT EXISTS updated_by VARCHAR(200)",
      "ALTER TABLE inventory_quality_templates ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP",
      "ALTER TABLE reel_issues ADD COLUMN IF NOT EXISTS issue_mode VARCHAR(20) NOT NULL DEFAULT 'LEGACY'",
      "ALTER TABLE reel_issues ADD COLUMN IF NOT EXISTS slitting_card JSON",
      # Issue history (2026-10-30): who issued, from which rack, and the desk's request key.
      "ALTER TABLE reel_issues ADD COLUMN IF NOT EXISTS issued_by VARCHAR(200)",
      "ALTER TABLE reel_issues ADD COLUMN IF NOT EXISTS from_location_id UUID",
      "ALTER TABLE reel_issues ADD COLUMN IF NOT EXISTS request_id UUID",
      "CREATE INDEX IF NOT EXISTS ix_reel_issues_request_id ON reel_issues (request_id)",
      # Back-dated issue (client 29 Nov 2026): the real entry time and who back-dated it.
      "ALTER TABLE reel_issues ADD COLUMN IF NOT EXISTS entered_at TIMESTAMP",
      "ALTER TABLE reel_issues ADD COLUMN IF NOT EXISTS backdated BOOLEAN NOT NULL DEFAULT false",
      "ALTER TABLE reel_issues ADD COLUMN IF NOT EXISTS backdated_by VARCHAR(200)",
      "ALTER TABLE IF EXISTS inventory_quality_tolerances ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 1",
      "ALTER TABLE IF EXISTS customer_rejections ADD COLUMN IF NOT EXISTS complaint_batch VARCHAR(120)",
      "ALTER TABLE IF EXISTS customer_rejections ADD COLUMN IF NOT EXISTS size_label VARCHAR(160)",
      "ALTER TABLE IF EXISTS inventory_quality_standard_events ADD COLUMN IF NOT EXISTS version INTEGER",
      # Band types "at least / at most the master value" (client QC sheet 2026-10-18).
      "ALTER TABLE IF EXISTS inventory_quality_tolerances DROP CONSTRAINT IF EXISTS ck_inventory_qc_tolerance_mode",
      "ALTER TABLE IF EXISTS inventory_quality_tolerances ADD CONSTRAINT ck_inventory_qc_tolerance_mode CHECK (mode IN ('RANGE','PLUS_MINUS','PERCENT','AT_LEAST','AT_MOST'))",
      "ALTER TABLE IF EXISTS purchase_receipt_lines ADD COLUMN IF NOT EXISTS barrel_type_id UUID",
      "ALTER TABLE IF EXISTS item_master ADD COLUMN IF NOT EXISTS inward_uom VARCHAR(20)",
      "ALTER TABLE IF EXISTS item_master ADD COLUMN IF NOT EXISTS inward_to_base_factor DOUBLE PRECISION NOT NULL DEFAULT 1.0",
      "ALTER TABLE IF EXISTS item_master ADD COLUMN IF NOT EXISTS qc_required BOOLEAN",
      "ALTER TABLE IF EXISTS plant_settings ADD COLUMN IF NOT EXISTS opening_setup_finalized BOOLEAN NOT NULL DEFAULT FALSE",
      "ALTER TABLE IF EXISTS plant_settings ADD COLUMN IF NOT EXISTS opening_setup_finalized_by VARCHAR(200)",
      "ALTER TABLE IF EXISTS plant_settings ADD COLUMN IF NOT EXISTS opening_setup_finalized_at TIMESTAMP",
      "ALTER TABLE IF EXISTS plant_settings ADD COLUMN IF NOT EXISTS packing_auto_consume BOOLEAN NOT NULL DEFAULT FALSE",
      "ALTER TABLE IF EXISTS plant_settings ADD COLUMN IF NOT EXISTS packing_auto_consume_by VARCHAR(200)",
      "ALTER TABLE IF EXISTS plant_settings ADD COLUMN IF NOT EXISTS packing_auto_consume_at TIMESTAMP",
    ):
      connection.execute(text(statement))
    connection.execute(
      text(
        "DO $$ BEGIN "
        "IF EXISTS (SELECT 1 FROM pg_type WHERE typname = 'itemtype') THEN "
        "BEGIN ALTER TYPE itemtype ADD VALUE IF NOT EXISTS 'PACKAGING'; EXCEPTION WHEN duplicate_object THEN NULL; END; "
        "BEGIN ALTER TYPE itemtype ADD VALUE IF NOT EXISTS 'TOOL'; EXCEPTION WHEN duplicate_object THEN NULL; END; "
        "BEGIN ALTER TYPE itemtype ADD VALUE IF NOT EXISTS 'OTHER'; EXCEPTION WHEN duplicate_object THEN NULL; END; "
        "END IF; "
        "END $$;"
      )
    )
    # Slitting and location moves write these scan types; the 004 migration
    # created the enum with only inward/issue/close, so slitting failed on insert.
    connection.execute(
      text(
        "DO $$ BEGIN "
        "IF EXISTS (SELECT 1 FROM pg_type WHERE typname = 'reelscaneventtype') THEN "
        "BEGIN ALTER TYPE reelscaneventtype ADD VALUE IF NOT EXISTS 'MOVE_SCAN'; EXCEPTION WHEN duplicate_object THEN NULL; END; "
        "BEGIN ALTER TYPE reelscaneventtype ADD VALUE IF NOT EXISTS 'SLIT_SCAN'; EXCEPTION WHEN duplicate_object THEN NULL; END; "
        "END IF; "
        "END $$;"
      )
    )
    connection.execute(
      text(
        "DO $$ BEGIN "
        "IF EXISTS (SELECT 1 FROM pg_type WHERE typname = 'transactiontype') THEN "
        "BEGIN ALTER TYPE transactiontype ADD VALUE IF NOT EXISTS 'MOVE'; EXCEPTION WHEN duplicate_object THEN NULL; END; "
        "BEGIN ALTER TYPE transactiontype ADD VALUE IF NOT EXISTS 'OPENING'; EXCEPTION WHEN duplicate_object THEN NULL; END; "
        "BEGIN ALTER TYPE transactiontype ADD VALUE IF NOT EXISTS 'ADJUSTMENT'; EXCEPTION WHEN duplicate_object THEN NULL; END; "
        "END IF; "
        "END $$;"
      )
    )
    connection.execute(
      text(
        "DO $$ BEGIN "
        "IF EXISTS (SELECT 1 FROM pg_type WHERE typname = 'referencetype') THEN "
        "BEGIN ALTER TYPE referencetype ADD VALUE IF NOT EXISTS 'PURCHASE'; EXCEPTION WHEN duplicate_object THEN NULL; END; "
        "BEGIN ALTER TYPE referencetype ADD VALUE IF NOT EXISTS 'PRODUCTION_JOB'; EXCEPTION WHEN duplicate_object THEN NULL; END; "
        "BEGIN ALTER TYPE referencetype ADD VALUE IF NOT EXISTS 'DISPATCH'; EXCEPTION WHEN duplicate_object THEN NULL; END; "
        "BEGIN ALTER TYPE referencetype ADD VALUE IF NOT EXISTS 'SALES_ORDER'; EXCEPTION WHEN duplicate_object THEN NULL; END; "
        "BEGIN ALTER TYPE referencetype ADD VALUE IF NOT EXISTS 'INTERNAL'; EXCEPTION WHEN duplicate_object THEN NULL; END; "
        "BEGIN ALTER TYPE referencetype ADD VALUE IF NOT EXISTS 'ADJUSTMENT'; EXCEPTION WHEN duplicate_object THEN NULL; END; "
        "END IF; "
        "END $$;"
      )
    )
    for table_name in ("item_master", "stock_batch", "stock_transaction", "reservations"):
      connection.execute(text(f"ALTER TABLE IF EXISTS {table_name} ALTER COLUMN plant_id DROP DEFAULT"))
      connection.execute(
        text(
          f"ALTER TABLE IF EXISTS {table_name} "
          "ALTER COLUMN plant_id TYPE VARCHAR(50) USING plant_id::text"
        )
      )
      connection.execute(text(f"ALTER TABLE IF EXISTS {table_name} ALTER COLUMN plant_id SET DEFAULT 'PLANT_A'"))

    connection.execute(
      text(
        "ALTER TABLE IF EXISTS stock_batch "
        "ADD COLUMN IF NOT EXISTS location_id UUID"
      )
    )
    connection.execute(
      text(
        "ALTER TABLE IF EXISTS stock_batch "
        "ADD COLUMN IF NOT EXISTS stock_status VARCHAR(20) DEFAULT 'UNRESTRICTED'"
      )
    )
    connection.execute(
      text(
        "ALTER TABLE IF EXISTS stock_batch "
        "ADD COLUMN IF NOT EXISTS unit_cost DOUBLE PRECISION"
      )
    )
    connection.execute(
      text(
        "ALTER TABLE IF EXISTS stock_batch "
        "ADD COLUMN IF NOT EXISTS cost_source VARCHAR(20)"
      )
    )
    connection.execute(
      text(
        "ALTER TABLE IF EXISTS stock_batch "
        "ADD COLUMN IF NOT EXISTS supplier_id UUID"
      )
    )
    connection.execute(
      text(
        "ALTER TABLE IF EXISTS stock_batch "
        "ADD COLUMN IF NOT EXISTS supplier_name_snapshot VARCHAR(200)"
      )
    )
    connection.execute(
      text("UPDATE stock_batch SET stock_status = 'UNRESTRICTED' WHERE stock_status IS NULL")
    )
    connection.execute(
      text(
        "ALTER TABLE IF EXISTS stock_batch "
        "ADD COLUMN IF NOT EXISTS inward_metadata JSONB"
      )
    )

    connection.execute(
      text("ALTER TABLE IF EXISTS item_master ADD COLUMN IF NOT EXISTS unit_cost DOUBLE PRECISION")
    )
    connection.execute(
      text("ALTER TABLE IF EXISTS item_master ADD COLUMN IF NOT EXISTS cost_source VARCHAR(20)")
    )
    connection.execute(
      text("ALTER TABLE IF EXISTS item_master ADD COLUMN IF NOT EXISTS reorder_level DOUBLE PRECISION DEFAULT 0")
    )
    connection.execute(
      text("ALTER TABLE IF EXISTS item_master ADD COLUMN IF NOT EXISTS safety_stock DOUBLE PRECISION DEFAULT 0")
    )
    connection.execute(
      text("ALTER TABLE IF EXISTS item_master ADD COLUMN IF NOT EXISTS lead_time_days DOUBLE PRECISION DEFAULT 0")
    )
    connection.execute(
      text(
        "UPDATE item_master "
        "SET reorder_level = COALESCE(reorder_level, 0), "
        "safety_stock = COALESCE(safety_stock, 0), "
        "lead_time_days = COALESCE(lead_time_days, 0)"
      )
    )

    connection.execute(
      text(
        "ALTER TABLE IF EXISTS stock_transaction "
        "ADD COLUMN IF NOT EXISTS location_id UUID"
      )
    )
    connection.execute(
      text(
        "ALTER TABLE IF EXISTS stock_transaction "
        "ADD COLUMN IF NOT EXISTS stock_status VARCHAR(20) DEFAULT 'UNRESTRICTED'"
      )
    )
    connection.execute(
      text(
        "ALTER TABLE IF EXISTS stock_transaction "
        "ADD COLUMN IF NOT EXISTS movement_metadata JSONB"
      )
    )
    connection.execute(
      text(
        "ALTER TABLE IF EXISTS stock_transaction "
        "ADD COLUMN IF NOT EXISTS effective_date DATE"
      )
    )
    connection.execute(
      text(
        "ALTER TABLE IF EXISTS stock_transaction "
        "ADD COLUMN IF NOT EXISTS effective_at TIMESTAMP"
      )
    )
    connection.execute(
      text(
        "CREATE INDEX IF NOT EXISTS ix_stock_transaction_effective_date "
        "ON stock_transaction (effective_date)"
      )
    )
    connection.execute(
      text(
        "CREATE INDEX IF NOT EXISTS ix_stock_transaction_effective_at "
        "ON stock_transaction (effective_at)"
      )
    )
    connection.execute(
      text("UPDATE stock_transaction SET stock_status = 'UNRESTRICTED' WHERE stock_status IS NULL")
    )
    # Review N-C (29 Nov 2026): effective_at is set only where a row has a real business moment (a back-dated
    # issue's shift, a count or opening at day end). It is never invented: an empty one means "order by
    # created_at within the business day" (stock_calc.business_order). One-off repairs, each run once (marker):
    #  - M2: rows back-dated before the M2 fix had created_at set to the chosen shift; put the entry time back
    #    (the ledger keeps the shift moment in effective_at). Live (7788ca0) has no back-dated rows.
    #  - N-C: an older startup backfill set every empty effective_at to effective_date 23:59:59 (exactly), so a
    #    same-day issue of the current shift (which carried its real moment) sorted before its inward and the
    #    running balance read negative. Clear exactly those invented values (never a back-dated row).
    connection.execute(text(
      "CREATE TABLE IF NOT EXISTS inventory_runtime_markers ("
      "marker VARCHAR(80) PRIMARY KEY, done_at TIMESTAMP NOT NULL DEFAULT now())"
    ))
    for marker, statements in (
      ("m2_backdated_entry_time_2026_11_29", (
        "UPDATE reel_issues SET created_at = entered_at WHERE backdated AND entered_at IS NOT NULL AND created_at < entered_at",
        "UPDATE stock_transaction SET effective_at = COALESCE(effective_at, created_at), "
        "created_at = CAST(movement_metadata->>'entered_at' AS TIMESTAMP) "
        "WHERE movement_metadata IS NOT NULL AND movement_metadata->>'backdated' = 'true' "
        "AND created_at < CASE WHEN (movement_metadata->>'entered_at') ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}' "
        "THEN CAST(movement_metadata->>'entered_at' AS TIMESTAMP) END",
      )),
      ("nc_no_invented_day_end_2026_11_29", (
        "UPDATE stock_transaction SET effective_at = NULL "
        "WHERE effective_date IS NOT NULL AND effective_at = effective_date::timestamp + interval '23 hours 59 minutes 59 seconds' "
        "AND COALESCE(movement_metadata->>'backdated', '') <> 'true'",
        _backdated_shift_moments,
      )),
    ):
      if connection.execute(text("SELECT 1 FROM inventory_runtime_markers WHERE marker = :marker"), {"marker": marker}).first():
        continue
      for statement in statements:
        statement(connection) if callable(statement) else connection.execute(text(statement))
      connection.execute(text("INSERT INTO inventory_runtime_markers (marker) VALUES (:marker) ON CONFLICT DO NOTHING"), {"marker": marker})

    connection.execute(
      text(
        "ALTER TABLE IF EXISTS paper_reels "
        "ADD COLUMN IF NOT EXISTS stock_status VARCHAR(20) DEFAULT 'UNRESTRICTED'"
      )
    )
    connection.execute(
      text(
        "ALTER TABLE IF EXISTS paper_reels "
        "ADD COLUMN IF NOT EXISTS location_id UUID"
      )
    )
    connection.execute(
      text(
        "ALTER TABLE IF EXISTS paper_reels "
        "ADD COLUMN IF NOT EXISTS parent_reel_id UUID"
      )
    )
    connection.execute(
      text(
        "ALTER TABLE IF EXISTS paper_reels "
        "ADD COLUMN IF NOT EXISTS genealogy_metadata JSONB"
      )
    )
    connection.execute(
      text(
        "ALTER TABLE IF EXISTS paper_reels "
        "ADD COLUMN IF NOT EXISTS inward_metadata JSONB"
      )
    )
    connection.execute(
      text(
        "ALTER TABLE IF EXISTS paper_reels "
        "ADD COLUMN IF NOT EXISTS unit_cost DOUBLE PRECISION"
      )
    )
    connection.execute(
      text(
        "ALTER TABLE IF EXISTS paper_reels "
        "ADD COLUMN IF NOT EXISTS cost_source VARCHAR(20)"
      )
    )
    connection.execute(
      text(
        "ALTER TABLE IF EXISTS paper_reels "
        "ADD COLUMN IF NOT EXISTS supplier_id UUID"
      )
    )
    connection.execute(
      text(
        "ALTER TABLE IF EXISTS paper_reels "
        "ADD COLUMN IF NOT EXISTS supplier_name_snapshot VARCHAR(200)"
      )
    )
    connection.execute(
      text("UPDATE paper_reels SET stock_status = 'UNRESTRICTED' WHERE stock_status IS NULL")
    )
    connection.execute(
      text(
        "ALTER TABLE IF EXISTS reel_scan_events "
        "ADD COLUMN IF NOT EXISTS event_metadata JSONB"
      )
    )
    connection.execute(
      text(
        "ALTER TABLE IF EXISTS reel_issues "
        "ADD COLUMN IF NOT EXISTS consumed_weight_kg DOUBLE PRECISION DEFAULT 0"
      )
    )
    connection.execute(
      text(
        "ALTER TABLE IF EXISTS reel_issues "
        "ADD COLUMN IF NOT EXISTS closed_at TIMESTAMP"
      )
    )
    connection.execute(
      text(
        "UPDATE reel_issues "
        "SET consumed_weight_kg = GREATEST(0, COALESCE(issued_weight_kg, 0) - COALESCE(remaining_weight_kg, 0)) "
        "WHERE status = 'CLOSED' AND (consumed_weight_kg IS NULL OR consumed_weight_kg = 0)"
      )
    )
    connection.execute(
      text(
        "UPDATE reel_issues "
        "SET closed_at = COALESCE(closed_at, created_at) "
        "WHERE status = 'CLOSED'"
      )
    )
    for ddl in (
      "ALTER TABLE IF EXISTS purchase_orders ADD COLUMN IF NOT EXISTS metadata_json JSONB",
      "ALTER TABLE IF EXISTS purchase_order_lines ADD COLUMN IF NOT EXISTS metadata_json JSONB",
      # Supplier challan on every inward (client 2026-10-26); older GRNs keep it empty.
      "ALTER TABLE IF EXISTS purchase_receipts ADD COLUMN IF NOT EXISTS supplier_challan_no VARCHAR(120)",
      "ALTER TABLE IF EXISTS purchase_receipts ADD COLUMN IF NOT EXISTS supplier_challan_key VARCHAR(120)",
      "CREATE INDEX IF NOT EXISTS ix_purchase_receipts_supplier_challan ON purchase_receipts (plant_id, supplier_id, supplier_challan_key)",
      "ALTER TABLE IF EXISTS inventory_certifications ADD COLUMN IF NOT EXISTS count_session_no VARCHAR(80)",
      "ALTER TABLE IF EXISTS inventory_certifications ADD COLUMN IF NOT EXISTS count_location_scope VARCHAR(200)",
      "ALTER TABLE IF EXISTS inventory_certifications ADD COLUMN IF NOT EXISTS count_state VARCHAR(30) DEFAULT 'DRAFT'",
      "ALTER TABLE IF EXISTS inventory_certifications ADD COLUMN IF NOT EXISTS attachment_refs JSONB DEFAULT '[]'::jsonb",
      "ALTER TABLE IF EXISTS inventory_certifications ADD COLUMN IF NOT EXISTS counted_by VARCHAR(200)",
      "ALTER TABLE IF EXISTS inventory_certifications ADD COLUMN IF NOT EXISTS checked_by VARCHAR(200)",
      "ALTER TABLE IF EXISTS inventory_certifications ADD COLUMN IF NOT EXISTS stock_as_of_at TIMESTAMP",
      "ALTER TABLE IF EXISTS inventory_certifications ADD COLUMN IF NOT EXISTS count_taken_at TIMESTAMP",
      "ALTER TABLE IF EXISTS inventory_certifications ADD COLUMN IF NOT EXISTS counted_at TIMESTAMP",
      "ALTER TABLE IF EXISTS inventory_certifications ADD COLUMN IF NOT EXISTS checked_at TIMESTAMP",
      "ALTER TABLE IF EXISTS inventory_certification_lines ADD COLUMN IF NOT EXISTS batch_id UUID",
      "ALTER TABLE IF EXISTS inventory_certification_lines ADD COLUMN IF NOT EXISTS reel_id UUID",
      "ALTER TABLE IF EXISTS inventory_certification_lines ADD COLUMN IF NOT EXISTS stock_status VARCHAR(20) DEFAULT 'UNRESTRICTED'",
      "ALTER TABLE IF EXISTS inventory_certification_lines ADD COLUMN IF NOT EXISTS location_id UUID",
      "ALTER TABLE IF EXISTS inventory_certification_lines ADD COLUMN IF NOT EXISTS bin_code VARCHAR(120)",
      "ALTER TABLE IF EXISTS inventory_certification_lines ADD COLUMN IF NOT EXISTS count_state VARCHAR(30) DEFAULT 'DRAFT'",
      "ALTER TABLE IF EXISTS inventory_certification_lines ADD COLUMN IF NOT EXISTS counted_by VARCHAR(200)",
      "ALTER TABLE IF EXISTS inventory_certification_lines ADD COLUMN IF NOT EXISTS checked_by VARCHAR(200)",
      "ALTER TABLE IF EXISTS inventory_certification_lines ADD COLUMN IF NOT EXISTS counted_at TIMESTAMP",
      "ALTER TABLE IF EXISTS inventory_certification_lines ADD COLUMN IF NOT EXISTS checked_at TIMESTAMP",
      "ALTER TABLE IF EXISTS inventory_certification_lines ADD COLUMN IF NOT EXISTS recount_required BOOLEAN DEFAULT FALSE",
      "ALTER TABLE IF EXISTS inventory_certification_lines ADD COLUMN IF NOT EXISTS recount_qty DOUBLE PRECISION",
      "ALTER TABLE IF EXISTS inventory_certification_lines ADD COLUMN IF NOT EXISTS recount_notes VARCHAR(500)",
      "ALTER TABLE IF EXISTS inventory_certification_lines ADD COLUMN IF NOT EXISTS attachment_refs JSONB DEFAULT '[]'::jsonb",
      "ALTER TABLE IF EXISTS stock_adjustment_vouchers ADD COLUMN IF NOT EXISTS attachment_refs JSONB DEFAULT '[]'::jsonb",
      "ALTER TABLE IF EXISTS stock_adjustment_vouchers ADD COLUMN IF NOT EXISTS effective_at TIMESTAMP",
      "ALTER TABLE IF EXISTS customer_rejections ADD COLUMN IF NOT EXISTS effective_date DATE",
      "ALTER TABLE IF EXISTS customer_rejections ADD COLUMN IF NOT EXISTS root_cause_department VARCHAR(80)",
      "ALTER TABLE IF EXISTS customer_rejections ADD COLUMN IF NOT EXISTS owner_department VARCHAR(80)",
      "ALTER TABLE IF EXISTS customer_rejections ADD COLUMN IF NOT EXISTS corrective_action TEXT",
      "ALTER TABLE IF EXISTS customer_rejections ADD COLUMN IF NOT EXISTS closure_due_date DATE",
      "ALTER TABLE IF EXISTS customer_rejections ADD COLUMN IF NOT EXISTS closure_status VARCHAR(30) DEFAULT 'OPEN'",
      "ALTER TABLE IF EXISTS customer_rejections ADD COLUMN IF NOT EXISTS rework_cost DOUBLE PRECISION DEFAULT 0",
      "ALTER TABLE IF EXISTS customer_rejections ADD COLUMN IF NOT EXISTS scrap_cost DOUBLE PRECISION DEFAULT 0",
      "ALTER TABLE IF EXISTS customer_rejections ADD COLUMN IF NOT EXISTS cost_impact DOUBLE PRECISION DEFAULT 0",
      "ALTER TABLE IF EXISTS customer_rejections ADD COLUMN IF NOT EXISTS attachment_refs JSONB DEFAULT '[]'::jsonb",
    ):
      connection.execute(text(ddl))
    connection.execute(
      text(
        "UPDATE inventory_certifications "
        "SET count_state = COALESCE(count_state, status, 'DRAFT')"
      )
    )
    connection.execute(
      text("UPDATE inventory_certifications SET attachment_refs = '[]' WHERE attachment_refs IS NULL")
    )
    connection.execute(
      text(
        "UPDATE inventory_certifications "
        "SET stock_as_of_at = COALESCE(stock_as_of_at, period_end::timestamp + interval '23 hours 59 minutes 59 seconds') "
        "WHERE stock_as_of_at IS NULL"
      )
    )
    connection.execute(
      text(
        "UPDATE inventory_certifications "
        "SET count_taken_at = COALESCE(count_taken_at, counted_at, created_at, stock_as_of_at) "
        "WHERE count_taken_at IS NULL"
      )
    )
    connection.execute(
      text(
        "UPDATE inventory_certification_lines "
        "SET stock_status = COALESCE(stock_status, 'UNRESTRICTED'), "
        "count_state = COALESCE(count_state, 'DRAFT'), "
        "recount_required = COALESCE(recount_required, FALSE)"
      )
    )
    connection.execute(
      text("UPDATE inventory_certification_lines SET attachment_refs = '[]' WHERE attachment_refs IS NULL")
    )
    connection.execute(
      text("UPDATE stock_adjustment_vouchers SET attachment_refs = '[]' WHERE attachment_refs IS NULL")
    )
    connection.execute(
      text(
        "UPDATE stock_adjustment_vouchers "
        "SET effective_at = COALESCE(effective_at, effective_date::timestamp + interval '23 hours 59 minutes 59 seconds', created_at) "
        "WHERE effective_at IS NULL"
      )
    )
    connection.execute(
      text(
        "UPDATE customer_rejections "
        "SET effective_date = COALESCE(effective_date, created_at::date), "
        "closure_status = COALESCE(closure_status, CASE WHEN closed_at IS NULL THEN 'OPEN' ELSE 'CLOSED' END), "
        "rework_cost = COALESCE(rework_cost, 0), "
        "scrap_cost = COALESCE(scrap_cost, 0), "
        "cost_impact = COALESCE(cost_impact, 0)"
      )
    )
    connection.execute(
      text("UPDATE customer_rejections SET attachment_refs = '[]' WHERE attachment_refs IS NULL")
    )
    connection.execute(
      text("ALTER TABLE IF EXISTS inventory_quality_inspections ADD COLUMN IF NOT EXISTS eligibility_status VARCHAR(40)")
    )
    connection.execute(
      text("ALTER TABLE IF EXISTS inventory_quality_inspections ADD COLUMN IF NOT EXISTS concession_reason TEXT")
    )
    connection.execute(
      text("ALTER TABLE IF EXISTS inventory_quality_inspections ADD COLUMN IF NOT EXISTS concession_approved_by VARCHAR(200)")
    )
    connection.execute(
      text("ALTER TABLE IF EXISTS inventory_quality_inspections ADD COLUMN IF NOT EXISTS concession_approved_at TIMESTAMP")
    )
    connection.execute(
      text("ALTER TABLE IF EXISTS item_master ADD COLUMN IF NOT EXISTS quality_profile JSONB")
    )
    connection.execute(text("ALTER TABLE IF EXISTS item_master DROP CONSTRAINT IF EXISTS item_master_item_code_key"))
    connection.execute(text("DROP INDEX IF EXISTS item_master_item_code_key"))
    connection.execute(
      text("CREATE UNIQUE INDEX IF NOT EXISTS uq_item_master_plant_code ON item_master (plant_id, item_code)")
    )
    connection.execute(
      text(
        "CREATE TABLE IF NOT EXISTS purchase_workbook_imports ("
        "id UUID PRIMARY KEY, "
        "plant_id VARCHAR(50) NOT NULL, "
        "source_name VARCHAR(120) NOT NULL, "
        "sheet_name VARCHAR(120) NOT NULL, "
        "fingerprint VARCHAR(64) NOT NULL, "
        "preview_json JSONB NOT NULL DEFAULT '{}'::jsonb, "
        "commit_json JSONB, "
        "posted_po_ids JSONB, "
        "ledger_posted BOOLEAN NOT NULL DEFAULT FALSE, "
        "created_by VARCHAR(200) NOT NULL, "
        "created_at TIMESTAMP, "
        "CONSTRAINT uq_purchase_workbook_plant_fingerprint UNIQUE (plant_id, fingerprint)"
        ")"
      )
    )
    connection.execute(
      text("ALTER TABLE IF EXISTS inventory_quality_inspections ADD COLUMN IF NOT EXISTS reasons JSONB DEFAULT '{}'::jsonb")
    )
    connection.execute(
      text("ALTER TABLE IF EXISTS inventory_quality_inspections ADD COLUMN IF NOT EXISTS evaluation JSONB DEFAULT '{}'::jsonb")
    )
    connection.execute(text("ALTER TABLE IF EXISTS inventory_quality_inspections DROP CONSTRAINT IF EXISTS ck_inventory_qc_status"))
    connection.execute(
      text(
        "ALTER TABLE IF EXISTS inventory_quality_inspections "
        "ADD CONSTRAINT ck_inventory_qc_status "
        "CHECK (status IN ('PENDING','PASS','FAIL','SKIPPED','INCOMPLETE','INVALID','NOT_REQUIRED'))"
      )
    )
    connection.execute(text("ALTER TABLE IF EXISTS purchase_receipt_lines DROP CONSTRAINT IF EXISTS ck_purchase_receipt_lines_qc_status"))
    connection.execute(
      text(
        "ALTER TABLE IF EXISTS purchase_receipt_lines "
        "ADD CONSTRAINT ck_purchase_receipt_lines_qc_status "
        "CHECK (qc_status IN ('PENDING','PASS','HOLD','NOT_REQUIRED','REJECTED'))"
      )
    )
    connection.execute(text("ALTER TABLE IF EXISTS purchase_order_lines ADD COLUMN IF NOT EXISTS qty_rejected DOUBLE PRECISION DEFAULT 0"))
    connection.execute(text("UPDATE purchase_order_lines SET qty_rejected = 0 WHERE qty_rejected IS NULL"))
    connection.execute(text("ALTER TABLE IF EXISTS purchase_order_lines DROP CONSTRAINT IF EXISTS ck_purchase_order_lines_status"))
    connection.execute(
      text(
        "ALTER TABLE IF EXISTS purchase_order_lines "
        "ADD CONSTRAINT ck_purchase_order_lines_status "
        "CHECK (line_status IN ('OPEN','PARTIAL','CLOSED','REJECTED'))"
      )
    )
    connection.execute(
      text(
        "CREATE TABLE IF NOT EXISTS purchase_line_schedules ("
        "id UUID PRIMARY KEY, "
        "plant_id VARCHAR(50) NOT NULL, "
        "purchase_order_line_id UUID NOT NULL REFERENCES purchase_order_lines(id), "
        "scheduled_qty DOUBLE PRECISION NOT NULL, "
        "promised_date DATE NOT NULL, "
        "current_expected_date DATE NOT NULL, "
        "confirmation_status VARCHAR(20) NOT NULL DEFAULT 'TENTATIVE', "
        "notes VARCHAR(500), "
        "created_by VARCHAR(200) NOT NULL, "
        "created_at TIMESTAMP, "
        "cancelled_at TIMESTAMP"
        ")"
      )
    )
    connection.execute(
      text(
        "CREATE TABLE IF NOT EXISTS receipt_schedule_allocations ("
        "id UUID PRIMARY KEY, "
        "plant_id VARCHAR(50) NOT NULL, "
        "receipt_line_id UUID NOT NULL REFERENCES purchase_receipt_lines(id), "
        "schedule_id UUID NOT NULL REFERENCES purchase_line_schedules(id), "
        "allocated_qty DOUBLE PRECISION NOT NULL, "
        "created_at TIMESTAMP"
        ")"
      )
    )
    connection.execute(
      text(
        "ALTER TABLE receipt_schedule_allocations DROP CONSTRAINT IF EXISTS uq_receipt_schedule_alloc_receipt_line"
      )
    )
    connection.execute(text("DROP INDEX IF EXISTS uq_receipt_schedule_alloc_receipt_line"))
    for statement in (
      "ALTER TABLE purchase_line_schedules ADD COLUMN IF NOT EXISTS revision_line_id UUID REFERENCES purchase_order_revision_lines(id)",
      "ALTER TABLE purchase_line_schedules ADD COLUMN IF NOT EXISTS source_plan_entry_id UUID",
      "ALTER TABLE purchase_line_schedules ADD COLUMN IF NOT EXISTS cancelled_qty DOUBLE PRECISION NOT NULL DEFAULT 0",
      "ALTER TABLE purchase_line_schedules ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 1",
      "ALTER TABLE purchase_line_schedules ADD COLUMN IF NOT EXISTS change_history JSONB NOT NULL DEFAULT '[]'::jsonb",
      "ALTER TABLE reel_issues ADD COLUMN IF NOT EXISTS issue_section VARCHAR(40) NOT NULL DEFAULT 'WINDER_SECTION'",
      "ALTER TABLE reel_issues ADD COLUMN IF NOT EXISTS sales_order_id UUID",
      "ALTER TABLE reel_issues ADD COLUMN IF NOT EXISTS customer_id UUID",
      "ALTER TABLE reel_issues ALTER COLUMN winder_machine_id DROP NOT NULL",
    ):
      connection.execute(text(statement))
    connection.execute(
      text(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_receipt_schedule_alloc_pair "
        "ON receipt_schedule_allocations (receipt_line_id, schedule_id)"
      )
    )
    connection.execute(
      text("CREATE INDEX IF NOT EXISTS ix_purchase_line_schedules_line ON purchase_line_schedules (purchase_order_line_id)")
    )
    connection.execute(
      text("ALTER TABLE IF EXISTS purchase_line_schedules ADD COLUMN IF NOT EXISTS current_expected_date DATE")
    )
    connection.execute(
      text(
        "DO $$ BEGIN "
        "IF EXISTS ("
        "SELECT 1 FROM information_schema.columns "
        "WHERE table_name = 'purchase_line_schedules' AND column_name = 'current_date'"
        ") THEN "
        "UPDATE purchase_line_schedules "
        "SET current_expected_date = COALESCE(current_expected_date, \"current_date\", promised_date) "
        "WHERE current_expected_date IS NULL; "
        "END IF; "
        "END $$;"
      )
    )
    connection.execute(
      text(
        "UPDATE purchase_line_schedules "
        "SET current_expected_date = COALESCE(current_expected_date, promised_date) "
        "WHERE current_expected_date IS NULL"
      )
    )
    connection.execute(text('ALTER TABLE IF EXISTS purchase_line_schedules DROP COLUMN IF EXISTS "current_date"'))
    connection.execute(
      text("ALTER TABLE IF EXISTS inventory_quality_concessions ADD COLUMN IF NOT EXISTS released_entity_id UUID")
    )
    connection.execute(
      text("ALTER TABLE IF EXISTS inventory_quality_concessions ADD COLUMN IF NOT EXISTS residual_entity_id UUID")
    )
    connection.execute(
      text("ALTER TABLE IF EXISTS inventory_quality_concessions ADD COLUMN IF NOT EXISTS operation_id VARCHAR(120)")
    )
    connection.execute(
      text("CREATE INDEX IF NOT EXISTS ix_inventory_quality_concessions_operation ON inventory_quality_concessions (operation_id)")
    )
    connection.execute(
      text("ALTER TABLE IF EXISTS inventory_quality_concessions ADD COLUMN IF NOT EXISTS permitted_customer_id UUID")
    )
    connection.execute(
      text("ALTER TABLE IF EXISTS inventory_quality_concessions ADD COLUMN IF NOT EXISTS permitted_sales_order_id UUID")
    )
    connection.execute(
      text("ALTER TABLE IF EXISTS inventory_quality_concessions ADD COLUMN IF NOT EXISTS expires_at TIMESTAMP")
    )
    connection.execute(
      text("CREATE INDEX IF NOT EXISTS ix_inventory_quality_concessions_released_entity ON inventory_quality_concessions (released_entity_id)")
    )
    from .models import STOCK_STATUS_CHECK
    for table_name, constraint_name in (
      ("stock_batch", "ck_stock_batch_stock_status"),
      ("stock_transaction", "ck_stock_transaction_stock_status"),
      ("paper_reels", "ck_paper_reels_stock_status"),
    ):
      connection.execute(text(f"ALTER TABLE IF EXISTS {table_name} DROP CONSTRAINT IF EXISTS {constraint_name}"))
      connection.execute(
        text(
          f"ALTER TABLE IF EXISTS {table_name} ADD CONSTRAINT {constraint_name} CHECK ({STOCK_STATUS_CHECK})"
        )
      )
    connection.execute(
      text(
        "CREATE TABLE IF NOT EXISTS inventory_quality_holds ("
        "id UUID PRIMARY KEY, "
        "plant_id VARCHAR(50) NOT NULL, "
        "entity_type VARCHAR(40) NOT NULL, "
        "entity_id UUID NOT NULL, "
        "source_inspection_id UUID, "
        "quantity DOUBLE PRECISION NOT NULL DEFAULT 0, "
        "reason TEXT NOT NULL, "
        "status VARCHAR(20) NOT NULL DEFAULT 'HOLD', "
        "hold_kind VARCHAR(40) NOT NULL DEFAULT 'INSPECTION', "
        "created_by VARCHAR(200), "
        "released_by VARCHAR(200), "
        "created_at TIMESTAMP, "
        "released_at TIMESTAMP"
        ")"
      )
    )
    connection.execute(
      text("CREATE INDEX IF NOT EXISTS ix_inventory_quality_holds_entity ON inventory_quality_holds (entity_type, entity_id, status)")
    )


ensure_runtime_schema()


# Stock counts, locations, books lock and the RM inward calendar (client 2026-10-28). New tables come
# from create_all; these add the columns on existing tables and backfill old rows once (columns are
# added without a default first, filled, then given their default and NOT NULL), so a restart is a no-op.
STOCK_COUNT_SCHEMA_STATEMENTS = (
  # Locations: plain name, one receiving default per plant, who changed it last.
  "ALTER TABLE inventory_locations ADD COLUMN IF NOT EXISTS name VARCHAR(120)",
  "ALTER TABLE inventory_locations ADD COLUMN IF NOT EXISTS is_receiving_default BOOLEAN NOT NULL DEFAULT FALSE",
  "ALTER TABLE inventory_locations ADD COLUMN IF NOT EXISTS updated_by VARCHAR(200)",
  "ALTER TABLE inventory_locations ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP",
  "CREATE UNIQUE INDEX IF NOT EXISTS uq_inventory_locations_receiving_default "
  "ON inventory_locations (plant_id) WHERE is_receiving_default",
  # Counts: kind / month / scope and the who-when-note of every step.
  "ALTER TABLE inventory_certifications ADD COLUMN IF NOT EXISTS kind VARCHAR(20)",
  "ALTER TABLE inventory_certifications ADD COLUMN IF NOT EXISTS month DATE",
  "ALTER TABLE inventory_certifications ADD COLUMN IF NOT EXISTS scope_location_ids JSONB NOT NULL DEFAULT '[]'::jsonb",
  "ALTER TABLE inventory_certifications ADD COLUMN IF NOT EXISTS scope_item_ids JSONB NOT NULL DEFAULT '[]'::jsonb",
  *(
    f"ALTER TABLE inventory_certifications ADD COLUMN IF NOT EXISTS {column} {kind}"
    for column, kind in (
      ("submitted_by", "VARCHAR(200)"), ("submitted_at", "TIMESTAMP"), ("submit_note", "VARCHAR(500)"),
      ("approved_by", "VARCHAR(200)"), ("approved_at", "TIMESTAMP"), ("approve_note", "VARCHAR(500)"),
      ("sent_back_by", "VARCHAR(200)"), ("sent_back_at", "TIMESTAMP"), ("sent_back_note", "VARCHAR(500)"),
      ("cancelled_by", "VARCHAR(200)"), ("cancelled_at", "TIMESTAMP"), ("cancel_note", "VARCHAR(500)"),
      ("updated_at", "TIMESTAMP"),
    )
  ),
  # Old CERTIFIED (or carried-forward) certificates that cover exactly one calendar month become that
  # month's MONTH_END count (one per plant and month, the newest); every other one is a SPOT count. An
  # old DRAFT or SUBMITTED sheet stays SPOT: as a MONTH_END count it could never be approved or cancelled
  # (it has no racks), so the month could never be counted or closed.
  "WITH whole_month AS ("
  " SELECT id, period_start, row_number() OVER ("
  "  PARTITION BY plant_id, period_start"
  "  ORDER BY created_at DESC NULLS LAST, id"
  " ) AS rn"
  " FROM inventory_certifications"
  " WHERE kind IS NULL AND status IN ('CERTIFIED','CARRIED_FORWARD')"
  "  AND period_start = date_trunc('month', period_start)::date"
  "  AND period_end = (date_trunc('month', period_start) + interval '1 month - 1 day')::date"
  ") "
  "UPDATE inventory_certifications c SET kind = 'MONTH_END', month = w.period_start "
  "FROM whole_month w WHERE c.id = w.id AND w.rn = 1 AND NOT EXISTS ("
  " SELECT 1 FROM inventory_certifications x WHERE x.plant_id = c.plant_id AND x.month = w.period_start"
  " AND x.kind = 'MONTH_END' AND x.status <> 'CANCELLED')",
  "UPDATE inventory_certifications SET kind = 'SPOT' WHERE kind IS NULL",
  # Repair for databases where the first version of this backfill made an uncertified old sheet the
  # month's MONTH_END count. Rack counts always have rack rows, so only old sheets match.
  "UPDATE inventory_certifications c SET kind = 'SPOT', month = NULL "
  "WHERE c.kind = 'MONTH_END' AND c.status NOT IN ('CERTIFIED','CARRIED_FORWARD','APPROVED','CANCELLED') "
  "AND NOT EXISTS (SELECT 1 FROM stock_count_locations l WHERE l.count_id = c.id)",
  "UPDATE inventory_certifications SET approved_by = certified_by, approved_at = certified_at "
  "WHERE approved_by IS NULL AND certified_by IS NOT NULL",
  "ALTER TABLE inventory_certifications ALTER COLUMN kind SET DEFAULT 'SPOT'",
  "ALTER TABLE inventory_certifications ALTER COLUMN kind SET NOT NULL",
  # Many SPOT counts may share dates; only one live MONTH_END per plant and month.
  "ALTER TABLE inventory_certifications DROP CONSTRAINT IF EXISTS uq_inventory_certifications_period",
  "DROP INDEX IF EXISTS uq_inventory_certifications_period",
  "CREATE UNIQUE INDEX IF NOT EXISTS uq_inventory_certifications_month_end "
  "ON inventory_certifications (plant_id, month) WHERE kind = 'MONTH_END' AND status <> 'CANCELLED'",
  "CREATE INDEX IF NOT EXISTS ix_inventory_certifications_plant_kind_status ON inventory_certifications (plant_id, kind, status)",
  "ALTER TABLE inventory_certifications DROP CONSTRAINT IF EXISTS ck_inventory_certifications_kind",
  "ALTER TABLE inventory_certifications ADD CONSTRAINT ck_inventory_certifications_kind CHECK (kind IN ('SPOT','MONTH_END'))",
  "ALTER TABLE inventory_certifications DROP CONSTRAINT IF EXISTS ck_inventory_certifications_month_end_month",
  "ALTER TABLE inventory_certifications ADD CONSTRAINT ck_inventory_certifications_month_end_month "
  "CHECK (kind <> 'MONTH_END' OR month IS NOT NULL)",
  # Corrections: the count that posted a voucher, and the Owner's reject note.
  "ALTER TABLE stock_adjustment_vouchers ADD COLUMN IF NOT EXISTS count_id UUID REFERENCES inventory_certifications(id)",
  "ALTER TABLE stock_adjustment_vouchers ADD COLUMN IF NOT EXISTS cancelled_by VARCHAR(200)",
  "ALTER TABLE stock_adjustment_vouchers ADD COLUMN IF NOT EXISTS cancelled_at TIMESTAMP",
  "ALTER TABLE stock_adjustment_vouchers ADD COLUMN IF NOT EXISTS cancel_note VARCHAR(500)",
  "CREATE INDEX IF NOT EXISTS ix_stock_adjustment_vouchers_count_id ON stock_adjustment_vouchers (count_id)",
  "UPDATE stock_adjustment_vouchers v SET count_id = v.source_id "
  "WHERE v.count_id IS NULL AND v.source_type = 'CERTIFICATION_VARIANCE' "
  "AND EXISTS (SELECT 1 FROM inventory_certifications c WHERE c.id = v.source_id)",
  # Purchase orders: source, Owner's schedule approval, sending and the vendor's confirmation.
  "ALTER TABLE purchase_orders ADD COLUMN IF NOT EXISTS source VARCHAR(20)",
  "UPDATE purchase_orders SET source = CASE "
  "WHEN NULLIF(metadata_json->>'source_plan_id', '') IS NOT NULL THEN 'PLAN' "
  "WHEN NULLIF(metadata_json->>'requisition_id', '') IS NOT NULL THEN 'REQUISITION' "
  "WHEN NULLIF(metadata_json->>'workbook_source', '') IS NOT NULL THEN 'WORKBOOK' "
  "ELSE 'MANUAL' END WHERE source IS NULL",
  "ALTER TABLE purchase_orders ALTER COLUMN source SET DEFAULT 'MANUAL'",
  "ALTER TABLE purchase_orders ALTER COLUMN source SET NOT NULL",
  *(
    f"ALTER TABLE purchase_orders ADD COLUMN IF NOT EXISTS {column} {kind}"
    for column, kind in (
      ("scheduled_by", "VARCHAR(200)"), ("scheduled_at", "TIMESTAMP"), ("approved_schedule_hash", "VARCHAR(64)"),
      ("approval_source", "VARCHAR(20)"), ("sent_at", "TIMESTAMP"), ("sent_by", "VARCHAR(200)"),
      ("sent_channel", "VARCHAR(20)"), ("vendor_confirmed_at", "TIMESTAMP"), ("vendor_confirmed_by", "VARCHAR(200)"),
    )
  ),
  "UPDATE purchase_orders SET approval_source = 'OWNER' WHERE approval_source IS NULL AND approved_by IS NOT NULL",
  "ALTER TABLE purchase_orders DROP CONSTRAINT IF EXISTS ck_purchase_orders_source",
  "ALTER TABLE purchase_orders ADD CONSTRAINT ck_purchase_orders_source "
  "CHECK (source IN ('MANUAL','SCHEDULE','REQUISITION','PLAN','WORKBOOK'))",
  "ALTER TABLE purchase_orders DROP CONSTRAINT IF EXISTS ck_purchase_orders_sent_channel",
  "ALTER TABLE purchase_orders ADD CONSTRAINT ck_purchase_orders_sent_channel "
  "CHECK (sent_channel IS NULL OR sent_channel IN ('WHATSAPP','EMAIL','PDF','PRINT'))",
  "ALTER TABLE purchase_orders DROP CONSTRAINT IF EXISTS ck_purchase_orders_approval_source",
  "ALTER TABLE purchase_orders ADD CONSTRAINT ck_purchase_orders_approval_source "
  "CHECK (approval_source IS NULL OR approval_source IN ('OWNER','SCHEDULE'))",
  "CREATE INDEX IF NOT EXISTS ix_purchase_orders_plant_source_status ON purchase_orders (plant_id, source, status)",
  # RM arrivals: approval status, source, who proposed / approved and the PO they became.
  "ALTER TABLE procurement_plan_entries ADD COLUMN IF NOT EXISTS approval_status VARCHAR(20)",
  "ALTER TABLE procurement_plan_entries ADD COLUMN IF NOT EXISTS source VARCHAR(20)",
  *(
    f"ALTER TABLE procurement_plan_entries ADD COLUMN IF NOT EXISTS {column} {kind}"
    for column, kind in (
      ("proposed_by", "VARCHAR(200)"), ("proposed_at", "TIMESTAMP"), ("approved_by", "VARCHAR(200)"),
      ("approved_at", "TIMESTAMP"), ("cancelled_by", "VARCHAR(200)"), ("cancelled_at", "TIMESTAMP"),
      ("updated_by", "VARCHAR(200)"), ("updated_at", "TIMESTAMP"),
      ("po_id", "UUID REFERENCES purchase_orders(id)"),
      ("po_line_id", "UUID REFERENCES purchase_order_lines(id)"),
      ("schedule_row_id", "UUID REFERENCES purchase_line_schedules(id)"),
    )
  ),
  # Entries already converted by the retired month plan are ON_PO with their PO links; the rest are
  # proposals the Owner has not approved under the new rule.
  "UPDATE procurement_plan_entries e SET approval_status = 'ON_PO', schedule_row_id = s.id, "
  "po_line_id = s.purchase_order_line_id, po_id = l.purchase_order_id "
  "FROM (SELECT DISTINCT ON (source_plan_entry_id) id, source_plan_entry_id, purchase_order_line_id "
  "      FROM purchase_line_schedules WHERE source_plan_entry_id IS NOT NULL "
  "      ORDER BY source_plan_entry_id, created_at NULLS LAST, id) s "
  "JOIN purchase_order_lines l ON l.id = s.purchase_order_line_id "
  "WHERE e.id = s.source_plan_entry_id AND e.approval_status IS NULL",
  "UPDATE procurement_plan_entries SET approval_status = CASE WHEN COALESCE(converted_qty_kg, 0) > 0 "
  "THEN 'ON_PO' ELSE 'PROPOSED' END WHERE approval_status IS NULL",
  "UPDATE procurement_plan_entries SET source = 'MANUAL' WHERE source IS NULL",
  "UPDATE procurement_plan_entries e SET proposed_by = p.created_by, proposed_at = e.created_at "
  "FROM procurement_plans p WHERE p.id = e.plan_id AND e.proposed_by IS NULL",
  "ALTER TABLE procurement_plan_entries ALTER COLUMN approval_status SET DEFAULT 'PROPOSED'",
  "ALTER TABLE procurement_plan_entries ALTER COLUMN approval_status SET NOT NULL",
  "ALTER TABLE procurement_plan_entries ALTER COLUMN source SET DEFAULT 'MANUAL'",
  "ALTER TABLE procurement_plan_entries ALTER COLUMN source SET NOT NULL",
  "ALTER TABLE procurement_plan_entries DROP CONSTRAINT IF EXISTS ck_procurement_plan_entry_approval_status",
  "ALTER TABLE procurement_plan_entries ADD CONSTRAINT ck_procurement_plan_entry_approval_status "
  "CHECK (approval_status IN ('PROPOSED','APPROVED','ON_PO','CANCELLED'))",
  "ALTER TABLE procurement_plan_entries DROP CONSTRAINT IF EXISTS ck_procurement_plan_entry_source",
  "ALTER TABLE procurement_plan_entries ADD CONSTRAINT ck_procurement_plan_entry_source CHECK (source IN ('MANUAL','SUGGESTED'))",
  "CREATE INDEX IF NOT EXISTS ix_procurement_plan_entries_po_id ON procurement_plan_entries (po_id)",
  "CREATE INDEX IF NOT EXISTS ix_procurement_plan_entries_item_date ON procurement_plan_entries (item_id, entry_date)",
)


def ensure_stock_count_and_schedule_schema() -> None:
  """Runs STOCK_COUNT_SCHEMA_STATEMENTS in one transaction: a failure stops the start instead of
  leaving half a schema."""
  with engine.begin() as connection:
    for statement in STOCK_COUNT_SCHEMA_STATEMENTS:
      connection.execute(text(statement))


ensure_stock_count_and_schedule_schema()


# Reason codes from Masters › Reason codes (owner decision 4, 1 Nov 2026): records keep the code, the
# label at the time and the note next to the old free-text column. Nullable columns, so old rows stay.
REASON_CODE_SCHEMA_STATEMENTS = tuple(
  f"ALTER TABLE IF EXISTS {table} ADD COLUMN IF NOT EXISTS {column}"
  for table, columns in (
    ("purchase_order_revisions", ("change_reason_code VARCHAR(80)", "change_reason_label VARCHAR(200)", "change_reason_note TEXT",
                                  "rejection_reason_code VARCHAR(80)", "rejection_reason_label VARCHAR(200)", "rejection_reason_note TEXT")),
    ("purchase_debit_notes", ("reason_code VARCHAR(80)", "reason_label VARCHAR(200)", "reason_note TEXT", "void_reason TEXT",
                              "void_reason_code VARCHAR(80)", "void_reason_label VARCHAR(200)", "void_reason_note TEXT")),
    ("procurement_plan_entries", ("cancel_reason_code VARCHAR(80)", "cancel_reason_label VARCHAR(200)", "cancel_reason_note TEXT")),
    ("inventory_quality_concessions", ("reason_code VARCHAR(80)", "reason_label VARCHAR(200)", "reason_note TEXT")),
    ("customer_rejections", ("reason_label VARCHAR(200)",)),
    ("stock_adjustment_vouchers", ("reason_label VARCHAR(200)", "cancel_reason_code VARCHAR(80)", "cancel_reason_label VARCHAR(200)")),
    ("inventory_certifications", ("sent_back_reason_code VARCHAR(80)", "sent_back_reason_label VARCHAR(200)")),
    ("inventory_quality_inspections", ("reason_code VARCHAR(80)", "reason_label VARCHAR(200)", "reason_note TEXT")),
    ("label_print_jobs", ("reprint_reason_code VARCHAR(80)", "reprint_reason_label VARCHAR(200)", "reprint_reason_note TEXT")),
    ("reel_serial_settings", ("reason_code VARCHAR(80)", "reason_label VARCHAR(200)", "reason_note TEXT",
                              # Glue tank number settings share the table (owner, 3 Nov 2026); NULL = reel.
                              "kind VARCHAR(20)")),
    ("stock_alert_policies", ("change_reason_code VARCHAR(80)", "change_reason_label VARCHAR(200)", "change_reason_note TEXT")),
    ("rm_cost_versions", ("change_reason_code VARCHAR(80)", "change_reason_label VARCHAR(200)", "change_reason_note TEXT")),
    ("purchase_requisitions", ("reason_code VARCHAR(80)", "reason_label VARCHAR(200)", "reason_note TEXT")),
    ("inventory_quality_standard_events", ("reason_code VARCHAR(80)", "reason_label VARCHAR(200)", "reason_note TEXT")),
  )
  for column in columns
)


def ensure_reason_code_schema() -> None:
  with engine.begin() as connection:
    for statement in REASON_CODE_SCHEMA_STATEMENTS:
      connection.execute(text(statement))


ensure_reason_code_schema()


# Inward QC by bill (6 Nov 2026, alembic 013_incoming_bill_qc): QC's scale weight on each reel / lot (a
# record only, stock stays on the bill weight), the billed qty of bulk lots, and a source on purchase cases
# so a weighed-short case can sit beside the GRN's own quantity case on one invoice line.
from .schema_incoming_bill import DROP_OLD_DISCREPANCY_KEY_SQL  # noqa: E402

INCOMING_BILL_QC_SCHEMA_STATEMENTS = (
  "ALTER TABLE paper_reels ADD COLUMN IF NOT EXISTS actual_qty NUMERIC(14,3)",
  "ALTER TABLE paper_reels ADD COLUMN IF NOT EXISTS weighed_at TIMESTAMP",
  "ALTER TABLE paper_reels ADD COLUMN IF NOT EXISTS weighed_by VARCHAR(200)",
  "ALTER TABLE paper_reels ADD COLUMN IF NOT EXISTS weigh_note TEXT",
  "ALTER TABLE stock_batch ADD COLUMN IF NOT EXISTS billed_qty NUMERIC(14,3)",
  "ALTER TABLE stock_batch ADD COLUMN IF NOT EXISTS actual_qty NUMERIC(14,3)",
  "ALTER TABLE stock_batch ADD COLUMN IF NOT EXISTS weighed_at TIMESTAMP",
  "ALTER TABLE stock_batch ADD COLUMN IF NOT EXISTS weighed_by VARCHAR(200)",
  "ALTER TABLE stock_batch ADD COLUMN IF NOT EXISTS weigh_note TEXT",
  "UPDATE stock_batch SET billed_qty = received_qty WHERE billed_qty IS NULL",
  "ALTER TABLE purchase_discrepancies ADD COLUMN IF NOT EXISTS case_source VARCHAR(20) NOT NULL DEFAULT 'GRN'",
  # The new (allocation, type, source) key first, then drop the old (allocation, type) key whatever it is
  # called (constraint or bare unique index). Rows already unique on the pair stay unique on the triple,
  # so no row changes; safe to run on every start.
  "CREATE UNIQUE INDEX IF NOT EXISTS uq_purchase_discrepancy_allocation_type_source "
  "ON purchase_discrepancies (allocation_id, discrepancy_type, case_source)",
  "ALTER TABLE purchase_discrepancies DROP CONSTRAINT IF EXISTS uq_purchase_discrepancy_allocation_type",
  DROP_OLD_DISCREPANCY_KEY_SQL,
)


def ensure_incoming_bill_qc_schema() -> None:
  from .schema_incoming_bill import migrate_incoming_bill_qc_data

  with engine.begin() as connection:
    for statement in INCOMING_BILL_QC_SCHEMA_STATEMENTS:
      connection.execute(text(statement))
    migrate_incoming_bill_qc_data(connection)


ensure_incoming_bill_qc_schema()


def ensure_gate_goods_out_schema() -> None:
  """Goods out linked by Store (8 Nov 2026, alembic 016_gate_goods_out_link); see src/schema_gate.py."""
  from .schema_gate import GATE_GOODS_OUT_SCHEMA_STATEMENTS

  with engine.begin() as connection:
    for statement in GATE_GOODS_OUT_SCHEMA_STATEMENTS:
      connection.execute(text(statement))


ensure_gate_goods_out_schema()


# 30 Nov Stream C: host approval before Let in, invites, escort, safety tick (alembic 021_gate_host_approval).
def ensure_gate_host_approval_schema() -> None:
  from .schema_gate import GATE_HOST_APPROVAL_SCHEMA_STATEMENTS

  with engine.begin() as connection:
    for statement in GATE_HOST_APPROVAL_SCHEMA_STATEMENTS:
      connection.execute(text(statement))


ensure_gate_host_approval_schema()


def ensure_open_po_schema() -> None:
  """Open POs and dated POs (R2, 29 Nov 2026, alembic 018_open_purchase_orders); see src/schema_open_po.py."""
  from .schema_open_po import OPEN_PO_SCHEMA_STATEMENTS

  with engine.begin() as connection:
    for statement in OPEN_PO_SCHEMA_STATEMENTS:
      connection.execute(text(statement))


ensure_open_po_schema()


def ensure_vault_vehicle_links_schema() -> None:
  """Doc Vault link types VEHICLE / MAINTENANCE (transport R3, alembic 019_vault_vehicle_links); see src/schema_vault_links.py."""
  from .schema_vault_links import VAULT_LINK_SCHEMA_STATEMENTS

  with engine.begin() as connection:
    for statement in VAULT_LINK_SCHEMA_STATEMENTS:
      connection.execute(text(statement))


ensure_vault_vehicle_links_schema()


def backfill_fail_accept_concession_eligibility() -> dict[str, int]:
    """Classify pre-existing FAIL+ACCEPT inspections that never got a concession.

    Historical rows could be FAIL with disposition=ACCEPT and unrestricted stock
    because the inspection write path used to honor that shortcut. The concession
    model forbids rewriting those to PASS. This backfill is idempotent: it only
    touches rows whose eligibility_status is still null, marks them
    NEEDS_CONCESSION_REVIEW, and blocks linked UNRESTRICTED stock.
    """
    counts = {
        "inspections_marked": 0,
        "batches_blocked": 0,
        "reels_blocked": 0,
        "rejections_blocked": 0,
    }
    statements = [
        (
            "inspections_marked",
            """
            UPDATE inventory_quality_inspections
            SET eligibility_status = 'NEEDS_CONCESSION_REVIEW'
            WHERE status = 'FAIL'
              AND UPPER(COALESCE(disposition, '')) = 'ACCEPT'
              AND eligibility_status IS NULL
              AND concession_approved_at IS NULL
            """,
        ),
        (
            "batches_blocked",
            """
            UPDATE stock_batch AS batch
            SET stock_status = 'BLOCKED'
            FROM inventory_quality_inspections AS inspection
            WHERE inspection.entity_type = 'BATCH'
              AND inspection.entity_id = batch.id
              AND inspection.status = 'FAIL'
              AND UPPER(COALESCE(inspection.disposition, '')) = 'ACCEPT'
              AND inspection.eligibility_status = 'NEEDS_CONCESSION_REVIEW'
              AND inspection.concession_approved_at IS NULL
              AND batch.stock_status = 'UNRESTRICTED'
            """,
        ),
        (
            "reels_blocked",
            """
            UPDATE paper_reels AS reel
            SET stock_status = 'BLOCKED'
            FROM inventory_quality_inspections AS inspection
            WHERE inspection.entity_type = 'REEL'
              AND inspection.entity_id = reel.id
              AND inspection.status = 'FAIL'
              AND UPPER(COALESCE(inspection.disposition, '')) = 'ACCEPT'
              AND inspection.eligibility_status = 'NEEDS_CONCESSION_REVIEW'
              AND inspection.concession_approved_at IS NULL
              AND reel.stock_status = 'UNRESTRICTED'
            """,
        ),
        (
            "rejections_blocked",
            """
            UPDATE customer_rejections AS rejection
            SET status = 'BLOCKED'
            FROM inventory_quality_inspections AS inspection
            WHERE inspection.entity_type = 'CUSTOMER_REJECTION'
              AND inspection.entity_id = rejection.id
              AND inspection.status = 'FAIL'
              AND UPPER(COALESCE(inspection.disposition, '')) = 'ACCEPT'
              AND inspection.eligibility_status = 'NEEDS_CONCESSION_REVIEW'
              AND inspection.concession_approved_at IS NULL
              AND rejection.status = 'UNRESTRICTED'
            """,
        ),
    ]
    for key, statement in statements:
        try:
            with engine.begin() as connection:
                result = connection.execute(text(statement))
                counts[key] = int(result.rowcount or 0)
        except Exception as exc:  # pragma: no cover - defensive migration guard
            print(f"[schema-compat] skipped concession backfill {key}: {exc}")
    print(
        "[schema-compat] concession eligibility backfill: "
        f"inspections={counts['inspections_marked']} "
        f"batches={counts['batches_blocked']} "
        f"reels={counts['reels_blocked']} "
        f"rejections={counts['rejections_blocked']}"
    )
    return counts


backfill_fail_accept_concession_eligibility()


def seed_default_locations() -> None:
  """Seed practical store locations so inward screens never start with blank selects.

  Only missing rows are added: a location the store edited or switched off stays as the store left it
  (locations are managed on Stores → Locations, client 2026-10-28)."""
  default_locations = (
    {
      "id": "00000000-0000-0000-0000-00000000aa01",
      "plant_id": "00000000-0000-0000-0000-0000000000a1",
      "code": "RM-A-01",
      "warehouse": "RAW MATERIAL STORE",
      "zone": "PAPER",
      "bin": "A1",
      "purpose": "STORAGE",
    },
    {
      "id": "00000000-0000-0000-0000-00000000aa02",
      "plant_id": "00000000-0000-0000-0000-0000000000a1",
      "code": "WIP-A-01",
      "warehouse": "PRODUCTION FLOOR",
      "zone": "WINDER",
      "bin": "WIP",
      "purpose": "WIP",
    },
    {
      "id": "00000000-0000-0000-0000-00000000aa03",
      "plant_id": "00000000-0000-0000-0000-0000000000a1",
      "code": "FG-A-01",
      "warehouse": "FINISHED GOODS",
      "zone": "DISPATCH",
      "bin": "FG",
      "purpose": "DISPATCH",
    },
    {
      "id": "00000000-0000-0000-0000-00000000bb01",
      "plant_id": "00000000-0000-0000-0000-0000000000b2",
      "code": "RM-B-01",
      "warehouse": "RAW MATERIAL STORE",
      "zone": "PAPER",
      "bin": "B1",
      "purpose": "STORAGE",
    },
    {
      "id": "00000000-0000-0000-0000-00000000bb02",
      "plant_id": "00000000-0000-0000-0000-0000000000b2",
      "code": "WIP-B-01",
      "warehouse": "PRODUCTION FLOOR",
      "zone": "WINDER",
      "bin": "WIP",
      "purpose": "WIP",
    },
    {
      "id": "00000000-0000-0000-0000-00000000bb03",
      "plant_id": "00000000-0000-0000-0000-0000000000b2",
      "code": "FG-B-01",
      "warehouse": "FINISHED GOODS",
      "zone": "DISPATCH",
      "bin": "FG",
      "purpose": "DISPATCH",
    },
  )
  upsert_sql = text(
    """
    INSERT INTO inventory_locations (
      id, plant_id, code, warehouse, zone, bin, purpose, active, created_at
    )
    VALUES (
      :id, :plant_id, :code, :warehouse, :zone, :bin, :purpose, 'true', NOW()
    )
    ON CONFLICT (plant_id, code) DO NOTHING
    """
  )
  with engine.begin() as connection:
    for location in default_locations:
      connection.execute(upsert_sql, location)


seed_default_locations()


def seed_receiving_default_locations() -> None:
  """Every plant gets an "RM store" receiving default (spec 2.7) and every location a plain name.

  Idempotent: names are only filled where empty; RM-STORE is created (or flagged) only for a plant
  that has no receiving default yet.
  """
  with engine.begin() as connection:
    connection.execute(text(
      "UPDATE inventory_locations SET name = CASE "
      "WHEN bin IS NOT NULL AND UPPER(bin) NOT IN ('WIP', 'FG') "
      "THEN upper(left(warehouse, 1)) || lower(substr(warehouse, 2)) || ' · ' || bin "
      "ELSE upper(left(warehouse, 1)) || lower(substr(warehouse, 2)) END "
      "WHERE name IS NULL OR btrim(name) = ''"
    ))
    connection.execute(text(
      "INSERT INTO inventory_locations "
      "(id, plant_id, code, warehouse, zone, bin, purpose, active, name, is_receiving_default, updated_by, updated_at, created_at) "
      "SELECT gen_random_uuid(), plants.plant_id, 'RM-STORE', 'RAW MATERIAL STORE', NULL, NULL, 'STORAGE', 'true', "
      "'RM store', TRUE, 'system', NOW(), NOW() "
      "FROM (SELECT DISTINCT plant_id FROM inventory_locations) AS plants "
      "WHERE NOT EXISTS (SELECT 1 FROM inventory_locations l WHERE l.plant_id = plants.plant_id AND l.is_receiving_default) "
      "ON CONFLICT (plant_id, code) DO UPDATE SET is_receiving_default = TRUE, active = 'true', "
      "name = COALESCE(NULLIF(btrim(inventory_locations.name), ''), 'RM store'), updated_by = 'system', updated_at = NOW()"
    ))


seed_receiving_default_locations()


def seed_default_quality_templates() -> None:
  """Seed editable QC parameter templates from the current client QC forms."""
  upsert_sql = text(
    """
    INSERT INTO inventory_quality_templates (
      id, plant_id, material_type, parameter_key, label, input_type, options,
      required, sort_order, active, unit, created_at
    )
    VALUES (
      :id, 'GLOBAL', :material_type, :parameter_key, :label, :input_type,
      CAST(:options AS JSON), :required, :sort_order, CAST(:active AS boolean_enum), :unit, NOW()
    )
    ON CONFLICT (plant_id, material_type, parameter_key) DO UPDATE SET
      label = EXCLUDED.label,
      input_type = EXCLUDED.input_type,
      options = EXCLUDED.options,
      required = EXCLUDED.required,
      sort_order = EXCLUDED.sort_order,
      unit = COALESCE(inventory_quality_templates.unit, EXCLUDED.unit),
      active = EXCLUDED.active
    WHERE inventory_quality_templates.updated_by IS NULL
    """
  )
  with engine.begin() as connection:
    for preset in QC_TEMPLATE_PRESETS:
      connection.execute(
        upsert_sql,
        {
          "id": str(uuid.uuid4()),
          "material_type": preset["material_type"],
          "parameter_key": preset["parameter_key"],
          "label": preset["label"],
          "input_type": preset["input_type"],
          "options": json.dumps(preset.get("options") or []),
          "required": bool(preset.get("required")),
          "sort_order": preset.get("sort_order") or 0,
          "unit": preset.get("unit") or None,
          "active": "false" if preset.get("active") is False else "true",
        },
      )


seed_default_quality_templates()


def apply_quality_standards() -> None:
  """Derive every material's incoming QC profile from QC parameters + Masters bands (2026-10-18).

  Bands QC had approved per item are carried over first, so no live check is loosened."""
  from .database import SessionLocal
  from .quality_standards import MATERIAL_TYPES, adopt_existing_profile_bands, convert_rule_text_checks, materialize_type, note_checks_as_text, rekey_item_tolerances, seed_client_paper_rules

  db = SessionLocal()
  try:
    rekey_item_tolerances(db)
    adopt_existing_profile_bands(db)
    convert_rule_text_checks(db)
    note_checks_as_text(db)
    seed_client_paper_rules(db)
    for material in MATERIAL_TYPES:
      materialize_type(db, material, actor="standards", reason="Material standards applied")
    db.commit()
  except Exception:
    db.rollback()
    raise
  finally:
    db.close()


apply_quality_standards()


def release_commercially_blocked_stock() -> int:
  """Inward lots blocked only by the old commercial gate follow their own QC verdict (2026-10-27).

  Idempotent: re-derives every receipt line that still has a BLOCKED reel or batch. Lots that QC
  rejected or failed stay BLOCKED; uninspected lots go to QC_HOLD; passed lots become issuable."""
  from .database import SessionLocal
  from .services.receipt_quality import release_blocked_receipt_lines

  db = SessionLocal()
  try:
    count = release_blocked_receipt_lines(db)
    db.commit()
    print(f"[schema-compat] commercial gate retired: {count} inward line(s) re-derived from QC")
    return count
  except Exception as exc:  # pragma: no cover - defensive migration guard
    db.rollback()
    print(f"[schema-compat] skipped commercial gate release: {exc}")
    return 0
  finally:
    db.close()


release_commercially_blocked_stock()

app = FastAPI(
  title="Hari Om Paper Inventory Service",
  description="Inventory, inward, issue, reservation, and dispatch material control",
  version="1.0.0",
)

app.include_router(items.router)
app.include_router(labels.router)
app.include_router(inward.router)
app.include_router(issue.router)
app.include_router(balance.router)
app.include_router(ledger.router)
app.include_router(fg_inward.router)
app.include_router(dispatch.router)
app.include_router(reservations.router)
app.include_router(locations.router)
app.include_router(purchase.router)
# 30 Nov Stream A: GRN print with reels (+ grn_print_log, alembic 020_grn_print_log) and vendor material facts
# (last rate / last received per vendor and material, purchase history for the vendor materials seed).
from .routers import grn_print, vendor_material_facts  # noqa: E402
app.include_router(grn_print.router)
app.include_router(vendor_material_facts.router)
from .routers import purchase_open; app.include_router(purchase_open.router)  # noqa: E402,E702 open POs (R2, 29 Nov 2026)
app.include_router(requisitions.router)
from .routers import manual_receipts  # registers routes on the shared procurement router
app.include_router(procurement.router)
app.include_router(quality.router)
app.include_router(quality_standards.router)
app.include_router(reels.router)
app.include_router(reel_issues.router)
from .routers import issue_history; app.include_router(issue_history.router)  # noqa: E402,E702 issue history (2026-10-30)
app.include_router(stock_moves.router)
app.include_router(health.router)
app.include_router(valuation.router)
app.include_router(stock_control.router)
app.include_router(stock_count.router)
from .routers import opening_stock; app.include_router(opening_stock.router)  # noqa: E402,E702 go-live opening stock page
from .routers import reel_serial; app.include_router(reel_serial.router)  # noqa: E402,E702 AIT reel serial setting (2026-11-01)
app.include_router(reel_serial.tank_router)  # glue tank number setting (2026-11-03)
app.include_router(books.router)
app.include_router(tool_assets.router)
from .routers import documents; app.include_router(documents.router)  # noqa: E402,E702 Doc Vault (2026-11-06)
# 30 Nov Stream E: stock summary
from .routers import stock_summary as stock_summary_routes  # noqa: E402
app.include_router(stock_summary_routes.router)
# 30 Nov Reports R4: the Suppliers & paper feed (read-only, per plant).
from .routers import supplier_report as supplier_report_routes  # noqa: E402
app.include_router(supplier_report_routes.router)
# 30 Nov Stock balances: the register page (rows, racks, movements, item drawer) in one call.
from .routers import stock_register as stock_register_routes  # noqa: E402
app.include_router(stock_register_routes.router)


@app.get("/")
def root():
  return {"service": "inventory-service", "status": "healthy"}


@app.get("/health")
def health():
  return {"service": "inventory-service", "status": "healthy"}

from .routers import production_effects
app.include_router(production_effects.router)
from .routers import adhesive_barrels  # noqa: E402
app.include_router(adhesive_barrels.router)
from .routers import packing_settings as _packing_settings  # noqa: E402
app.include_router(_packing_settings.router)
app.include_router(number_series.router)

# Inward QC by bill and the bill weight check (2026-11-06): bills, weigh-in rows, re-weigh, weight
# differences, plant weight limits; and the 48 h Owner reminder sweep.
from .routers import incoming_bills  # noqa: E402
app.include_router(incoming_bills.quality_router)
app.include_router(incoming_bills.procurement_router)


@app.on_event("startup")
def start_weight_reminder_sweep():
  from .weight_variance_worker import start
  start()


@app.on_event("shutdown")
def stop_weight_reminder_sweep():
  from .weight_variance_worker import stop
  stop()


# Gate (2026-11-06, alembic 015_gate): gates, watchman desk, bills in, visitors (public check-in through
# the BFF), goods out with the Tally bill no.; and the gate sweep (24 h reminders, digests, photo purge).
from .routers import gate as gate_routes  # noqa: E402
app.include_router(gate_routes.router)
app.include_router(gate_routes.public_router)
# 30 Nov Stream C: host side of visitors (approve / wait / decline, My visitors, invites, phone approval, scan).
from .routers import gate_host as gate_host_routes  # noqa: E402
app.include_router(gate_host_routes.router)


@app.on_event("startup")
def start_gate_sweep():
  from .gate_worker import start
  start()


@app.on_event("shutdown")
def stop_gate_sweep():
  from .gate_worker import stop
  stop()
