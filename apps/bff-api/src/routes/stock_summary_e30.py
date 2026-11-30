"""30 Nov Stream E: the Stock overview summary, one read-only call (registered under /api/inventory)."""
import os

from fastapi import APIRouter, Depends, Request

from src.middleware.auth import get_token
from src.services.http_client import proxy_to_service

router = APIRouter()
INVENTORY_SERVICE_URL = os.getenv("INVENTORY_SERVICE_URL", "http://127.0.0.1:18005")


@router.get("/stock/summary")
async def get_stock_summary(request: Request, token: str = Depends(get_token)):
    # X-Plant-ID and ?sections=… are forwarded as they came; the service scopes and computes.
    return await proxy_to_service(INVENTORY_SERVICE_URL, "/stock/summary", request, token)
