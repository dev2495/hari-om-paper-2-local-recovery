"""The owner daily pack on paper: the printable HTML, the PDF and the emailed pack (30 Nov 2026, Reports R1).

Decision 11: the emailed / PDF / printable pack uses the same layout as the screen, on two A4 pages.
  Page 1: the period in one line, the KPI tiles in three groups (Orders & money · Floor · Quality & stock) with
          the compare line, the missing-data line, Needs your decision and where the order book is.
  Page 2: the floor by stage (each stage in its own unit), quality by check point, late orders, stock and paper,
          the material check and, on All plants, the plants side by side.

One view model (``owner_pack_view``) feeds both the HTML and the PDF, so they always say the same thing as each
other and as the screen. Honest states: a figure that failed says "Couldn't load", a figure nobody measured says
"Not measured" with the reason (machine use with untimed runs, decision 10), never a 0. ₹ in lakh / crore on
tiles, en-IN numbers, dates like 30 Nov 2026, names instead of codes.
"""
from __future__ import annotations

import html as html_lib
import os
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from typing import Any, Optional

IST = timezone(timedelta(hours=5, minutes=30))
STAGES = (("winder_qty", "Winding", "bamboos"), ("oven_qty", "Oven", "bamboos"), ("process_qty", "Process", "pcs"), ("packing_qty", "Packing", "pcs"))
STAGE_WORDS = {"SLITTING": "Slitting", "WINDER": "Winding", "OVEN": "Oven", "PROCESS": "Process", "PACKING": "Packing", "QC": "QC", "DISPATCH": "Dispatch",
               "INCOMING": "Incoming paper", "FINAL": "Final"}
TARGETS = {"otif_percent": 95.0, "adherence_percent": 92.0, "qc_pass_percent": 95.0}  # decision 6


# ── words for numbers, money and dates ──────────────────────────────────────────────────────────────────


def _num(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def en_in(value: Any, digits: int = 0) -> str:
    """150000 → "1,50,000" (Indian grouping). Not a number → "—"."""
    number = _num(value)
    if number is None:
        return "—"
    text = f"{abs(number):.{digits}f}"
    whole, _, frac = text.partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups: list[str] = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups + [tail])
    if frac:
        frac = frac.rstrip("0")
    return f"{'-' if number < 0 else ''}{whole}{'.' + frac if frac else ''}"


def inr_words(value: Any, rupee: str = "₹") -> str:
    """₹ on a tile: "₹1.26 crore", "₹83.9 lakh", "₹48,200"."""
    number = _num(value)
    if number is None:
        return "—"
    size = abs(number)
    if size >= 1_00_00_000:
        return f"{rupee}{en_in(number / 1_00_00_000, 2)} crore"
    if size >= 1_00_000:
        return f"{rupee}{en_in(number / 1_00_000, 1 if size >= 10_00_000 else 2)} lakh"
    return f"{rupee}{en_in(number)}"


def qty(value: Any, unit: str, digits: int = 0) -> str:
    number = _num(value)
    if number is None:
        return "—"
    singular = {"orders": "order", "cards": "card", "challans": "challan", "bamboos": "bamboo", "days": "day", "items": "item", "runs": "run"}
    return f"{en_in(number, digits)} {singular.get(unit, unit) if number == 1 else unit}"


def pct(value: Any, digits: int = 1) -> str:
    number = _num(value)
    return "—" if number is None else f"{en_in(number, digits)}%"


def _day(value: Any) -> Optional[date]:
    try:
        return date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def date_words(value: Any) -> str:
    day = _day(value)
    return "—" if day is None else f"{day.day} {day:%b %Y}"


def range_words(start: Optional[date], end: Optional[date]) -> str:
    """1–30 Nov 2026 · 30 Nov 2026 · 24 Oct – 5 Nov 2026."""
    if not start or not end:
        return "—"
    if start == end:
        return f"{end.day} {end:%b %Y}"
    if (start.year, start.month) == (end.year, end.month):
        return f"{start.day}–{end.day} {end:%b %Y}"
    if start.year == end.year:
        return f"{start.day} {start:%b} – {end.day} {end:%b %Y}"
    return f"{start.day} {start:%b %Y} – {end.day} {end:%b %Y}"


def _whole_months(start: date, end: date) -> bool:
    return start.day == 1 and (end + timedelta(days=1)).day == 1


def period_tag(start: Optional[date], end: Optional[date]) -> str:
    """The short name of a period: "Nov", "30 Nov", "24–30 Nov"."""
    if not start or not end:
        return "Period"
    if start == end:
        return f"{end.day} {end:%b}"
    if _whole_months(start, end) and (start.year, start.month) == (end.year, end.month):
        return f"{end:%b}"
    if start.day == 1 and (start.year, start.month) == (end.year, end.month):
        return f"{end:%b}"
    return range_words(start, end).replace(f" {end.year}", "")


def _plant_words(report: dict[str, Any]) -> str:
    meta = report.get("meta") or {}
    plants = [row.get("plant_name") for row in meta.get("plants") or [] if row.get("plant_name")]
    scope = str((report.get("filters") or {}).get("plant_scope") or meta.get("plant_scope") or "")
    if not scope or scope.upper() == "ALL":
        return "All plants" if len(plants) != 1 else plants[0]
    return plants[0] if len(plants) == 1 else (plants and ", ".join(plants)) or "Plant"


# ── the view model ──────────────────────────────────────────────────────────────────────────────────────


def _compare_text(change: Optional[dict[str, Any]], label: str, kind: str, good: str, fmt) -> tuple[Optional[str], Optional[str]]:
    """("▲ 12% vs Oct (₹34.5 lakh)", "good"|"bad"|"flat") from a server change block; None when nothing to say."""
    if not change:
        return None, None
    previous, delta = _num(change.get("previous")), _num(change.get("delta"))
    if previous is None or delta is None:
        return None, None
    if abs(delta) < 1e-9:
        return f"= same as {label} ({fmt(previous)})", "flat"
    up = delta > 0
    arrow = "▲" if up else "▼"
    if kind == "points" or change.get("kind") == "points":
        words = f"{arrow} {en_in(abs(delta), 1)} points vs {label} ({fmt(previous)})"
    else:
        relative = _num(change.get("delta_percent"))
        if relative is None:  # the period before was 0: a % of nothing means nothing
            return None, None
        words = f"{arrow} {en_in(abs(relative), 0 if abs(relative) >= 10 else 1)}% vs {label} ({fmt(previous)})"
    tone = "flat" if good == "none" else ("good" if up == (good == "up") else "bad")
    return words, tone


