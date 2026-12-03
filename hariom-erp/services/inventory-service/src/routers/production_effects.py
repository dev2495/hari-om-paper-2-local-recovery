"""Narrow inventory effects of authenticated production outbox commands.

Includes:
- Production job QC hold / release on FG batches
- Durable idempotent packing material auto-consumption at the Process / box-pack step
  (Box in PCS with per-box weight recorded; Plastic, Fadda, and all other packing in KG via pcs × unit_weight_kg)
- Durable reversal when a box is voided or Process is reopened.
"""
from __future__ import annotations

import json
import uuid
from datetime import date, datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import (
    InventoryQualityHold,
    ItemMaster,
    ReferenceType,
    StockBatch,
    StockTransaction,
    TransactionType,
)
from ..services.books import ist_today
from ..utils.auth import get_current_plant, get_current_user

router = APIRouter(prefix="/inventory/production-effects", tags=["production effects"])


def _assert_production_effects_actor(user: dict) -> None:
    if user.get("service") != "production-effects" or "ProductionEffects" not in user.get("roles", []):
        raise HTTPException(403, "Production service identity required")


class HoldInput(BaseModel):
    job_card_id: uuid.UUID
    effect_key: str = Field(min_length=8, max_length=180)


@router.post("/hold")
def hold_production_stock(
    payload: HoldInput,
    db: Session = Depends(get_db),
    plant: str = Depends(get_current_plant),
    user: dict = Depends(get_current_user),
):
    return set_production_hold(payload, db, plant, user, True)


@router.post("/release")
def release_production_stock(
    payload: HoldInput,
    db: Session = Depends(get_db),
    plant: str = Depends(get_current_plant),
    user: dict = Depends(get_current_user),
):
    return set_production_hold(payload, db, plant, user, False)


def set_production_hold(payload, db, plant, user, held):
    _assert_production_effects_actor(user)
    batches = (
        db.query(StockBatch)
        .join(StockTransaction, StockTransaction.batch_id == StockBatch.id)
        .filter(
            StockBatch.plant_id == plant,
            StockTransaction.reference_id == payload.job_card_id,
            StockTransaction.reference_type == ReferenceType.PRODUCTION_JOB,
        )
        .with_for_update(of=StockBatch)
        .all()
    )
    for batch in batches:
        own = (
            db.query(InventoryQualityHold)
            .filter_by(plant_id=plant, entity_id=batch.id, hold_kind="PRODUCTION_JOB", status="HOLD")
            .first()
        )
        if held:
            if not own:
                quantity = max(
                    0,
                    float(
                        db.query(func.coalesce(func.sum(StockTransaction.qty_change), 0))
                        .filter_by(batch_id=batch.id, plant_id=plant)
                        .scalar()
                    ),
                )
                own = InventoryQualityHold(
                    plant_id=plant,
                    entity_type="BATCH",
                    entity_id=batch.id,
                    quantity=quantity,
                    hold_kind="PRODUCTION_JOB",
                    created_by=user["sub"],
                    reason=json.dumps({"job_card_id": str(payload.job_card_id), "prior_status": batch.stock_status}),
                    status="HOLD",
                )
                db.add(own)
            if batch.stock_status in ("UNRESTRICTED", "WIP", "DISPATCH_STAGING", "CONCESSION"):
                batch.stock_status = "QC_HOLD"
        elif own:
            own.status = "RELEASED"
            own.released_by = user["sub"]
            own.released_at = datetime.utcnow()
            others = (
                db.query(InventoryQualityHold)
                .filter(
                    InventoryQualityHold.plant_id == plant,
                    InventoryQualityHold.entity_id == batch.id,
                    InventoryQualityHold.status == "HOLD",
                    InventoryQualityHold.id != own.id,
                )
                .count()
            )
            if not others and batch.stock_status == "QC_HOLD":
                batch.stock_status = json.loads(own.reason).get("prior_status", "UNRESTRICTED")
    db.commit()
    return {"affected_batches": len(batches), "effect_key": payload.effect_key}


