"""A lot QC put on hold through Change decision (review 29 Nov 2026, N-A).

Only QC or the owner releases it, after a re-test with a reading for every measured check of the lot's QC
profile; the evaluation decides. Inward QC sees it read-only. Holds caused by an out-of-band reading keep their
rule (the re-test needs every failed check, and Inward QC may do it).
"""
from __future__ import annotations

from typing import Any, Optional

from .quality_templates import RETIRED_WEIGHT_PARAMETERS
from .utils.people import person_name

RELEASE_ROLES = frozenset({"QC", "Owner", "Admin"})
_RETIRED = {code for _, code in RETIRED_WEIGHT_PARAMETERS}
_NUMERIC = {"number", "numeric", "decimal"}


def measured_check_codes(profile: Any) -> list[str]:
    """Every check of a QC profile that has a band: record-only, text and retired weight checks are not measured."""
    codes: list[str] = []
    rows = (profile or {}).get("parameters") if isinstance(profile, dict) else None
    for rule in rows or []:
        if not isinstance(rule, dict) or rule.get("applicable") is False or rule.get("record_only"):
            continue
        code = str(rule.get("code") or rule.get("parameter_key") or "")
        if not code or code in _RETIRED or str(rule.get("input_type") or "number").lower() not in _NUMERIC:
            continue
        if rule.get("min") is None and rule.get("max") is None:
            continue
        if code not in codes:
            codes.append(code)
    return codes


def active_change_hold(db: Any, entity_type: str, entity_id: Any, plant_id: Any = None) -> Optional[dict[str, Any]]:
    """The Change decision to Hold still in effect on a lot: newest inspections first, stopping at the last plain
    passing Accept (the lot was released or re-tested in band since). None when readings or a first decision held it."""
    from .models import InventoryQualityInspection

    query = db.query(InventoryQualityInspection).filter(InventoryQualityInspection.entity_type == entity_type,
                                                         InventoryQualityInspection.entity_id == entity_id)
    if plant_id is not None:
        query = query.filter(InventoryQualityInspection.plant_id == str(plant_id))
    for inspection in query.order_by(InventoryQualityInspection.created_at.desc()).limit(25).all():
        change = (inspection.evaluation or {}).get("decision_change") or {}
        if isinstance(change, dict) and change:
            return change if str(change.get("to") or "").upper() == "HOLD" else None
        if str(inspection.status or "").upper() == "PASS" and str(inspection.disposition or "ACCEPT").upper() == "ACCEPT":
            return None
    return None


def may_release(current_user: Optional[dict]) -> bool:
    roles = set((current_user or {}).get("roles") or []) | set((current_user or {}).get("actual_roles") or [])
    return bool(roles & RELEASE_ROLES)


def held_sentence(change: dict[str, Any]) -> str:
    name = change.get("by_name") or person_name(change.get("by"), None, "QC")
    why = " — ".join(str(part) for part in (change.get("reason_label") or change.get("reason_code"), change.get("reason_note")) if part)
    return f"Held by {name}{f' ({why})' if why else ''}. Only QC or the owner can release it after a re-test."


def missing_measured(profile: Any, readings: dict[str, Any]) -> list[str]:
    """Measured checks without a reading, by label."""
    labels = {str(rule.get("code")): str(rule.get("label") or rule.get("code"))
              for rule in ((profile or {}).get("parameters") or []) if isinstance(rule, dict)} if isinstance(profile, dict) else {}
    return [labels.get(code, code) for code in measured_check_codes(profile) if readings.get(code) in (None, "")]