def _tile(label: str, scope: str, value: Any, text: str, detail: str = "", *, change: Optional[dict[str, Any]] = None, compare_label: str = "",
          kind: str = "relative", good: str = "up", fmt=None, reason: Optional[str] = None, failed: Optional[str] = None,
          not_measured: bool = False, note: str = "", tone: Optional[str] = None) -> dict[str, Any]:
    if failed:
        return {"label": label, "scope": scope, "state": "failed", "value": "Couldn't load", "detail": failed, "compare": None, "compare_tone": None, "note": "", "tone": None}
    if not_measured or value is None:
        return {"label": label, "scope": scope, "state": "not_measured", "value": "Not measured", "detail": reason or "Nothing to measure in this period",
                "compare": None, "compare_tone": None, "note": "", "tone": None}
    words, compare_tone = _compare_text(change, compare_label, kind, good, fmt or (lambda v: en_in(v))) if change else (None, None)
    return {"label": label, "scope": scope, "state": "ok", "value": text, "detail": detail, "compare": words, "compare_tone": compare_tone, "note": note, "tone": tone}


def owner_pack_view(report: dict[str, Any], *, report_date: Optional[date] = None, rupee: str = "₹") -> dict[str, Any]:
    """Everything both renderers print, already in words."""
    headline = report.get("headline") or {}
    reasons = report.get("headline_reasons") or {}
    filters = report.get("filters") or {}
    start, end = _day(filters.get("start_date")), _day(filters.get("end_date"))
    compare = report.get("compare") or {}
    prev = compare.get("period") or {}
    prev_start, prev_end = _day(prev.get("start_date")), _day(prev.get("end_date"))
    tag = period_tag(start, end)
    vs = (f"{prev_end:%b}" if prev_start and prev_end and _whole_months(prev_start, prev_end) and prev_start.month == prev_end.month
          else period_tag(prev_start, prev_end)) if prev_start else ""
    if prev_start and prev_end and prev_start == prev_end and end and prev_end == end - timedelta(days=1):
        vs = "yesterday"
    changes: dict[str, Any] = dict(compare.get("change") or {})
    for name, block in (compare.get("sections") or {}).items():
        for key, value in ((block or {}).get("change") or {}).items():
            changes.setdefault(f"{name}.{key}", value)

    sales, production, quality, dispatch, inventory = (report.get(k) or {} for k in ("sales", "production", "quality", "dispatch", "inventory"))
    s, p, q, d, inv = (r.get("summary") or {} for r in (sales, production, quality, dispatch, inventory))
    money = lambda v: inr_words(v, rupee)  # noqa: E731

    def failed(key: str) -> Optional[str]:
        reason = reasons.get(key)
        return reason[len("Couldn't load: "):] if reason and reason.startswith("Couldn't load") else None

    def why(key: str) -> Optional[str]:
        reason = reasons.get(key)
        return None if not reason or reason.startswith("Couldn't load") else reason

    use_measured = headline.get("machine_use_measured")
    groups = [
        {"title": "Orders & money", "tiles": [
            _tile("Dispatched", tag, headline.get("dispatch_value"), money(headline.get("dispatch_value")),
                  f"{qty(headline.get('dispatch_qty'), 'pcs')} · {qty(headline.get('sealed_dispatches'), 'challans')}",
                  change=changes.get("dispatch_value"), compare_label=vs, fmt=money, failed=failed("dispatch_value"), reason=why("dispatch_value")),
            _tile("Dispatched pieces", tag, headline.get("dispatch_qty"), qty(headline.get("dispatch_qty"), "pcs"),
                  f"{qty(headline.get('closed_orders'), 'orders')} closed", change=changes.get("dispatch_qty"), compare_label=vs,
                  fmt=lambda v: qty(v, "pcs"), failed=failed("dispatch_qty"), reason=why("dispatch_qty")),
            _tile("Open order book", "Now", headline.get("open_value"), money(headline.get("open_value")),
                  f"{qty(headline.get('open_orders'), 'orders')} open · {en_in(headline.get('approval_queue'))} {'waits' if _num(headline.get('approval_queue')) == 1 else 'wait'} for approval",
                  failed=failed("open_value"), reason=why("open_value")),
            _tile("Orders booked", tag, headline.get("orders_created"), qty(headline.get("orders_created"), "orders"), "New orders in the period",
                  change=changes.get("orders_created"), compare_label=vs, fmt=lambda v: qty(v, "orders"), failed=failed("orders_created"),
                  reason=why("orders_created")),
            _tile("On time, in full", tag, headline.get("otif_percent"), pct(headline.get("otif_percent")),
                  f"{qty((s.get('otif_measured')), 'orders')} closed with a due date · target 95%", change=changes.get("otif_percent"),
                  compare_label=vs, kind="points", fmt=pct, failed=failed("otif_percent"), reason=why("otif_percent"),
                  tone="bad" if (_num(headline.get("otif_percent")) or 100) < TARGETS["otif_percent"] else None),
            _tile("Order → last dispatch", tag, headline.get("order_to_dispatch_days"), qty(headline.get("order_to_dispatch_days"), "days", 1),
                  "Average, orders closed in the period", change=changes.get("order_to_dispatch_days"), compare_label=vs, good="down",
                  fmt=lambda v: qty(v, "days", 1), failed=failed("order_to_dispatch_days"), reason=why("order_to_dispatch_days")),
        ]},
        {"title": "Floor", "tiles": [
            _tile("Packed", tag, headline.get("packed_qty"), qty(headline.get("packed_qty"), "pcs"), "Boxes packed in the period",
                  change=changes.get("packed_qty"), compare_label=vs, fmt=lambda v: qty(v, "pcs"), failed=failed("packed_qty"), reason=why("packed_qty")),
            _tile("Open job cards", "Now", headline.get("active_job_cards"), en_in(headline.get("active_job_cards")),
                  f"{qty(headline.get('ready_job_count'), 'cards')} ready at the gate", failed=failed("active_job_cards"), reason=why("active_job_cards")),
            _tile("Stopped cards", "Now", headline.get("blocked_jobs"), en_in(headline.get("blocked_jobs")), "On a QC hold, or the stage not started",
                  failed=failed("blocked_jobs"), reason=why("blocked_jobs"), tone="bad" if (_num(headline.get("blocked_jobs")) or 0) > 0 else None),
            _tile("Schedule kept", tag, headline.get("adherence_percent"), pct(headline.get("adherence_percent")), "Planned slots done in their own slot · target 92%",
                  change=changes.get("adherence_percent"), compare_label=vs, kind="points", fmt=pct, failed=failed("adherence_percent"),
                  reason=why("adherence_percent")),
            _tile("Machine use", tag, headline.get("machine_use_percent"), pct(headline.get("machine_use_percent")),
                  "Run hours ÷ available shift hours", change=changes.get("machine_use_percent") if use_measured else None, compare_label=vs,
                  kind="points", fmt=pct, failed=failed("machine_use_percent"), reason=why("machine_use_percent"), not_measured=use_measured is False),
            _tile("Late orders", "Now", headline.get("delayed_orders"), en_in(headline.get("delayed_orders")), "Open orders past their due date",
                  failed=failed("delayed_orders"), reason=why("delayed_orders"), tone="bad" if (_num(headline.get("delayed_orders")) or 0) > 0 else None),
        ]},
        {"title": "Quality & stock", "tiles": [
            _tile("QC pass rate", tag, headline.get("qc_pass_percent"), pct(headline.get("qc_pass_percent")),
                  f"{qty(headline.get('qc_checked'), 'checks')} · {en_in(headline.get('qc_failed'))} failed · target 95%", change=changes.get("qc_pass_percent"),
                  compare_label=vs, kind="points", fmt=pct, failed=failed("qc_pass_percent"), reason=why("qc_pass_percent"),
                  tone="bad" if (_num(headline.get("qc_pass_percent")) or 100) < TARGETS["qc_pass_percent"] else None),
            _tile("QC holds", "Now", headline.get("active_qc_holds"), en_in(headline.get("active_qc_holds")), "Waiting for a quality decision",
                  failed=failed("active_qc_holds"), reason=why("active_qc_holds")),
            _tile("Stock value", "Now", headline.get("inventory_value"), money(headline.get("inventory_value")),
                  f"Paper {qty(inv.get('paper_kg'), 'kg')} · {qty(inv.get('qc_hold_qty'), 'kg')} waits for QC", failed=failed("inventory_value"),
                  reason=why("inventory_value"),
                  note=f"{en_in(inv.get('no_cost_count'))} item{'s have' if (_num(inv.get('no_cost_count')) or 0) != 1 else ' has'} no cost" if (_num(inv.get("no_cost_count")) or 0) > 0 else ""),
            _tile("Low stock", "Now", headline.get("low_stock_items"), en_in(headline.get("low_stock_items")), "Usable below the reorder level",
                  failed=failed("low_stock_items"), reason=why("low_stock_items")),
        ]},
    ]

    # The floor: each stage in its own unit, never added together.
    series = production.get("series") or []
    stages = []
    for key, label, unit in STAGES:
        values = [(_num(row.get(key)) or 0.0) for row in series]
        stages.append({"label": label, "unit": unit, "total": sum(values), "text": qty(sum(values), unit), "bars": values,
                       "buckets": [str(row.get("bucket") or "") for row in series]})
    pipeline = [{"stage": STAGE_WORDS.get(str(row.get("stage_type") or "").upper(), str(row.get("stage_type") or "").title()), "count": int(row.get("count") or 0)}
                for row in production.get("stage_pipeline") or []]
    fail_by_stage = [{"stage": STAGE_WORDS.get(str(row.get("stage_type") or "").upper(), str(row.get("stage_type") or "").title()), "count": int(row.get("count") or 0)}
                     for row in quality.get("fail_by_stage") or []]

    late = [{"order": row.get("order_no") or "Order", "customer": row.get("customer_name") or "—", "due": date_words(row.get("due_date")),
             "days_late": qty(row.get("days_late"), "days")} for row in (sales.get("delayed_rows") or [])[:6]]
    by_type = [{"label": row.get("label") or str(row.get("type") or "").title(), "value": _num(row.get("value_inr")) or 0.0,
                "text": money(row.get("value_inr"))} for row in inv.get("value_by_type") or [] if (_num(row.get("value_inr")) or 0) > 0]
    low = [{"name": row.get("name") or row.get("item_code") or "Material", "usable": qty(row.get("usable_qty", row.get("available_qty")), str(row.get("unit") or "").lower()),
            "reorder": qty(row.get("reorder_level"), str(row.get("unit") or "").lower()), "level": "Critical" if row.get("severity") == "CRITICAL" else "Warning"}
           for row in ((inventory.get("risk_items") or {}).get("low_stock") or [])[:4]]

    variance = report.get("variance") or report.get("reconciliation") or {}
    v = variance.get("summary") or {}
    material_rows = []
    materials = variance.get("materials")
    if isinstance(materials, list):
        # 30 Nov Reports R4: one honest status per material (Count needed until that material is counted).
        live = [row for row in materials if row.get("status") not in ("MATCHED", "NO_USE")]
        counted = v.get("all_counted") is True
        counted_n, active_n = _num(v.get("counted_items")), _num(v.get("active_items"))
        for row in live[:6]:
            unit = str(row.get("unit") or "kg")
            actual = _num(row.get("actual"))
            material_rows.append({
                "name": row.get("name") or row.get("code") or "Material", "code": row.get("code") or "",
                "issued": qty(row.get("issued"), unit), "recipe": qty(row.get("recipe"), unit),
                "counted": qty(actual, unit) if row.get("counted") and actual is not None else "not counted",
                "status": row.get("status_label") or "Count needed",
            })
        if counted:
            line = "Counted: the gap is judged against each material's limit."
        elif counted_n and active_n:
            line = f"Actual use is counted for {en_in(counted_n)} of {en_in(active_n)} materials; the rest are not judged yet (Month-end close)."
        else:
            line = "The month is not closed: actual use is not counted, so no gap is judged yet (Month-end close)."
    else:
        counted = v.get("actual_entered") is True
        for row in (variance.get("items") or [])[:6]:
            uom = str(row.get("uom") or "kg").lower()
            unit = "pcs" if uom in ("pcs", "nos", "pc", "no") else "kg"
            actual = _num(row.get("actual"))
            material_rows.append({
                "name": row.get("name") or row.get("item_code") or "Material", "code": row.get("item_code") or "",
                "issued": qty(row.get("ledger"), unit), "recipe": qty(row.get("theoretical"), unit),
                "counted": qty(actual, unit) if counted and actual is not None else "not counted",
                "status": ("Over the limit" if row.get("over_tolerance") else "Within the limit") if counted and actual is not None else "Count needed",
            })
        line = ("Counted: the gap is judged against each material's limit." if counted else
                "The month is not closed: actual use is not counted, so no gap is judged yet (Month-end close).")
    month_day = _day(f"{v.get('month')}-01") if v.get("month") else end
    material = {"month": f"{month_day:%B %Y}" if month_day else "", "counted": counted, "rows": material_rows, "line": line}

    plants = []
    rows = report.get("plant_compare") or []
    if len(rows) > 1:
        for row in rows:
            plants.append({"plant": row.get("plant_name") or row.get("plant_code") or "Plant", "dispatched": qty(row.get("dispatch_qty"), "pcs"),
                           "on_time": pct(row.get("otif_percent")) if row.get("otif_percent") is not None else "—",
                           "cards": en_in(row.get("job_cards")), "stopped": en_in(row.get("blocked_jobs")), "stock": money(row.get("inventory_value")),
                           "late": en_in(row.get("delayed_orders")), "low": en_in(row.get("low_stock"))})

    notes = [str(note.get("text")) for note in ((report.get("meta") or {}).get("data_notes") or []) if note and note.get("text")]
    meta = report.get("meta") or {}
    calculated = meta.get("calculated_at")
    try:
        when = datetime.fromisoformat(str(calculated).replace("Z", "+00:00")).astimezone(IST) if calculated else datetime.now(IST)
    except ValueError:
        when = datetime.now(IST)
    view = {
        "title": "Owner daily pack",
        "plant": _plant_words(report),
        "period": range_words(start, end),
        "tag": tag,
        "compare_label": vs,
        "compare_period": range_words(prev_start, prev_end) if prev_start else "",
        "generated": f"{when.day} {when:%b %Y}, {when:%H:%M} IST",
        "report_date": date_words(report_date.isoformat()) if report_date else "",
        "groups": groups,
        "notes": notes,
        "needs": list(report.get("needs_decision") or [])[:7],
        "order_book": {
            "open_value": money(s.get("open_value")), "open_orders": qty(s.get("open_orders"), "orders"),
            "steps": [
                {"label": "Waiting approval", "value": qty(s.get("approval_queue"), "orders")},
                {"label": "Released, in work", "value": qty(s.get("backlog_orders"), "orders")},
                {"label": "Cards at the gate", "value": qty(d.get("ready_job_count"), "cards")},
                {"label": "Late", "value": qty(s.get("delayed_orders"), "orders")},
            ],
        },
        "stages": stages,
        "pipeline": pipeline,
        "adherence": pct(headline.get("adherence_percent")) if headline.get("adherence_percent") is not None else (why("adherence_percent") or "—"),
        "machine_use": pct(headline.get("machine_use_percent")) if use_measured else f"Not measured · {why('machine_use_percent') or 'no timed runs'}",
        "quality": {"pass_rate": pct(q.get("pass_rate")) if q.get("pass_rate") is not None else "Not measured", "checked": en_in(q.get("checked")),
                    "failed": en_in(q.get("failed")), "fail_by_stage": fail_by_stage, "holds": en_in(q.get("active_holds"))},
        "late": late,
        "stock": {"total": money(inv.get("total_value")), "by_type": by_type, "qc_hold": qty(inv.get("qc_hold_qty"), "kg"),
                  "on_hold": qty(inv.get("blocked_qty"), "kg"), "usable": qty(inv.get("usable_kg"), "kg"), "low": low},
        "material": material,
        "plants": plants,
    }
    view["sentence"] = headline_sentence(view, headline)
    return view


