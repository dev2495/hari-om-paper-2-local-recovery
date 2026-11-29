"""People by name, not by login (29 Nov 2026 polish).

Records keep the login in their "by" field (it is what permissions and "you made this" checks compare). The
display name is stored beside it at write time when the sign-in token carries it (auth adds a ``name`` claim),
and resolved at read time from the auth people directory otherwise. Nothing here ever shows a UUID.
"""
from __future__ import annotations

import logging
import re
import time
from typing import Any, Optional

_log = logging.getLogger(__name__)
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)
_CACHE: dict[str, tuple[float, dict[str, str]]] = {}
_TTL_SECONDS = 120.0


def actor_name(current_user: Optional[dict]) -> Optional[str]:
    """The signed-in person's display name from the token (None on tokens issued before the claim existed)."""
    name = str((current_user or {}).get("name") or "").strip()
    return name[:200] or None


def people_names(token: str) -> dict[str, str]:
    """Login -> display name from the auth people directory. Best effort and cached briefly per token:
    if auth-service is slow or down, callers fall back to the login's title-cased local part."""
    if not token:
        return {}
    now = time.monotonic()
    cached = _CACHE.get(token)
    if cached and now - cached[0] < _TTL_SECONDS:
        return cached[1]
    try:
        import requests

        from .audit_client import AUTH_SERVICE_URL

        response = requests.get(f"{AUTH_SERVICE_URL}/users/directory", headers={"Authorization": f"Bearer {token}"}, timeout=2.0)
        if response.status_code >= 300:
            return {}
        names = {str(row.get("email") or "").strip().lower(): str(row.get("name") or "").strip()
                 for row in (response.json() or {}).get("items") or [] if row.get("email") and row.get("name")}
    except Exception as exc:  # pragma: no cover - names are a nicety, never a failure
        _log.warning("people directory unavailable: %s", exc)
        return {}
    if len(_CACHE) > 200:
        _CACHE.clear()
    _CACHE[token] = (now, names)
    return names


def person_name(actor: Any, names: Optional[dict[str, str]] = None, fallback: str = "") -> str:
    """A person by name, never by login or id: "owner2.e2e@hariom.com" -> "Owner two".

    ``names`` is the people directory (login -> display name). An unknown login shows its part before
    the @, title-cased ("store.maker" -> "Store Maker"); a value that is already a name stays; a bare
    UUID (a user id) shows ``fallback``."""
    text = str(actor or "").strip()
    if not text or _UUID.match(text):
        return fallback
    lookup = {str(key).strip().lower(): value for key, value in (names or {}).items() if value}
    key = text.lower()
    known = lookup.get(key) or (lookup.get(key.split("@")[0]) if "@" in key else None)
    if not known and "@" not in key:
        locals_ = {login.split("@")[0]: value for login, value in lookup.items()}
        known = locals_.get(key)
    if known:
        return str(known).strip()
    if "@" not in text and text != text.lower():
        return text
    local = text.split("@")[0]
    return " ".join(part[:1].upper() + part[1:] for part in local.replace("_", ".").replace("-", ".").split(".") if part) or text
