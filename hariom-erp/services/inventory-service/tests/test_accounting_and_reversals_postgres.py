"""Real PostgreSQL tests for Phase 1 inventory accounting & reversal fixes:
1. reverse-packaging posts positive ISSUE_PRODUCTION on the original box date (never ist_today),
   reducing `issued` (Floor Gap) while keeping `corrections` (Store Gap) = 0 and all 4 book checks green.
2. reverse-fg-box reverses un-dispatched FG box batches idempotently and hard-blocks (409) DISPATCHED boxes.
3. /reel-issues/by-weight cleanly delegates FIFO kg issues for BULK parchment items.
4. scrap_tool posts paired -1 PCS StockTransaction so StockBatch stays synced with active ToolAssets.
"""
import os
import uuid
from datetime import date, datetime

import pytest
from fastapi import HTTPException

pytestmark = pytest.mark.skipif("hariom_nverify" not in os.getenv("DATABASE_URL", ""), reason="disposable database only")

PLANT = "00000000-0000-0000-0000-0000000000a1"
PROD_EFFECTS_USER = {"sub": "production-completion-worker", "service": "production-effects", "roles": ["ProductionEffects"], "allowed_plants": [PLANT]}
STORE_USER = {"sub": "store-tester", "roles": ["Store", "Owner"], "allowed_plants": [PLANT], "token": ""}


@pytest.fixture
def inv_db():
    from src.database import SessionLocal
    from src.main import app  # noqa: F401  ensures tables exist

    db = SessionLocal()
    yield db
    db.rollback()
    db.close()


def _make_location(db, code_suffix: str):
    from src.models import InventoryLocation

    loc = InventoryLocation(
        plant_id=PLANT,
        code=f"TST-{code_suffix}"[:30],
        name=f"Test Rack {code_suffix}",
        warehouse="MAIN",
        zone="A",
        bin=code_suffix[:6],
        purpose="RM_STORE",
        active="true",
    )
    db.add(loc)
    db.flush()
    return loc


def test_reverse_packaging_preserves_original_date_and_reduces_issued_not_corrections(inv_db, monkeypatch):
    from src.models import ItemMaster, ItemType, ReferenceType, StockBatch, StockTransaction, TrackingMode, TransactionType
    from src.routers import production_effects as pe
    from src.services import packing_settings
    from src.services.stock_control import book_period

    monkeypatch.setattr(pe, "ist_today", lambda: date(2026, 12, 20))
    monkeypatch.setattr(packing_settings, "packing_auto_consume_on", lambda db, plant: True)
    loc = _make_location(inv_db, uuid.uuid4().hex[:6])
    item = ItemMaster(
        plant_id=PLANT,
        item_code=f"BOX-TST-{uuid.uuid4().hex[:6].upper()}",
        name="Test 3-Ply Box",
        type=ItemType.PACKAGING,
        tracking_mode=TrackingMode.BULK,
        uom="PCS",
        active="true",
    )
    inv_db.add(item)
    inv_db.flush()

    batch = StockBatch(
        plant_id=PLANT,
        item_id=item.id,
        batch_no=f"B-{uuid.uuid4().hex[:8]}",
        received_qty=50.0,
        location_id=loc.id,
        stock_status="UNRESTRICTED",
    )
    inv_db.add(batch)
    inv_db.flush()

    orig_day = date(2026, 11, 25)
    inv_db.add(
        StockTransaction(
            plant_id=PLANT,
            item_id=item.id,
            batch_id=batch.id,
            location_id=loc.id,
            stock_status="UNRESTRICTED",
            transaction_type=TransactionType.INWARD,
            qty_change=50.0,
            reference_type=ReferenceType.PURCHASE,
            reference_id=uuid.uuid4(),
            effective_date=date(2026, 11, 10),
        )
    )
    inv_db.commit()

    job_id = uuid.uuid4()
    box_id = uuid.uuid4()
    eff_key = f"{job_id}:BOX:{box_id}:box_packaging_consume"

    res_consume = pe.consume_packaging_for_box(
        pe.PackagingConsumeInput(
            effect_key=eff_key,
            job_card_id=job_id,
            job_card_no="JC-TEST-01",
            box_id=box_id,
            box_code="BTEST-001",
            effective_date=orig_day,
            lines=[pe.PackagingConsumeLine(kind="BOX", item_code=item.item_code, uom="PCS", qty=1.0, pieces=1.0)],
        ),
        db=inv_db,
        plant=PLANT,
        user=PROD_EFFECTS_USER,
    )
    assert res_consume["posted_lines"] == 1

    # Reverse on a later month (Dec 20): MUST land on Nov 25 and reduce `issued`, NOT pollute `corrections`!
    rev_key = f"rev-{uuid.uuid4().hex[:10]}"
    res_rev = pe.reverse_packaging_for_box(
        pe.PackagingReverseInput(
            job_card_id=job_id,
            original_effect_key=eff_key,
            reversal_key=rev_key,
            reason="Owner-approved log edit voided box",
        ),
        db=inv_db,
        plant=PLANT,
        user=PROD_EFFECTS_USER,
    )
    assert res_rev["idempotent"] is False
    assert res_rev["reversed_lines"] == 1
    assert res_rev["reversed"][0]["effective_date"] == orig_day.isoformat()

    # Idempotent replay does not double-post
    res_rev2 = pe.reverse_packaging_for_box(
        pe.PackagingReverseInput(job_card_id=job_id, original_effect_key=eff_key, reversal_key=rev_key),
        db=inv_db,
        plant=PLANT,
        user=PROD_EFFECTS_USER,
    )
    assert res_rev2["idempotent"] is True

    # Verify Store Book for November: issued == 0, corrections == 0, closing == 50, identity_ok == True!
    nov_book = book_period(inv_db, PLANT, date(2026, 11, 1), date(2026, 11, 30), item_ids=[str(item.id)])
    row = next(r for r in nov_book["items"] if r["item_id"] == str(item.id))
    assert row["received"] == 50.0
    assert row["issued"] == 0.0
    assert row["corrections"] == 0.0
    assert row["closing"] == 50.0
    assert row["identity_ok"] is True


