from __future__ import annotations

import os
import smtplib
from datetime import date
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import requests

from src.config import AUTH_SERVICE_URL
from src.owner_pack_render import owner_pack_view, render_html, render_pdf

INTERNAL_EVENT_TOKEN = os.getenv("INTERNAL_EVENT_TOKEN", "hariom-internal-events")
OUTPUT_DIR = Path(os.getenv("OWNER_PACK_OUTPUT_DIR", Path(__file__).resolve().parents[3] / "output" / "pdf"))


# 30 Nov 2026 Reports R1 (decision 11): the printable pack, the PDF and the emailed pack use the same layout as
# the Owner daily pack screen, on two A4 pages. Both are drawn from one view model in src/owner_pack_render.py
# (the old three-page cover / waterfall layout and its "blank renders as 0" numbers are gone).


def build_owner_pack_context(report: dict[str, Any], *, report_date: date | None = None) -> dict[str, Any]:
    """What the printable pack and the PDF print, already in words (kept under its old name)."""
    return owner_pack_view(report, report_date=report_date)


def render_owner_pack_html(report: dict[str, Any], *, report_date: date | None = None) -> str:
    return render_html(owner_pack_view(report, report_date=report_date))


def render_owner_pack_pdf(report: dict[str, Any], *, report_date: date | None = None) -> bytes:
    """The owner pack on two A4 pages, laid out like the screen."""
    return render_pdf(report, report_date=report_date)


def owner_report_filename(report_date: date) -> str:
    return f"hariom-owner-pack-{report_date.isoformat()}.pdf"


def persist_owner_pack_pdf(pdf_bytes: bytes, report_date: date) -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    destination = OUTPUT_DIR / owner_report_filename(report_date)
    destination.write_bytes(pdf_bytes)
    return destination


def get_owner_recipients() -> list[dict[str, str]]:
    response = requests.get(
        f"{AUTH_SERVICE_URL}/users/owners/active",
        headers={"x-internal-token": INTERNAL_EVENT_TOKEN},
        timeout=15.0,
    )
    response.raise_for_status()
    return list((response.json() or {}).get("items") or [])


def send_owner_pack_email(*, report_date: date, pdf_bytes: bytes, html: str, recipients: list[str]) -> None:
    smtp_host = os.getenv("SMTP_HOST")
    smtp_port = int(os.getenv("SMTP_PORT", "587"))
    smtp_username = os.getenv("SMTP_USERNAME")
    smtp_password = os.getenv("SMTP_PASSWORD")
    smtp_from = os.getenv("SMTP_FROM", smtp_username or "reports@hariom.local")
    smtp_use_tls = os.getenv("SMTP_USE_TLS", "true").lower() != "false"
    if not recipients:
        raise RuntimeError("At least one owner-pack recipient is required")
    if not smtp_host:
        raise RuntimeError("SMTP_HOST is required for owner-pack delivery")

    message = EmailMessage()
    message["Subject"] = f"Hari Om · Owner daily pack · {report_date.day} {report_date:%b %Y}"
    message["From"] = smtp_from
    message["To"] = ", ".join(recipients)
    message.set_content(
        "The owner daily pack is attached as a PDF (two A4 pages, the same layout as the Owner daily pack screen). The HTML part shows the same pack."
    )
    message.add_alternative(html, subtype="html")
    message.add_attachment(
        pdf_bytes,
        maintype="application",
        subtype="pdf",
        filename=owner_report_filename(report_date),
    )

    with smtplib.SMTP(smtp_host, smtp_port, timeout=30) as smtp:
        if smtp_use_tls:
            smtp.starttls()
        if smtp_username:
            smtp.login(smtp_username, smtp_password or "")
        smtp.send_message(message)


def emit_delivery_notification(*, success: bool, report_date: date, detail: str) -> None:
    payload = {
        "event_type": "REPORT_DAILY_SENT" if success else "REPORT_DAILY_FAILED",
        "title": f"Owner daily pack {'sent' if success else 'failed'}",
        "message": detail,
        "href": "/reports/owner",
        "recipient_roles": ["Owner"] if success else ["Owner", "Admin"],
        "payload": {"report_date": report_date.isoformat()},
    }
    requests.post(
        f"{AUTH_SERVICE_URL}/notifications/events",
        headers={
            "x-internal-token": INTERNAL_EVENT_TOKEN,
            "content-type": "application/json",
        },
        json=payload,
        timeout=15.0,
    )
