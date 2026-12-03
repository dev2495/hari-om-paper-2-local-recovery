import enum
import uuid
from datetime import datetime
from sqlalchemy import Boolean, Column, String, Float, Integer, Date, DateTime, ForeignKey, Enum as SQLEnum, Index, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import relationship
from .database import Base


class SalesOrderStatus(str, enum.Enum):
    DRAFT = "draft"
    SUBMITTED = "submitted"
    APPROVED = "approved"
    RELEASED = "released"
    PARTIALLY_RELEASED = "partially_released"
    PARTIALLY_DISPATCHED = "partially_dispatched"
    CLOSED = "closed"


class SalesOrderOrigin(str, enum.Enum):
    CUSTOMER_PO = "CUSTOMER_PO"
    INTERNAL = "INTERNAL"
    REVIEW = "REVIEW"


class SalesOrder(Base):
    __tablename__ = "sales_orders"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    order_no = Column(String(50), unique=True, nullable=False)
    plant_id = Column(String(50), nullable=False, index=True, default="PLANT-1")
    customer_id = Column(UUID(as_uuid=True), nullable=False)
    origin = Column(String(20), nullable=False, default=SalesOrderOrigin.CUSTOMER_PO.value)
    origin_review_required = Column(Boolean, nullable=False, default=False)
    po_number = Column(String(100), nullable=True)
    po_date = Column(Date, nullable=True)
    internal_order_date = Column(Date, nullable=True)
    notes = Column(Text, nullable=True)

    status = Column(SQLEnum(SalesOrderStatus), nullable=False, default=SalesOrderStatus.DRAFT)

    created_by = Column(String(200), nullable=False)
    approved_by = Column(String(200), nullable=True)
    # Set when the person who entered the order approved it themselves, which only an Owner or Admin
    # may do (user decision 2026-10-30): the role that allowed it ("Owner" or "Admin"), for the history.
    self_approved_role = Column(String(20), nullable=True)
    released_by = Column(String(200), nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)
    approved_at = Column(DateTime, nullable=True)
    released_at = Column(DateTime, nullable=True)
    schedule_revision = Column(Integer, nullable=False, default=0)
    # Commercial validity. Defaults to PO/order date + 45 days; editable on create/edit.
    expiry_date = Column(Date, nullable=True, index=True)
    # Customer hold: the customer stopped lifting material, so the open balance is held and the PO closed.
    hold_reason = Column(Text, nullable=True)
    # Reason code from Masters › Reason codes ("Order cancel / short close"), like cancel / short close.
    hold_reason_code = Column(String(40), nullable=True)
    held_at = Column(DateTime, nullable=True)
    held_by = Column(String(200), nullable=True)
    hold_prev_status = Column(String(40), nullable=True)
    # Cancel / short close (order_closure.py): kind CANCELLED | SHORT_CLOSED, reason code from
    # Masters › Reason codes, who and when. A cancelled order is stored CLOSED and reported "cancelled".
    closure_kind = Column(String(20), nullable=True, index=True)
    closure_reason_code = Column(String(40), nullable=True)
    closure_reason = Column(String(200), nullable=True)
    closure_note = Column(Text, nullable=True)
    closure_by = Column(String(200), nullable=True)
    closure_at = Column(DateTime, nullable=True)
    # Every customer hold / resume with its reason (code, label, note, by, at), oldest first (1 Nov 2026).
    hold_history = Column(JSONB, nullable=True)

    lines = relationship("SalesOrderLine", back_populates="sales_order", cascade="all, delete-orphan")
    # Customer PO history (SalesOrderPoChange), oldest first; selectin keeps the list endpoint to one query.
    po_changes = relationship(
        "SalesOrderPoChange",
        cascade="all, delete-orphan",
        order_by="SalesOrderPoChange.changed_at",
        lazy="selectin",
    )


