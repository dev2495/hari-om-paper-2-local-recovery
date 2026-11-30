import json
import hashlib
from typing import Any, Dict, Optional, Callable
from fastapi import Response

def _scope_cache_fragment(plant_scope: dict) -> str:
    if plant_scope.get("scope_all"):
        allowed = ",".join(sorted(plant_scope.get("allowed_plants") or []))
        return f"ALL:{allowed}"
    return f"SINGLE:{plant_scope.get('selected_plant_id')}"

def _build_cache_key(endpoint_key: str, plant_scope: dict, params: Dict[str, Any]) -> str:
    payload = json.dumps({"scope": _scope_cache_fragment(plant_scope), "params": params}, sort_keys=True, default=str)
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return f"analytics:{endpoint_key}:{digest}"

def _cache_get_json(cache_key: str) -> Optional[Any]:
    # 30 Nov 2026 Stream E: Redis when configured, else the in-process 2-minute cache (live has no Redis).
    from src.feeds import cache_get

    return cache_get(cache_key)


def _cache_set_json(cache_key: str, payload: Any) -> None:
    from src.feeds import cache_set

    cache_set(cache_key, payload)


def cached_compute(
    *,
    endpoint_key: str,
    params: Dict[str, Any],
    plant_scope: dict,
    response: Optional[Response],
    producer: Callable[[], Any],
) -> Any:
    cache_key = _build_cache_key(endpoint_key, plant_scope, params)
    cached = _cache_get_json(cache_key)
    if cached is not None:
        if response is not None:
            response.headers["X-Cache"] = "HIT"
        return cached

    payload = producer()
    _cache_set_json(cache_key, payload)
    if response is not None:
        response.headers["X-Cache"] = "MISS"
    return payload
