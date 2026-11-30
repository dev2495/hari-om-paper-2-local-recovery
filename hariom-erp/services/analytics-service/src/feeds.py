"""Parallel, cached reads of the other services for the reports (30 Nov 2026, Stream E: real numbers).

Every report is built from a few "parts" (the production figures, the sales figures, the stock summary,
the dispatch register, ...). Each part is one call per plant to the service that owns the data, all
fired side by side; each answer is kept for two minutes (Redis when it is there, else in this process).
A part that fails carries its own reason, so a card shows "Couldn't load" instead of a false 0.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable, Optional

import requests

from src.config import (
    ANALYTICS_CACHE_TTL_SECONDS,
    AUTH_SERVICE_URL,
    INVENTORY_SERVICE_URL,
    MASTER_DATA_SERVICE_URL,
    PRODUCTION_SERVICE_URL,
    SALES_SERVICE_URL,
    get_redis_client,
)

PART_TIMEOUT_SECONDS = 25.0
_POOL = ThreadPoolExecutor(max_workers=16, thread_name_prefix="analytics-part")

SERVICE_WORDS = {
    PRODUCTION_SERVICE_URL: "production",
    SALES_SERVICE_URL: "sales",
    INVENTORY_SERVICE_URL: "stock",
    MASTER_DATA_SERVICE_URL: "masters",
    AUTH_SERVICE_URL: "sign-in",
}


# ── the 2-minute cache: Redis when present, else in process ─────────────────────────────────


class TtlCache:
    """A small thread-safe TTL cache used when Redis is not configured (live has no Redis)."""

    def __init__(self, ttl_seconds: int, max_entries: int = 512):
        self.ttl = max(1, int(ttl_seconds))
        self.max_entries = max_entries
        self._data: dict[str, tuple[float, Any]] = {}
        self._lock = threading.Lock()

    def get(self, key: str, now: Optional[float] = None) -> Optional[Any]:
        now = time.monotonic() if now is None else now
        with self._lock:
            hit = self._data.get(key)
            if hit is None:
                return None
            expires, value = hit
            if expires <= now:
                self._data.pop(key, None)
                return None
            return value

    def set(self, key: str, value: Any, now: Optional[float] = None) -> None:
        now = time.monotonic() if now is None else now
        with self._lock:
            if len(self._data) >= self.max_entries:
                for stale in [k for k, (expires, _) in self._data.items() if expires <= now]:
                    self._data.pop(stale, None)
                while len(self._data) >= self.max_entries:
                    self._data.pop(next(iter(self._data)))
            self._data[key] = (now + self.ttl, value)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


LOCAL_CACHE = TtlCache(ANALYTICS_CACHE_TTL_SECONDS)


def cache_get(key: str) -> Optional[Any]:
    client = get_redis_client()
    if client is not None:
        try:
            raw = client.get(key)
            return json.loads(raw) if raw is not None else None
        except Exception:
            return None
    return LOCAL_CACHE.get(key)


def cache_set(key: str, value: Any) -> None:
    client = get_redis_client()
    if client is not None:
        try:
            client.setex(key, ANALYTICS_CACHE_TTL_SECONDS, json.dumps(value, default=str))
            return
        except Exception:
            return
    LOCAL_CACHE.set(key, value)


# ── one part ────────────────────────────────────────────────────────────────────────────────


@dataclass
class PartResult:
    ok: bool
    data: Any = None
    status: int = 200
    error: Optional[str] = None
    ms: int = 0
    cached: bool = False


def _service_word(url: str) -> str:
    for base, word in SERVICE_WORDS.items():
        if url.startswith(base):
            return word
    return "a"


def explain_failure(url: str, status: int, body_text: str) -> str:
    """A plain reason for a failed part (shown on the card)."""
    detail = ""
    try:
        payload = json.loads(body_text or "")
        raw = payload.get("detail") if isinstance(payload, dict) else None
        detail = raw if isinstance(raw, str) else ""
    except ValueError:
        detail = ""
    word = _service_word(url)
    if status in (401, 403):
        return f"Not available for your role ({detail or 'the ' + word + ' service refused it'})."
    if status == 404:
        return f"The {word} service has no such report yet (it may need restarting after an update)."
    if status == 400 and detail:
        return detail
    return f"The {word} service answered {status}{': ' + detail[:160] if detail else ''}."


def fetch_part(url: str, token: str, *, params: Optional[dict] = None, plant_id: Optional[str] = None,
               cache_scope: str = "", timeout: float = PART_TIMEOUT_SECONDS) -> PartResult:
    """GET one service URL; never raises. Successful answers are cached for two minutes per sign-in."""
    key_source = json.dumps({"u": url, "p": params or {}, "plant": plant_id, "who": cache_scope}, sort_keys=True, default=str)
    key = "analytics:part:" + hashlib.sha256(key_source.encode("utf-8")).hexdigest()
    cached = cache_get(key) if cache_scope else None
    if cached is not None:
        return PartResult(ok=True, data=cached, cached=True)
    headers = {"Authorization": f"Bearer {token}"}
    if plant_id:
        headers["X-Plant-ID"] = plant_id
    began = time.perf_counter()
    try:
        response = requests.get(url, params=params, headers=headers, timeout=timeout)
    except requests.Timeout:
        return PartResult(ok=False, status=504, error=f"The {_service_word(url)} service took too long to answer.", ms=round((time.perf_counter() - began) * 1000))
    except requests.RequestException:
        return PartResult(ok=False, status=502, error=f"The {_service_word(url)} service is not answering.", ms=round((time.perf_counter() - began) * 1000))
    ms = round((time.perf_counter() - began) * 1000)
    if response.status_code != 200:
        return PartResult(ok=False, status=response.status_code, error=explain_failure(url, response.status_code, response.text), ms=ms)
    try:
        data = response.json()
    except ValueError:
        return PartResult(ok=False, status=502, error=f"The {_service_word(url)} service sent an answer that could not be read.", ms=ms)
    if cache_scope:
        cache_set(key, data)
    return PartResult(ok=True, data=data, ms=ms)


# ── parts per plant ─────────────────────────────────────────────────────────────────────────


@dataclass
class Part:
    """One part over the plants in scope: ok only when every plant answered."""
    name: str
    by_plant: dict[str, Any] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)
    ms: int = 0
    cached: bool = True

    @property
    def ok(self) -> bool:
        return not self.errors

    def error_text(self, plant_names: Optional[dict[str, str]] = None) -> Optional[str]:
        if not self.errors:
            return None
        reasons = sorted(set(self.errors.values()))
        if len(self.by_plant) + len(self.errors) > 1 and plant_names:
            named = ", ".join(plant_names.get(pid, pid[-4:]) for pid in self.errors)
            return f"{named}: {reasons[0]}"
        return reasons[0]


def part_urls(start: date, end: date) -> dict[str, tuple[str, dict]]:
    period = {"date_from": start.isoformat(), "date_to": end.isoformat()}
    month = f"{end.year:04d}-{end.month:02d}"
    return {
        "prod": (f"{PRODUCTION_SERVICE_URL}/analytics-feed/production", dict(period)),
        "sales": (f"{SALES_SERVICE_URL}/analytics-feed/sales", dict(period)),
        "stock": (f"{INVENTORY_SERVICE_URL}/stock/summary", {}),
        "ready": (f"{PRODUCTION_SERVICE_URL}/dispatch/ready-jobs/", {}),
        "flagged": (f"{PRODUCTION_SERVICE_URL}/entries/flagged", {}),
        "machines": (f"{MASTER_DATA_SERVICE_URL}/master/machines/", {}),
        "customers": (f"{MASTER_DATA_SERVICE_URL}/master/customers/", {}),
        "close": (f"{PRODUCTION_SERVICE_URL}/reconciliation/monthly-summary", {"month": month}),
        # 30 Nov Reports R4: Material check reads the month-end close page and the month's slitting cards.
        "month_end": (f"{PRODUCTION_SERVICE_URL}/reconciliation/month-end/overview", {"month": month}),
        "slitting": (f"{INVENTORY_SERVICE_URL}/reel-issues/slitting-report", _month_range(end)),
    }


def _month_range(day: date) -> dict:
    """30 Nov Reports R4: the whole calendar month of ``day`` (the month the variance answer is for)."""
    import calendar

    last = calendar.monthrange(day.year, day.month)[1]
    return {"date_from": date(day.year, day.month, 1).isoformat(), "date_to": date(day.year, day.month, last).isoformat()}


def fetch_parts(names: list[str], token: str, plant_ids: list[str], start: date, end: date, cache_scope: str,
                fetch: Callable[..., PartResult] = fetch_part) -> dict[str, Part]:
    """Every (part, plant) call side by side; the result per part."""
    urls = part_urls(start, end)
    jobs = []
    for name in names:
        url, params = urls[name]
        for plant_id in plant_ids:
            jobs.append((name, plant_id, _POOL.submit(fetch, url, token, params=params, plant_id=plant_id, cache_scope=cache_scope)))
    parts = {name: Part(name=name) for name in names}
    for name, plant_id, future in jobs:
        try:
            result = future.result(timeout=PART_TIMEOUT_SECONDS + 5)
        except Exception:
            result = PartResult(ok=False, status=504, error="The answer took too long.")
        part = parts[name]
        part.ms = max(part.ms, result.ms)
        part.cached = part.cached and result.cached
        if result.ok:
            part.by_plant[plant_id] = result.data
        else:
            part.errors[plant_id] = result.error or "Could not load."
    return parts


def fetch_plants(token: str, cache_scope: str) -> list[dict[str, Any]]:
    result = fetch_part(f"{AUTH_SERVICE_URL}/plants", token, cache_scope=cache_scope)
    return result.data if result.ok and isinstance(result.data, list) else []


def cache_scope_for(claims: Optional[dict]) -> str:
    """Cache per sign-in identity and roles (a part can differ by role)."""
    claims = claims or {}
    who = str(claims.get("actor_identity") or claims.get("sub") or "")
    roles = ",".join(sorted(str(role) for role in claims.get("roles") or []))
    return f"{who}|{roles}" if who else ""
