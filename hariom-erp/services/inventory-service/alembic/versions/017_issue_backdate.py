"""Back-dated issue (client 29 Nov 2026): one "Issued on" date and shift for a batch of issues.

``reel_issues`` keeps the chosen shift in ``issue_date`` / ``shift`` (as before) and gains the real entry time
(``entered_at``), ``backdated`` and ``backdated_by``. Material (lot) issues carry the same keys in the stock
transaction's ``movement_metadata``. On live the service runs the same statements at startup
(``ensure_runtime_schema`` in ``src/main.py``). Idempotent; existing rows read as not back-dated.
"""
from alembic import op

revision = "017_issue_backdate"
down_revision = "016_gate_goods_out_link"
branch_labels = None
depends_on = None

STATEMENTS = (
    "ALTER TABLE IF EXISTS reel_issues ADD COLUMN IF NOT EXISTS entered_at TIMESTAMP",
    "ALTER TABLE IF EXISTS reel_issues ADD COLUMN IF NOT EXISTS backdated BOOLEAN NOT NULL DEFAULT false",
    "ALTER TABLE IF EXISTS reel_issues ADD COLUMN IF NOT EXISTS backdated_by VARCHAR(200)",
)


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    # The columns stay: older code ignores them, and dropping them would lose who back-dated what.
    pass
