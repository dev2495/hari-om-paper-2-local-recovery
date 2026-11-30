"""30 Nov 2026 Reports R4: GET /supplier-report/feed, one plant's supplier figures for Suppliers & paper.

Read-only. The analytics ``/reports/suppliers`` answer calls it once per plant (side by side, cached two
minutes) and adds the plants up. The rules are in ``services/supplier_report.py``.
"""
from __future__ import annotations

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..database import get_db
from ..services import open_orders
from ..services.supplier_report import month_key, supplier_feed
from ..utils.auth import authorized_plant_ids, get_current_plant_scope, require_role

router = APIRouter(prefix="/supplier-report", tags=["inventory-supplier-report"])

SUPPLIER_REPORT_ROLES = ["Owner", "Admin", "PlantManager", "Store", "Purchase", "QC", "InwardQC", "Planner"]


@router.get("/feed")
def supplier_report_feed(
    date_from: date = Query(...),
    date_to: date = Query(...),
    db: Session = Depends(get_db),
    plant_scope: dict = Depends(get_current_plant_scope),
    current_user: dict = Depends(require_role(SUPPLIER_REPORT_ROLES)),
):
    if date_to < date_from:
        raise HTTPException(status_code=422, detail="The period end is before its start")
    plants = authorized_plant_ids(plant_scope)
    if len(plants) != 1:
        raise HTTPException(status_code=400, detail="Ask one plant at a time (the report adds the plants up)")
    plant_id = plants[0]
    try:
        try:
            on_time = open_orders.vendor_on_time(db, plant_id, month_key(date_from), month_key(date_to))
        except HTTPException:
            on_time = None
        return supplier_feed(db, plant_id, date_from, date_to, on_time)
    finally:
        db.rollback()  # read-only: never leave a transaction open on the pooled connection