def headline_sentence(view: dict[str, Any], headline: dict[str, Any]) -> str:
    """The period in one line: "Plant A dispatched ₹90,625 (7,250 pcs) in Nov; 1 card stopped; nothing late." """
    tiles = {tile["label"]: tile for group in view["groups"] for tile in group["tiles"]}
    parts = []
    dispatched = tiles.get("Dispatched")
    if dispatched and dispatched["state"] == "ok":
        pieces = tiles.get("Dispatched pieces")
        piece_text = f" ({pieces['value']})" if pieces and pieces["state"] == "ok" else ""
        trend = f", {dispatched['compare'].split(' (')[0]}" if dispatched.get("compare") else ""
        parts.append(f"{view['plant']} dispatched {dispatched['value']}{piece_text} in {view['tag']}{trend}")
    packed = tiles.get("Packed")
    if packed and packed["state"] == "ok":
        parts.append(f"packed {packed['value']}")
    late = _num(headline.get("delayed_orders"))
    stopped = _num(headline.get("blocked_jobs"))
    worries = []
    if late:
        worries.append(f"{en_in(late)} order{'s' if late != 1 else ''} late")
    if stopped:
        worries.append(f"{en_in(stopped)} card{'s' if stopped != 1 else ''} stopped")
    holds = _num(headline.get("active_qc_holds"))
    if holds:
        worries.append(f"{en_in(holds)} on QC hold")
    if worries:
        parts.append(", ".join(worries))
    elif late is not None and stopped is not None:
        parts.append("nothing late or stopped")
    return ("; ".join(parts) + ".") if parts else "The figures for this period could not be loaded."


