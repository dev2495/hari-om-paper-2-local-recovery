"""GRN print log (30 Nov 2026, Stream A): who printed which GRN, when and how.

Parity only: on live ``Base.metadata.create_all`` makes the table at startup (``src/models_grn_print.py`` is
imported by ``src/models.py``). A new table; no existing row changes. Idempotent.
"""
from alembic import op

revision = "020_grn_print_log"
down_revision = "019_vault_vehicle_links"
branch_labels = None
depends_on = None

UPGRADE = """
CREATE TABLE IF NOT EXISTS grn_print_log (
    id UUID PRIMARY KEY,
    plant_id VARCHAR(50) NOT NULL,
    receipt_id UUID NOT NULL,
    grn_no VARCHAR(80),
    mode VARCHAR(20) NOT NULL DEFAULT 'GRN',
    print_ref UUID NOT NULL,
    grn_count INTEGER NOT NULL DEFAULT 1,
    label_job_id UUID,
    printed_by VARCHAR(200) NOT NULL,
    printed_by_name VARCHAR(200),
    printed_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    CONSTRAINT ck_grn_print_log_mode CHECK (mode IN ('GRN','GRN_LABELS'))
);
CREATE INDEX IF NOT EXISTS ix_grn_print_log_plant_id ON grn_print_log (plant_id);
CREATE INDEX IF NOT EXISTS ix_grn_print_log_receipt_id ON grn_print_log (receipt_id);
CREATE INDEX IF NOT EXISTS ix_grn_print_log_print_ref ON grn_print_log (print_ref);
CREATE INDEX IF NOT EXISTS ix_grn_print_log_receipt_at ON grn_print_log (receipt_id, printed_at);
"""


def upgrade():
    op.execute(UPGRADE)


def downgrade():
    op.execute("DROP TABLE IF EXISTS grn_print_log")
