"""Phone alerts by web push (30 Nov 2026, plan §10, decision 10: free alerts from the ERP, no WhatsApp API).

- Keys: one VAPID key pair, made by this service the first time it is needed and kept in ``web_push_keys``.
  ``WEB_PUSH_VAPID_PUBLIC_KEY`` / ``WEB_PUSH_VAPID_PRIVATE_KEY`` (base64url, raw P-256) override it. The
  contact sent to the push services is ``WEB_PUSH_SUBJECT`` (default ``mailto:`` + the bootstrap admin e-mail).
- Devices: ``push_subscriptions`` (one row per browser / installed app endpoint). Only the endpoints of the
  real push services are accepted (Google, Mozilla, Apple, Microsoft), never an internal address.
- What is pushed: generic by category. ``PUSH_RULES`` says which notification event types go to phones
  (this round: visitor events ``GATE_VISIT*`` of priority action or critical). Later rounds add QC holds or
  approvals by adding a rule; the sender does not change.
- Sending happens after the in-app notification is saved, on a background thread; a failure never touches
  the notification. A device the push service reports gone (404 / 410) is removed; one that fails 10 times
  in a row too.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import re
import threading
import uuid
from datetime import datetime
from typing import Any, Iterable, Optional
from urllib.parse import urlparse

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import models

log = logging.getLogger(__name__)

PRIORITY_RANK = {"info": 0, "action": 1, "critical": 2}
PUSH_RULES: tuple[dict[str, Any], ...] = (
    {"category": "visitor", "prefixes": ("GATE_VISIT",), "min_priority": "action", "ttl": 600, "urgency": "high"},
)
# Push services browsers use (Chrome/Android, Firefox, Safari/iOS, Edge/Windows). Anything else is refused.
PUSH_HOST_SUFFIXES = ("fcm.googleapis.com", "android.googleapis.com", "push.services.mozilla.com", "push.apple.com",
                      "notify.windows.com")
MAX_FAILURES = 10
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_key_lock = threading.Lock()


def enabled() -> bool:
    return os.getenv("WEB_PUSH_ENABLED", "1").strip().lower() not in {"0", "false", "no", "off"}


def push_library_available() -> bool:
    try:
        import pywebpush  # noqa: F401
    except ImportError:
        return False
    return True


def rule_for(event_type: Optional[str], priority: Optional[str]) -> Optional[dict[str, Any]]:
    value = str(event_type or "").upper()
    rank = PRIORITY_RANK.get(str(priority or "info").lower(), 0)
    for rule in PUSH_RULES:
        if any(value.startswith(prefix) for prefix in rule["prefixes"]) and rank >= PRIORITY_RANK[rule["min_priority"]]:
            return rule
    return None


def allowed_endpoint(endpoint: str) -> bool:
    try:
        parsed = urlparse(str(endpoint or ""))
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and bool(host) and any(host == suffix or host.endswith("." + suffix) for suffix in PUSH_HOST_SUFFIXES)


# ── VAPID keys ─────────────────────────────────────────────────────────────────────────────────
def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def generate_keys() -> tuple[str, str]:
    """(public, private): the public key as the browser wants it (uncompressed P-256 point, base64url) and the
    private key as a raw 32-byte scalar (base64url), which pywebpush reads as is."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    private = ec.generate_private_key(ec.SECP256R1())
    public = private.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    scalar = private.private_numbers().private_value.to_bytes(32, "big")
    return _b64url(public), _b64url(scalar)


def vapid_keys(db: Session) -> tuple[str, str]:
    env_public, env_private = os.getenv("WEB_PUSH_VAPID_PUBLIC_KEY", "").strip(), os.getenv("WEB_PUSH_VAPID_PRIVATE_KEY", "").strip()
    if env_public and env_private:
        return env_public, env_private
    row = db.get(models.WebPushKey, 1)
    if row:
        return row.public_key, row.private_key
    with _key_lock:
        row = db.get(models.WebPushKey, 1)
        if row:
            return row.public_key, row.private_key
        public, private = generate_keys()
        try:
            db.add(models.WebPushKey(id=1, public_key=public, private_key=private))
            db.commit()
        except IntegrityError:  # another worker made it first
            db.rollback()
            row = db.get(models.WebPushKey, 1)
            return row.public_key, row.private_key
        log.info("web push: made the VAPID key pair")
        return public, private


def subject() -> str:
    explicit = os.getenv("WEB_PUSH_SUBJECT", "").strip()
    if explicit:
        return explicit
    return "mailto:" + os.getenv("BOOTSTRAP_ADMIN_EMAIL", "devarsh@hariom.com").strip()