# ── HTML (the printable pack and the email body) ────────────────────────────────────────────────────────

_CSS = """
@page { size: A4 portrait; margin: 11mm 11mm 12mm; }
* { box-sizing: border-box; }
body { margin: 0; font: 11.5px/1.45 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Noto Sans", sans-serif; color: #14202b; background: #f4f6f8; }
.sheet { max-width: 794px; margin: 0 auto; padding: 18px; background: #fff; }
.page2 { break-before: page; page-break-before: always; padding-top: 14px; }
.top { display: flex; justify-content: space-between; align-items: flex-end; gap: 12px; border-bottom: 1px solid #d9e0e6; padding-bottom: 8px; }
.crumb { color: #5b6b79; font-size: 10.5px; }
h1 { margin: 2px 0 0; font-size: 20px; letter-spacing: -.01em; }
.when { text-align: right; color: #5b6b79; font-size: 10.5px; }
.tag { display: inline-block; border-radius: 5px; padding: 0 5px; font-size: 9.5px; font-weight: 700; line-height: 15px; }
.tag.p { background: #e3f1f3; color: #0b5c67; } .tag.n { background: #eef0f3; color: #3c4a57; }
.band { margin-top: 10px; border: 1px solid #d9e0e6; border-radius: 10px; background: #f2f8f9; padding: 8px 12px; font-size: 12.5px; }
.band b { color: #0b5c67; }
.group { margin-top: 10px; }
.group h2, h3 { margin: 0 0 5px; font-size: 11px; text-transform: uppercase; letter-spacing: .05em; color: #5b6b79; }
.tiles { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 6px; }
.tile { border: 1px solid #d9e0e6; border-radius: 9px; padding: 6px 9px; break-inside: avoid; }
.tile .l { font-size: 10px; font-weight: 600; color: #5b6b79; }
.tile .v { font-size: 16px; font-weight: 700; font-variant-numeric: tabular-nums; }
.tile .v.bad { color: #b4233c; } .tile .v.muted { color: #6b7785; font-size: 13.5px; }
.tile .d { font-size: 10px; color: #5b6b79; } .tile .c { font-size: 10px; font-weight: 700; }
.c.good { color: #127a4b; } .c.bad { color: #b4233c; } .c.flat { color: #5b6b79; }
.note { color: #9a5b00; font-size: 10px; font-weight: 600; }
.missing { margin-top: 8px; font-size: 10.5px; color: #8a5300; }
.panel { margin-top: 10px; border: 1px solid #d9e0e6; border-radius: 10px; padding: 8px 11px; break-inside: avoid; }
.panel h3 { color: #14202b; text-transform: none; letter-spacing: 0; font-size: 13px; margin: 0; }
.panel .hint { color: #5b6b79; font-size: 10.5px; margin: 1px 0 6px; }
.need { display: flex; gap: 8px; padding: 5px 0; border-top: 1px solid #eef1f4; }
.need:first-of-type { border-top: 0; }
.dot { flex: 0 0 8px; height: 8px; margin-top: 5px; border-radius: 50%; background: #c98a00; } .dot.alert { background: #b4233c; }
.need b { display: block; font-size: 11.5px; } .need span { color: #5b6b79; font-size: 10.5px; }
.need .who { margin-left: auto; white-space: nowrap; color: #5b6b79; font-size: 10px; }
.steps { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 6px; }
.step { background: #f6f8fa; border-radius: 8px; padding: 5px 8px; } .step b { display: block; font-size: 13px; } .step span { color: #5b6b79; font-size: 10px; }
.two { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
.stages { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 6px; }
.stage { background: #f6f8fa; border-radius: 8px; padding: 6px 8px; }
.stage .t { font-size: 10px; color: #5b6b79; font-weight: 600; } .stage .n { font-size: 13.5px; font-weight: 700; }
.bars { display: flex; align-items: flex-end; gap: 2px; height: 26px; margin-top: 4px; }
.bars i { flex: 1; background: #0e7c86; border-radius: 2px 2px 0 0; min-height: 1px; }
.bars i.z { background: #dde3e8; }
table { width: 100%; border-collapse: collapse; font-size: 10.5px; }
th { text-align: left; font-size: 9.5px; text-transform: uppercase; letter-spacing: .04em; color: #5b6b79; border-bottom: 1px solid #d9e0e6; padding: 3px 4px; }
td { border-bottom: 1px solid #eef1f4; padding: 3px 4px; } td.r, th.r { text-align: right; font-variant-numeric: tabular-nums; }
.stack { display: flex; height: 9px; border-radius: 5px; overflow: hidden; background: #e7ecf0; margin: 4px 0; }
.foot { margin-top: 10px; color: #6b7785; font-size: 9.5px; display: flex; justify-content: space-between; }
.muted { color: #5b6b79; }
"""

