from __future__ import annotations

from datetime import date
from io import BytesIO
from typing import Any, Optional

import os
import requests
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, StreamingResponse

from src.config import AUTH_SERVICE_URL
from src.dependencies import get_current_user_claims, get_plant_scope, get_token, require_capability
from src.feeds import cache_scope_for
from src.report_builder import build_report, parse_day
from src.report_exports import (
    emit_delivery_notification,
    get_owner_recipients,
    persist_owner_pack_pdf,
    render_owner_pack_html,
    render_owner_pack_pdf,
    send_owner_pack_email,
)

router = APIRouter(prefix="/reports", tags=["Reports"])
INTERNAL_EVENT_TOKEN = os.getenv("INTERNAL_EVENT_TOKEN", "hariom-internal-events")
DAILY_REPORT_EMAIL = os.getenv("DAILY_REPORT_EMAIL", os.getenv("BOOTSTRAP_OWNER_EMAIL", "owner@hariom.com"))
DAILY_REPORT_PASSWORD = os.getenv("DAILY_REPORT_PASSWORD", os.getenv("BOOTSTRAP_OWNER_PASSWORD", "owner123"))


# 30 Nov 2026 Stream E: every report is built from the owning services' summaries (src/report_builder.py):
# no per-card / per-order calls, no caps, parts fetched side by side with a 2-minute cache, and a failed
# part named with its reason instead of read as 0.
REPORT_KINDS = ("owner_pack", "production", "sales", "quality", "dispatch", "inventory", "plants", "exceptions", "variance")


def _build_reports(token: str, plant_scope: dict, start_date: Optional[str], end_date: Optional[str], granularity: Optional[str],
                   kind: str = "owner_pack", claims: Optional[dict] = None, compare: Optional[str] = None) -> dict[str, Any]:
    """One report (``kind``); "owner_pack" returns the whole pack. Kept as the single entry point.
    ``compare="previous"`` adds the period-before figures (30 Nov 2026 Reports R0); the screens ask for it by
    default, the emailed pack and the checks do not."""
    scope = cache_scope_for(claims) if claims is not None else ""
    return build_report(kind, token, plant_scope, start_date, end_date, granularity, cache_scope=scope, compare=compare)


# 30 Nov 2026 Reports R0: every report screen gets ``compare`` (the same headline figures for the period
# before, same length) unless it asks ``compare=none``.
COMPARE_QUERY = Query(default="previous", description="previous (default): add the period before's figures; none: skip them")


def _resolve_daily_owner_token() -> tuple[str, dict[str, Any]]:
    response = requests.post(
        f"{AUTH_SERVICE_URL}/auth/login",
        data={"username": DAILY_REPORT_EMAIL, "password": DAILY_REPORT_PASSWORD},
        timeout=15.0,
    )
    if response.status_code != 200:
        raise RuntimeError("Unable to authenticate daily owner-pack sender")
    payload = response.json() or {}
    token = payload.get("access_token")
    user = payload.get("user") or {}
    if not token:
        raise RuntimeError("Daily owner-pack login returned no access token")
    return token, user


def build_daily_owner_pack(*, report_date: date | None = None) -> dict[str, Any]:
    report_date = report_date or date.today()
    token, user = _resolve_daily_owner_token()
    allowed_plants = [str(value) for value in (user.get("allowed_plant_ids") or user.get("allowed_plants") or []) if value]
    plant_scope = {
        "scope_all": True,
        "selected_plant_id": None,
        "allowed_plants": allowed_plants,
    }
    # 30 Nov 2026 Reports R1: the emailed pack compares the day with the day before, as the screen does.
    return _build_reports(token, plant_scope, report_date.isoformat(), report_date.isoformat(), "day", "owner_pack", compare="previous")


def _require_internal_token(request: Request) -> None:
    if request.headers.get("x-internal-token") != INTERNAL_EVENT_TOKEN:
        raise HTTPException(status_code=401, detail="Invalid internal report token")


def send_daily_owner_pack_now(*, report_date: date | None = None, include_recipients: bool = False) -> dict[str, Any]:
    resolved_date = report_date or date.today()
    report = build_daily_owner_pack(report_date=resolved_date)
    html = render_owner_pack_html(report, report_date=resolved_date)
    pdf_bytes = render_owner_pack_pdf(report, report_date=resolved_date)
    recipients = [row["email"] for row in get_owner_recipients() if row.get("email")]
    if not recipients:
        raise RuntimeError("No active Owner recipients configured")
    persist_owner_pack_pdf(pdf_bytes, resolved_date)
    try:
        send_owner_pack_email(report_date=resolved_date, pdf_bytes=pdf_bytes, html=html, recipients=recipients)
        emit_delivery_notification(
            success=True,
            report_date=resolved_date,
            detail=f"Daily owner close pack sent to {len(recipients)} owner recipients.",
        )
    except Exception as exc:
        emit_delivery_notification(
            success=False,
            report_date=resolved_date,
            detail=f"Daily owner close pack failed: {exc}",
        )
        raise
    result = {
        "status": "sent",
        "report_date": resolved_date.isoformat(),
        "recipient_count": len(recipients),
    }
    if include_recipients:
        result["recipients"] = recipients
    return result