class SalesOrderLine(Base):
    __tablename__ = "sales_order_lines"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    sales_order_id = Column(UUID(as_uuid=True), ForeignKey("sales_orders.id"), nullable=False)

    line_no = Column(Float, nullable=False, default=1)
    approved_spec_id = Column(UUID(as_uuid=True), nullable=False)
    product_code = Column(String(120), nullable=True)
    size_label = Column(String(160), nullable=True)
    parchment_required = Column(Boolean, nullable=False, default=False)
    parchment_color_id = Column(UUID(as_uuid=True), nullable=True)
    parchment_color = Column(String(100), nullable=True)
    rate_per_pc = Column(Float, nullable=True)
    qty = Column(Float, nullable=False)
    # Delivery date is optional everywhere (client 2026-10-28): NULL means "No date".
    due_date = Column(Date, nullable=True)
    fulfilled_qty = Column(Float, nullable=False, default=0.0)
    hold_qty = Column(Float, nullable=False, default=0.0)
    # Pieces dropped from this line by a short close (qty already excludes them).
    short_closed_qty = Column(Float, nullable=False, default=0.0)

    sales_order = relationship("SalesOrder", back_populates="lines")
    dispatch_logs = relationship("SalesOrderDispatchLog", back_populates="line", cascade="all, delete-orphan")
    release_lots = relationship("SalesOrderReleaseLot", back_populates="line", cascade="all, delete-orphan")
    color_splits = relationship(
        "SalesOrderLineColor",
        back_populates="line",
        cascade="all, delete-orphan",
        order_by="SalesOrderLineColor.created_at",
    )
    delivery_schedules = relationship("SalesOrderDeliverySchedule", back_populates="line", cascade="all, delete-orphan")