_STACK_COLOURS = ("#0e7c86", "#2f6fd6", "#7a5bd1", "#d9822b", "#1593a8", "#c98a00")


def _e(value: Any) -> str:
    return html_lib.escape(str(value if value is not None else ""))


def _tile_html(tile: dict[str, Any]) -> str:
    scope = "n" if tile["scope"] == "Now" else "p"
    value_class = "muted" if tile["state"] != "ok" else ("bad" if tile.get("tone") == "bad" else "")
    compare = f'<div class="c {tile["compare_tone"]}">{_e(tile["compare"])}</div>' if tile.get("compare") else ""
    note = f'<div class="note">{_e(tile["note"])}</div>' if tile.get("note") else ""
    return (f'<div class="tile"><div class="l"><span class="tag {scope}">{_e(tile["scope"])}</span> {_e(tile["label"])}</div>'
            f'<div class="v {value_class}">{_e(tile["value"])}</div><div class="d">{_e(tile["detail"])}</div>{compare}{note}</div>')


def render_html(view: dict[str, Any]) -> str:
    out: list[str] = []
    w = out.append
    w(f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
      f'<title>{_e(view["title"])} · {_e(view["plant"])} · {_e(view["period"])}</title><style>{_CSS}</style></head><body><div class="sheet">')
    # ── page 1 ──
    w(f'<div class="top"><div><div class="crumb">Hari Om ERP · Reports › Owner daily pack · {_e(view["plant"])}</div><h1>{_e(view["title"])}</h1>'
      f'<div class="muted"><span class="tag p">{_e(view["tag"])}</span> = {_e(view["period"])}'
      + (f', compared with {_e(view["compare_period"])}' if view.get("compare_period") else "")
      + f' · <span class="tag n">Now</span> = as it stands at {_e(view["generated"])}</div></div>'
      f'<div class="when">{_e(view["plant"])}<br>Figures of {_e(view["generated"])}</div></div>')
    w(f'<div class="band"><b>{_e(view["period"])} in one line:</b> {_e(view["sentence"])}</div>')
    for group in view["groups"]:
        w(f'<div class="group"><h2>{_e(group["title"])}</h2><div class="tiles">{"".join(_tile_html(t) for t in group["tiles"])}</div></div>')
    if view["notes"]:
        w(f'<div class="missing"><b>Missing data:</b> {" · ".join(_e(n) for n in view["notes"])}</div>')
    w('<div class="two">')
    w('<div class="panel"><h3>Needs your decision</h3><p class="hint">Most urgent first. Each line opens its list in the app.</p>')
    if view["needs"]:
        for item in view["needs"]:
            w(f'<div class="need"><i class="dot {"alert" if item.get("tone") == "alert" else ""}"></i><div><b>{_e(item.get("title"))}</b>'
              f'<span>{_e(item.get("detail"))}</span></div><div class="who">{_e(item.get("who"))}</div></div>')
    else:
        w('<p class="muted">Nothing is late, stopped, held or short right now.</p>')
    w('</div>')
    ob = view["order_book"]
    w(f'<div class="panel"><h3>Where the order book is</h3><p class="hint"><span class="tag n">Now</span> {_e(ob["open_value"])} open · {_e(ob["open_orders"])}</p>'
      f'<div class="steps" style="grid-template-columns:repeat(2,minmax(0,1fr))">'
      + "".join(f'<div class="step"><b>{_e(st["value"])}</b><span>{_e(st["label"])}</span></div>' for st in ob["steps"]) + '</div></div>')
    w('</div>')
    # ── page 2 ──
    w('<div class="page2">')
    w(f'<div class="panel"><h3>The floor</h3><p class="hint"><span class="tag p">{_e(view["tag"])}</span> Good output per stage, each in its own unit. '
      f'Schedule kept {_e(view["adherence"])} · Machine use {_e(view["machine_use"])}</p><div class="stages">')
    for stage in view["stages"]:
        top = max(stage["bars"] or [0]) or 1
        bars = "".join(f'<i class="{"z" if not value else ""}" style="height:{max(4, round(value / top * 100)) if value else 4}%"></i>' for value in stage["bars"])
        w(f'<div class="stage"><div class="t">{_e(stage["label"])} · {_e(stage["unit"])}</div><div class="n">{_e(stage["text"])}</div><div class="bars">{bars}</div></div>')
    w('</div>')
    if view["pipeline"]:
        w('<p class="hint" style="margin-top:6px">Open cards now: ' + " · ".join(f'{_e(row["stage"])} {_e(row["count"])}' for row in view["pipeline"]) + '</p>')
    w('</div>')
    qv = view["quality"]
    w('<div class="two">')
    w(f'<div class="panel"><h3>Quality</h3><p class="hint"><span class="tag p">{_e(view["tag"])}</span> Pass rate {_e(qv["pass_rate"])} · {_e(qv["checked"])} checks · '
      f'{_e(qv["failed"])} failed · {_e(qv["holds"])} on hold now</p>')
    if qv["fail_by_stage"]:
        w('<table><tr><th>Where it failed</th><th class="r">Failed</th></tr>' + "".join(
            f'<tr><td>{_e(row["stage"])}</td><td class="r">{_e(en_in(row["count"]))}</td></tr>' for row in qv["fail_by_stage"][:5]) + '</table>')
    else:
        w('<p class="muted">No failed check in this period.</p>')
    w('</div>')
    w('<div class="panel"><h3>Late orders</h3><p class="hint"><span class="tag n">Now</span> Oldest first.</p>')
    if view["late"]:
        w('<table><tr><th>Order</th><th>Customer</th><th>Due</th><th class="r">Late</th></tr>' + "".join(
            f'<tr><td>{_e(r["order"])}</td><td>{_e(r["customer"])}</td><td>{_e(r["due"])}</td><td class="r">{_e(r["days_late"])}</td></tr>' for r in view["late"]) + '</table>')
    else:
        w('<p class="muted">No open order is past its due date.</p>')
    w('</div></div>')
    st = view["stock"]
    total = sum(row["value"] for row in st["by_type"]) or 1
    stack = "".join(f'<i style="width:{row["value"] / total * 100:.2f}%;background:{_STACK_COLOURS[i % len(_STACK_COLOURS)]}"></i>' for i, row in enumerate(st["by_type"]))
    w(f'<div class="panel"><h3>Stock and paper</h3><p class="hint"><span class="tag n">Now</span> {_e(st["total"])} in stock · usable paper {_e(st["usable"])} · '
      f'{_e(st["qc_hold"])} waits for QC · {_e(st["on_hold"])} on hold</p><div class="stack">{stack}</div><p class="hint">'
      + " · ".join(f'{_e(row["label"])} {_e(row["text"])}' for row in st["by_type"]) + '</p>')
    if st["low"]:
        w('<table><tr><th>Below reorder level</th><th class="r">Usable</th><th class="r">Reorder at</th><th>Level</th></tr>' + "".join(
            f'<tr><td>{_e(r["name"])}</td><td class="r">{_e(r["usable"])}</td><td class="r">{_e(r["reorder"])}</td><td>{_e(r["level"])}</td></tr>' for r in st["low"]) + '</table>')
    w('</div>')
    mat = view["material"]
    w(f'<div class="panel"><h3>Material check, {_e(mat["month"])}</h3><p class="hint">Issued from stores vs what the recipes say vs the month-end count. {_e(mat["line"])}</p>')
    if mat["rows"]:
        w('<table><tr><th>Material</th><th class="r">Issued</th><th class="r">Recipe use</th><th class="r">Counted</th><th>Status</th></tr>' + "".join(
            f'<tr><td>{_e(r["name"])}</td><td class="r">{_e(r["issued"])}</td><td class="r">{_e(r["recipe"])}</td><td class="r">{_e(r["counted"])}</td><td>{_e(r["status"])}</td></tr>'
            for r in mat["rows"]) + '</table>')
    else:
        w('<p class="muted">No material issued in this month yet.</p>')
    w('</div>')
    if view["plants"]:
        w('<div class="panel"><h3>Plants side by side</h3><table><tr><th>Plant</th><th class="r">Dispatched</th><th class="r">On time</th><th class="r">Open cards</th>'
          '<th class="r">Stopped</th><th class="r">Stock</th><th class="r">Late</th><th class="r">Low stock</th></tr>' + "".join(
              f'<tr><td>{_e(r["plant"])}</td><td class="r">{_e(r["dispatched"])}</td><td class="r">{_e(r["on_time"])}</td><td class="r">{_e(r["cards"])}</td>'
              f'<td class="r">{_e(r["stopped"])}</td><td class="r">{_e(r["stock"])}</td><td class="r">{_e(r["late"])}</td><td class="r">{_e(r["low"])}</td></tr>'
              for r in view["plants"]) + '</table></div>')
    w(f'<div class="foot"><span>Hari Om ERP · Owner daily pack · {_e(view["plant"])} · {_e(view["period"])}</span><span>Figures of {_e(view["generated"])}</span></div>')
    w('</div></div></body></html>')
    return "".join(out)


