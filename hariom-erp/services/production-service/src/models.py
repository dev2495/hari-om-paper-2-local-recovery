import uuid
from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import relationship

from .database import Base


PLANT_A_UUID = uuid.UUID("00000000-0000-0000-0000-0000000000a1")
PLANT_B_UUID = uuid.UUID("00000000-0000-0000-0000-0000000000b2")


class ProductionJob(Base):
    __tablename__ = "production_job"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_card_no = Column(String(50), unique=True, nullable=True)
    date = Column(Date, nullable=False)
    plant_id = Column(UUID(as_uuid=True), nullable=False, index=True, default=PLANT_A_UUID)
    shift = Column(String(20), nullable=False)
    sales_order_id = Column(UUID(as_uuid=True), nullable=True)
    sales_order_line_id = Column(UUID(as_uuid=True), nullable=True)
    spec_id = Column(UUID(as_uuid=True), nullable=False)
    recipe_id = Column(UUID(as_uuid=True), nullable=False)
    planned_tubes_qty = Column(Float, nullable=False, default=0.0)
    parchment_color = Column(String(100), nullable=True)
    operator_name = Column(String(100), nullable=False)
    supervisor_name = Column(String(100), nullable=True)
    mandrel_id = Column(UUID(as_uuid=True), nullable=False)
    total_reel_weight_issued = Column(Float, nullable=False)
    bamboo_produced_qty = Column(Integer, nullable=False, default=0)
    bamboo_scrap_qty = Column(Integer, nullable=False, default=0)
    bamboo_weight_total = Column(Float, nullable=False, default=0.0)
    oven_input_weight = Column(Float, nullable=False, default=0.0)
    oven_output_weight = Column(Float, nullable=False, default=0.0)
    tubes_produced_qty = Column(Integer, nullable=False, default=0)
    tube_scrap_qty = Column(Integer, nullable=False, default=0)
    finished_weight = Column(Float, nullable=False, default=0.0)
    actual_cs = Column(Float, nullable=True)
    notes = Column(Text, nullable=True)
    job_state = Column(String(20), nullable=False, default="draft")
    tube_length_mm = Column(Integer, nullable=False, default=150)
    expected_tubes_per_bamboo = Column(Float, nullable=True)
    expected_tube_weight = Column(Float, nullable=True)
    piece_variance_percent = Column(Float, nullable=True)
    weight_variance_percent = Column(Float, nullable=True)
    variance_severity = Column(String(20), nullable=True)
    fg_posted = Column(Boolean, nullable=False, default=False)
    fg_transaction_ref = Column(String(120), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    validated_at = Column(DateTime, nullable=True)
    validated_by = Column(String(200), nullable=True)
    closed_at = Column(DateTime, nullable=True)
    closed_by = Column(String(200), nullable=True)

    reel_issues = relationship("ReelIssue", back_populates="job", cascade="all, delete-orphan")


class ReelIssue(Base):
    __tablename__ = "reel_issues"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_id = Column(UUID(as_uuid=True), ForeignKey("production_job.id"), nullable=False)
    plant_id = Column(UUID(as_uuid=True), nullable=False, index=True, default=PLANT_A_UUID)
    reel_barcode = Column(String(100), nullable=False)
    weight_used = Column(Float, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    job = relationship("ProductionJob", back_populates="reel_issues")


class SalesOrder(Base):
    __tablename__ = "sales_orders"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(UUID(as_uuid=True), nullable=False, index=True, default=PLANT_A_UUID)
    customer_id = Column(UUID(as_uuid=True), nullable=False)
    spec_id = Column(UUID(as_uuid=True), nullable=False)
    order_qty = Column(Float, nullable=False)
    due_date = Column(Date, nullable=False)
    priority = Column(String(20), nullable=False, default="NORMAL")
    status = Column(String(20), nullable=False, default="OPEN")
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    job_cards = relationship("JobCard", back_populates="sales_order", cascade="all, delete-orphan")

    __table_args__ = (
        CheckConstraint("priority IN ('LOW','NORMAL','HIGH')", name="ck_sales_orders_priority"),
        CheckConstraint("status IN ('OPEN','PLANNED','COMPLETED','CANCELLED')", name="ck_sales_orders_status"),
        CheckConstraint("order_qty > 0", name="ck_sales_orders_qty_positive"),
    )


class JobCard(Base):
    __tablename__ = "job_cards"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(UUID(as_uuid=True), nullable=False, index=True, default=PLANT_A_UUID)
    sales_order_id = Column(UUID(as_uuid=True), ForeignKey("sales_orders.id"), nullable=False, index=True)
    sales_order_line_id = Column(UUID(as_uuid=True), nullable=True)
    release_lot_id = Column(UUID(as_uuid=True), nullable=True)
    spec_id = Column(UUID(as_uuid=True), nullable=False)
    spec_snapshot = Column(JSONB, nullable=False, default=dict)
    routing_snapshot = Column(JSONB, nullable=False, default=dict)
    material_plan_snapshot = Column(JSONB, nullable=False, default=dict)
    released_qty = Column(Float, nullable=False, default=0.0)
    assigned_winder_machine_id = Column(UUID(as_uuid=True), nullable=True)
    product_code = Column(String(120), nullable=True)
    planned_qty = Column(Float, nullable=False)
    status = Column(String(20), nullable=False, default="CREATED")
    current_stage = Column(String(20), nullable=False, default="WINDER")
    requires_slitting = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    # Human job card number YY/MM/NN (series restarts monthly); splits/rework add -A, -B …
    job_card_no = Column(String(24), nullable=True, unique=True)
    parent_job_card_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    split_kind = Column(String(20), nullable=True)  # SPLIT | CARRY_FORWARD | REWORK
    # One job card = one parchment color (None for plain tubes).
    parchment_color = Column(String(100), nullable=True)
    is_emergency = Column(Boolean, nullable=False, default=False)
    close_mode = Column(String(20), nullable=True)  # FORCE | CANCELLED
    close_reason = Column(Text, nullable=True)  # "Label — note" (legacy text)
    close_reason_code = Column(String(40), nullable=True)  # JOB_CARD_CLOSE master code
    close_reason_label = Column(String(200), nullable=True)  # label at the time
    close_reason_note = Column(Text, nullable=True)
    returned_qty = Column(Float, nullable=False, default=0.0)
    closed_at = Column(DateTime, nullable=True)
    closed_by = Column(String(200), nullable=True)
    # Scheduled but no floor entry 36h after the slot → put back in queue and flagged.
    missed_slot_count = Column(Integer, nullable=False, default=0)
    missed_slot_open = Column(Boolean, nullable=False, default=False)
    last_missed_slot = Column(JSONB, nullable=True)

    sales_order = relationship("SalesOrder", back_populates="job_cards")
    stages = relationship("JobCardStage", back_populates="job_card", cascade="all, delete-orphan")
    queue_entries = relationship("StageQueueOrder", back_populates="job_card", cascade="all, delete-orphan")
    stage_segments = relationship("JobCardStageSegment", back_populates="job_card", cascade="all, delete-orphan")

    __table_args__ = (
        CheckConstraint(
            "status IN ('CREATED','PLANNED','IN_PROGRESS','COMPLETED','CANCELLED')",
            name="ck_job_cards_status",
        ),
        CheckConstraint(
            "current_stage IN ('SLITTING','WINDER','OVEN','PROCESS','PACKING','QC','DISPATCH','DONE')",
            name="ck_job_cards_current_stage",
        ),
        CheckConstraint("planned_qty > 0", name="ck_job_cards_qty_positive"),
    )


class JobCardNumberCounter(Base):
    """Atomic monthly allocator for YY/MM/NN job card numbers."""

    __tablename__ = "job_card_number_counters"

    month_key = Column(String(64), primary_key=True)  # YYMM or plant-scoped period key
    last_seq = Column(Integer, nullable=False, default=0)


class JobCardStage(Base):
    __tablename__ = "job_card_stages"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_card_id = Column(UUID(as_uuid=True), ForeignKey("job_cards.id"), nullable=False, index=True)
    stage_type = Column(String(20), nullable=False)
    machine_id = Column(UUID(as_uuid=True), nullable=True)
    planned_start = Column(DateTime, nullable=True)
    planned_end = Column(DateTime, nullable=True)
    actual_start = Column(DateTime, nullable=True)
    actual_end = Column(DateTime, nullable=True)
    input_qty = Column(Float, nullable=True)
    output_qty = Column(Float, nullable=True)
    scrap_qty = Column(Float, nullable=True)
    status = Column(String(20), nullable=False, default="PLANNED")
    reel_issue_ids = Column(JSONB, nullable=False, default=list)
    entry_snapshot = Column(JSONB, nullable=False, default=dict)
    actuals_snapshot = Column(JSONB, nullable=False, default=dict)
    quality_checks = Column(JSONB, nullable=False, default=dict)
    material_allocations = Column(JSONB, nullable=False, default=list)
    location_id = Column(UUID(as_uuid=True), nullable=True)
    plan_date = Column(Date, nullable=True)
    shift_code = Column(String(20), nullable=True)
    required_capacity = Column(Float, nullable=True)
    remarks = Column(Text, nullable=True)
    entered_by = Column(String(200), nullable=True)
    entered_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    job_card = relationship("JobCard", back_populates="stages")

    __table_args__ = (
        UniqueConstraint("job_card_id", "stage_type", name="uq_job_card_stage_type"),
        CheckConstraint(
            "stage_type IN ('SLITTING','WINDER','OVEN','PROCESS','PACKING','QC','DISPATCH')",
            name="ck_job_card_stages_type",
        ),
        CheckConstraint(
            "status IN ('PLANNED','QUEUED','ASSIGNED','RUNNING','COMPLETED')",
            name="ck_job_card_stages_status",
        ),
        CheckConstraint("COALESCE(input_qty, 0) >= 0", name="ck_job_card_stages_input_nonnegative"),
        CheckConstraint("COALESCE(output_qty, 0) >= 0", name="ck_job_card_stages_output_nonnegative"),
        CheckConstraint("COALESCE(scrap_qty, 0) >= 0", name="ck_job_card_stages_scrap_nonnegative"),
    )


class JobCardStageSegment(Base):
    __tablename__ = "job_card_stage_segments"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(UUID(as_uuid=True), nullable=False, index=True, default=PLANT_A_UUID)
    job_card_id = Column(UUID(as_uuid=True), ForeignKey("job_cards.id"), nullable=False, index=True)
    stage_type = Column(String(20), nullable=False)
    segment_no = Column(Integer, nullable=False, default=1)
    machine_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    plan_date = Column(Date, nullable=True)
    shift_code = Column(String(20), nullable=True)
    planned_qty = Column(Float, nullable=False, default=0.0)
    input_qty = Column(Float, nullable=True)
    output_qty = Column(Float, nullable=True)
    scrap_qty = Column(Float, nullable=True)
    required_capacity = Column(Float, nullable=False, default=0.0)
    status = Column(String(20), nullable=False, default="QUEUED")
    split_source = Column(String(20), nullable=False, default="NONE")
    split_parent_segment_id = Column(UUID(as_uuid=True), nullable=True)
    sequence_no = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)

    job_card = relationship("JobCard", back_populates="stage_segments")

    __table_args__ = (
        CheckConstraint(
            "stage_type IN ('SLITTING','WINDER','OVEN','PROCESS','PACKING','QC','DISPATCH')",
            name="ck_job_card_stage_segments_type",
        ),
        CheckConstraint(
            "status IN ('PLANNED','QUEUED','ASSIGNED','RUNNING','COMPLETED','CANCELLED')",
            name="ck_job_card_stage_segments_status",
        ),
        CheckConstraint("segment_no > 0", name="ck_job_card_stage_segments_segment_positive"),
        CheckConstraint("sequence_no > 0", name="ck_job_card_stage_segments_sequence_positive"),
    )


class PlannerView(Base):
    """A saved planner queue view: name + filters, for one user or the whole plant (client 2026-10-26)."""

    __tablename__ = "planner_views"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    owner_id = Column(String(200), nullable=False, index=True)
    owner_name = Column(String(200), nullable=True)
    name = Column(String(80), nullable=False)
    scope = Column(String(20), nullable=False, default="PERSONAL")
    stage = Column(String(20), nullable=True)
    filters = Column(JSONB, nullable=False, default=dict)
    position = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        CheckConstraint("scope IN ('PERSONAL','PLANT')", name="ck_planner_views_scope"),
    )


