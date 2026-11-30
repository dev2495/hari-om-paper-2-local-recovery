"""Job card layout setting and print facts (30 Nov 2026, Stream B): thin proxies to production-service.

/api/production/job-card-layout[...] → /job-card-layout[...]; /api/production/job-cards/{id}/print-facts →
/job-cards/{id}/print-facts. production-service checks roles (Owner/Admin for the layout), plant scope and rules.
"""
import os
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request

from src.middleware.auth import get_token
from src.services.http_client import proxy_to_service

router = APIRouter()
PRODUCTION_SERVICE_URL = os.getenv("PRODUCTION_SERVICE_URL", "http://127.0.0.1:18004")


@router.get("/job-card-layout")
async def get_job_card_layout(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/job-card-layout", request, token)


@router.get("/job-card-layout/versions")
async def list_job_card_layout_versions(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/job-card-layout/versions", request, token)


@router.post("/job-card-layout")
async def save_job_card_layout(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/job-card-layout", request, token)


@router.get("/job-cards/{job_card_id}/print-facts")
async def job_card_print_facts(job_card_id: str, request: Request, token: str = Depends(get_token)):
    try:
        card = uuid.UUID(job_card_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Job card not found") from exc
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/job-cards/{card}/print-facts", request, token)
