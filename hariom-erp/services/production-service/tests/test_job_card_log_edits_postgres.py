"""Real PostgreSQL tests for Owner-Approved Controlled Job Card Log Editing:
1. Window 1 (0-7 days): eligible within 7 days, locked on Day 9 when no Month-End Stock Count is open.
2. Window 2 (Open Month-End Stock Count): Day-19 entry re-opens when DRAFT/SUBMITTED count exists,
   and locks again once the count is closed.
3. Hard Lock: Approved MonthlyMaterialClose permanently blocks edits (409 BOOKS_LOCKED).
4. Strict Owner Governance: Admin/PlantManager cannot apply directly or approve (403); Owner approves/rejects
   or executes in 1 step (apply_immediately=True).
5. Decision 2 (Box Void + New Part-Box QR + Packing & FG Reversal + Theory Refresh):
   - Process 5500 -> 5000 voids Box #11, queues fg_box_reverse & box_packaging_reverse on original box date,
     and updates MonthlyMaterialProvisional theory immediately.
   - Process 5500 -> 5300 voids Box #11 (500 pcs) AND mints fresh part Box #12 (300 pcs).
   - Hard blocks (409) reducing below DISPATCHED box qty.
6. Decision 3 (Bundled Multi-Stage Edit):
   - Reducing Winder below Oven input alone -> 409 asking to bundle Oven.
   - Bundling Winder + Oven + Process together -> succeeds atomically in one Owner approval!
"""
import os
import uuid
from datetime import date, datetime, timedelta

import pytest
from fastapi import HTTPException

pytestmark = pytest.mark.skipif("hariom_nverify" not in os.getenv("DATABASE_URL", ""), reason="disposable database only")

PLANT = "00000000-0000-0000-0000-0000000000a1"
OWNER = {"sub": "owner@hariom.test", "name": "Plant Owner", "roles": ["Owner"], "allowed_plants": [PLANT], "token": "tok"}
ADMIN = {"sub": "admin@hariom.test", "name": "Plant Admin", "roles": ["Admin"], "allowed_plants": [PLANT], "token": "tok"}
SUPERVISOR = {"sub": "sup@hariom.test", "name": "Shift Supervisor", "roles": ["PlantManager"], "allowed_plants": [PLANT], "token": "tok"}