# ── Packing Auto-Consumption at Process Step ──────────────────────────────────────────────────

class PackagingConsumeLine(BaseModel):
    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)

    kind: str = Field(min_length=1, max_length=20)  # BOX | PLASTIC | FADDA
    item_code: str = Field(min_length=1, max_length=80)
    uom: str = Field(default="KG", max_length=12)
    qty: float = Field(gt=0)
    pieces: float = Field(gt=0)
    unit_weight_kg: Optional[float] = Field(default=None, gt=0)
    total_weight_kg: Optional[float] = Field(default=None, gt=0)


class PackagingConsumeInput(BaseModel):
    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)

    effect_key: str = Field(min_length=8, max_length=180)
    job_card_id: uuid.UUID
    job_card_no: Optional[str] = Field(default=None, max_length=80)
    box_id: Optional[uuid.UUID] = None
    box_code: Optional[str] = Field(default=None, max_length=80)
    effective_date: Optional[date] = None
    lines: list[PackagingConsumeLine] = Field(min_length=1, max_length=50)


class PackagingReverseInput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    job_card_id: uuid.UUID
    original_effect_key: str = Field(min_length=8, max_length=180)
    reversal_key: str = Field(min_length=8, max_length=180)
    effective_date: Optional[date] = None
    reason: Optional[str] = Field(default=None, max_length=500)


class FgBoxReverseInput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    job_card_id: uuid.UUID
    box_id: uuid.UUID
    box_code: Optional[str] = Field(default=None, max_length=80)
    inventory_batch_id: Optional[uuid.UUID] = None
    reversal_key: str = Field(min_length=8, max_length=180)
    effective_date: Optional[date] = None
    reason: Optional[str] = Field(default=None, max_length=500)


def _auto_pkg_prefix(effect_key: str) -> str:
    return f"PKG:{effect_key}:"