# ── PDF (reportlab, the same two pages) ─────────────────────────────────────────────────────────────────

_FONT_CANDIDATES = (
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ("/usr/share/fonts/dejavu/DejaVuSans.ttf", "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf"),
    ("/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf", "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf"),
    ("/Library/Fonts/Arial Unicode.ttf", "/Library/Fonts/Arial Unicode.ttf"),
    ("/System/Library/Fonts/Supplemental/Arial Unicode.ttf", "/System/Library/Fonts/Supplemental/Arial Unicode.ttf"),
)
# Characters the pack prints that a font may not have, and what to print instead.
_STAND_INS = {"₹": "Rs ", "▲": "up ", "▼": "down ", "→": "to", "›": ">", "÷": "/", "…": "...", "–": "-", "—": "-", "·": "-", "’": "'", "‘": "'"}
_HELVETICA_MISSING = frozenset("₹▲▼→")  # WinAnsi has the rest
_FONTS: Optional[tuple[str, str, frozenset]] = None


def pdf_fonts() -> tuple[str, str, frozenset]:
    """(regular, bold, characters the font lacks): a Unicode TTF when the machine has one (DejaVu on Debian with
    fonts-dejavu-core), else Helvetica. A missing ₹ prints as "Rs", a missing ▲ / ▼ as "up" / "down"."""
    global _FONTS
    if _FONTS is not None:
        return _FONTS
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    extra = os.getenv("OWNER_PACK_FONT")
    candidates = ((extra, os.getenv("OWNER_PACK_FONT_BOLD") or extra),) + _FONT_CANDIDATES if extra else _FONT_CANDIDATES
    for regular, bold in candidates:
        if regular and os.path.exists(regular) and bold and os.path.exists(bold):
            try:
                face = TTFont("OwnerPack", regular)
                pdfmetrics.registerFont(face)
                pdfmetrics.registerFont(TTFont("OwnerPack-Bold", bold))
                glyphs = getattr(face.face, "charToGlyph", {}) or {}
                _FONTS = ("OwnerPack", "OwnerPack-Bold", frozenset(ch for ch in _STAND_INS if ord(ch) not in glyphs))
                return _FONTS
            except Exception:  # a broken font file: try the next
                continue
    _FONTS = ("Helvetica", "Helvetica-Bold", _HELVETICA_MISSING)
    return _FONTS