@pytest.fixture
def prod_env(monkeypatch):
    from src.database import SessionLocal
    from src.main import app  # noqa: F401
    from src.models import JobCard, JobCardStage, SalesOrder
    from src.entry_models import FgBox, InputAllocation, StageEntry
    from src.routers import job_card_edits as jce
    from src.routers import planning

    db = SessionLocal()
    order = SalesOrder(
        plant_id=uuid.UUID(PLANT),
        customer_id=uuid.uuid4(),
        spec_id=uuid.uuid4(),
        order_qty=5000,
        due_date=date.today(),
    )
    db.add(order)
    db.flush()

    jc_no = f"JC-ED-{uuid.uuid4().hex[:6].upper()}"
    job = JobCard(
        plant_id=uuid.UUID(PLANT),
        job_card_no=jc_no,
        sales_order_id=order.id,
        spec_id=order.spec_id,
        planned_qty=5000,
        released_qty=5000,
        status="COMPLETED",
        current_stage="DONE",
        spec_snapshot={
            "entry_model": "V2",
            "pcs_per_bamboo": 10,
            "qty_per_box": 500,
            "tube_weight_g": 200,
            "box_code": "BX-3PLY",
            "box_unit_weight_kg": 0.65,
            "plastic_sku": "PL-STD",
            "plastic_per_box": 1,
            "plastic_unit_weight_kg": 0.55,
            "fadda_sku": "FD-STD",
            "fadda_per_box": 1,
            "fadda_unit_weight_kg": 0.25,
        },
        routing_snapshot={"stages": ["WINDER", "OVEN", "PROCESS", "PACKING", "QC", "DISPATCH"]},
        material_plan_snapshot={
            "planned_output_qty": 5000,
            "target_bamboo_count": 500,
            "pcs_per_bamboo": 10,
            "bom_snapshot": {
                "raw_materials": {
                    "papers": [{"paper_id": "P350", "gsm": 350, "weight_kg": 2.2}],
                    "adhesives": {"components": [{"adhesive_id": "ADH1", "item_code": "ADH-20100", "name": "Glue 20100", "weight_kg": 0.24}]},
                    "parchment": {"color": "APPLE GREEN", "weight_kg": 0.10},
                }
            },
        },
    )
    db.add(job)
    db.flush()

    bday = date.today() - timedelta(days=2)
    saved_at = datetime.utcnow() - timedelta(days=2)

    for stg, status in [("WINDER", "COMPLETED"), ("OVEN", "COMPLETED"), ("PROCESS", "COMPLETED"), ("PACKING", "COMPLETED"), ("QC", "COMPLETED"), ("DISPATCH", "RUNNING")]:
        db.add(JobCardStage(job_card_id=job.id, stage_type=stg, status=status, actual_end=saved_at if status == "COMPLETED" else None))
    db.flush()

    w_entry = StageEntry(
        plant_id=uuid.UUID(PLANT), job_card_id=job.id, stage="WINDER", entry_no=1, status="SUBMITTED", kind="PRODUCTION",
        business_date=bday, shift_code="SHIFT_A", operator_name="Op Winder", produced=560, accepted=550, rejected=10,
        input_quantity=0, created_by="sup", created_at=saved_at, submitted_at=saved_at,
    )
    o_entry = StageEntry(
        plant_id=uuid.UUID(PLANT), job_card_id=job.id, stage="OVEN", entry_no=1, status="SUBMITTED", kind="PRODUCTION",
        business_date=bday, shift_code="SHIFT_A", operator_name="Op Oven", produced=550, accepted=550, rejected=0,
        input_quantity=550, created_by="sup", created_at=saved_at, submitted_at=saved_at,
    )
    p_entry = StageEntry(
        plant_id=uuid.UUID(PLANT), job_card_id=job.id, stage="PROCESS", entry_no=1, status="SUBMITTED", kind="PRODUCTION",
        business_date=bday, shift_code="SHIFT_A", operator_name="Op Process", produced=5500, accepted=5500, rejected=0,
        input_quantity=550, created_by="sup", created_at=saved_at, submitted_at=saved_at,
    )
    db.add_all([w_entry, o_entry, p_entry])
    db.flush()
    db.add(InputAllocation(job_card_id=job.id, source_entry_id=w_entry.id, consumer_entry_id=o_entry.id, quantity=550))
    db.add(InputAllocation(job_card_id=job.id, source_entry_id=o_entry.id, consumer_entry_id=p_entry.id, quantity=550))

    # Pack 11 full boxes of 500 pcs = 5,500 pcs
    boxes = []
    for seq in range(1, 12):
        bx = FgBox(
            plant_id=uuid.UUID(PLANT),
            job_card_id=job.id,
            seq_no=seq,
            box_code=f"B{jc_no}-{seq:03d}",
            qty=500,
            qty_per_box=500,
            is_part=False,
            box_master_code="BX-3PLY",
            status="PACKED",
            allocations=[{"entry_id": str(p_entry.id), "entry_no": 1, "pcs": 500}],
            business_date=bday,
            shift_code="SHIFT_A",
            fg_status="POSTED",
            packaging={"lines": [{"kind": "BOX", "code": "BX-3PLY", "pcs": 1, "unit_weight_kg": 0.65}, {"kind": "PLASTIC", "code": "PL-STD", "pcs": 1, "unit_weight_kg": 0.55}, {"kind": "FADDA", "code": "FD-STD", "pcs": 1, "unit_weight_kg": 0.25}]},
        )
        db.add(bx)
        boxes.append(bx)
    db.commit()

    # Stub external HTTP service lookups so tests stay 100% deterministic
    monkeypatch.setattr(jce, "fetch_open_month_end_counts", lambda plant_id, token=None: {})
    monkeypatch.setattr(jce, "deliver_keys", lambda keys: None)
    monkeypatch.setattr(jce, "packaging_masters", lambda actor, plant: {
        "BX-3PLY": {"weight_kg": 0.65},
        "PL-STD": {"weight_kg": 0.55},
        "FD-STD": {"weight_kg": 0.25},
    })
    monkeypatch.setattr(planning, "_fetch_paper_catalog_for_theory", lambda token, plant: {"P350": {"code": "PAPER-350", "variety": "Kraft 350 GSM", "gsm": 350}})
    monkeypatch.setattr(planning, "_fetch_adhesive_catalog_for_theory", lambda token, plant: {"ADH1": {"internal_code": "ADH-20100", "name": "Glue 20100"}})
    monkeypatch.setattr(planning, "_fetch_inventory_item_catalog_for_theory", lambda token, plant: [
        {"item_code": "PAPER-350", "name": "Kraft 350 GSM", "type": "RAW_PAPER", "uom": "KG", "active": "true"},
        {"item_code": "ADH-20100", "name": "Glue 20100", "type": "ADHESIVE", "uom": "KG", "active": "true"},
        {"item_code": "PARCHMENT-APPLE-GREEN", "name": "Parchment Apple Green", "type": "PARCHMENT", "uom": "KG", "active": "true"},
        {"item_code": "BX-3PLY", "name": "Box 3-Ply", "type": "PACKAGING", "uom": "PCS", "active": "true"},
        {"item_code": "PL-STD", "name": "Plastic Sheet", "type": "PACKAGING", "uom": "KG", "active": "true"},
        {"item_code": "FD-STD", "name": "Fadda", "type": "PACKAGING", "uom": "KG", "active": "true"},
    ])

    yield jce, db, job, w_entry, o_entry, p_entry, boxes
    db.rollback()
    db.close()


