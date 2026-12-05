"""Provisional specs (client 4 Dec 2026).

Until PROVISIONAL_SPEC_UNTIL (default 31 Dec 2026, end of that day IST) the Owner or Admin may approve a
spec on the minimum: customer, tube size, the paper combination and the glue recipe. Job cards can then be
released while the team fills in the rest; their theory numbers are not trusted. After the date the switch
locks by itself: no new provisional approval, and the production service refuses to release on a spec that
is still provisional.
"""
from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))


def provisional_until() -> date:
    raw = str(os.getenv("PROVISIONAL_SPEC_UNTIL") or "2026-12-31").strip()
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return date(2026, 12, 31)


def provisional_open(today: date | None = None) -> bool:
    return (today or datetime.now(IST).date()) <= provisional_until()


def provisional_blockers(spec, recipe, dynamic: dict) -> list[str]:
    """What a spec still needs before it can be released provisionally (the client's minimum)."""
    out: list[str] = []
    if not str(spec.customer_name or "").strip() and not spec.customer_id:
        out.append("Customer: choose the customer")
    if not spec.tube_size_id:
        out.append("Tube size: choose the tube size")
    layers = list(getattr(recipe, "layers", None) or []) if recipe is not None else []
    if not layers:
        out.append("Paper combination: add the papers and plies")
    try:
        adhesives = json.loads(dynamic.get("adhesive_components_json") or "[]")
        if not 1 <= len(adhesives) <= 6 or abs(sum(float(c.get("ratio_percent") or 0) for c in adhesives) - 100) > .01:
            out.append("Glue: enter 1–6 adhesive components whose ratios total 100%")
    except (ValueError, TypeError, AttributeError):
        out.append("Glue: the adhesive component list is not valid, re-enter it")
    return out