def render_pdf(report: dict[str, Any], *, report_date: Optional[date] = None) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.pdfgen import canvas

    regular, bold, missing = pdf_fonts()
    view = owner_pack_view(report, report_date=report_date, rupee="Rs " if "₹" in missing else "₹")
    ellipsis = "..." if "…" in missing else "…"

    def clean(text: Any) -> str:
        words = str(text if text is not None else "")
        for char in missing:
            words = words.replace(char, _STAND_INS[char])
        return words.replace("  ", " ")

    ink, muted, line, teal, rose, green, amber, soft = (colors.HexColor(c) for c in ("#14202b", "#5b6b79", "#d9e0e6", "#0e7c86", "#b4233c", "#127a4b", "#c98a00", "#f6f8fa"))
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    pdf.setTitle(f"Owner daily pack · {view['plant']} · {view['period']}")
    width, height = A4
    left, right = 12 * mm, width - 12 * mm
    inner = right - left

    def text(x: float, y: float, words: Any, size: float = 8.5, font: Optional[str] = None, colour=ink, max_width: Optional[float] = None, align: str = "left") -> None:
        value = clean(words)
        font = font or regular
        if max_width:
            while value and stringWidth(value, font, size) > max_width:
                value = value[: -(len(ellipsis) + 1)].rstrip() + ellipsis
        pdf.setFont(font, size)
        pdf.setFillColor(colour)
        if align == "right":
            pdf.drawRightString(x, y, value)
        else:
            pdf.drawString(x, y, value)

    def box(x: float, y: float, w: float, h: float, fill=None, stroke=line, radius: float = 2.5 * mm) -> None:
        if stroke is not None:
            pdf.setStrokeColor(stroke)
            pdf.setLineWidth(0.6)
        if fill is not None:
            pdf.setFillColor(fill)
        pdf.roundRect(x, y, w, h, radius, stroke=1 if stroke is not None else 0, fill=1 if fill is not None else 0)

    def footer(page: int) -> None:
        text(left, 7 * mm, f"Hari Om ERP · Owner daily pack · {view['plant']} · {view['period']}", 7, colour=muted)
        text(right, 7 * mm, f"Figures of {view['generated']} · page {page} of 2", 7, colour=muted, align="right")

    # ── page 1 ──
    y = height - 14 * mm
    text(left, y, f"Reports › Owner daily pack · {view['plant']}", 7.5, colour=muted)
    y -= 7 * mm
    text(left, y, view["title"], 17, bold)
    text(right, y, view["plant"], 9, bold, align="right")
    y -= 5 * mm
    scope = f"{view['tag']} = {view['period']}" + (f", compared with {view['compare_period']}" if view.get("compare_period") else "") + f" · Now = as it stands at {view['generated']}"
    text(left, y, scope, 7.5, colour=muted, max_width=inner)
    y -= 4 * mm
    band_h = 9 * mm
    box(left, y - band_h, inner, band_h, fill=colors.HexColor("#f2f8f9"))
    text(left + 3 * mm, y - 5.7 * mm, f"{view['period']} in one line: {view['sentence']}", 8.5, bold, colour=colors.HexColor("#0b5c67"), max_width=inner - 6 * mm)
    y -= band_h + 4 * mm

    col_gap = 2.5 * mm
    tile_w = (inner - 2 * col_gap) / 3
    tile_h = 17 * mm
    for group in view["groups"]:
        text(left, y, group["title"].upper(), 7.5, bold, colour=muted)
        y -= 2 * mm
        for index, tile in enumerate(group["tiles"]):
            row, col = divmod(index, 3)
            x = left + col * (tile_w + col_gap)
            top = y - row * (tile_h + col_gap)
            box(x, top - tile_h, tile_w, tile_h, fill=colors.white)
            text(x + 2.5 * mm, top - 4 * mm, f"[{tile['scope']}] {tile['label']}", 7, bold, colour=muted, max_width=tile_w - 5 * mm)
            ok = tile["state"] == "ok"
            text(x + 2.5 * mm, top - 9.2 * mm, tile["value"], 12.5 if ok else 10, bold, colour=(rose if tile.get("tone") == "bad" else ink) if ok else muted,
                 max_width=tile_w - 5 * mm)
            text(x + 2.5 * mm, top - 12.4 * mm, tile["detail"], 6.6, colour=muted, max_width=tile_w - 5 * mm)
            if tile.get("compare"):
                tone = {"good": green, "bad": rose}.get(tile.get("compare_tone") or "", muted)
                text(x + 2.5 * mm, top - 15.4 * mm, tile["compare"], 6.6, bold, colour=tone, max_width=tile_w - 5 * mm)
            elif tile.get("note"):
                text(x + 2.5 * mm, top - 15.4 * mm, tile["note"], 6.6, bold, colour=amber, max_width=tile_w - 5 * mm)
        rows = (len(group["tiles"]) + 2) // 3
        y -= rows * (tile_h + col_gap) + 3 * mm

    if view["notes"]:
        text(left, y, "Missing data: " + " · ".join(view["notes"]), 7, colour=colors.HexColor("#8a5300"), max_width=inner)
        y -= 5 * mm

    half = (inner - 4 * mm) / 2
    needs = view["needs"]
    need_h = 8 + max(1, len(needs)) * 9.5
    panel_h = need_h * mm if need_h * mm < y - 16 * mm else y - 16 * mm
    box(left, y - panel_h, half, panel_h, fill=colors.white)
    text(left + 3 * mm, y - 5 * mm, "Needs your decision", 10, bold)
    text(left + 3 * mm, y - 8.5 * mm, "Most urgent first. Each line opens its list in the app.", 6.8, colour=muted)
    line_y = y - 13.5 * mm
    if needs:
        for item in needs:
            if line_y < y - panel_h + 3 * mm:
                break
            pdf.setFillColor(rose if item.get("tone") == "alert" else amber)
            pdf.circle(left + 4.5 * mm, line_y + 1 * mm, 1.1 * mm, stroke=0, fill=1)
            text(left + 7 * mm, line_y, item.get("title"), 7.8, bold, max_width=half - 10 * mm)
            text(left + 7 * mm, line_y - 3.4 * mm, f"{item.get('detail')} · {item.get('who')}", 6.6, colour=muted, max_width=half - 10 * mm)
            line_y -= 9.5 * mm
    else:
        text(left + 3 * mm, line_y, "Nothing is late, stopped, held or short right now.", 7.5, colour=muted)
    ob = view["order_book"]
    x2 = left + half + 4 * mm
    ob_h = min(panel_h, 38 * mm)
    box(x2, y - ob_h, half, ob_h, fill=colors.white)
    text(x2 + 3 * mm, y - 5 * mm, "Where the order book is", 10, bold)
    text(x2 + 3 * mm, y - 8.5 * mm, f"Now: {ob['open_value']} open · {ob['open_orders']}", 6.8, colour=muted, max_width=half - 6 * mm)
    step_w = (half - 9 * mm) / 2
    for index, step in enumerate(ob["steps"]):
        row, col = divmod(index, 2)
        sx = x2 + 3 * mm + col * (step_w + 3 * mm)
        sy = y - 12 * mm - row * 12 * mm
        box(sx, sy - 10 * mm, step_w, 10 * mm, fill=soft, stroke=None, radius=1.8 * mm)
        text(sx + 2 * mm, sy - 4.5 * mm, step["value"], 9.5, bold, max_width=step_w - 4 * mm)
        text(sx + 2 * mm, sy - 8 * mm, step["label"], 6.6, colour=muted, max_width=step_w - 4 * mm)
    footer(1)
    pdf.showPage()

    # ── page 2 ──
    y = height - 14 * mm
    text(left, y, f"Owner daily pack · {view['plant']} · {view['period']} (continued)", 7.5, colour=muted)
    y -= 4 * mm
    floor_h = 40 * mm
    box(left, y - floor_h, inner, floor_h, fill=colors.white)
    text(left + 3 * mm, y - 5 * mm, "The floor", 10, bold)
    text(left + 3 * mm, y - 8.5 * mm, f"{view['tag']}: good output per stage, each in its own unit. Schedule kept {view['adherence']} · Machine use {view['machine_use']}",
         6.8, colour=muted, max_width=inner - 6 * mm)
    stage_w = (inner - 6 * mm - 3 * 2.5 * mm) / 4
    for index, stage in enumerate(view["stages"]):
        sx = left + 3 * mm + index * (stage_w + 2.5 * mm)
        sy = y - 11 * mm
        box(sx, sy - 25 * mm, stage_w, 25 * mm, fill=soft, stroke=None, radius=1.8 * mm)
        text(sx + 2 * mm, sy - 4 * mm, f"{stage['label']} · {stage['unit']}", 6.8, bold, colour=muted)
        text(sx + 2 * mm, sy - 8.8 * mm, stage["text"], 10.5, bold, max_width=stage_w - 4 * mm)
        values = stage["bars"] or []
        if values:
            top = max(values) or 1
            bar_area = stage_w - 4 * mm
            bar_w = bar_area / len(values)
            for b, value in enumerate(values):
                bar_h = (value / top) * 11 * mm if value else 0.4 * mm
                pdf.setFillColor(teal if value else line)
                pdf.rect(sx + 2 * mm + b * bar_w + 0.3, sy - 23 * mm, max(0.6, bar_w - 0.8), bar_h, stroke=0, fill=1)
    if view["pipeline"]:
        text(left + 3 * mm, y - floor_h + 1.8 * mm, "Open cards now: " + " · ".join(f"{row['stage']} {row['count']}" for row in view["pipeline"]), 6.6, colour=muted,
             max_width=inner - 6 * mm)
    y -= floor_h + 3 * mm

    qv = view["quality"]
    two_h = 36 * mm
    box(left, y - two_h, half, two_h, fill=colors.white)
    text(left + 3 * mm, y - 5 * mm, "Quality", 10, bold)
    text(left + 3 * mm, y - 8.5 * mm, f"{view['tag']}: pass rate {qv['pass_rate']} · {qv['checked']} checks · {qv['failed']} failed · {qv['holds']} on hold now", 6.8,
         colour=muted, max_width=half - 6 * mm)
    row_y = y - 13 * mm
    if qv["fail_by_stage"]:
        top = max(row["count"] for row in qv["fail_by_stage"]) or 1
        for row in qv["fail_by_stage"][:5]:
            text(left + 3 * mm, row_y, row["stage"], 7, max_width=24 * mm)
            bar = (half - 40 * mm) * row["count"] / top
            pdf.setFillColor(rose)
            pdf.rect(left + 28 * mm, row_y - 0.4 * mm, max(0.8, bar), 2.6 * mm, stroke=0, fill=1)
            text(left + half - 3 * mm, row_y, en_in(row["count"]), 7, bold, align="right")
            row_y -= 4.4 * mm
    else:
        text(left + 3 * mm, row_y, "No failed check in this period.", 7.5, colour=muted)
    box(x2, y - two_h, half, two_h, fill=colors.white)
    text(x2 + 3 * mm, y - 5 * mm, "Late orders", 10, bold)
    text(x2 + 3 * mm, y - 8.5 * mm, "Now: open orders past their due date, oldest first.", 6.8, colour=muted)
    row_y = y - 13 * mm
    if view["late"]:
        for row in view["late"][:5]:
            text(x2 + 3 * mm, row_y, f"{row['order']} · {row['customer']}", 7, max_width=half - 34 * mm)
            text(x2 + half - 3 * mm, row_y, f"due {row['due']} · {row['days_late']}", 6.8, colour=rose, align="right")
            row_y -= 4.4 * mm
    else:
        text(x2 + 3 * mm, row_y, "No open order is past its due date.", 7.5, colour=muted)
    y -= two_h + 3 * mm

    st = view["stock"]
    stock_h = 30 * mm
    box(left, y - stock_h, inner, stock_h, fill=colors.white)
    text(left + 3 * mm, y - 5 * mm, "Stock and paper", 10, bold)
    text(left + 3 * mm, y - 8.5 * mm, f"Now: {st['total']} in stock · usable paper {st['usable']} · {st['qc_hold']} waits for QC · {st['on_hold']} on hold", 6.8,
         colour=muted, max_width=inner - 6 * mm)
    total = sum(row["value"] for row in st["by_type"]) or 1
    bx = left + 3 * mm
    bar_w = inner - 6 * mm
    for index, row in enumerate(st["by_type"]):
        part = bar_w * row["value"] / total
        pdf.setFillColor(colors.HexColor(_STACK_COLOURS[index % len(_STACK_COLOURS)]))
        pdf.rect(bx, y - 13.5 * mm, part, 3 * mm, stroke=0, fill=1)
        bx += part
    text(left + 3 * mm, y - 17.5 * mm, " · ".join(f"{row['label']} {row['text']}" for row in st["by_type"]) or "No stock with a cost.", 6.8, colour=muted,
         max_width=inner - 6 * mm)
    if st["low"]:
        text(left + 3 * mm, y - 22 * mm, "Below reorder level: " + " · ".join(f"{row['name']} {row['usable']} (reorder at {row['reorder']})" for row in st["low"]), 6.8,
             bold, colour=rose, max_width=inner - 6 * mm)
    else:
        text(left + 3 * mm, y - 22 * mm, "No material is below its reorder level.", 6.8, colour=muted)
    y -= stock_h + 3 * mm

    mat = view["material"]
    plants = view["plants"]
    mat_h = min(14 * mm + max(1, len(mat["rows"])) * 4.4 * mm, y - (30 * mm if plants else 14 * mm))
    box(left, y - mat_h, inner, mat_h, fill=colors.white)
    text(left + 3 * mm, y - 5 * mm, f"Material check, {mat['month']}", 10, bold)
    text(left + 3 * mm, y - 8.5 * mm, mat["line"], 6.8, colour=muted, max_width=inner - 6 * mm)
    cols = (left + 3 * mm, left + 80 * mm, left + 108 * mm, left + 136 * mm, left + 162 * mm)
    for x, head, align in zip(cols, ("MATERIAL", "ISSUED", "RECIPE USE", "COUNTED", "STATUS"), ("left", "right", "right", "right", "left")):
        text(x + (18 * mm if align == "right" else 0), y - 12.5 * mm, head, 6.2, bold, colour=muted, align=align)
    row_y = y - 16.5 * mm
    for row in mat["rows"]:
        if row_y < y - mat_h + 2 * mm:
            break
        text(cols[0], row_y, row["name"], 7, max_width=74 * mm)
        text(cols[1] + 18 * mm, row_y, row["issued"], 7, align="right")
        text(cols[2] + 18 * mm, row_y, row["recipe"], 7, align="right")
        text(cols[3] + 18 * mm, row_y, row["counted"], 7, colour=muted if row["counted"] == "not counted" else ink, align="right")
        text(cols[4], row_y, row["status"], 7, bold, colour=rose if row["status"] == "Over the limit" else (muted if row["status"] == "Count needed" else green))
        row_y -= 4.4 * mm
    if not mat["rows"]:
        text(left + 3 * mm, row_y, "No material issued in this month yet.", 7.5, colour=muted)
    y -= mat_h + 3 * mm

    if plants and y > 26 * mm:
        plant_h = min(y - 12 * mm, 10 * mm + len(plants) * 4.4 * mm)
        box(left, y - plant_h, inner, plant_h, fill=colors.white)
        text(left + 3 * mm, y - 5 * mm, "Plants side by side", 10, bold)
        row_y = y - 9.5 * mm
        for row in plants:
            if row_y < y - plant_h + 2 * mm:
                break
            text(left + 3 * mm, row_y, f"{row['plant']}: dispatched {row['dispatched']} · on time {row['on_time']} · {row['cards']} open cards, {row['stopped']} stopped · "
                 f"stock {row['stock']} · {row['late']} late · {row['low']} low", 7, max_width=inner - 6 * mm)
            row_y -= 4.4 * mm
    footer(2)
    pdf.showPage()
    pdf.save()
    return buffer.getvalue()