def test_two_window_eligibility_and_closed_month_lock(prod_env, monkeypatch):
    from src.models import MonthlyMaterialClose

    jce, db, job, w_entry, o_entry, p_entry, boxes = prod_env

    # Day 2 -> WITHIN_7_DAYS eligible
    elig = jce.get_job_card_edit_eligibility(job.id, db=db, plant=PLANT, user=SUPERVISOR)
    row = next(r for r in elig["entries"] if r["entry_id"] == str(p_entry.id))
    assert row["eligible"] is True
    assert row["window_type"] == "WITHIN_7_DAYS"
    assert row["days_remaining"] >= 4.5

    # Age entry to 19 days old with NO open stock count -> LOCKED
    p_entry.submitted_at = datetime.utcnow() - timedelta(days=19)
    p_entry.created_at = p_entry.submitted_at
    db.commit()
    elig_locked = jce.get_job_card_edit_eligibility(job.id, db=db, plant=PLANT, user=SUPERVISOR)
    row_locked = next(r for r in elig_locked["entries"] if r["entry_id"] == str(p_entry.id))
    assert row_locked["eligible"] is False
    assert "7 days" in row_locked["lock_reason"]

    # Open a MONTH_END Stock Count for that entry's month -> RE-OPENS via OPEN_STOCK_COUNT!
    month_str = p_entry.business_date.strftime("%Y-%m")
    monkeypatch.setattr(
        jce,
        "fetch_open_month_end_counts",
        lambda plant_id, token=None: {
            month_str: {"id": str(uuid.uuid4()), "count_no": "SC-2026-12", "month": month_str, "status": "DRAFT"}
        },
    )
    elig_reopened = jce.get_job_card_edit_eligibility(job.id, db=db, plant=PLANT, user=SUPERVISOR)
    row_reopened = next(r for r in elig_reopened["entries"] if r["entry_id"] == str(p_entry.id))
    assert row_reopened["eligible"] is True
    assert row_reopened["window_type"] == "OPEN_STOCK_COUNT"
    assert row_reopened["stock_count"]["count_no"] == "SC-2026-12"

    # Close the month books -> HARD LOCK even with open count!
    month_start = p_entry.business_date.replace(day=1)
    existing_close = db.query(MonthlyMaterialClose).filter_by(plant_id=job.plant_id, month_start=month_start).first()
    if existing_close is None:
        close_row = MonthlyMaterialClose(plant_id=job.plant_id, month_start=month_start, status="APPROVED", closed_by="owner")
        db.add(close_row)
    else:
        existing_close.status = "APPROVED"
    db.commit()
    elig_closed = jce.get_job_card_edit_eligibility(job.id, db=db, plant=PLANT, user=OWNER)
    row_closed = next(r for r in elig_closed["entries"] if r["entry_id"] == str(p_entry.id))
    assert row_closed["eligible"] is False
    assert "CLOSED" in row_closed["lock_reason"]
    # Clean up close row for isolation
    db.query(MonthlyMaterialClose).filter_by(plant_id=job.plant_id, month_start=month_start).delete()
    db.commit()


