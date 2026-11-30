"""Phone alerts (web push, 30 Nov 2026). BFF: /api/auth/push/* → here (/push/*).

    GET  /push/config                 {enabled, public_key, devices}: what the "Allow phone alerts" button needs
    POST /push/subscriptions          this device allowed alerts (endpoint + keys from the browser)
    POST /push/subscriptions/remove   this device turned alerts off (or the user signed out of it)
    POST /push/test                   send a test alert to my own devices
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from .. import models, push_service
from ..database import get_db
from ..utils.deps import get_current_user

router = APIRouter(prefix="/push", tags=["push"])


class Keys(BaseModel):
    model_config = ConfigDict(extra="ignore")
    p256dh: str = Field(min_length=20, max_length=200)
    auth: str = Field(min_length=8, max_length=100)


class SubscriptionIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    endpoint: str = Field(min_length=20, max_length=2000)
    keys: Keys
    device_label: Optional[str] = Field(default=None, max_length=80)


class EndpointIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    endpoint: str = Field(min_length=20, max_length=2000)


def _devices(db: Session, user: models.User) -> int:
    return db.query(models.PushSubscription).filter(models.PushSubscription.user_id == user.id).count()


@router.get("/config")
def push_config(db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    ready = push_service.enabled() and push_service.push_library_available()
    public_key = push_service.vapid_keys(db)[0] if ready else None
    return {"enabled": ready, "public_key": public_key, "devices": _devices(db, current_user),
            "categories": [rule["category"] for rule in push_service.PUSH_RULES]}


@router.post("/subscriptions")
def subscribe(payload: SubscriptionIn, request: Request, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    if not push_service.allowed_endpoint(payload.endpoint):
        raise HTTPException(status_code=422, detail="This browser's alert service is not supported. Use Chrome on Android or Safari on iPhone.")
    push_service.save_subscription(db, current_user, endpoint=payload.endpoint, p256dh=payload.keys.p256dh, auth=payload.keys.auth,
                                   user_agent=request.headers.get("user-agent"), device_label=payload.device_label)
    db.commit()
    return {"ok": True, "message": "Phone alerts are on for this device.", "devices": _devices(db, current_user)}


@router.post("/subscriptions/remove")
def unsubscribe(payload: EndpointIn, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    removed = push_service.remove_subscription(db, current_user, payload.endpoint)
    db.commit()
    return {"ok": True, "removed": removed, "devices": _devices(db, current_user)}


@router.post("/test")
def send_test(db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    if not (push_service.enabled() and push_service.push_library_available()):
        raise HTTPException(status_code=503, detail="Phone alerts are switched off on the server.")
    counts = push_service.send_to_users(db, [current_user.id], title="Hari Om ERP: test alert",
                                        body="Phone alerts work on this device. Visitor alerts will look like this.",
                                        url="/my-visitors", tag="test", category="test", ttl=120, urgency="high")
    if not counts["devices"]:
        return {"ok": False, "message": "No device has allowed alerts yet. Tap Allow phone alerts first.", **counts}
    ok = counts["sent"] > 0
    return {"ok": ok, "message": f"Test alert sent to {counts['sent']} device{'s' if counts['sent'] != 1 else ''}." if ok
            else "The test alert did not go through. Allow alerts again on this device.", **counts}
