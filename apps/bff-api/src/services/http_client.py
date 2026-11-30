from __future__ import annotations

import json
import math
import os
from typing import Any
from urllib.parse import unquote

import httpx
from fastapi import HTTPException, Request, Response


HTTP_TIMEOUT = float(os.getenv("BFF_HTTP_TIMEOUT_SECONDS", "30"))
http_client = httpx.AsyncClient(timeout=HTTP_TIMEOUT)


_MAX_DECODE_ROUNDS = 5


def unsafe_service_path(service_path: str, *, allow_empty_segments: bool = False) -> bool:
    """True when a service path could walk out of its route once the upstream decodes it.

    Path parameters arrive decoded once by Starlette, but a client can double-encode (``%252e%252e``) or mix
    slashes, and httpx / the upstream normalise ``.`` and ``..`` segments. So decode until the text stops
    changing, then refuse any ``.`` / ``..`` segment, any backslash, and any empty segment inside the path
    (``a//b``), which some servers collapse. One leading and one trailing slash are fine (``/jobs/``).
    """
    path = str(service_path or "").split("?", 1)[0]
    seen = path
    for _ in range(_MAX_DECODE_ROUNDS):
        decoded = unquote(seen)
        if decoded == seen:
            break
        seen = decoded
    else:
        return True  # still changing after several rounds: nobody sends that on purpose
    if "\\" in seen or "\x00" in seen:
        return True
    inner = seen[1:] if seen.startswith("/") else seen
    if inner.endswith("/"):
        inner = inner[:-1]
    if not inner:
        return False
    refused = (".", "..") if allow_empty_segments else ("", ".", "..")
    return any(segment in refused for segment in inner.split("/"))


def assert_safe_service_path(service_path: str) -> None:
    if unsafe_service_path(service_path):
        raise HTTPException(status_code=404, detail="Not found")


NON_FINITE_DETAIL = "Every number must be a plain number: NaN and Infinity are not numbers."


class _NonFinite(ValueError):
    pass


def _refuse_constant(_name: str) -> Any:
    raise _NonFinite(_name)


def _finite_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise _NonFinite(text)
    return value


def strict_json_loads(raw: bytes | str) -> Any:
    """``json.loads`` that refuses NaN, Infinity and overflowing numbers (review N-G) with a plain 422."""
    try:
        return json.loads(raw, parse_constant=_refuse_constant, parse_float=_finite_float)
    except _NonFinite as exc:
        raise HTTPException(status_code=422, detail=NON_FINITE_DETAIL) from exc


def has_non_finite(value: Any) -> bool:
    if isinstance(value, float):
        return not math.isfinite(value)
    if isinstance(value, dict):
        return any(has_non_finite(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(has_non_finite(item) for item in value)
    return False


def _forward_headers(token: str, request: Request) -> dict[str, str]:
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": request.headers.get("accept", "application/json"),
    }
    plant_id = request.headers.get("X-Plant-ID")
    if plant_id:
        headers["X-Plant-ID"] = plant_id
    content_type = request.headers.get("content-type")
    if content_type:
        headers["Content-Type"] = content_type
    return headers


async def proxy_to_service(
    base_url: str,
    service_path: str,
    request: Request,
    token: str,
    *,
    json_body: Any | None = None,
    force_method: str | None = None,
    timeout: float | httpx.Timeout | None = None,
) -> Response:
    assert_safe_service_path(service_path)
    raw_body = await request.body()
    # A raw NaN / Infinity never reaches a service, and a parsed one never makes the re-encode fail (a 500).
    if json_body is not None and has_non_finite(json_body):
        raise HTTPException(status_code=422, detail=NON_FINITE_DETAIL)
    if json_body is None and raw_body and "json" in (request.headers.get("content-type") or "").lower():
        try:
            strict_json_loads(raw_body)
        except ValueError:
            pass  # not JSON at all: the service answers that in its own words
    request_kwargs: dict[str, Any] = {
        "method": force_method or request.method,
        "url": f"{base_url}{service_path}",
        "headers": _forward_headers(token, request),
        "params": dict(request.query_params),
    }
    if json_body is not None:
        request_kwargs["json"] = json_body
    elif raw_body:
        request_kwargs["content"] = raw_body
    if timeout is not None:
        request_kwargs["timeout"] = timeout

    try:
        response = await http_client.request(**request_kwargs)
    except httpx.TimeoutException as exc:
        raise HTTPException(status_code=504, detail=f"Upstream service timed out for {service_path}") from exc
    except httpx.RequestError as exc:
        raise HTTPException(status_code=502, detail=f"Upstream service unavailable for {service_path}") from exc
    return Response(
        content=response.content,
        status_code=response.status_code,
        media_type=response.headers.get("content-type"),
        headers=passthrough_headers(response.headers),
    )


# 30 Nov 2026: a PDF's file name and the GRN print record (Print selected) reach the browser; nothing else does.
PASSTHROUGH_RESPONSE_HEADERS = ("content-disposition", "x-print-ref", "x-grn-count")


def passthrough_headers(headers: Any) -> dict[str, str]:
    out: dict[str, str] = {}
    for name in PASSTHROUGH_RESPONSE_HEADERS:
        value = headers.get(name) if headers is not None else None
        if value:
            out[name] = value
    return out
