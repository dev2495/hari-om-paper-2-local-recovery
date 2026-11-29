"""Open POs (R2, 29 Nov 2026): open purchase orders, their lines and events; dated POs link to them.

On live the service creates the three tables itself at startup (Base.metadata.create_all in src/main.py) and runs
the column statements from src/schema_open_po.py; this file does the same for alembic-managed databases.
Idempotent (IF NOT EXISTS). Additive only: existing POs keep NULL open PO links.
"""
from alembic import op

revision = "018_open_purchase_orders"
down_revision = "017_issue_backdate"
branch_labels = None
depends_on = None

COLUMN_STATEMENTS = (
    "ALTER TABLE IF EXISTS purchase_open_order_events ADD COLUMN IF NOT EXISTS actor_name VARCHAR(200)",
    "ALTER TABLE IF EXISTS purchase_orders ADD COLUMN IF NOT EXISTS open_order_id UUID",
    "CREATE INDEX IF NOT EXISTS ix_purchase_orders_open_order_id ON purchase_orders (open_order_id)",
    "ALTER TABLE IF EXISTS purchase_order_lines ADD COLUMN IF NOT EXISTS open_order_line_id UUID",
    "CREATE INDEX IF NOT EXISTS ix_purchase_order_lines_open_order_line_id ON purchase_order_lines (open_order_line_id)",
    "ALTER TABLE IF EXISTS plant_settings ADD COLUMN IF NOT EXISTS open_po_prefix VARCHAR(30)",
    "ALTER TABLE IF EXISTS plant_settings ADD COLUMN IF NOT EXISTS po_terms JSON",
    "ALTER TABLE IF EXISTS plant_settings ADD COLUMN IF NOT EXISTS po_letterhead JSON",
    "ALTER TABLE IF EXISTS plant_settings ADD COLUMN IF NOT EXISTS purchase_settings_version INTEGER NOT NULL DEFAULT 0",
)