@router.post("/consume-packaging")
def consume_packaging_for_box(
    payload: PackagingConsumeInput,
    db: Session = Depends(get_db),
    plant: str = Depends(get_current_plant),
    user: dict = Depends(get_current_user),
):
    """Idempotently auto-consume Box (PCS), Plastic (KG), and Fadda (KG) when a box is packed at Process.

    FIFO-deducts from UNRESTRICTED stock batches. If physical store stock is temporarily short,
    never blocks the floor: consumes all available FIFO stock and records an explicit shortfall
    backflush transaction so book stock and month-end reconciliation remain exact.
    """
    _assert_production_effects_actor(user)
    prefix = _auto_pkg_prefix(payload.effect_key)
    from ..services.packing_settings import packing_auto_consume_on

    if not packing_auto_consume_on(db, plant):
        # Switch OFF (System › Plants): the store issues packing by hand and theory meets it.
        return {"idempotent": False, "skipped": "AUTO_CONSUME_OFF", "effect_key": payload.effect_key, "posted_lines": 0}
    already = (
        db.query(StockTransaction)
        .filter(
            StockTransaction.plant_id == str(plant),
            StockTransaction.external_ref.like(f"{prefix}%"),
            StockTransaction.transaction_type == TransactionType.ISSUE_PRODUCTION,
        )
        .all()
    )
    if already:
        return {
            "idempotent": True,
            "effect_key": payload.effect_key,
            "transactions": [str(tx.id) for tx in already],
            "posted_lines": len(already),
        }

    eff_day = payload.effective_date or ist_today()
    items_by_code = {
        str(row.item_code or "").strip().upper(): row
        for row in db.query(ItemMaster)
        .filter(ItemMaster.plant_id == str(plant), ItemMaster.active == "true")
        .all()
    }

    posted: list[dict[str, Any]] = []
    warnings: list[str] = []
    tx_index = 0

    for line in payload.lines:
        code = str(line.item_code or "").strip().upper()
        item = items_by_code.get(code)
        if item is None:
            warnings.append(f"{line.kind} {code} has no active stock item in inventory; skipped")
            continue

        item_uom = str(getattr(item.uom, "value", item.uom) or "PCS").upper()
        if item_uom == "KG":
            if line.unit_weight_kg and line.unit_weight_kg > 0:
                consume_qty = round(float(line.pieces) * float(line.unit_weight_kg), 6)
            elif str(line.uom or "").upper() == "KG":
                consume_qty = round(float(line.qty), 6)
            else:
                warnings.append(f"{code} is stocked in KG but has no per-piece weight; skipped auto-deduction")
                continue
        else:
            consume_qty = round(float(line.pieces), 6)

        if consume_qty <= 0:
            continue

        # Lock cleared batches FIFO (oldest first).
        batches = (
            db.query(StockBatch)
            .filter(
                StockBatch.item_id == item.id,
                StockBatch.plant_id == str(plant),
                StockBatch.stock_status.in_(("UNRESTRICTED", "WIP")),
            )
            .order_by(StockBatch.created_at.asc())
            .with_for_update()
            .populate_existing()
            .all()
        )
        balances = {}
        if batches:
            balances = {
                bid: float(bal or 0.0)
                for bid, bal in db.query(StockTransaction.batch_id, func.sum(StockTransaction.qty_change))
                .filter(StockTransaction.batch_id.in_([b.id for b in batches]))
                .group_by(StockTransaction.batch_id)
                .all()
            }

        remaining = consume_qty
        base_meta = {
            "source": "AUTO_PACKING_CONSUMPTION",
            "destination": "FLOOR",
            "reason_code": "AUTO_PACKING_CONSUMPTION",
            "effect_key": payload.effect_key,
            "job_card_id": str(payload.job_card_id),
            "job_card_no": payload.job_card_no,
            "box_id": str(payload.box_id) if payload.box_id else None,
            "box_code": payload.box_code,
            "packing_kind": line.kind.upper(),
            "pieces": float(line.pieces),
            "unit_weight_kg": float(line.unit_weight_kg) if line.unit_weight_kg else None,
            "total_weight_kg": float(line.total_weight_kg) if line.total_weight_kg else (round(float(line.pieces) * float(line.unit_weight_kg), 6) if line.unit_weight_kg else None),
            "uom": item_uom,
            "issued_by": user.get("sub"),
        }

        for batch in batches:
            if remaining <= 1e-9:
                break
            avail = float(balances.get(batch.id) or 0.0)
            if avail <= 1e-9:
                continue
            take = round(min(remaining, avail), 6)
            tx_index += 1
            tx = StockTransaction(
                item_id=item.id,
                batch_id=batch.id,
                transaction_type=TransactionType.ISSUE_PRODUCTION,
                qty_change=-take,
                reference_type=ReferenceType.PRODUCTION_JOB,
                reference_id=payload.job_card_id,
                plant_id=str(plant),
                location_id=batch.location_id,
                stock_status=batch.stock_status,
                effective_date=eff_day,
                external_ref=f"{prefix}{tx_index}"[:120],
                movement_metadata={**base_meta, "shortfall_backflush": False},
            )
            db.add(tx)
            remaining = round(remaining - take, 6)
            posted.append({"item_code": code, "batch_id": str(batch.id), "qty": take, "uom": item_uom, "shortfall": False})

        if remaining > 1e-6:
            # Backflush remaining shortfall onto latest batch (or item level) without blocking Process close.
            fallback_batch = batches[-1] if batches else None
            tx_index += 1
            tx = StockTransaction(
                item_id=item.id,
                batch_id=fallback_batch.id if fallback_batch else None,
                transaction_type=TransactionType.ISSUE_PRODUCTION,
                qty_change=-remaining,
                reference_type=ReferenceType.PRODUCTION_JOB,
                reference_id=payload.job_card_id,
                plant_id=str(plant),
                location_id=fallback_batch.location_id if fallback_batch else None,
                stock_status=fallback_batch.stock_status if fallback_batch else "UNRESTRICTED",
                effective_date=eff_day,
                external_ref=f"{prefix}{tx_index}"[:120],
                movement_metadata={**base_meta, "shortfall_backflush": True},
            )
            db.add(tx)
            warnings.append(f"{code}: auto-consumed {remaining:g} {item_uom} as backflush shortfall (store stock was low)")
            posted.append({"item_code": code, "batch_id": str(fallback_batch.id) if fallback_batch else None, "qty": remaining, "uom": item_uom, "shortfall": True})

    db.commit()
    return {
        "idempotent": False,
        "effect_key": payload.effect_key,
        "posted_lines": len(posted),
        "posted": posted,
        "warnings": warnings,
    }


