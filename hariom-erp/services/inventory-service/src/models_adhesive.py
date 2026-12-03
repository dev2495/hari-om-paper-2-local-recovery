"""Adhesive barrel container profiles and monthly average empty barrel weights per vendor.

A single adhesive vendor can supply multiple barrel / container sizes (e.g. 200 kg HDPE Drum,
50 kg Carboy, 25 kg Bucket). Each month the plant records the average empty container weight
for each vendor + container size, and Incoming QC subtracts that monthly empty weight from
each barrel's gross scale weight to verify actual net kg against billed kg.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from .database import Base


class AdhesiveBarrelType(Base):
    """One barrel / container size supplied by a vendor in a plant."""

    __tablename__ = "adhesive_barrel_types"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(String(50), nullable=False, index=True)
    supplier_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    supplier_name_snapshot = Column(String(200), nullable=False)
    container_code = Column(String(40), nullable=False)
    container_label = Column(String(120), nullable=False)
    nominal_net_kg = Column(Numeric(14, 3), nullable=True)
    default_empty_weight_kg = Column(Numeric(14, 3), nullable=True)
    active = Column(Boolean, nullable=False, default=True, server_default="true")
    created_by = Column(String(200), nullable=True)
    updated_by = Column(String(200), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    monthly_weights = relationship(
        "VendorEmptyBarrelWeight",
        back_populates="barrel_type",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        UniqueConstraint("plant_id", "supplier_id", "container_code", name="uq_adhesive_barrel_type_scope"),
        CheckConstraint("nominal_net_kg IS NULL OR nominal_net_kg > 0", name="ck_adhesive_barrel_nominal_pos"),
        CheckConstraint(
            "default_empty_weight_kg IS NULL OR default_empty_weight_kg > 0",
            name="ck_adhesive_barrel_default_empty_pos",
        ),
        Index("ix_adhesive_barrel_types_plant_supplier", "plant_id", "supplier_id"),
    )


class VendorEmptyBarrelWeight(Base):
    """Monthly average empty barrel / container weight for a vendor's container size."""

    __tablename__ = "vendor_empty_barrel_weights"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(String(50), nullable=False, index=True)
    barrel_type_id = Column(
        UUID(as_uuid=True),
        ForeignKey("adhesive_barrel_types.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    supplier_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    # First day of the calendar month (YYYY-MM-01) in IST.
    month_start = Column(Date, nullable=False, index=True)
    avg_empty_weight_kg = Column(Numeric(14, 3), nullable=False)
    sample_weights_json = Column(JSON, nullable=False, default=list)
    sample_count = Column(Integer, nullable=False, default=1)
    measured_by = Column(String(200), nullable=True)
    measured_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    notes = Column(Text, nullable=True)
    version = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    barrel_type = relationship("AdhesiveBarrelType", back_populates="monthly_weights")

    __table_args__ = (
        UniqueConstraint("plant_id", "barrel_type_id", "month_start", name="uq_vendor_empty_barrel_weight_month"),
        CheckConstraint("avg_empty_weight_kg > 0", name="ck_vendor_empty_barrel_weight_positive"),
        CheckConstraint("sample_count >= 1", name="ck_vendor_empty_barrel_sample_count_positive"),
        Index("ix_vendor_empty_barrel_weights_plant_month", "plant_id", "month_start"),
    )