def test_strict_owner_approval_and_full_box_void_theory_cascade(prod_env):
    from src.entry_models import CompletionEffect, EntryRevision, FgBox
    from src.models import MonthlyMaterialProvisional

    jce, db, job, w_entry, o_entry, p_entry, boxes = prod_env

    patch = jce.EntryPatchInput(entry_id=p_entry.id, expected_version=p_entry.row_version, produced=5000, accepted=5000)

    # Non-owner CANNOT apply immediately
    with pytest.raises(HTTPException) as exc_direct:
        jce.create_job_card_edit_request(
            job.id,
            jce.CreateEditRequestInput(patches=[patch], reason_note="Typo 5500 -> 5000", apply_immediately=True),
            db=db, plant=PLANT, user=ADMIN,
        )
    assert exc_direct.value.status_code == 403

    # Supervisor submits request -> PENDING_OWNER
    created = jce.create_job_card_edit_request(
        job.id,
        jce.CreateEditRequestInput(patches=[patch], reason_note="Typo 5500 -> 5000 on Process sheet"),
        db=db, plant=PLANT, user=SUPERVISOR,
    )
    assert created["applied"] is False
    req_id = uuid.UUID(created["request"]["id"])
    assert created["request"]["status"] == "PENDING_OWNER"
    assert len(created["request"]["impact_preview"]["fg_boxes"]["voided_boxes"]) == 1
    assert created["request"]["impact_preview"]["fg_boxes"]["voided_boxes"][0]["seq_no"] == 11

    # Even Admin CANNOT approve (strict Owner-only dependency check)
    with pytest.raises(HTTPException) as exc_admin:
        jce.require_strict_owner(ADMIN)
    assert exc_admin.value.status_code == 403

    # Owner approves -> executes full 8-layer cascade!
    approved = jce.approve_job_card_edit_request(
        req_id, jce.OwnerDecisionInput(decision_note="Verified against physical boxes"), db=db, plant=PLANT, owner_user=OWNER
    )
    assert approved["request"]["status"] == "APPROVED"
    db.refresh(p_entry)
    assert p_entry.accepted == 5000
    assert p_entry.row_version == 2

    # Immutable EntryRevision recorded
    rev = db.query(EntryRevision).filter_by(entry_id=p_entry.id, row_version=2).first()
    assert rev is not None

    # Box #11 VOIDED, 10 boxes remain PACKED
    live_boxes = db.query(FgBox).filter(FgBox.job_card_id == job.id, FgBox.status != "VOID").all()
    assert len(live_boxes) == 10
    box11 = db.query(FgBox).filter_by(job_card_id=job.id, seq_no=11).first()
    assert box11.status == "VOID"

    # fg_box_reverse + box_packaging_reverse queued with original box business_date
    effs = db.query(CompletionEffect).filter(CompletionEffect.job_card_id == job.id).all()
    fg_revs = [e for e in effs if e.kind == "fg_box_reverse"]
    pkg_revs = [e for e in effs if e.kind == "box_packaging_reverse"]
    assert len(fg_revs) == 1
    assert len(pkg_revs) == 1
    assert pkg_revs[0].payload["effective_date"] == box11.business_date.isoformat()

    # MonthlyMaterialProvisional theory synchronously updated to 500 bamboos -> Paper = 500 * 2.2 = 1100 kg!
    paper_theory = (
        db.query(MonthlyMaterialProvisional)
        .filter_by(job_card_id=job.id, item_code="PAPER-350")
        .first()
    )
    assert paper_theory is not None
    assert abs(paper_theory.provisional_theory_consumption_kg - 1100.0) < 1e-3