@router.post("/reverse-packaging")
def reverse_packaging_for_box(
    payload: PackagingReverseInput,
    db: Session = Depends(get_db),
    plant: str = Depends(get_current_plant),
    user: dict = Depends(get_current_user),
):
    """Idempotently reverse a previously auto-consumed packing effect (e.g. when a box is voided)."""
    _assert_production_effects_actor(user)
    rev_prefix = f"PKGREV:{payload.reversal_key}:"
    existing = (
        db.query(StockTransaction)
        .filter(
            StockTransaction.plant_id == str(plant),
            StockTransaction.external_ref.like(f"{rev_prefix}%"),
        )
        .all()
    )
    if existing:
        return {"idempotent": True, "reversed_lines": len(existing)}

    orig_prefix = _auto_pkg_prefix(payload.original_effect_key)
    originals = (
        db.query(StockTransaction)
        .filter(
            StockTransaction.plant_id == str(plant),
            StockTransaction.external_ref.like(f"{orig_prefix}%"),
            StockTransaction.transaction_type == TransactionType.ISSUE_PRODUCTION,
        )
        .all()
    )
    reversed_summary: list[dict[str, Any]] = []
    for idx, orig in enumerate(originals, start=1):
        # Post on the original box's effective_date (never drifting to next month) and as positive
        # ISSUE_PRODUCTION so book_period subtracts it from `issued` (Floor Gap) instead of
        # polluting `corrections` (Store Gap).
        eff_day = orig.effective_date or payload.effective_date or ist_today()
        restore_qty = abs(float(orig.qty_change or 0.0))
        if restore_qty <= 1e-9:
            continue
        db.add(
            StockTransaction(
                item_id=orig.item_id,
                batch_id=orig.batch_id,
                transaction_type=TransactionType.ISSUE_PRODUCTION,
                qty_change=restore_qty,
                reference_type=ReferenceType.PRODUCTION_JOB,
                reference_id=payload.job_card_id,
                plant_id=str(plant),
                location_id=orig.location_id,
                stock_status=orig.stock_status,
                effective_date=eff_day,
                external_ref=f"{rev_prefix}{idx}"[:120],
                movement_metadata={
                    "source": "AUTO_PACKING_REVERSAL",
                    "packing_reversal": True,
                    "original_effect_key": payload.original_effect_key,
                    "original_tx_id": str(orig.id),
                    "reason": payload.reason or "Box voided / Job card log edited",
                    "reversed_by": user.get("sub"),
                },
            )
        )
        reversed_summary.append({
            "item_id": str(orig.item_id),
            "batch_id": str(orig.batch_id) if orig.batch_id else None,
            "qty_restored": restore_qty,
            "effective_date": eff_day.isoformat(),
        })
    db.commit()
    return {"idempotent": False, "reversed_lines": len(reversed_summary), "reversed": reversed_summary}


