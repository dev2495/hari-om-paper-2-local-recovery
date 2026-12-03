import uuid
from datetime import datetime
from sqlalchemy import Boolean, Column, String, Integer, DateTime, Date, Text, ForeignKey, UniqueConstraint, CheckConstraint
from sqlalchemy.dialects.postgresql import UUID, JSONB
from .database import Base


class StageEntry(Base):
    __tablename__ = "continuous_stage_entries"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    job_card_id = Column(UUID(as_uuid=True), ForeignKey("job_cards.id"), nullable=False, index=True)
    stage = Column(String(20), nullable=False)
    entry_no = Column(Integer, nullable=False)
    status = Column(String(12), nullable=False, default="DRAFT")
    kind = Column(String(12), nullable=False, default="PRODUCTION")
    business_date = Column(Date, nullable=True)
    shift_code = Column(String(20))
    operator_id = Column(UUID(as_uuid=True))
    operator_name = Column(String(200))
    operator_code = Column(String(40))
    produced = Column(Integer, nullable=False, default=0)
    accepted = Column(Integer, nullable=False, default=0)
    rejected = Column(Integer, nullable=False, default=0)
    input_quantity = Column(Integer, nullable=False, default=0)
    cutting_loss_pcs = Column(Integer, nullable=False, default=0)
    carry_in_pcs = Column(Integer, nullable=False, default=0)
    carry_out_pcs = Column(Integer, nullable=False, default=0)
    segment_id = Column(UUID(as_uuid=True))
    machine_id = Column(UUID(as_uuid=True))
    samples = Column(JSONB, nullable=False, default=list)
    evaluation = Column(JSONB, nullable=False, default=dict)
    details = Column(JSONB, nullable=False, default=dict)
    row_version = Column(Integer, nullable=False, default=1)
    created_by = Column(String(200), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    submitted_at = Column(DateTime)
    __table_args__ = (UniqueConstraint("job_card_id","stage","entry_no",name="uq_continuous_entry_no"),CheckConstraint("produced>=accepted AND accepted>=0 AND rejected=produced-accepted","ck_continuous_quantities"),CheckConstraint("input_quantity>=0 AND cutting_loss_pcs>=0","ck_continuous_input"))


class EntryRevision(Base):
    __tablename__ = "continuous_entry_revisions"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    entry_id = Column(UUID(as_uuid=True), ForeignKey("continuous_stage_entries.id"), nullable=False,index=True)
    row_version = Column(Integer, nullable=False)
    payload = Column(JSONB, nullable=False)
    actor = Column(String(200), nullable=False)
    reason = Column(Text, nullable=False)
    # Reason master (owner decision 4, 2026-11-01): ENTRY_CORRECTION code + label at the time (void, reading correction).
    reason_code = Column(String(40))
    reason_label = Column(String(200))
    created_at = Column(DateTime, default=datetime.utcnow)
    __table_args__ = (UniqueConstraint("entry_id","row_version",name="uq_continuous_entry_revision"),)


class InputAllocation(Base):
    __tablename__ = "continuous_input_allocations"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_card_id = Column(UUID(as_uuid=True), ForeignKey("job_cards.id"), nullable=False,index=True)
    source_entry_id = Column(UUID(as_uuid=True), ForeignKey("continuous_stage_entries.id"), nullable=False,index=True)
    consumer_entry_id = Column(UUID(as_uuid=True), ForeignKey("continuous_stage_entries.id"), nullable=False,index=True)
    quantity = Column(Integer, nullable=False)
    __table_args__ = (UniqueConstraint("source_entry_id","consumer_entry_id",name="uq_continuous_allocation"),CheckConstraint("quantity>0","ck_continuous_allocation_positive"))


class EntryReceipt(Base):
    __tablename__ = "continuous_command_receipts"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_card_id = Column(UUID(as_uuid=True),ForeignKey("job_cards.id"),nullable=False,index=True)
    request_id = Column(String(120),nullable=False)
    fingerprint = Column(String(64),nullable=False)
    response = Column(JSONB,nullable=False)
    __table_args__ = (UniqueConstraint("job_card_id","request_id",name="uq_continuous_command_request"),)


class ResidualWip(Base):
    __tablename__ = "continuous_residual_wip"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_card_id = Column(UUID(as_uuid=True), ForeignKey("job_cards.id"), nullable=False,index=True)
    source_entry_id = Column(UUID(as_uuid=True), ForeignKey("continuous_stage_entries.id"), nullable=False,index=True)
    stage = Column(String(20),nullable=False)
    unit = Column(String(20),nullable=False)
    quantity = Column(Integer,nullable=False)
    disposition = Column(String(20),nullable=False)
    status = Column(String(20),nullable=False)
    reason = Column(Text,nullable=False)
    # LEFTOVER_INPUT code + label at the time (owner decision 4, 2026-11-01); ``reason`` keeps "Label — note".
    reason_code = Column(String(40))
    reason_label = Column(String(200))
    created_by = Column(String(200),nullable=False)
    created_at = Column(DateTime,default=datetime.utcnow)
    resolved_by = Column(String(200))
    resolved_at = Column(DateTime)
    row_version = Column(Integer,nullable=False,default=1)
    __table_args__ = (CheckConstraint("quantity>0","ck_residual_wip_positive"),UniqueConstraint("job_card_id","stage","source_entry_id",name="uq_residual_wip_source"))


class CompletionEffect(Base):
    __tablename__ = "continuous_completion_outbox"
    id = Column(UUID(as_uuid=True),primary_key=True,default=uuid.uuid4)
    job_card_id = Column(UUID(as_uuid=True),ForeignKey("job_cards.id"),nullable=False,index=True)
    effect_key = Column(String(180),nullable=False,unique=True)
    kind = Column(String(30),nullable=False)
    payload = Column(JSONB,nullable=False)
    status = Column(String(20),nullable=False,default="PENDING")
    attempts = Column(Integer,nullable=False,default=0)
    last_error = Column(Text)
    created_at = Column(DateTime,default=datetime.utcnow)
    delivered_at = Column(DateTime)
    next_attempt_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class FgBox(Base):
    """One packed box of finished tubes (client decision 2026-11-01): the dispatch unit.

    Boxes are packed at the end of Process from QC-cleared good pcs (full boxes of the spec's
    qty per box; the remainder at Process close becomes a part box). Each box is posted to stock
    as its own FG batch (named by the box code) and is shipped whole on a challan."""
    __tablename__ = "fg_boxes"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    job_card_id = Column(UUID(as_uuid=True), ForeignKey("job_cards.id"), nullable=False, index=True)
    seq_no = Column(Integer, nullable=False)
    box_code = Column(String(60), nullable=False, unique=True)
    qty = Column(Integer, nullable=False)
    qty_per_box = Column(Integer, nullable=True)
    is_part = Column(Boolean, nullable=False, default=False)
    box_master_code = Column(String(80))
    status = Column(String(20), nullable=False, default="PACKED")
    allocations = Column(JSONB, nullable=False, default=list)
    business_date = Column(Date)
    shift_code = Column(String(20))
    operator_name = Column(String(200))
    machine_id = Column(UUID(as_uuid=True))
    qc_flagged = Column(Boolean, nullable=False, default=False)
    qc_flags = Column(JSONB, nullable=False, default=list)
    packaging = Column(JSONB, nullable=False, default=dict)
    fg_status = Column(String(20), nullable=False, default="PENDING")
    fg_item_id = Column(UUID(as_uuid=True))
    inventory_batch_id = Column(UUID(as_uuid=True))
    inventory_transaction_id = Column(UUID(as_uuid=True))
    dispatch_id = Column(UUID(as_uuid=True), index=True)
    dispatched_at = Column(DateTime)
    label_prints = Column(Integer, nullable=False, default=0)
    last_printed_at = Column(DateTime)
    packed_by = Column(String(200))
    packed_at = Column(DateTime, default=datetime.utcnow)
    row_version = Column(Integer, nullable=False, default=1)
    __table_args__ = (UniqueConstraint("job_card_id","seq_no",name="uq_fg_box_seq"),CheckConstraint("qty>0","ck_fg_box_qty_positive"),CheckConstraint("status IN ('PACKED','DISPATCHED','RETAINED','VOID')","ck_fg_box_status"))


class BoxLabelPrint(Base):
    """One print of a job card's box labels from Box labels (client 2026-11-21).

    Labels are printed before packing, in series 1..N (+ spare), each with the box code the packing
    will give that box (``B<card>-<seq>``), so the QR stuck on box 7 opens box 7 once it is packed.
    Every print is kept here (who, when, which serials); a second print of a serial is a reprint and
    needs the reason code from the Reason codes master. Printing never creates stock or boxes."""
    __tablename__ = "box_label_prints"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    job_card_id = Column(UUID(as_uuid=True), ForeignKey("job_cards.id"), nullable=False, index=True)
    job_card_no = Column(String(40))
    from_seq = Column(Integer, nullable=False)
    to_seq = Column(Integer, nullable=False)
    label_count = Column(Integer, nullable=False)
    planned_boxes = Column(Integer, nullable=False)
    spare_labels = Column(Integer, nullable=False, default=0)
    qty_per_box = Column(Integer)
    released_qty = Column(Integer)
    is_reprint = Column(Boolean, nullable=False, default=False)
    reason_code = Column(String(40))
    reason_note = Column(Text)
    label_size = Column(String(20))
    printed_by = Column(String(200))
    printed_by_name = Column(String(200))
    printed_by_roles = Column(String(300))
    printed_at = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)
    __table_args__ = (CheckConstraint("from_seq>=1 AND to_seq>=from_seq", "ck_box_label_print_range"),)


