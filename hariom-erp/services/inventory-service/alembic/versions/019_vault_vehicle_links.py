"""Doc Vault link types VEHICLE and MAINTENANCE (transport R3, 29 Nov 2026).

Parity only: on live the service runs the same statements at startup (``src/schema_vault_links.py`` from
``src/main.py``). Idempotent; existing links keep their (still allowed) types.
"""
from alembic import op

revision = "019_vault_vehicle_links"
down_revision = "018_open_purchase_orders"
branch_labels = None
depends_on = None

TYPES_BEFORE = ("GRN", "REEL", "BATCH", "GATE_ENTRY", "VISIT", "DISPATCH", "DEBIT_NOTE", "PO", "WEIGHT_VARIANCE")
TYPES_AFTER = TYPES_BEFORE + ("VEHICLE", "MAINTENANCE")


def _check(types):
    return ("ALTER TABLE IF EXISTS document_links ADD CONSTRAINT ck_document_links_entity_type CHECK (entity_type IN ("
            + ",".join(f"'{value}'" for value in types) + "))")


def upgrade():
    op.execute("ALTER TABLE IF EXISTS document_links DROP CONSTRAINT IF EXISTS ck_document_links_entity_type")
    op.execute(_check(TYPES_AFTER))


def downgrade():
    # Links already made to vehicles or maintenance entries would break the older CHECK, so it comes back NOT VALID
    # (new rows are checked, existing ones are kept).
    op.execute("ALTER TABLE IF EXISTS document_links DROP CONSTRAINT IF EXISTS ck_document_links_entity_type")
    op.execute(_check(TYPES_BEFORE) + " NOT VALID")
