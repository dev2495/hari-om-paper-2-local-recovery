"""422 in plain sentences for the open PO routes (R2 review, 29 Nov 2026).

FastAPI's default validation answer is a list of machine errors that echoes the input; a raw ``NaN`` in the body
then made the answer itself fail to encode (a 500). ``PlainValidationRoute`` answers 422 with one short sentence
per problem (never the input), e.g. "Quantity (kg): use at most 3 decimal places."
"""
from __future__ import annotations

from typing import Any, Callable

from fastapi import Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

FIELD_WORDS = {
    "qty_kg": "Quantity (kg)", "total_qty_kg": "Total quantity (kg)", "rate": "Rate (₹ / kg)", "width_mm": "Width (mm)",
    "diameter_in": "Reel diameter (inch)", "slitted_width_mm": "Slitted width (mm)", "gsm": "GSM", "bf": "BF", "plybond": "Ply bond",
    "bulk": "Bulk", "cobb": "COBB", "po_date": "PO date", "valid_till": "Valid till", "delivery_date": "Delivery date",
    "expected_version": "Version", "request_id": "Request key", "supplier_id": "Vendor", "item_id": "Material",
    "open_order_line_id": "Open PO grade", "line_id": "Open PO grade", "lines": "Lines", "add_lines": "New grades",
    "terms": "Terms", "notes": "Notes", "special_instruction": "Special instruction", "contact_person": "Contact person",
    "reason_code": "Reason", "reason_note": "Reason note", "open_po_prefix": "Open PO prefix", "from": "From month", "to": "To month",
    "start": "Start date", "end": "End date", "status": "Status", "limit": "Limit", "offset": "Offset",
    # Dated PO revision (review N-G).
    "qty_ordered": "Quantity", "unit_cost": "Rate", "expected_date": "Delivery date", "expected_unit_count": "Expected count",
}


def _field(loc: tuple[Any, ...]) -> str:
    parts = [part for part in loc if part not in ("body", "query", "path", "header")]
    names = [str(part) for part in parts if not isinstance(part, int)]
    index = next((part for part in reversed(parts) if isinstance(part, int)), None)
    label = FIELD_WORDS.get(names[-1], names[-1].replace("_", " ").capitalize()) if names else "The request"
    if index is not None and names and names[-1] not in {"lines", "add_lines", "terms"}:
        return f"{label} (line {index + 1})"
    return label


def _words(error: dict[str, Any]) -> str:
    kind = str(error.get("type") or "")
    ctx = error.get("ctx") or {}
    if kind in {"greater_than", "greater_than_equal"}:
        bound = ctx.get("gt", ctx.get("ge"))
        return f"must be more than {bound}" if kind == "greater_than" else f"must be at least {bound}"
    if kind in {"less_than", "less_than_equal"}:
        return f"must be at most {ctx.get('lt', ctx.get('le'))}"
    if kind in {"finite_number", "float_parsing", "decimal_parsing", "int_parsing", "decimal_type", "float_type", "int_type"}:
        return "must be a plain number"
    if kind == "decimal_max_places":
        places = ctx.get("decimal_places")
        return f"use at most {places} decimal place{'s' if places != 1 else ''}"
    if kind == "decimal_max_digits":
        return "is too large"
    if kind == "missing":
        return "is required"
    if kind in {"date_parsing", "date_from_datetime_parsing", "date_type", "date_from_datetime_inexact"}:
        return "must be a date like 2026-12-04"
    if kind in {"uuid_parsing", "uuid_type"}:
        return "is not a valid record id"
    if kind == "string_too_long":
        return f"is too long (at most {ctx.get('max_length')} characters)"
    if kind == "string_too_short":
        return "is required"
    if kind in {"too_long"}:
        return f"has too many entries (at most {ctx.get('max_length')})"
    if kind in {"too_short"}:
        return "needs at least one entry"
    if kind == "extra_forbidden":
        return "is not a field this form takes"
    if kind == "string_pattern_mismatch":
        return "is not in the expected form"
    if kind in {"value_error", "assertion_error"}:
        message = str(error.get("msg") or "").removeprefix("Value error, ").removeprefix("Assertion failed, ")
        return message[:1].lower() + message[1:] if message else "is not valid"
    return "is not valid"


def plain_detail(errors: list[dict[str, Any]]) -> str:
    sentences: list[str] = []
    for error in errors[:6]:
        sentence = f"{_field(tuple(error.get('loc') or ()))}: {_words(error)}."
        if sentence not in sentences:
            sentences.append(sentence)
    return " ".join(sentences) or "Some values are not valid."


class PlainValidationRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Any]:
        handler = super().get_route_handler()

        async def route(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError as exc:
                return JSONResponse(status_code=422, content={"detail": plain_detail(list(exc.errors()))})

        return route