@router.post("/reverse-fg-box")
def reverse_fg_box_inward(
    payload: FgBoxReverseInput,
    db: Session = Depends(get_db),
    plant: str = Depends(get_current_plant),
    user: dict = Depends(get_current_user),
):
    """Idempotently reverse an un-dispatched FG box inward batch when a box is voided via an Owner-approved log edit."""
    _assert_production_effects_actor(user)
    rev_ref = f"FGREV:{payload.reversal_key}"[:120]
    existing = (
        db.query(StockTransaction)
        .filter(
            StockTransaction.plant_id == str(plant),
            StockTransaction.external_ref == rev_ref,
        )
        .first()
    )
    if existing:
        return {
            "idempotent": True,
            "reversed_qty": abs(float(existing.qty_change or 0.0)),
            "batch_id": str(existing.batch_id) if existing.batch_id else None,
            "transaction_id": str(existing.id),
        }

    orig_ref = f"FG-BOX-{payload.box_id}"
    orig = (
        db.query(StockTransaction)
        .filter(
            StockTransaction.plant_id == str(plant),
            StockTransaction.external_ref == orig_ref,
            StockTransaction.transaction_type == TransactionType.FG_INWARD,
        )
        .first()
    )
    if orig is None and payload.inventory_batch_id is not None:
        orig = (
            db.query(StockTransaction)
            .filter(
                StockTransaction.plant_id == str(plant),
                StockTransaction.batch_id == payload.inventory_batch_id,
                StockTransaction.transaction_type == TransactionType.FG_INWARD,
            )
            .first()
        )
    if orig is None:
        # Box FG batch was never inwarded into inventory (e.g. still PENDING when voided): clean no-op.
        return {"idempotent": False, "reversed_qty": 0.0, "batch_id": None, "skipped": True}

    batch = (
        db.query(StockBatch)
        .filter(StockBatch.id == orig.batch_id, StockBatch.plant_id == str(plant))
        .with_for_update()
        .first()
    ) if orig.batch_id else None

    orig_qty = abs(float(orig.qty_change or 0.0))
    if batch is not None:
        dispatched = (
            db.query(StockTransaction)
            .filter(
                StockTransaction.plant_id == str(plant),
                StockTransaction.batch_id == batch.id,
                StockTransaction.transaction_type == TransactionType.DISPATCH,
            )
            .first()
        )
        if dispatched is not None:
            raise HTTPException(
                status_code=409,
                detail=f"FG box {payload.box_code or batch.batch_no} has already been dispatched and cannot be reversed here.",
            )
        current_bal = float(
            db.query(func.coalesce(func.sum(StockTransaction.qty_change), 0.0))
            .filter(StockTransaction.batch_id == batch.id, StockTransaction.plant_id == str(plant))
            .scalar()
            or 0.0
        )
        if current_bal < orig_qty - 1e-6:
            raise HTTPException(
                status_code=409,
                detail=f"FG box {payload.box_code or batch.batch_no} has balance {current_bal:g} (expected {orig_qty:g}); cannot reverse cleanly.",
            )

    eff_day = orig.effective_date or payload.effective_date or ist_today()
    rev_tx = StockTransaction(
        item_id=orig.item_id,
        batch_id=orig.batch_id,
        transaction_type=TransactionType.ADJUSTMENT,
        qty_change=-orig_qty,
        reference_type=ReferenceType.PRODUCTION_JOB,
        reference_id=payload.job_card_id,
        plant_id=str(plant),
        location_id=orig.location_id,
        stock_status="SCRAP",
        effective_date=eff_day,
        external_ref=rev_ref,
        movement_metadata={
            "source": "FG_BOX_REVERSAL",
            "box_id": str(payload.box_id),
            "box_code": payload.box_code or (batch.batch_no if batch else None),
            "original_tx_id": str(orig.id),
            "reason": payload.reason or "Box voided via Owner-approved Job Card edit",
            "reversed_by": user.get("sub"),
        },
    )
    db.add(rev_tx)
    if batch is not None:
        batch.stock_status = "SCRAP"
    db.commit()
    db.refresh(rev_tx)
    return {
        "idempotent": False,
        "reversed_qty": orig_qty,
        "batch_id": str(orig.batch_id) if orig.batch_id else None,
        "transaction_id": str(rev_tx.id),
        "effective_date": eff_day.isoformat(),
    }