def test_partial_box_drop_voids_old_qr_and_mints_fresh_part_box_qr(prod_env):
    from src.entry_models import FgBox

    jce, db, job, w_entry, o_entry, p_entry, boxes = prod_env

    # Decision 1 + Decision 2: Owner direct 1-step edit reducing 5,500 -> 5,300 (-200 pcs)
    patch = jce.EntryPatchInput(entry_id=p_entry.id, expected_version=p_entry.row_version, produced=5300, accepted=5300)
    res = jce.create_job_card_edit_request(
        job.id,
        jce.CreateEditRequestInput(patches=[patch], reason_note="200 pcs damaged during final check", apply_immediately=True),
        db=db, plant=PLANT, user=OWNER,
    )
    assert res["applied"] is True
    assert res["request"]["owner_direct"] is True

    # Box #11 (500 pcs) VOIDED, brand-new Box #12 (300 pcs part box) minted!
    box11 = db.query(FgBox).filter_by(job_card_id=job.id, seq_no=11).first()
    box12 = db.query(FgBox).filter_by(job_card_id=job.id, seq_no=12).first()
    assert box11.status == "VOID"
    assert box12 is not None
    assert box12.status == "PACKED"
    assert box12.is_part is True
    assert box12.qty == 300


def test_dispatched_box_hard_blocks_reduction_and_bundled_multistage_edit_succeeds(prod_env):
    from src.entry_models import InputAllocation

    jce, db, job, w_entry, o_entry, p_entry, boxes = prod_env

    # Mark first 10 boxes (5,000 pcs) as DISPATCHED -> reducing Process to 4,800 MUST fail 409!
    for b in boxes[:10]:
        b.status = "DISPATCHED"
        b.dispatch_id = uuid.uuid4()
    db.commit()

    with pytest.raises(HTTPException) as exc_disp:
        jce.preview_job_card_edit(
            job.id,
            jce.EditPreviewInput(patches=[jce.EntryPatchInput(entry_id=p_entry.id, expected_version=p_entry.row_version, produced=4800, accepted=4800)]),
            db=db, plant=PLANT, user=OWNER,
        )
    assert exc_disp.value.status_code == 409
    assert "DISPATCHED" in str(exc_disp.value.detail)

    # Reducing Winder alone from 550 -> 500 without Oven MUST fail 409 advising to bundle Oven!
    with pytest.raises(HTTPException) as exc_up:
        jce.preview_job_card_edit(
            job.id,
            jce.EditPreviewInput(patches=[jce.EntryPatchInput(entry_id=w_entry.id, expected_version=w_entry.row_version, produced=510, accepted=500)]),
            db=db, plant=PLANT, user=OWNER,
        )
    assert exc_up.value.status_code == 409
    assert "Bundle an Oven" in str(exc_up.value.detail)

    # Decision 3: Bundle Winder (500) + Oven (500) + Process (5000, still >= 5000 dispatched!) in ONE atomic request -> SUCCEEDS!
    bundle = [
        jce.EntryPatchInput(entry_id=w_entry.id, expected_version=w_entry.row_version, produced=510, accepted=500),
        jce.EntryPatchInput(entry_id=o_entry.id, expected_version=o_entry.row_version, input_quantity=500, produced=500, accepted=500),
        jce.EntryPatchInput(entry_id=p_entry.id, expected_version=p_entry.row_version, input_quantity=500, produced=5000, accepted=5000),
    ]
    res = jce.create_job_card_edit_request(
        job.id,
        jce.CreateEditRequestInput(patches=bundle, reason_note="Bundled fix across Winder->Oven->Process", apply_immediately=True),
        db=db, plant=PLANT, user=OWNER,
    )
    assert res["applied"] is True
    assert res["request"]["stages"] == ["WINDER", "OVEN", "PROCESS"]
    alloc_wo = db.query(InputAllocation).filter_by(source_entry_id=w_entry.id, consumer_entry_id=o_entry.id).first()
    alloc_op = db.query(InputAllocation).filter_by(source_entry_id=o_entry.id, consumer_entry_id=p_entry.id).first()
    assert alloc_wo.quantity == 500
    assert alloc_op.quantity == 500
