"""30 Nov: the Stock balances register, one read-only call (registered under /api/inventory)."""
import os

from fastapi import APIRouter, Depends, Request

from src.middleware.auth import get_token
from src.services.http_client import proxy_to_service

router = APIRouter()
INVENTORY_SERVICE_URL = os.getenv("INVENTORY_SERVICE_URL", "http://127.0.0.1:18005")


@router.get("/stock/balances-register")
async def get_balances_register(request: Request, token: str = Depends(get_token)):
    # X-Plant-ID and ?item_id / moves_from / moves_to are forwarded as they came; the service scopes and computes.
    return await proxy_to_service(INVENTORY_SERVICE_URL, "/stock/balances-register", request, token)