def test_reverse_fg_box_works_for_undispatched_and_blocks_dispatched(inv_db):
    from sqlalchemy import func
    from src.models import ItemMaster, ItemType, ReferenceType, StockBatch, StockTransaction, TrackingMode, TransactionType
    from src.routers import production_effects as pe

    loc = _make_location(inv_db, uuid.uuid4().hex[:6])
    fg_item = ItemMaster(
        plant_id=PLANT,
        item_code=f"FG-TST-{uuid.uuid4().hex[:6].upper()}",
        name="Test Tube FG",
        type=ItemType.FINISHED_GOOD,
        tracking_mode=TrackingMode.BULK,
        uom="PCS",
        active="true",
    )
    inv_db.add(fg_item)
    inv_db.flush()

    job_id = uuid.uuid4()
    box1_id = uuid.uuid4()
    b1 = StockBatch(plant_id=PLANT, item_id=fg_item.id, batch_no=f"BTST1-{uuid.uuid4().hex[:5]}", received_qty=500.0, location_id=loc.id, stock_status="UNRESTRICTED")
    inv_db.add(b1)
    inv_db.flush()
    inv_db.add(
        StockTransaction(
            plant_id=PLANT,
            item_id=fg_item.id,
            batch_id=b1.id,
            location_id=loc.id,
            stock_status="UNRESTRICTED",
            transaction_type=TransactionType.FG_INWARD,
            qty_change=500.0,
            reference_type=ReferenceType.PRODUCTION_JOB,
            reference_id=job_id,
            effective_date=date(2026, 12, 1),
            external_ref=f"FG-BOX-{box1_id}",
        )
    )
    inv_db.commit()

    rev_key = f"fgrev-{uuid.uuid4().hex[:10]}"
    out = pe.reverse_fg_box_inward(
        pe.FgBoxReverseInput(job_card_id=job_id, box_id=box1_id, box_code=b1.batch_no, inventory_batch_id=b1.id, reversal_key=rev_key),
        db=inv_db,
        plant=PLANT,
        user=PROD_EFFECTS_USER,
    )
    assert out["idempotent"] is False
    assert out["reversed_qty"] == 500.0
    bal = float(inv_db.query(func.coalesce(func.sum(StockTransaction.qty_change), 0.0)).filter_by(batch_id=b1.id).scalar())
    assert abs(bal) < 1e-6

    # Box 2 already DISPATCHED -> must return 409 Conflict!
    box2_id = uuid.uuid4()
    b2 = StockBatch(plant_id=PLANT, item_id=fg_item.id, batch_no=f"BTST2-{uuid.uuid4().hex[:5]}", received_qty=500.0, location_id=loc.id, stock_status="UNRESTRICTED")
    inv_db.add(b2)
    inv_db.flush()
    inv_db.add(
        StockTransaction(
            plant_id=PLANT, item_id=fg_item.id, batch_id=b2.id, location_id=loc.id, stock_status="UNRESTRICTED",
            transaction_type=TransactionType.FG_INWARD, qty_change=500.0, reference_type=ReferenceType.PRODUCTION_JOB,
            reference_id=job_id, effective_date=date(2026, 12, 1), external_ref=f"FG-BOX-{box2_id}",
        )
    )
    inv_db.add(
        StockTransaction(
            plant_id=PLANT, item_id=fg_item.id, batch_id=b2.id, location_id=loc.id, stock_status="UNRESTRICTED",
            transaction_type=TransactionType.DISPATCH, qty_change=-500.0, reference_type=ReferenceType.DISPATCH,
            reference_id=uuid.uuid4(), effective_date=date(2026, 12, 2),
        )
    )
    inv_db.commit()

    with pytest.raises(HTTPException) as exc:
        pe.reverse_fg_box_inward(
            pe.FgBoxReverseInput(job_card_id=job_id, box_id=box2_id, box_code=b2.batch_no, inventory_batch_id=b2.id, reversal_key=f"fgrev2-{uuid.uuid4().hex[:8]}"),
            db=inv_db,
            plant=PLANT,
            user=PROD_EFFECTS_USER,
        )
    assert exc.value.status_code == 409


