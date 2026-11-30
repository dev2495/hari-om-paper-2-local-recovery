"""My shortcuts and other per-login preferences (30 Nov 2026, plan section 11, Stream D).

Thin proxy to auth-service ``/auth/me/preferences``: saved to the user's login, so the phone shows the same
shortcuts as the PC. Not plant data (the plant guard skips /api/auth/me*).
"""
from __future__ import annotations

import os

from fastapi import APIRouter, Depends, Request

from src.middleware.auth import get_token
from src.services.http_client import proxy_to_service

router = APIRouter()
AUTH_SERVICE_URL = os.getenv("AUTH_SERVICE_URL", "http://127.0.0.1:18001")


@router.get("/me/preferences")
async def get_my_preferences(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(AUTH_SERVICE_URL, "/auth/me/preferences", request, token)


@router.put("/me/preferences")
async def put_my_preferences(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(AUTH_SERVICE_URL, "/auth/me/preferences", request, token)
