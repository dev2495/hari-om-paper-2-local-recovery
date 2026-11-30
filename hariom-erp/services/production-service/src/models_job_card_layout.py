"""Job card layout versions per plant (30 Nov 2026, plan section 9).

``job_card_layout_versions``: one row per saved version of a plant's printed job card layout. The live layout is
the plant's highest version. Rows are never changed or deleted; "Reset to standard" saves a new version. A plant
with no row prints the client preset ("Client design (Nov 2026)") as v1, and the first save writes that v1 row
before the new version, so the versions list always starts at v1.

``create_all`` makes the table at startup; alembic ``013_job_card_layout`` mirrors it (parity only).
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Column, DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID

from .database import Base


class JobCardLayoutVersion(Base):
    __tablename__ = "job_card_layout_versions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(String(50), nullable=False, index=True)
    version = Column(Integer, nullable=False)
    preset_key = Column(String(40), nullable=True)
    config = Column(JSONB, nullable=False)
    note = Column(Text, nullable=True)
    created_by = Column(String(120), nullable=True)
    created_by_name = Column(String(200), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (UniqueConstraint("plant_id", "version", name="uq_job_card_layout_plant_version"),)