class SalesOrderLineColor(Base):
    """Parchment color breakup of one line (e.g. 10,000 pcs = 2,000 blue + 3,000 red + 5,000 unassigned).

    Placement is flexible: the sum may stay below the line qty. Release is strict: every
    release lot of a parchment line carries exactly one color, and a color can never be
    released beyond its allocation (unassigned qty tops a color up at release time).
    """

    __tablename__ = "sales_order_line_colors"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    sales_order_line_id = Column(UUID(as_uuid=True), ForeignKey("sales_order_lines.id"), nullable=False, index=True)
    color_id = Column(UUID(as_uuid=True), nullable=True)
    color = Column(String(100), nullable=False)
    qty = Column(Float, nullable=False)
    # Commercial rate of this colour (₹/pc); NULL means the line's rate applies.
    rate_per_pc = Column(Float, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    line = relationship("SalesOrderLine", back_populates="color_splits")


class SalesOrderPoChange(Base):
    """Every change of an order's customer PO number (client 2026-10-28).

    Before release the number is freely editable; after release it may change ONCE in the
    order's lifetime (``after_release``), then it is locked. ``kind`` CONFIRMED marks an internal
    order that became a confirmed customer order when its customer PO number was added.
    """

    __tablename__ = "sales_order_po_changes"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    sales_order_id = Column(UUID(as_uuid=True), ForeignKey("sales_orders.id"), nullable=False, index=True)
    kind = Column(String(20), nullable=False, default="EDITED")
    old_po_number = Column(String(100), nullable=True)
    new_po_number = Column(String(100), nullable=True)
    old_po_date = Column(Date, nullable=True)
    new_po_date = Column(Date, nullable=True)
    after_release = Column(Boolean, nullable=False, default=False)
    note = Column(Text, nullable=True)
    changed_by = Column(String(200), nullable=False)
    changed_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class SalesOrderReleaseLot(Base):
    __tablename__ = "sales_order_release_lots"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    sales_order_id = Column(UUID(as_uuid=True), ForeignKey("sales_orders.id"), nullable=False, index=True)
    sales_order_line_id = Column(UUID(as_uuid=True), ForeignKey("sales_order_lines.id"), nullable=False, index=True)
    product_code = Column(String(120), nullable=True)
    released_qty = Column(Float, nullable=False)
    winder_machine_id = Column(UUID(as_uuid=True), nullable=False)
    job_card_id = Column(UUID(as_uuid=True), nullable=True)
    # Exact commercial lineage for split/carry-forward replay validation.
    source_release_lot_id = Column(UUID(as_uuid=True), nullable=True)
    # One job card = one color: the color this lot was released in (parchment lines only).
    parchment_color = Column(String(100), nullable=True)
    parchment_color_id = Column(UUID(as_uuid=True), nullable=True)
    # Optional remark entered when releasing to production; printed in the Job Card REMARK box.
    release_remark = Column(String(240), nullable=True)
    # Qty handed back to the line when the job card was force-closed early (re-releasable).
    returned_qty = Column(Float, nullable=False, default=0.0)
    # Why (force close): master reason checked in production — "Label — note", code, label at the time, note.
    returned_reason = Column(Text, nullable=True)
    returned_reason_code = Column(String(40), nullable=True)
    returned_reason_label = Column(String(200), nullable=True)
    returned_reason_note = Column(Text, nullable=True)
    status = Column(String(30), nullable=False, default="released")
    released_by = Column(String(200), nullable=True)
    released_by_identity = Column(String(200), nullable=True)
    released_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    created_at = Column(DateTime, default=datetime.utcnow)

    line = relationship("SalesOrderLine", back_populates="release_lots")


class SalesOrderNumberCounter(Base):
    """Atomic per-day allocator for the ``SO-YYYYMMDD-NNNN`` order reference.

    The previous count-based allocator (``COUNT(*) + 1``) let two concurrent
    creates read the same count and mint duplicate references (audit finding S03).
    A single counter row per date key is bumped atomically with
    ``INSERT ... ON CONFLICT DO UPDATE ... RETURNING`` so each caller receives a
    distinct sequence value.
    """

    __tablename__ = "sales_order_number_counters"

    date_key = Column(String(64), primary_key=True)
    last_seq = Column(Integer, nullable=False, default=0)


class SalesOrderDispatchLog(Base):
    __tablename__ = "sales_order_dispatch_logs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    line_id = Column(UUID(as_uuid=True), ForeignKey("sales_order_lines.id"), nullable=False)
    dispatch_line_ref = Column(String(100), nullable=False, unique=True)
    qty = Column(Float, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    line = relationship("SalesOrderLine", back_populates="dispatch_logs")


class SalesOrderDeliverySchedule(Base):
    """Customer delivery / call-off row. Distinct from release lots and GRN."""

    __tablename__ = "sales_order_delivery_schedules"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    sales_order_id = Column(UUID(as_uuid=True), ForeignKey("sales_orders.id"), nullable=False, index=True)
    sales_order_line_id = Column(UUID(as_uuid=True), ForeignKey("sales_order_lines.id"), nullable=False, index=True)
    plant_id = Column(String(50), nullable=False, index=True)
    delivery_date = Column(Date, nullable=False, index=True)
    quantity = Column(Float, nullable=False)
    status = Column(String(30), nullable=False, default="committed")
    revision = Column(Integer, nullable=False, default=1)
    created_by = Column(String(200), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    line = relationship("SalesOrderLine", back_populates="delivery_schedules")
    allocations = relationship(
        "SalesOrderScheduleAllocation",
        back_populates="delivery_schedule",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        Index("ix_delivery_schedules_line_date", "sales_order_line_id", "delivery_date"),
        Index("ix_delivery_schedules_plant_status", "plant_id", "status"),
    )


class SalesOrderScheduleAllocation(Base):
    """Optional link from a customer call-off to a release lot. Bounded by both parents."""

    __tablename__ = "sales_order_schedule_allocations"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    delivery_schedule_id = Column(
        UUID(as_uuid=True), ForeignKey("sales_order_delivery_schedules.id"), nullable=False, index=True
    )
    release_lot_id = Column(UUID(as_uuid=True), ForeignKey("sales_order_release_lots.id"), nullable=False, index=True)
    quantity = Column(Float, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    delivery_schedule = relationship("SalesOrderDeliverySchedule", back_populates="allocations")

    __table_args__ = (
        UniqueConstraint("delivery_schedule_id", "release_lot_id", name="uq_schedule_release_alloc"),
    )


class SalesOrderReleaseLotReturn(Base):
    """Pcs a job card gave back to its order line when a stage closed short (owner decision 2026-11-01).

    One row per return, keyed by the production return key, so a retry never returns twice and a
    reopen can reverse exactly that return (only while the line still has those pcs unreleased)."""

    __tablename__ = "sales_order_release_lot_returns"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    release_lot_id = Column(UUID(as_uuid=True), ForeignKey("sales_order_release_lots.id"), nullable=False, index=True)
    sales_order_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    sales_order_line_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    job_card_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    return_key = Column(String(160), nullable=False)
    stage = Column(String(20), nullable=True)
    qty = Column(Float, nullable=False)
    reason = Column(Text, nullable=True)  # "Label — note" (legacy text)
    reason_code = Column(String(40), nullable=True)  # STAGE_SHORT_CLOSE / SURPLUS_RETAIN code checked in production
    reason_label = Column(String(200), nullable=True)
    reason_note = Column(Text, nullable=True)
    status = Column(String(20), nullable=False, default="ACTIVE")
    dropped = Column(Boolean, nullable=False, default=False)
    created_by = Column(String(200), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    reversed_by = Column(String(200), nullable=True)
    reversed_at = Column(DateTime, nullable=True)
    reverse_reason = Column(Text, nullable=True)
    reverse_reason_code = Column(String(40), nullable=True)
    reverse_reason_label = Column(String(200), nullable=True)

    __table_args__ = (UniqueConstraint("release_lot_id", "return_key", name="uq_release_lot_return_key"),)
