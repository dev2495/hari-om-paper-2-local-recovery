"""30 Nov: GET /stock/balances-register, the Stores › Stock balances page in one read-only call.

Plant-scoped like ``/stock/summary`` (one plant, or Owner/Admin on "All plants": every allowed plant's rows,
each with its plant). ``item_id`` returns only that item's drawer detail (reels / lots and movements).
``moves_from`` / ``moves_to`` (IST days) set the movement window, default the last 30 days.
The rules are in ``services/stock_register.py``.
"""
from __future__ import annotations

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..database import get_db
from ..services.stock_register import build_balances_register
from ..utils.auth import authorized_plant_ids, get_current_plant_scope, get_current_user

router = APIRouter(prefix="/stock", tags=["inventory-stock-register"])


@router.get("/balances-register")
def balances_register(
    item_id: Optional[str] = Query(default=None, description="Only this item's drawer detail"),
    moves_from: Optional[date] = Query(default=None, description="First day of the movement window (IST)"),
    moves_to: Optional[date] = Query(default=None, description="Last day of the movement window (IST)"),
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(get_current_user),
):
    plants = authorized_plant_ids(plant_scope)
    try:
        return build_balances_register(
            db,
            plants,
            scope_all=bool(plant_scope.get("scope_all")),
            item_id=item_id,
            moves_from=moves_from,
            moves_to=moves_to,
        )
    finally:
        # Read-only: never leave a transaction open on the pooled connection.
        db.rollback()
