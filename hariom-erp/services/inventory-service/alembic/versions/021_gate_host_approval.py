"""Visitors: the host approves before Let in (30 Nov 2026, plan §10, Stream C).

``gate_visits`` gains the approval (status, how, channel, who, when, wait, decline, plant-head override),
escort, "Visitor with me" / "Meeting over", the safety-rules tick, invites (date and time window, who invited,
status EXPECTED / CANCELLED, source INVITE, arrived_at empty until the pass is scanned) and an event log.
``gate_plant_settings`` gains the reminder / plant-head minutes, the purposes that need no approval and the
safety-rules text. Visits made before this revision are flow 1 and need no approval.

On live the service runs the same statements at startup (``src/schema_gate.py`` from ``src/main.py``).
Idempotent.
"""
from alembic import op

revision = "021_gate_host_approval"
down_revision = "020_grn_print_log"
branch_labels = None
depends_on = None


def upgrade():
    from src.schema_gate import GATE_HOST_APPROVAL_SCHEMA_STATEMENTS

    for statement in GATE_HOST_APPROVAL_SCHEMA_STATEMENTS:
        op.execute(statement)


def downgrade():
    # The columns stay (older code ignores them). The wider CHECK constraints stay too: rows with an
    # invite status would break the narrower ones.
    pass