class JobCardEditRequest(Base):
    """Owner-governed edit request for submitted Job Card StageEntry log rows.

    Editable ONLY inside two strict windows while the entry's month books are OPEN:
      1. WITHIN_7_DAYS    — within 7 calendar days of saving/submitting the entry.
      2. OPEN_STOCK_COUNT — re-opened while a MONTH_END Stock Count for that month is DRAFT/SUBMITTED.
    Supports single-entry edits AND bundled multi-stage edits (Winder -> Oven -> Process) approved atomically.
    """
    __tablename__ = "job_card_edit_requests"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    job_card_id = Column(UUID(as_uuid=True), ForeignKey("job_cards.id"), nullable=False, index=True)
    job_card_no = Column(String(48))
    window_type = Column(String(30), nullable=False)  # WITHIN_7_DAYS | OPEN_STOCK_COUNT
    stock_count_session_id = Column(UUID(as_uuid=True), nullable=True)
    stock_count_no = Column(String(60), nullable=True)
    stock_count_month = Column(String(10), nullable=True)
    status = Column(String(24), nullable=False, default="PENDING_OWNER", index=True)
    entry_ids = Column(JSONB, nullable=False, default=list)
    stages = Column(JSONB, nullable=False, default=list)
    before_snapshot = Column(JSONB, nullable=False, default=list)
    proposed_patches = Column(JSONB, nullable=False, default=list)
    impact_preview = Column(JSONB, nullable=False, default=dict)
    execution_result = Column(JSONB, nullable=True)
    reason_code = Column(String(40), nullable=True)
    reason_label = Column(String(200), nullable=True)
    reason_note = Column(Text, nullable=False)
    owner_direct = Column(Boolean, nullable=False, default=False)
    requested_by = Column(String(200), nullable=False)
    requested_by_name = Column(String(200), nullable=True)
    requested_by_role = Column(String(60), nullable=True)
    requested_at = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)
    decided_by = Column(String(200), nullable=True)
    decided_by_name = Column(String(200), nullable=True)
    decided_at = Column(DateTime, nullable=True)
    decision_note = Column(Text, nullable=True)
    __table_args__ = (
        CheckConstraint("status IN ('PENDING_OWNER','APPROVED','REJECTED','CANCELLED')", "ck_job_card_edit_req_status"),
        CheckConstraint("window_type IN ('WITHIN_7_DAYS','OPEN_STOCK_COUNT')", "ck_job_card_edit_req_window"),
    )
