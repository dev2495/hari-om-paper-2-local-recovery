"""Per-login preferences (30 Nov 2026, plan section 11, Stream D): My shortcuts in the sidebar.

Saved to the user, not the browser, so the phone shows the same shortcuts as the PC. One row per user in
``user_preferences`` (created by ``create_all`` at startup; no alembic in auth-service). Not plant data.

GET /auth/me/preferences -> {"shortcuts": [...] | null, "updated_at": ...}; null = never saved (the UI then
shows the role's default shortcuts). PUT takes {"shortcuts": [...]}: in-app addresses only, de-duplicated,
at most 30.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, field_validator
from sqlalchemy import JSON, Column, DateTime, ForeignKey
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Session

from .. import models
from ..database import Base, get_db
from ..utils.deps import get_current_user

MAX_SHORTCUTS = 30
MAX_HREF = 300


class UserPreference(Base):
    __tablename__ = "user_preferences"

    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    data = Column(JSON, nullable=False, default=dict)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow)


def clean_shortcuts(values: Any) -> list[str]:
    """In-app addresses ("/inventory", "/sales-orders?due=week"), in order, without repeats; nothing else."""
    if values is None:
        return []
    if not isinstance(values, list):
        raise ValueError("shortcuts must be a list of page addresses")
    out: list[str] = []
    for value in values:
        href = str(value or "").strip()
        if not href:
            continue
        if len(href) > MAX_HREF:
            raise ValueError("a shortcut address is too long")
        # Only this app's own pages: a path, never another site ("//host", "https://…") or a script.
        if not href.startswith("/") or href.startswith("//") or "\\" in href or any(ch.isspace() for ch in href) or ":" in href.split("?")[0]:
            raise ValueError(f"not a page of this app: {href[:60]}")
        if href not in out:
            out.append(href)
    if len(out) > MAX_SHORTCUTS:
        raise ValueError(f"at most {MAX_SHORTCUTS} shortcuts")
    return out


class PreferencesUpdate(BaseModel):
    shortcuts: Optional[list[str]] = None

    @field_validator("shortcuts", mode="before")
    @classmethod
    def _shortcuts(cls, value):
        return None if value is None else clean_shortcuts(value)


def preferences_payload(row: Optional[UserPreference]) -> dict:
    data = row.data if row is not None and isinstance(row.data, dict) else {}
    shortcuts = data.get("shortcuts")
    return {
        "shortcuts": list(shortcuts) if isinstance(shortcuts, list) else None,
        "updated_at": row.updated_at.isoformat() if row is not None and row.updated_at else None,
    }


router = APIRouter(prefix="/auth/me", tags=["preferences"])


def _user_id(user: models.User) -> uuid.UUID:
    return user.id if isinstance(user.id, uuid.UUID) else uuid.UUID(str(user.id))


@router.get("/preferences")
def get_my_preferences(db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    return preferences_payload(db.get(UserPreference, _user_id(current_user)))


@router.put("/preferences")
def put_my_preferences(payload: PreferencesUpdate, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    user_id = _user_id(current_user)
    row = db.get(UserPreference, user_id)
    if row is None:
        row = UserPreference(user_id=user_id, data={})
        db.add(row)
    data = dict(row.data or {})
    if "shortcuts" in payload.model_fields_set:
        data["shortcuts"] = payload.shortcuts if payload.shortcuts is not None else None
    row.data = data
    row.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(row)
    return preferences_payload(row)