# ── Devices ────────────────────────────────────────────────────────────────────────────────────
def save_subscription(db: Session, user: models.User, *, endpoint: str, p256dh: str, auth: str, user_agent: Optional[str],
                      device_label: Optional[str]) -> models.PushSubscription:
    row = db.query(models.PushSubscription).filter(models.PushSubscription.endpoint == endpoint).first()
    now = datetime.utcnow()
    if row is None:
        row = models.PushSubscription(user_id=user.id, endpoint=endpoint, p256dh=p256dh, auth=auth, created_at=now)
        db.add(row)
    # The same device signed in as someone else now gets that person's alerts only.
    row.user_id, row.p256dh, row.auth = user.id, p256dh, auth
    row.user_agent = (user_agent or "")[:255] or None
    row.device_label = (device_label or "")[:80] or None
    row.last_seen_at, row.failures = now, 0
    db.flush()
    return row


def remove_subscription(db: Session, user: models.User, endpoint: str) -> int:
    return db.query(models.PushSubscription).filter(models.PushSubscription.user_id == user.id,
                                                    models.PushSubscription.endpoint == endpoint).delete(synchronize_session=False)


# ── Sending ────────────────────────────────────────────────────────────────────────────────────
def names_in(db: Session, text_value: str) -> str:
    """Notification texts carry logins (the ERP shows names); a phone alert shows the person's name."""
    emails = {match.lower() for match in _EMAIL.findall(text_value or "")}
    if not emails:
        return text_value
    from sqlalchemy import func

    names = {str(user.email).lower(): str(user.name or "").strip() for user in
             db.query(models.User).filter(func.lower(models.User.email).in_(sorted(emails))).all() if user.name}
    return _EMAIL.sub(lambda m: names.get(m.group(0).lower(), m.group(0)), text_value)


def send_to_users(db: Session, user_ids: Iterable[Any], *, title: str, body: str, url: Optional[str], tag: Optional[str] = None,
                  category: str = "general", ttl: int = 600, urgency: str = "normal", data: Optional[dict[str, Any]] = None) -> dict[str, int]:
    """Send one alert to every device of these users. Returns counts {devices, sent, failed, removed}."""
    counts = {"devices": 0, "sent": 0, "failed": 0, "removed": 0}
    ids = []
    for value in user_ids or []:
        try:
            ids.append(value if isinstance(value, uuid.UUID) else uuid.UUID(str(value)))
        except (TypeError, ValueError):
            continue
    if not ids or not enabled():
        return counts
    try:
        from pywebpush import WebPushException, webpush
    except ImportError:
        log.warning("web push: pywebpush is not installed; phone alerts are off")
        return counts
    subscriptions = db.query(models.PushSubscription).filter(models.PushSubscription.user_id.in_(ids)).all()
    counts["devices"] = len(subscriptions)
    if not subscriptions:
        return counts
    _public, private = vapid_keys(db)
    message = json.dumps({"title": names_in(db, title)[:120], "body": names_in(db, body)[:300], "url": url or "/", "tag": tag,
                          "category": category, "data": data or {}}, separators=(",", ":"))
    for row in subscriptions:
        try:
            webpush(subscription_info={"endpoint": row.endpoint, "keys": {"p256dh": row.p256dh, "auth": row.auth}}, data=message,
                    vapid_private_key=private, vapid_claims={"sub": subject()}, ttl=int(ttl), timeout=8,
                    headers={"Urgency": urgency})
            row.last_sent_at, row.failures = datetime.utcnow(), 0
            counts["sent"] += 1
        except WebPushException as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status in (404, 410):
                db.delete(row)
                counts["removed"] += 1
            else:
                row.failures = int(row.failures or 0) + 1
                if row.failures >= MAX_FAILURES:
                    db.delete(row)
                    counts["removed"] += 1
                counts["failed"] += 1
                log.warning("web push failed (HTTP %s) for a device of user %s", status, row.user_id)
        except Exception as exc:  # noqa: BLE001 - network trouble must not stop the others
            row.failures = int(row.failures or 0) + 1
            counts["failed"] += 1
            log.warning("web push failed for a device of user %s: %s", row.user_id, exc.__class__.__name__)
    db.commit()
    return counts


def push_for_notification(*, event_type: str, title: str, message: str, href: Optional[str], payload: Optional[dict[str, Any]],
                          user_ids: list[Any]) -> bool:
    """Called after a notification is saved: send it to the users' phones on a background thread when a rule
    says so. Returns True when a send was started."""
    payload = payload or {}
    from .notification_service import notification_priority

    rule = rule_for(event_type, notification_priority(event_type, payload))
    if not rule or not user_ids or not enabled():
        return False
    tag = str(payload.get("push_tag") or "") or None

    def run() -> None:
        from .database import SessionLocal

        db = SessionLocal()
        try:
            send_to_users(db, user_ids, title=title, body=message, url=href, tag=tag, category=rule["category"], ttl=rule["ttl"],
                          urgency=rule["urgency"], data={"event_type": event_type})
        except Exception:  # noqa: BLE001
            db.rollback()
            log.exception("web push: sending %s failed", event_type)
        finally:
            db.close()

    threading.Thread(target=run, daemon=True, name="web-push").start()
    return True
