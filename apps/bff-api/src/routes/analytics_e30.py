"""New analytics reports (30 Nov 2026, Stream E: real numbers). Thin proxies like routes/analytics.py."""
import os

from fastapi import APIRouter, Depends, Request

from src.middleware.auth import get_token
from src.services.http_client import proxy_to_service

router = APIRouter()
ANALYTICS_SERVICE_URL = os.getenv("ANALYTICS_SERVICE_URL", "http://127.0.0.1:18007")
REPORT_TIMEOUT = float(os.getenv("BFF_REPORT_HTTP_TIMEOUT_SECONDS", "90"))


@router.get("/reports/variance")
async def get_variance_report(request: Request, token: str = Depends(get_token)):
    """Material variance from the month-end close figures, with floor rejections by reason."""
    return await proxy_to_service(ANALYTICS_SERVICE_URL, "/reports/variance", request, token, timeout=REPORT_TIMEOUT)