def run_exceptions_check_now(*, report_date: date | None = None) -> dict[str, Any]:
    resolved_date = report_date or date.today()
    token, user = _resolve_daily_owner_token()
    allowed_plants = [str(value) for value in (user.get("allowed_plant_ids") or user.get("allowed_plants") or []) if value]
    plant_scope = {
        "scope_all": True,
        "selected_plant_id": None,
        "allowed_plants": allowed_plants,
    }
    exceptions = _build_reports(token, plant_scope, resolved_date.isoformat(), resolved_date.isoformat(), "day", "exceptions")
    summary = exceptions.get("summary") or {}
    exception_count = int(summary.get("delayed_orders") or 0) + int(summary.get("active_qc_holds") or 0) + int(summary.get("low_stock_items") or 0)
    if exception_count > 0:
        requests.post(
            f"{AUTH_SERVICE_URL}/notifications/events",
            headers={
                "x-internal-token": INTERNAL_EVENT_TOKEN,
                "content-type": "application/json",
            },
            json={
                "event_type": "REPORT_EXCEPTIONS_FOUND",
                "title": "Daily exceptions need review",
                "message": f"{exception_count} owner-report exceptions were found for {resolved_date.isoformat()}.",
                "href": "/reports/exceptions",
                "recipient_roles": ["Owner", "Admin"],
                "payload": {"report_date": resolved_date.isoformat(), "summary": summary},
            },
            timeout=15.0,
        )
    return {
        "status": "checked",
        "report_date": resolved_date.isoformat(),
        "exception_count": exception_count,
        "summary": summary,
    }


SALES_REPORT_CAPABILITIES = ("so:create", "so:approve", "analytics:view")


def _report(kind: str):
    """A GET handler for one report: plant scope, period, the caller's claims (for the 2-minute cache)."""

    def handler(
        start_date: Optional[str] = Query(default=None),
        end_date: Optional[str] = Query(default=None),
        granularity: Optional[str] = Query(default="day"),
        compare: Optional[str] = COMPARE_QUERY,
        token: str = Depends(get_token),
        plant_scope: dict = Depends(get_plant_scope),
        claims: dict = Depends(get_current_user_claims),
    ):
        return _build_reports(token, plant_scope, start_date, end_date, granularity, kind, claims, compare)

    return handler


@router.get("/owner-pack")
def owner_pack_report(
    start_date: Optional[str] = Query(default=None),
    end_date: Optional[str] = Query(default=None),
    granularity: Optional[str] = Query(default="day"),
    compare: Optional[str] = COMPARE_QUERY,
    token: str = Depends(get_token),
    plant_scope: dict = Depends(get_plant_scope),
    current_user: dict = Depends(require_capability("analytics:view")),
):
    return _build_reports(token, plant_scope, start_date, end_date, granularity, "owner_pack", current_user, compare)


@router.get("/owner-pack/html", response_class=HTMLResponse)
def owner_pack_report_html(
    start_date: Optional[str] = Query(default=None),
    end_date: Optional[str] = Query(default=None),
    granularity: Optional[str] = Query(default="day"),
    compare: Optional[str] = COMPARE_QUERY,
    token: str = Depends(get_token),
    plant_scope: dict = Depends(get_plant_scope),
    current_user: dict = Depends(require_capability("analytics:view")),
):
    # 30 Nov 2026 Reports R1: the printable pack shows the compare line like the screen (decision 11).
    report = _build_reports(token, plant_scope, start_date, end_date, granularity, "owner_pack", current_user, compare)
    return HTMLResponse(render_owner_pack_html(report))


@router.get("/owner-pack/pdf")
def owner_pack_report_pdf(
    start_date: Optional[str] = Query(default=None),
    end_date: Optional[str] = Query(default=None),
    granularity: Optional[str] = Query(default="day"),
    compare: Optional[str] = COMPARE_QUERY,
    token: str = Depends(get_token),
    plant_scope: dict = Depends(get_plant_scope),
    current_user: dict = Depends(require_capability("analytics:view")),
):
    report = _build_reports(token, plant_scope, start_date, end_date, granularity, "owner_pack", current_user, compare)  # 30 Nov Reports R1
    pdf_bytes = render_owner_pack_pdf(report)
    filename = f"hariom-owner-pack-{report['filters']['end_date']}.pdf"
    return StreamingResponse(
        BytesIO(pdf_bytes),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/owner-pack/send-daily")
def send_daily_owner_pack(request: Request, report_date: Optional[str] = Query(default=None)):
    _require_internal_token(request)
    resolved_date = parse_day(report_date, date.today())
    try:
        result = send_daily_owner_pack_now(report_date=resolved_date, include_recipients=True)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    return result


router.add_api_route("/production", _report("production"), methods=["GET"])
router.add_api_route("/quality", _report("quality"), methods=["GET"])
router.add_api_route("/dispatch", _report("dispatch"), methods=["GET"])
router.add_api_route("/inventory-health", _report("inventory"), methods=["GET"])
router.add_api_route("/plant-compare", _report("plants"), methods=["GET"])
router.add_api_route("/exceptions", _report("exceptions"), methods=["GET"])
# Material variance from the month-end close figures (30 Nov 2026, Stream E).
router.add_api_route("/variance", _report("variance"), methods=["GET"])


@router.get("/sales")
def sales_report(
    start_date: Optional[str] = Query(default=None),
    end_date: Optional[str] = Query(default=None),
    granularity: Optional[str] = Query(default="day"),
    token: str = Depends(get_token),
    plant_scope: dict = Depends(get_plant_scope),
    # Read-only sales numbers: sales roles, plus the plant head and planner who see Sales pulse in the menu.
    current_user: dict = Depends(require_capability(*SALES_REPORT_CAPABILITIES)),
    compare: Optional[str] = COMPARE_QUERY,
):
    return _build_reports(token, plant_scope, start_date, end_date, granularity, "sales", current_user, compare)
