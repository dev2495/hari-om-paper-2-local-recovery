"""30 Nov 2026 Reports R4: Suppliers & paper. A thin proxy like routes/analytics_e30.py."""
import os

from fastapi import APIRouter, Depends, Request

from src.middleware.auth import get_token
from src.services.http_client import proxy_to_service

router = APIRouter()
ANALYTICS_SERVICE_URL = os.getenv("ANALYTICS_SERVICE_URL", "http://127.0.0.1:18007")
REPORT_TIMEOUT = float(os.getenv("BFF_REPORT_HTTP_TIMEOUT_SECONDS", "90"))


@router.get("/reports/suppliers")
async def get_suppliers_report(request: Request, token: str = Depends(get_token)):
    """Per supplier: paper received, first-pass QC, rejects, weight short, on time, ₹/kg; per grade; the reels."""
    return await proxy_to_service(ANALYTICS_SERVICE_URL, "/reports/suppliers", request, token, timeout=REPORT_TIMEOUT)
