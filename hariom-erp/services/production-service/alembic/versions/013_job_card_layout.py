"""Job card layout versions per plant (30 Nov 2026, Stream B, plan section 9).

Parity only: on live, production-service makes ``job_card_layout_versions`` at startup
(``JobCardLayoutVersion.__table__.create(checkfirst=True)`` in ``src/main.py``). Nothing existing changes; a plant
with no row prints the client preset as v1.

Revision ID: 013_job_card_layout
Revises: 012_transport_challan_freight
Create Date: 2026-11-30
"""
from alembic import op

revision = "013_job_card_layout"
down_revision = "012_transport_challan_freight"
branch_labels = None
depends_on = None

STATEMENTS = (
    """
CREATE TABLE IF NOT EXISTS job_card_layout_versions (
    id UUID NOT NULL,
    plant_id VARCHAR(50) NOT NULL,
    version INTEGER NOT NULL,
    preset_key VARCHAR(40),
    config JSONB NOT NULL,
    note TEXT,
    created_by VARCHAR(120),
    created_by_name VARCHAR(200),
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_job_card_layout_plant_version UNIQUE (plant_id, version)
)""",
    "CREATE INDEX IF NOT EXISTS ix_job_card_layout_versions_plant_id ON job_card_layout_versions (plant_id)",
)


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS job_card_layout_versions")
