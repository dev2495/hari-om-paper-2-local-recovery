"""GRN print log (30 Nov 2026, plan section 4; alembic ``020_grn_print_log``).

One row per GRN in each print: who printed it, when, and how (GRN with reels, GRN + reel labels). Several GRNs
printed together ("Print selected") share one ``print_ref``. The GRN page shows these rows as its print history.
No reason is asked for a GRN print; reel labels printed with it follow the label reprint rule and keep their own
``label_print_jobs`` row (``label_job_id``).

Imported by ``models.py`` so ``Base.metadata.create_all`` at startup creates the table on live.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, Column, DateTime, Index, Integer, String
from sqlalchemy.dialects.postgresql import UUID

from .database import Base

PRINT_MODES = ("GRN", "GRN_LABELS")


class GrnPrintLog(Base):
    __tablename__ = "grn_print_log"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(String(50), nullable=False, index=True)
    receipt_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    grn_no = Column(String(80), nullable=True)
    mode = Column(String(20), nullable=False, default="GRN")
    print_ref = Column(UUID(as_uuid=True), nullable=False, index=True)
    grn_count = Column(Integer, nullable=False, default=1)
    label_job_id = Column(UUID(as_uuid=True), nullable=True)
    printed_by = Column(String(200), nullable=False)
    printed_by_name = Column(String(200), nullable=True)
    printed_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        CheckConstraint("mode IN ('GRN','GRN_LABELS')", name="ck_grn_print_log_mode"),
        Index("ix_grn_print_log_receipt_at", "receipt_id", "printed_at"),
    )
