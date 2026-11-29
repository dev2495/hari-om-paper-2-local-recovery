"""Open purchase orders (R2, 29 Nov 2026).

An open PO is the Owner's agreement with a vendor: materials, rates (optional), quantities (optional) and a
total in kg, valid till a date. It is not a purchase order kind. Each dated delivery booked against it is a
normal ``purchase_orders`` row with ``open_order_id`` set (and ``purchase_order_lines.open_order_line_id``), so
gate bill, incoming QC, GRN, partial receipt, rate cases, debit notes, short close and cancel work unchanged.

Called off, received and balance are never stored: they are summed from the linked dated PO lines
(cancelled POs left out), so a short close of a dated PO returns its unreceived kg to the balance by itself.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import JSON, CheckConstraint, Column, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from .database import Base

OPEN_ORDER_STATUSES = ("DRAFT", "ACTIVE", "CLOSED", "CANCELLED")
OPEN_ORDER_APPROVAL_STATES = ("PENDING", "APPROVED", "REJECTED")


class PurchaseOpenOrder(Base):
    __tablename__ = "purchase_open_orders"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(String(50), nullable=False, index=True)
    open_po_no = Column(String(80), nullable=False)
    request_id = Column(UUID(as_uuid=True), nullable=True)
    request_fingerprint = Column(String(64), nullable=True)
    supplier_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    supplier_name_snapshot = Column(String(200), nullable=False)
    # Vendor master facts at the time (address, GSTIN, contact …), printed on the open PO and copied to dated POs.
    vendor_snapshot = Column(JSON, nullable=False, default=dict)
    po_date = Column(Date, nullable=False)
    contact_person = Column(String(200), nullable=True)
    total_qty_kg = Column(Numeric(18, 3), nullable=False)
    valid_till = Column(Date, nullable=True)
    terms = Column(JSON, nullable=False, default=list)
    special_instruction = Column(Text, nullable=True)
    notes = Column(Text, nullable=True)
    status = Column(String(20), nullable=False, default="DRAFT")
    approval_state = Column(String(20), nullable=True)
    submitted_by = Column(String(200), nullable=True)
    submitted_at = Column(DateTime, nullable=True)
    approved_by = Column(String(200), nullable=True)
    approved_at = Column(DateTime, nullable=True)
    approval_role = Column(String(40), nullable=True)
    rejected_by = Column(String(200), nullable=True)
    rejected_at = Column(DateTime, nullable=True)
    rejection_reason = Column(Text, nullable=True)
    closed_by = Column(String(200), nullable=True)
    closed_at = Column(DateTime, nullable=True)
    close_reason_code = Column(String(80), nullable=True)
    close_reason_label = Column(String(200), nullable=True)
    close_reason_note = Column(Text, nullable=True)
    revision_no = Column(Integer, nullable=False, default=1)
    version = Column(Integer, nullable=False, default=1)
    # Serial of the next dated PO: <open_po_no>/<NN>.
    next_call_off_no = Column(Integer, nullable=False, default=1)
    metadata_json = Column(JSON, nullable=True)
    created_by = Column(String(200), nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=True)

    lines = relationship("PurchaseOpenOrderLine", back_populates="order", cascade="all, delete-orphan",
                         order_by="PurchaseOpenOrderLine.line_no")
    events = relationship("PurchaseOpenOrderEvent", back_populates="order", cascade="all, delete-orphan",
                          order_by="PurchaseOpenOrderEvent.created_at")

    __table_args__ = (
        UniqueConstraint("plant_id", "open_po_no", name="uq_purchase_open_orders_plant_no"),
        UniqueConstraint("plant_id", "request_id", name="uq_purchase_open_orders_plant_request"),
        CheckConstraint("status IN ('DRAFT','ACTIVE','CLOSED','CANCELLED')", name="ck_purchase_open_orders_status"),
        CheckConstraint("approval_state IS NULL OR approval_state IN ('PENDING','APPROVED','REJECTED')",
                        name="ck_purchase_open_orders_approval"),
        CheckConstraint("total_qty_kg > 0", name="ck_purchase_open_orders_total_positive"),
        CheckConstraint("next_call_off_no > 0", name="ck_purchase_open_orders_next_positive"),
        Index("ix_purchase_open_orders_plant_status", "plant_id", "status"),
    )


class PurchaseOpenOrderLine(Base):
    __tablename__ = "purchase_open_order_lines"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    open_order_id = Column(UUID(as_uuid=True), ForeignKey("purchase_open_orders.id"), nullable=False, index=True)
    plant_id = Column(String(50), nullable=False, index=True)
    line_no = Column(Integer, nullable=False)
    item_id = Column(UUID(as_uuid=True), ForeignKey("item_master.id"), nullable=False, index=True)
    item_code_snapshot = Column(String(50), nullable=True)
    item_name_snapshot = Column(String(200), nullable=True)
    uom = Column(String(12), nullable=False, default="KG")
    rate = Column(Numeric(18, 4), nullable=True)
    qty_kg = Column(Numeric(18, 3), nullable=True)
    width_mm = Column(Numeric(12, 2), nullable=True)
    diameter_in = Column(Numeric(8, 2), nullable=True)
    cobb = Column(String(40), nullable=True)
    # The paper master's values when the line was made (gsm, bf, plybond, bulk, cobb).
    spec_json = Column(JSON, nullable=False, default=dict)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    order = relationship("PurchaseOpenOrder", back_populates="lines")
    item = relationship("ItemMaster")

    __table_args__ = (
        UniqueConstraint("open_order_id", "item_id", name="uq_purchase_open_order_line_item"),
        CheckConstraint("rate IS NULL OR rate >= 0", name="ck_purchase_open_order_line_rate"),
        CheckConstraint("qty_kg IS NULL OR qty_kg > 0", name="ck_purchase_open_order_line_qty"),
    )


class PurchaseOpenOrderEvent(Base):
    """Every change of an open PO: created, submitted, approved, returned, edited, amended, short closed,
    cancelled, called off (dated PO made), with who, when, the reason and the before / after values."""

    __tablename__ = "purchase_open_order_events"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    open_order_id = Column(UUID(as_uuid=True), ForeignKey("purchase_open_orders.id"), nullable=False, index=True)
    plant_id = Column(String(50), nullable=False, index=True)
    event_type = Column(String(30), nullable=False)
    revision_no = Column(Integer, nullable=False, default=1)
    actor = Column(String(200), nullable=False)
    actor_name = Column(String(200), nullable=True)  # display name at write time (login stays in actor)
    actor_role = Column(String(40), nullable=True)
    reason_code = Column(String(80), nullable=True)
    reason_label = Column(String(200), nullable=True)
    reason_note = Column(Text, nullable=True)
    before_json = Column(JSON, nullable=True)
    after_json = Column(JSON, nullable=True)
    purchase_order_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    order = relationship("PurchaseOpenOrder", back_populates="events")