def test_by_weight_delegates_cleanly_for_bulk_parchment(inv_db):
    from src.models import ItemMaster, ItemType, ReferenceType, StockBatch, StockTransaction, TrackingMode, TransactionType
    from src.routers import reel_issues as ri

    loc = _make_location(inv_db, uuid.uuid4().hex[:6])
    parch = ItemMaster(
        plant_id=PLANT,
        item_code=f"PARCH-RED-{uuid.uuid4().hex[:5].upper()}",
        name="Parchment Red · TestVendor",
        type=ItemType.PARCHMENT,
        tracking_mode=TrackingMode.BULK,
        uom="KG",
        active="true",
    )
    inv_db.add(parch)
    inv_db.flush()
    batch = StockBatch(plant_id=PLANT, item_id=parch.id, batch_no=f"AIT-P-{uuid.uuid4().hex[:5]}", received_qty=120.0, location_id=loc.id, stock_status="UNRESTRICTED")
    inv_db.add(batch)
    inv_db.flush()
    inv_db.add(
        StockTransaction(
            plant_id=PLANT, item_id=parch.id, batch_id=batch.id, location_id=loc.id, stock_status="UNRESTRICTED",
            transaction_type=TransactionType.INWARD, qty_change=120.0, reference_type=ReferenceType.PURCHASE,
            reference_id=uuid.uuid4(), effective_date=date.today(),
        )
    )
    inv_db.commit()

    req_id = uuid.uuid4()
    res = ri.issue_parchment_by_weight(
        ri.WeightIssueCreate(item_id=parch.id, qty_kg=35.5, request_id=req_id, notes="Test bulk parchment"),
        db=inv_db,
        plant_id=PLANT,
        current_user=STORE_USER,
    )
    assert res["issued_kg"] == 35.5
    assert res["available_after_kg"] == 84.5
    assert res["idempotent"] is False

    # Replay is idempotent
    res2 = ri.issue_parchment_by_weight(
        ri.WeightIssueCreate(item_id=parch.id, qty_kg=35.5, request_id=req_id),
        db=inv_db,
        plant_id=PLANT,
        current_user=STORE_USER,
    )
    assert res2["idempotent"] is True
    assert res2["issued_kg"] == 35.5


def test_scrap_tool_deducts_stock_batch_balance(inv_db):
    from sqlalchemy import func
    from src.models import ItemMaster, ItemType, ReferenceType, StockBatch, StockTransaction, ToolAsset, TrackingMode, TransactionType
    from src.routers import tool_assets as ta

    loc = _make_location(inv_db, uuid.uuid4().hex[:6])
    code = f"TOOL-BLD-{uuid.uuid4().hex[:5].upper()}"
    item = ItemMaster(plant_id=PLANT, item_code=code, name="Slitter Blade", type=ItemType.TOOL, tracking_mode=TrackingMode.BULK, uom="PCS", active="true")
    inv_db.add(item)
    inv_db.flush()
    batch = StockBatch(plant_id=PLANT, item_id=item.id, batch_no=f"TB-{uuid.uuid4().hex[:6]}", received_qty=3.0, location_id=loc.id, stock_status="UNRESTRICTED")
    inv_db.add(batch)
    inv_db.flush()
    inv_db.add(
        StockTransaction(
            plant_id=PLANT, item_id=item.id, batch_id=batch.id, location_id=loc.id, stock_status="UNRESTRICTED",
            transaction_type=TransactionType.INWARD, qty_change=3.0, reference_type=ReferenceType.PURCHASE,
            reference_id=uuid.uuid4(), effective_date=date.today(),
        )
    )
    asset = ToolAsset(
        asset_no=f"TA-TST-{uuid.uuid4().hex[:6].upper()}",
        qr_value=f"hariom://tool/TA-{uuid.uuid4().hex[:6]}",
        category="BLADE",
        tool_definition_id=item.id,
        definition_name="Slitter Blade",
        attribute_snapshot={"item_code": code},
        status="AVAILABLE",
        location_id=loc.id,
        plant_id=PLANT,
    )
    inv_db.add(asset)
    inv_db.commit()

    ta.scrap_tool(str(asset.id), ta.ToolAction(notes="Worn out"), db=inv_db, plant_id=PLANT, current_user=STORE_USER)
    bal = float(inv_db.query(func.coalesce(func.sum(StockTransaction.qty_change), 0.0)).filter_by(batch_id=batch.id).scalar())
    assert bal == 2.0
