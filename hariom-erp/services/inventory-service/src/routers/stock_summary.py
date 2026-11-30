"""30 Nov Stream E: GET /stock/summary, every figure of the Stock overview in one read-only call.

Plant-scoped like the other inventory reads: one plant, or for Owner/Admin on "All plants" the allowed
plants added up with a per-plant breakdown. ``sections`` (comma list) limits the work to some blocks, e.g.
analytics asks ``sections=value,low_stock`` per plant. The rules are in ``services/stock_summary.py``.
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..database import get_db
from ..services.stock_summary import build_stock_summary, parse_sections
from ..utils.auth import authorized_plant_ids, get_current_plant_scope, get_current_user

router = APIRouter(prefix="/stock", tags=["inventory-stock-summary"])


@router.get("/summary")
def stock_summary(
    sections: Optional[str] = Query(default=None, description="Comma list of blocks, e.g. value,low_stock; empty = all"),
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(get_current_user),
):
    plants = authorized_plant_ids(plant_scope)
    try:
        return build_stock_summary(
            db,
            plants,
            scope_all=bool(plant_scope.get("scope_all")),
            sections=parse_sections(sections),
        )
    finally:
        # Read-only: never leave a transaction open on the pooled connection.
        db.rollback()