class StageQueueOrder(Base):
    __tablename__ = "stage_queue_order"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(UUID(as_uuid=True), nullable=False, index=True, default=PLANT_A_UUID)
    stage_type = Column(String(20), nullable=False)
    machine_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    job_card_id = Column(UUID(as_uuid=True), ForeignKey("job_cards.id"), nullable=False, index=True)
    sequence_no = Column(Integer, nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    plan_date = Column(Date, nullable=True)
    shift_code = Column(String(20), nullable=True)
    required_capacity = Column(Float, nullable=True)

    job_card = relationship("JobCard", back_populates="queue_entries")

    __table_args__ = (
        UniqueConstraint("job_card_id", "stage_type", name="uq_stage_queue_job_stage"),
        CheckConstraint(
            "stage_type IN ('WINDER','OVEN','PROCESS','PACKING')",
            name="ck_stage_queue_type",
        ),
        CheckConstraint("sequence_no > 0", name="ck_stage_queue_sequence_positive"),
    )


class MachineStageCapacityProfile(Base):
    __tablename__ = "machine_stage_capacity_profile"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(UUID(as_uuid=True), nullable=False, index=True, default=PLANT_A_UUID)
    machine_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    stage_type = Column(String(20), nullable=False)
    capacity_unit = Column(String(30), nullable=False)
    capacity_value = Column(Float, nullable=False)
    effective_date = Column(Date, nullable=True)
    active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        UniqueConstraint(
            "plant_id",
            "machine_id",
            "stage_type",
            "capacity_unit",
            "effective_date",
            name="uq_machine_stage_capacity_profile",
        ),
        CheckConstraint(
            "stage_type IN ('WINDER','OVEN','PROCESS')",
            name="ck_machine_stage_capacity_stage_type",
        ),
        CheckConstraint(
            "capacity_unit IN ('BAMBOOS_PER_DAY','METERS_PER_DAY','BATCHES_PER_DAY','TUBES_PER_DAY')",
            name="ck_machine_stage_capacity_unit",
        ),
        CheckConstraint("capacity_value > 0", name="ck_machine_stage_capacity_positive"),
    )


