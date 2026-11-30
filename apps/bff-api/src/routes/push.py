"""Phone alerts (web push, 30 Nov 2026, Stream C): /api/auth/push/* → auth-service /push/*.

Thin pass-through with the user's own session; auth-service keeps the devices and the VAPID keys and checks
that a device endpoint belongs to a real push service.
"""
from __future__ import annotations

import os

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from src.middleware.auth import extract_token

router = APIRouter()
AUTH_SERVICE_URL = os.getenv("AUTH_SERVICE_URL", "http://127.0.0.1:18001")
_client = httpx.AsyncClient(timeout=20.0)


async def _forward(method: str, path: str, request: Request) -> JSONResponse:
    headers = {"Authorization": f"Bearer {extract_token(request)}", "Content-Type": "application/json"}
    user_agent = request.headers.get("user-agent")
    if user_agent:
        headers["User-Agent"] = user_agent[:255]
    body = await request.body() if method != "GET" else None
    try:
        response = await _client.request(method, f"{AUTH_SERVICE_URL}/push/{path}", headers=headers, content=body or None)
    except httpx.RequestError:
        return JSONResponse(status_code=503, content={"detail": "Phone alerts are not reachable right now. Try again in a minute."})
    try:
        content = response.json()
    except ValueError:
        content = {"detail": "Phone alerts did not answer properly. Try again."}
    return JSONResponse(status_code=response.status_code, content=content)


@router.get("/config")
async def push_config(request: Request):
    return await _forward("GET", "config", request)


@router.post("/subscriptions")
async def push_subscribe(request: Request):
    return await _forward("POST", "subscriptions", request)


@router.post("/subscriptions/remove")
async def push_unsubscribe(request: Request):
    return await _forward("POST", "subscriptions/remove", request)


@router.post("/test")
async def push_test(request: Request):
    return await _forward("POST", "test", request)
