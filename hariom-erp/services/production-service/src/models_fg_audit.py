"""Finished-Goods (FG) Box QR Audit & Separate FG Audit Ledger tables (productiondb).

Kept completely separate from the RM Stock Book (inventorydb):
- ``fg_audit_sessions``: monthly or spot FG audit sessions snapshotting every ``PACKED`` FgBox.
- ``fg_audit_scans``: every QR scan made during an audit (verified, duplicate, status mismatch, unknown)
  plus inline reconciliation fields for closing month-end issues right inside Dispatch or Stock Count.
- ``fg_audit_ledger``: dedicated immutable ledger of every FG audit sign-off and reconciled box variance.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID

from .database import Base


class FgAuditSession(Base):
    __tablename__ = "fg_audit_sessions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    audit_no = Column(String(40), nullable=False, unique=True)
    audit_month = Column(String(7), nullable=False, index=True)  # YYYY-MM
    status = Column(String(20), nullable=False, default="OPEN")  # OPEN | COMPLETED | CANCELLED
    expected_boxes = Column(Integer, nullable=False, default=0)
    expected_pcs = Column(Integer, nullable=False, default=0)
    expected_weight_kg = Column(Float, nullable=False, default=0.0)
    verified_boxes = Column(Integer, nullable=False, default=0)
    verified_pcs = Column(Integer, nullable=False, default=0)
    missing_boxes = Column(Integer, nullable=False, default=0)
    missing_pcs = Column(Integer, nullable=False, default=0)
    unexpected_scans = Column(Integer, nullable=False, default=0)
    reconciled_count = Column(Integer, nullable=False, default=0)
    snapshot_json = Column(JSONB, nullable=False, default=list)
    reconciliations_json = Column(JSONB, nullable=False, default=dict)
    notes = Column(Text, nullable=True)
    started_by = Column(String(200), nullable=True)
    started_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    completed_by = Column(String(200), nullable=True)
    completed_at = Column(DateTime, nullable=True)

    __table_args__ = (
        CheckConstraint("status IN ('OPEN','COMPLETED','CANCELLED')", name="ck_fg_audit_session_status"),
    )


class FgAuditScan(Base):
    __tablename__ = "fg_audit_scans"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id = Column(UUID(as_uuid=True), ForeignKey("fg_audit_sessions.id"), nullable=False, index=True)
    plant_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    box_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    box_code = Column(String(80), nullable=False, index=True)
    job_card_no = Column(String(48), nullable=True)
    customer_name = Column(String(200), nullable=True)
    product_code = Column(String(120), nullable=True)
    qty = Column(Integer, nullable=False, default=0)
    weight_kg = Column(Float, nullable=False, default=0.0)
    result = Column(String(30), nullable=False)  # VERIFIED | DUPLICATE | DISPATCHED_ON_FLOOR | VOID_ON_FLOOR | RETAINED_ON_FLOOR | UNKNOWN
    scanned_by = Column(String(200), nullable=True)
    scanned_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    reconciled = Column(Boolean, nullable=False, default=False)
    reconcile_action = Column(String(40), nullable=True)
    reconcile_note = Column(Text, nullable=True)
    reconciled_by = Column(String(200), nullable=True)
    reconciled_at = Column(DateTime, nullable=True)


class FgAuditLedger(Base):
    __tablename__ = "fg_audit_ledger"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    session_id = Column(UUID(as_uuid=True), ForeignKey("fg_audit_sessions.id"), nullable=False, index=True)
    audit_no = Column(String(40), nullable=False, index=True)
    audit_month = Column(String(7), nullable=False, index=True)
    entry_type = Column(String(40), nullable=False, index=True)  # AUDIT_STARTED | MISSING_RECONCILED | EXCEPTION_RECONCILED | AUDIT_SIGNED_OFF
    box_id = Column(UUID(as_uuid=True), nullable=True)
    box_code = Column(String(80), nullable=True, index=True)
    job_card_no = Column(String(48), nullable=True)
    customer_name = Column(String(200), nullable=True)
    product_code = Column(String(120), nullable=True)
    delta_boxes = Column(Integer, nullable=False, default=0)
    delta_pcs = Column(Integer, nullable=False, default=0)
    delta_weight_kg = Column(Float, nullable=False, default=0.0)
    reconcile_action = Column(String(40), nullable=True)
    reason_note = Column(Text, nullable=True)
    actor = Column(String(200), nullable=True)
    occurred_at = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)