def upgrade():
    op.execute("""
CREATE TABLE IF NOT EXISTS purchase_open_orders (
	id UUID NOT NULL, 
	plant_id VARCHAR(50) NOT NULL, 
	open_po_no VARCHAR(80) NOT NULL, 
	request_id UUID, 
	request_fingerprint VARCHAR(64), 
	supplier_id UUID NOT NULL, 
	supplier_name_snapshot VARCHAR(200) NOT NULL, 
	vendor_snapshot JSON NOT NULL, 
	po_date DATE NOT NULL, 
	contact_person VARCHAR(200), 
	total_qty_kg NUMERIC(18, 3) NOT NULL, 
	valid_till DATE, 
	terms JSON NOT NULL, 
	special_instruction TEXT, 
	notes TEXT, 
	status VARCHAR(20) NOT NULL, 
	approval_state VARCHAR(20), 
	submitted_by VARCHAR(200), 
	submitted_at TIMESTAMP WITHOUT TIME ZONE, 
	approved_by VARCHAR(200), 
	approved_at TIMESTAMP WITHOUT TIME ZONE, 
	approval_role VARCHAR(40), 
	rejected_by VARCHAR(200), 
	rejected_at TIMESTAMP WITHOUT TIME ZONE, 
	rejection_reason TEXT, 
	closed_by VARCHAR(200), 
	closed_at TIMESTAMP WITHOUT TIME ZONE, 
	close_reason_code VARCHAR(80), 
	close_reason_label VARCHAR(200), 
	close_reason_note TEXT, 
	revision_no INTEGER NOT NULL, 
	version INTEGER NOT NULL, 
	next_call_off_no INTEGER NOT NULL, 
	metadata_json JSON, 
	created_by VARCHAR(200) NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	updated_at TIMESTAMP WITHOUT TIME ZONE, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_purchase_open_orders_plant_no UNIQUE (plant_id, open_po_no), 
	CONSTRAINT uq_purchase_open_orders_plant_request UNIQUE (plant_id, request_id), 
	CONSTRAINT ck_purchase_open_orders_status CHECK (status IN ('DRAFT','ACTIVE','CLOSED','CANCELLED')), 
	CONSTRAINT ck_purchase_open_orders_approval CHECK (approval_state IS NULL OR approval_state IN ('PENDING','APPROVED','REJECTED')), 
	CONSTRAINT ck_purchase_open_orders_total_positive CHECK (total_qty_kg > 0), 
	CONSTRAINT ck_purchase_open_orders_next_positive CHECK (next_call_off_no > 0)
)
""")
    op.execute("""
CREATE INDEX IF NOT EXISTS ix_purchase_open_orders_plant_status ON purchase_open_orders (plant_id, status)
""")
    op.execute("""
CREATE INDEX IF NOT EXISTS ix_purchase_open_orders_supplier_id ON purchase_open_orders (supplier_id)
""")
    op.execute("""
CREATE INDEX IF NOT EXISTS ix_purchase_open_orders_plant_id ON purchase_open_orders (plant_id)
""")
    op.execute("""
CREATE TABLE IF NOT EXISTS purchase_open_order_lines (
	id UUID NOT NULL, 
	open_order_id UUID NOT NULL, 
	plant_id VARCHAR(50) NOT NULL, 
	line_no INTEGER NOT NULL, 
	item_id UUID NOT NULL, 
	item_code_snapshot VARCHAR(50), 
	item_name_snapshot VARCHAR(200), 
	uom VARCHAR(12) NOT NULL, 
	rate NUMERIC(18, 4), 
	qty_kg NUMERIC(18, 3), 
	width_mm NUMERIC(12, 2), 
	diameter_in NUMERIC(8, 2), 
	cobb VARCHAR(40), 
	spec_json JSON NOT NULL, 
	notes TEXT, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_purchase_open_order_line_item UNIQUE (open_order_id, item_id), 
	CONSTRAINT ck_purchase_open_order_line_rate CHECK (rate IS NULL OR rate >= 0), 
	CONSTRAINT ck_purchase_open_order_line_qty CHECK (qty_kg IS NULL OR qty_kg > 0), 
	FOREIGN KEY(open_order_id) REFERENCES purchase_open_orders (id), 
	FOREIGN KEY(item_id) REFERENCES item_master (id)
)
""")
    op.execute("""
CREATE INDEX IF NOT EXISTS ix_purchase_open_order_lines_plant_id ON purchase_open_order_lines (plant_id)
""")
    op.execute("""
CREATE INDEX IF NOT EXISTS ix_purchase_open_order_lines_open_order_id ON purchase_open_order_lines (open_order_id)
""")
    op.execute("""
CREATE INDEX IF NOT EXISTS ix_purchase_open_order_lines_item_id ON purchase_open_order_lines (item_id)
""")
    op.execute("""
CREATE TABLE IF NOT EXISTS purchase_open_order_events (
	id UUID NOT NULL, 
	open_order_id UUID NOT NULL, 
	plant_id VARCHAR(50) NOT NULL, 
	event_type VARCHAR(30) NOT NULL, 
	revision_no INTEGER NOT NULL, 
	actor VARCHAR(200) NOT NULL, 
	actor_role VARCHAR(40), 
	reason_code VARCHAR(80), 
	reason_label VARCHAR(200), 
	reason_note TEXT, 
	before_json JSON, 
	after_json JSON, 
	purchase_order_id UUID, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(open_order_id) REFERENCES purchase_open_orders (id)
)
""")
    op.execute("""
CREATE INDEX IF NOT EXISTS ix_purchase_open_order_events_purchase_order_id ON purchase_open_order_events (purchase_order_id)
""")
    op.execute("""
CREATE INDEX IF NOT EXISTS ix_purchase_open_order_events_open_order_id ON purchase_open_order_events (open_order_id)
""")
    op.execute("""
CREATE INDEX IF NOT EXISTS ix_purchase_open_order_events_plant_id ON purchase_open_order_events (plant_id)
""")
    for statement in COLUMN_STATEMENTS:
        op.execute(statement)


def downgrade():
    # Additive release: the tables and columns stay (older code ignores them).
    pass