class AuditEvent(Base):
    __tablename__ = "audit_events"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(UUID(as_uuid=True), nullable=False, index=True, default=PLANT_A_UUID)
    entity_type = Column(String(60), nullable=False)
    entity_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    action = Column(String(60), nullable=False)
    actor_id = Column(String(200), nullable=True)
    actor_role = Column(String(120), nullable=True)
    job_card_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    request_id = Column(String(120), nullable=True)
    before_hash = Column(String(128), nullable=True)
    after_hash = Column(String(128), nullable=True)
    payload = Column(JSONB, nullable=False, default=dict)
    event_ts = Column(DateTime, nullable=False, default=datetime.utcnow)


class QualityInspection(Base):
    __tablename__ = "quality_inspections"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(UUID(as_uuid=True), nullable=False, index=True, default=PLANT_A_UUID)
    job_card_id = Column(UUID(as_uuid=True), ForeignKey("job_cards.id"), nullable=False, index=True)
    stage_type = Column(String(20), nullable=False)
    status = Column(String(20), nullable=False)
    readings = Column(JSONB, nullable=False, default=dict)
    failures = Column(JSONB, nullable=False, default=list)
    reasons = Column(JSONB, nullable=False, default=dict)
    evaluation = Column(JSONB, nullable=False, default=dict)
    sample_id = Column(String(80), nullable=True)
    parent_inspection_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    observation_fingerprint = Column(String(64), nullable=True, index=True)
    entry_mode = Column(String(40), nullable=True)
    created_by = Column(String(200), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class QualityHold(Base):
    __tablename__ = "quality_holds"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(UUID(as_uuid=True), nullable=False, index=True, default=PLANT_A_UUID)
    job_card_id = Column(UUID(as_uuid=True), ForeignKey("job_cards.id"), nullable=False, index=True)
    stage_type = Column(String(20), nullable=False)
    batch_id = Column(UUID(as_uuid=True), nullable=True)
    reason = Column(Text, nullable=False)
    # Reason master (owner decision 4, 1 Nov 2026): code + label at the time + note; `reason` keeps
    # "Label — note" for older screens. Automatic (system) holds leave the code columns empty.
    reason_code = Column(String(40), nullable=True)
    reason_label = Column(String(200), nullable=True)
    reason_note = Column(Text, nullable=True)
    status = Column(String(20), nullable=False, default="HOLD")
    source_inspection_id = Column(UUID(as_uuid=True), nullable=True)
    created_by = Column(String(200), nullable=True)
    released_by = Column(String(200), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    released_at = Column(DateTime, nullable=True)
    release_reason_code = Column(String(40), nullable=True)
    release_reason_label = Column(String(200), nullable=True)
    release_reason_note = Column(Text, nullable=True)
    release_disposition = Column(String(30), nullable=True)


class QcInstrument(Base):
    """Calibrated measuring instrument register (gauges, balances, C.S. tester, moisture meter).

    Stage inspections that require an instrument take calibration evidence from here, so
    a due date or status typed on the floor cannot vouch for an uncalibrated instrument.
    """

    __tablename__ = "qc_instruments"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    code = Column(String(80), nullable=False)
    name = Column(String(200), nullable=False)
    instrument_type = Column(String(80), nullable=True)
    calibration_due = Column(Date, nullable=True)
    certificate_ref = Column(String(200), nullable=True)
    active = Column(Boolean, nullable=False, default=True)
    updated_by = Column(String(200), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (UniqueConstraint("plant_id", "code", name="uq_qc_instruments_plant_code"),)


class PackingRecord(Base):
    __tablename__ = "packing_records"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(UUID(as_uuid=True), nullable=False, index=True, default=PLANT_A_UUID)
    job_card_id = Column(UUID(as_uuid=True), ForeignKey("job_cards.id"), nullable=False, index=True)
    fg_item_id = Column(UUID(as_uuid=True), nullable=True)
    fg_batch_no = Column(String(120), nullable=True)
    qty_per_bundle = Column(Float, nullable=False, default=0.0)
    bundle_count = Column(Integer, nullable=False, default=0)
    total_packed_qty = Column(Float, nullable=False, default=0.0)
    location_id = Column(UUID(as_uuid=True), nullable=True)
    stock_status = Column(String(40), nullable=True)
    snapshot = Column(JSONB, nullable=False, default=dict)
    created_by = Column(String(200), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


class MonthlyMaterialProvisional(Base):
    __tablename__ = "monthly_material_provisionals"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(UUID(as_uuid=True), nullable=False, index=True, default=PLANT_A_UUID)
    month_start = Column(Date, nullable=False, index=True)
    job_card_id = Column(UUID(as_uuid=True), ForeignKey("job_cards.id"), nullable=False, index=True)
    sales_order_line_id = Column(UUID(as_uuid=True), nullable=True)
    item_code = Column(String(120), nullable=False)
    item_name = Column(String(255), nullable=True)
    provisional_theory_consumption_kg = Column(Float, nullable=False, default=0.0)
    advisory_allocated_order_qty = Column(Float, nullable=False, default=0.0)
    source_stage = Column(String(30), nullable=True)
    snapshot = Column(JSONB, nullable=False, default=dict)
    created_by = Column(String(200), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

class MonthlyMaterialActual(Base):
    __tablename__ = "monthly_material_actuals"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(UUID(as_uuid=True), nullable=False, index=True, default=PLANT_A_UUID)
    month_start = Column(Date, nullable=False, index=True)
    item_code = Column(String(120), nullable=False)
    item_name = Column(String(255), nullable=True)
    actual_consumed_weight_kg = Column(Float, nullable=False, default=0.0)
    import_batch_id = Column(UUID(as_uuid=True), nullable=True)
    notes = Column(Text, nullable=True)
    created_by = Column(String(200), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    actual_cost = Column(Float, nullable=False, default=0.0)


class MonthlyMaterialClose(Base):
    __tablename__ = "monthly_material_close"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(UUID(as_uuid=True), nullable=False, index=True, default=PLANT_A_UUID)
    month_start = Column(Date, nullable=False, index=True)
    status = Column(String(30), nullable=False, default="OPEN")
    import_batch_id = Column(UUID(as_uuid=True), nullable=True)
    imported_rows_count = Column(Integer, nullable=False, default=0)
    approved_by = Column(String(200), nullable=True)
    approved_at = Column(DateTime, nullable=True)
    locked_at = Column(DateTime, nullable=True)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
    # Month-end close (client 2026-10-28): the figures are frozen at close (every number, status, the
    # limits used, notes and the spec rows with no stock item) and shown for a closed month; re-open
    # is Owner only with a reason. Every close / re-open is also a row in monthly_close_events.
    closed_by = Column(String(200), nullable=True)
    closed_at = Column(DateTime, nullable=True)
    close_note = Column(Text, nullable=True)
    snapshot = Column(JSONB, nullable=True)
    snapshot_at = Column(DateTime, nullable=True)
    reopened_by = Column(String(200), nullable=True)
    reopened_at = Column(DateTime, nullable=True)
    reopen_reason = Column(Text, nullable=True)
    version = Column(Integer, nullable=False, default=1, server_default="1")


class MonthlyCloseEvent(Base):
    """History of month-end close: one row per CLOSED / REOPENED event (never edited or deleted)."""

    __tablename__ = "monthly_close_events"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    month_start = Column(Date, nullable=False, index=True)
    event = Column(String(20), nullable=False)
    actor = Column(String(200), nullable=True)
    reason = Column(Text, nullable=True)
    snapshot_hash = Column(String(64), nullable=True)
    details = Column(JSONB, nullable=False, default=dict)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        CheckConstraint("event IN ('CLOSED','REOPENED')", name="ck_monthly_close_events_event"),
    )


class MonthlyMaterialNote(Base):
    """The month-end note on one material (plant + month + item), saved on its own (client 2026-10-28)."""

    __tablename__ = "monthly_material_notes"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    month_start = Column(Date, nullable=False, index=True)
    item_id = Column(UUID(as_uuid=True), nullable=True)
    item_code = Column(String(120), nullable=False)
    item_name = Column(String(255), nullable=True)
    note = Column(Text, nullable=False)
    # MONTH_END_VARIANCE reason (owner decision 4): code + label at the time + note; `note` keeps
    # "Label — note". Notes written before 1 Nov 2026 have only `note`.
    reason_code = Column(String(40), nullable=True)
    reason_label = Column(String(200), nullable=True)
    reason_note = Column(Text, nullable=True)
    noted_by = Column(String(200), nullable=True)
    noted_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (
        UniqueConstraint("plant_id", "month_start", "item_code", name="uq_monthly_material_notes_item"),
    )


class ShiftMaterialLedger(Base):
    __tablename__ = "shift_material_ledger"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(UUID(as_uuid=True), nullable=False, index=True, default=PLANT_A_UUID)
    stage_type = Column(String(20), nullable=False)
    work_date = Column(Date, nullable=False, index=True)
    shift_code = Column(String(20), nullable=False)
    machine_id = Column(UUID(as_uuid=True), nullable=True)
    reel_issue_ids = Column(JSONB, nullable=False, default=list)
    parent_reel_id = Column(String(120), nullable=True)
    child_reel_ids = Column(JSONB, nullable=False, default=list)
    issued_weight_kg = Column(Float, nullable=False, default=0.0)
    consumed_weight_kg = Column(Float, nullable=False, default=0.0)
    slit_output_weight_kg = Column(Float, nullable=False, default=0.0)
    wastage_weight_kg = Column(Float, nullable=False, default=0.0)
    remaining_weight_kg = Column(Float, nullable=False, default=0.0)
    actual_job_card_ids = Column(JSONB, nullable=False, default=list)
    notes = Column(Text, nullable=True)
    created_by = Column(String(200), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
    issue_section = Column(String(60), nullable=True)
    transfer_snapshot = Column(JSONB, nullable=False, default=dict)


class Dispatch(Base):
    __tablename__ = "dispatch"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_card_id = Column(UUID(as_uuid=True), ForeignKey("job_cards.id"), nullable=False, index=True)
    dispatch_snapshot = Column(JSONB, nullable=False, default=dict)
    status = Column(String(20), nullable=False, default="DRAFT")
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    job_card = relationship("JobCard")

    __table_args__ = (
        CheckConstraint("status IN ('DRAFT', 'SEALED')", name="ck_dispatch_status"),
    )


class DispatchIdempotency(Base):
    __tablename__ = "dispatch_idempotency"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(UUID(as_uuid=True), nullable=False, index=True, default=PLANT_A_UUID)
    request_id = Column(String(120), nullable=False)
    job_card_id = Column(UUID(as_uuid=True), ForeignKey("job_cards.id"), nullable=False, index=True)
    request_hash = Column(String(128), nullable=False)
    status = Column(String(20), nullable=False, default="PENDING")
    response_snapshot = Column(JSONB, nullable=False, default=dict)
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (
        UniqueConstraint("request_id", name="uq_dispatch_idempotency_request_id"),
        CheckConstraint("status IN ('PENDING', 'SUCCESS', 'FAILED')", name="ck_dispatch_idempotency_status"),
    )


class PlantToleranceSetting(Base):
    """Per-plant variance tolerance overrides.

    When a row exists for ``plant_id``, the reconciliation math will use these
    values instead of the global ``VARIANCE_TOLERANCE_*`` constants. Missing
    rows fall through to the global defaults — so this table is purely additive
    and the system stays correct even if it is empty.

    The values are tolerance bands in kilograms:
      * ``default_kg``                     — fallback for unknown item types
      * ``raw_paper_kg``, ``adhesive_kg``,
        ``parchment_kg``, ``packaging_kg`` — per-item-type overrides
      * ``paper_expected_consumption_factor`` /
        ``paper_standard_wastage_percent``  — the planning math factors

    Each save bumps ``updated_at`` and is captured on the audit timeline.
    """

    __tablename__ = "plant_tolerance_setting"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(UUID(as_uuid=True), nullable=False, unique=True, index=True)
    default_kg = Column(Float, nullable=False, default=5.0)
    raw_paper_kg = Column(Float, nullable=True)
    adhesive_kg = Column(Float, nullable=True)
    parchment_kg = Column(Float, nullable=True)
    packaging_kg = Column(Float, nullable=True)
    paper_expected_consumption_factor = Column(Float, nullable=True)
    paper_standard_wastage_percent = Column(Float, nullable=True)
    updated_by = Column(String(200), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


USAGE_LIMIT_MATERIAL_TYPES = ("RAW_PAPER", "ADHESIVE", "PARCHMENT", "PACKAGING", "OTHER")


class PlantUsageLimit(Base):
    """Usage limits per plant and material type (client 2026-10-28, "normal wastage 7%, gap %").

    expected use = spec x (1 + normal_wastage_pct / 100);
    allowed gap  = max(allowed_gap_pct x expected / 100, min_gap) in the item's own unit.
    A missing row means the spec defaults (services/usage_limits.py). ``plant_tolerance_setting``
    stays readable for old screens; closed months keep the limits frozen in their snapshot.
    """

    __tablename__ = "plant_usage_limits"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    material_type = Column(String(30), nullable=False)
    normal_wastage_pct = Column(Float, nullable=False, default=0.0)
    allowed_gap_pct = Column(Float, nullable=False, default=7.0)
    min_gap = Column(Float, nullable=False, default=5.0)
    updated_by = Column(String(200), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (
        UniqueConstraint("plant_id", "material_type", name="uq_plant_usage_limits_type"),
        CheckConstraint(
            "material_type IN ('RAW_PAPER','ADHESIVE','PARCHMENT','PACKAGING','OTHER')",
            name="ck_plant_usage_limits_type",
        ),
        CheckConstraint(
            "normal_wastage_pct >= 0 AND allowed_gap_pct >= 0 AND min_gap >= 0",
            name="ck_plant_usage_limits_non_negative",
        ),
    )


# ──────────────────────────────────────────────────────────────────────────
# Operations honesty pass — short-close, downtime, data-entry-lag
# ──────────────────────────────────────────────────────────────────────────


class JobCardShortClose(Base):
    """One row per short-close event when a job card finishes below planned qty.

    The job-card.close handler creates this row when `produced_qty < planned_qty`
    and the user picks a reason. The decision field captures what the user
    chose to do with the gap — carry it forward, short-close the SO line, or
    hold for later. If carry_forward is chosen the handler spawns a new JC and
    stores its id in `carry_forward_job_card_id` so the audit trail links the
    two.
    """

    __tablename__ = "job_card_short_close"
    __table_args__ = (
        UniqueConstraint("job_card_id", "stage_type", name="uq_short_close_job_card_stage"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(UUID(as_uuid=True), nullable=False, index=True, default=PLANT_A_UUID)
    job_card_id = Column(UUID(as_uuid=True), ForeignKey("job_cards.id"), nullable=False, index=True)
    # Which stage the short-close targets. A whole-card short-close uses "JOB_CARD".
    # Allowed: JOB_CARD | WINDER | OVEN | PROCESS | SLITTING | PACKING | QC
    stage_type = Column(String(20), nullable=False, default="JOB_CARD")
    planned_qty = Column(Float, nullable=False)
    produced_qty = Column(Float, nullable=False)
    gap_qty = Column(Float, nullable=False)
    reason_code = Column(String(40), nullable=False)
    # Label at the time + optional note (owner decision 4); old rows keep only the code.
    reason_label = Column(String(200), nullable=True)
    reason_note = Column(Text, nullable=True)
    decision = Column(String(20), nullable=False, default="HOLD")
    # CARRY_FORWARD | SHORT_CLOSE_SO | HOLD
    carry_forward_job_card_id = Column(UUID(as_uuid=True), nullable=True)
    notes = Column(Text, nullable=True)
    actor_id = Column(String(200), nullable=True)
    actor_role = Column(String(80), nullable=True)
    # HOLD follow-up tracking (only set when decision == "HOLD"): OPEN | RESOLVED
    hold_status = Column(String(20), nullable=True)
    resolved_at = Column(DateTime, nullable=True)
    resolved_by = Column(String(200), nullable=True)
    # The final CARRY_FORWARD | SHORT_CLOSE_SO chosen at resolve time
    resolution_decision = Column(String(20), nullable=True)
    resolution_note = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class MachineDowntime(Base):
    """One row per downtime event on a machine, with normalized reason code."""

    __tablename__ = "machine_downtime"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(UUID(as_uuid=True), nullable=False, index=True, default=PLANT_A_UUID)
    machine_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    machine_code = Column(String(80), nullable=True)
    started_at = Column(DateTime, nullable=False)
    ended_at = Column(DateTime, nullable=True)  # NULL = still down
    duration_minutes = Column(Float, nullable=True)
    reason_code = Column(String(40), nullable=False)
    # Label at the time + optional note (owner decision 4); old rows keep only the code.
    reason_label = Column(String(200), nullable=True)
    reason_note = Column(Text, nullable=True)
    notes = Column(Text, nullable=True)
    is_planned = Column(Boolean, nullable=False, default=False)
    actor_id = Column(String(200), nullable=True)
    actor_role = Column(String(80), nullable=True)
    affected_job_card_ids = Column(JSONB, nullable=False, default=list)
    # Planner reschedule nudge: NULL=none, PENDING|DONE|DISMISSED
    reschedule_status = Column(String(20), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
