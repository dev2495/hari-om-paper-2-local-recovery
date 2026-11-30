"""30 Nov: the Stock balances register (Stores › Stock balances), one read-only call.

One row per material with the same rules as the Stock overview (``services/stock_summary.py``): on hand,
usable (unrestricted less reservations), reserved, waiting for QC, on hold, value at the resolved cost,
reorder level (active stock-alert rule, else the item's level), days of cover from the last 30 days' use.
On top of that each row carries what the register needs and the summary does not: reels / coils / lots
counted, the racks it sits on, the reel and lot numbers (for search) and the last movement.

Also in the same answer: totals per type kept per unit (kg and pcs never added), racks with what is on
each, and the stock movements of a date window. ``item_id`` returns only the drawer detail for one item (its
reels / lots and its recent movements). Plant-scoped like ``/stock/summary``; All plants lists every
allowed plant's rows with their ``plant_id`` (items are per plant, so nothing is merged). No row caps on
the register; the movement window is capped at ``MOVES_CAP`` rows and says so.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy.orm import Session

from .stock_summary import (
    IST,
    TYPE_LABELS,
    TYPE_ORDER,
    _Facts,
    _MOVE_WORD,
    _REEL_ISSUE_KG,
    _SECTION_WORD,
    _BATCH_DAY,
    _day,
    _f,
    _iso_utc,
    _racks_block,
    _rows,
    cover_days,
    low_stock_severity,
    resolve_reorder,
    use_per_day,
)

MOVES_CAP = 1000
DETAIL_MOVES_DAYS = 90
DETAIL_MOVES_CAP = 200
DEFAULT_WINDOW_DAYS = 30

# What a movement is, in the words of the page's filter (receipt / issue / return / transfer / adjust / dispatch).
MOVE_GROUP = {
    "INWARD": "receipt", "OPENING": "receipt", "FG_INWARD": "receipt", "REEL_INWARD": "receipt",
    "ISSUE_PRODUCTION": "issue", "REEL_ISSUE": "issue",
    "PRODUCTION_RETURN": "return",
    "MOVE": "transfer",
    "ADJUSTMENT": "adjust",
    "DISPATCH": "dispatch",
}

STATUS_WORD = {
    "UNRESTRICTED": "Usable",
    "QC_HOLD": "Waiting for QC",
    "BLOCKED": "On hold",
    "CONCESSION": "On hold · concession",
    "REWORK": "On hold · rework",
    "DISPATCH_STAGING": "Staged for dispatch",
}


# ---------------------------------------------------------------- pure rules (unit-tested, no DB)

def move_group(kind: Any) -> str:
    return MOVE_GROUP.get(str(kind or "").upper(), "adjust")


def direction(qty: Any) -> str:
    n = _f(qty)
    if n > 0.0005:
        return "in"
    if n < -0.0005:
        return "out"
    return "none"


def status_word(stock_status: Any) -> str:
    status = str(stock_status or "").strip().upper() or "UNRESTRICTED"
    return STATUS_WORD.get(status, status.replace("_", " ").capitalize())


def window(moves_from: Optional[date], moves_to: Optional[date], today: date) -> tuple[date, date]:
    """The movement window: default the last 30 days; from after to is swapped; never past today."""
    end = min(moves_to or today, today)
    start = moves_from or (end - timedelta(days=DEFAULT_WINDOW_DAYS - 1))
    if start > end:
        start, end = end, start
    return start, end


def type_totals(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per type: items, value and the stock split kept PER UNIT (kg and pcs are never added together)."""
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        t = out.setdefault(row["type"], {
            "type": row["type"], "label": TYPE_LABELS.get(row["type"], row["type"]), "items": 0, "items_in_stock": 0,
            "value_inr": 0.0, "no_cost_items": 0, "low_count": 0, "reels": 0, "coils": 0, "lots": 0, "units": {},
        })
        t["items"] += 1
        if row["on_hand"] > 0.0005:
            t["items_in_stock"] += 1
        t["value_inr"] += row["value_inr"]
        if row["no_cost_qty"] > 0.0005:
            t["no_cost_items"] += 1
        if row["low"]:
            t["low_count"] += 1
        t["reels"] += row["reels"]
        t["coils"] += row["coils"]
        t["lots"] += row["lots"]
        u = t["units"].setdefault(row["unit"], {"unit": row["unit"], "on_hand": 0.0, "usable": 0.0, "reserved": 0.0, "qc_pending": 0.0, "hold": 0.0})
        for key in ("on_hand", "usable", "reserved", "qc_pending", "hold"):
            u[key] += row[key]
    result = []
    for key in TYPE_ORDER:
        t = out.get(key)
        if not t:
            continue
        t["value_inr"] = round(t["value_inr"], 2)
        t["units"] = [{k: (round(v, 3) if isinstance(v, float) else v) for k, v in u.items()} for u in sorted(t["units"].values(), key=lambda u: u["unit"])]
        result.append(t)
    return result


def _later(a: Optional[datetime], b: Optional[datetime]) -> Optional[datetime]:
    if a is None:
        return b
    if b is None:
        return a
    return a if a >= b else b


# ---------------------------------------------------------------- reading

def _ist_day_sql(column: str) -> str:
    return f"(({column}) AT TIME ZONE 'UTC' AT TIME ZONE 'Asia/Kolkata')::date"


def _document(grn, job, dispatch, voucher, doc, box, receipt_id, job_id) -> tuple[Optional[str], Optional[str]]:
    if grn:
        return f"GRN {grn}", (f"/purchase/receipts/{receipt_id}" if receipt_id else None)
    if dispatch:
        return f"Dispatch {dispatch}", (f"/logistics/dispatch/{job_id}" if job_id else None)
    if job:
        return f"Job card {job}", (f"/production/job-cards/{job_id}" if job_id else None)
    if voucher or doc:
        return str(voucher or doc), None
    if box:
        return f"Box {box}", None
    return None, None


def _movements(db: Session, facts: _Facts, start: date, end: date, *, item_id: Optional[str] = None, cap: int = MOVES_CAP) -> tuple[list[dict[str, Any]], bool]:
    """Stock movements between two IST days (both included): ledger rows, reel receipts (grouped per GRN
    line) and reel issues (grouped per issue request). Newest first, at most ``cap`` rows."""
    p: dict[str, Any] = {"plants": facts.plants, "start": start, "end": end, "lim": cap + 1}
    item_sql_t = " AND t.item_id::text = :item" if item_id else ""
    item_sql_r = " AND r.paper_id::text = :item" if item_id else ""
    if item_id:
        p["item"] = item_id
    moves: list[dict[str, Any]] = []
    capped = False

    rows = _rows(db, f"""
        SELECT t.created_at, t.transaction_type::text, t.item_id::text, t.qty_change, t.plant_id,
               t.movement_metadata->>'grn_no', t.movement_metadata->>'job_card_no', t.movement_metadata->>'dispatch_ref',
               t.movement_metadata->>'voucher_no', t.movement_metadata->>'document_no', t.movement_metadata->>'box_code',
               t.movement_metadata->>'receipt_id', t.movement_metadata->>'production_job_id', t.stock_status
        FROM stock_transaction t
        WHERE t.plant_id = ANY(:plants){item_sql_t}
          AND {_ist_day_sql('t.created_at')} BETWEEN :start AND :end
        ORDER BY t.created_at DESC LIMIT :lim""", p)
    capped = capped or len(rows) > cap
    for at, kind, iid, qty, plant_id, grn, job, dispatch, voucher, doc, box, receipt_id, job_id, stock_status in rows[:cap]:
        item = facts.items.get(iid) or {}
        document, href = _document(grn, job, dispatch, voucher, doc, box, receipt_id, job_id)
        moves.append({
            "at": _iso_utc(at), "_sort": at, "kind": kind, "group": move_group(kind), "direction": direction(qty),
            "what": _MOVE_WORD.get(kind, kind.replace("_", " ").capitalize()),
            "item_id": iid, "item": item.get("name"), "item_code": item.get("item_code"), "type": item.get("type", "OTHER"),
            "qty": round(_f(qty), 3), "unit": item.get("unit") or "", "document": document, "href": href,
            "plant_id": plant_id, "status": status_word(stock_status) if stock_status and str(stock_status).upper() != "UNRESTRICTED" else None,
        })

    rows = _rows(db, f"""
        SELECT MIN(r.created_at), r.paper_id::text, SUM(r.inward_weight_kg), COUNT(*), MIN(pr.grn_no), MIN(pr.id::text),
               MIN(r.plant_id::text), MIN(r.reel_code), MIN(r.physical_form)
        FROM paper_reels r
        LEFT JOIN purchase_receipt_lines l ON l.id = r.purchase_receipt_line_id
        LEFT JOIN purchase_receipts pr ON pr.id = l.receipt_id
        WHERE r.plant_id::text = ANY(:plants){item_sql_r}
          AND {_ist_day_sql('r.created_at')} BETWEEN :start AND :end
        GROUP BY COALESCE(r.purchase_receipt_line_id::text, r.paper_id::text || r.inward_date::text), r.paper_id
        ORDER BY MIN(r.created_at) DESC LIMIT :lim""", p)
    capped = capped or len(rows) > cap
    for at, iid, kg, count, grn, receipt_id, plant_id, first_code, form in rows[:cap]:
        item = facts.items.get(iid) or {}
        word = "coil" if str(form or "").upper() == "COIL" else "reel"
        moves.append({
            "at": _iso_utc(at), "_sort": at, "kind": "REEL_INWARD", "group": "receipt", "direction": "in",
            "what": f"Received · {int(count)} {word}{'' if int(count) == 1 else 's'}",
            "item_id": iid, "item": item.get("name"), "item_code": item.get("item_code"), "type": item.get("type", "PAPER"),
            "qty": round(_f(kg), 3), "unit": "kg",
            "document": f"GRN {grn}" if grn else "Opening stock",
            "href": f"/purchase/receipts/{receipt_id}" if receipt_id else None,
            "plant_id": plant_id, "status": None, "first_code": first_code,
        })

    rows = _rows(db, f"""
        SELECT MAX(ri.created_at), MIN(r.paper_id::text), SUM({_REEL_ISSUE_KG}), SUM(ri.issued_weight_kg), COUNT(*),
               MIN(ri.issue_section), MIN(r.reel_code), MIN(ri.plant_id::text)
        FROM reel_issues ri JOIN paper_reels r ON r.id = ri.reel_id
        WHERE ri.plant_id::text = ANY(:plants){item_sql_r}
          AND {_ist_day_sql('ri.created_at')} BETWEEN :start AND :end
        GROUP BY COALESCE(ri.request_id, ri.id)
        ORDER BY MAX(ri.created_at) DESC LIMIT :lim""", p)
    capped = capped or len(rows) > cap
    for at, iid, used_kg, issued_kg, count, section, first_code, plant_id in rows[:cap]:
        item = facts.items.get(iid) or {}
        where = _SECTION_WORD.get(str(section or "").upper(), "the floor")
        kg = _f(used_kg) or _f(issued_kg)
        moves.append({
            "at": _iso_utc(at), "_sort": at, "kind": "REEL_ISSUE", "group": "issue", "direction": "out" if kg > 0 else "none",
            "what": f"Issued to {where} · {int(count)} {'reel' if int(count) == 1 else 'reels'}",
            "item_id": iid, "item": item.get("name"), "item_code": item.get("item_code"), "type": item.get("type", "PAPER"),
            "qty": -round(kg, 3) if kg > 0 else 0.0, "unit": "kg",
            "document": f"{first_code}" + (f" + {int(count) - 1} more" if int(count) > 1 else ""),
            "href": "/inventory/issue-history", "plant_id": plant_id, "status": None,
        })

    moves.sort(key=lambda m: m["_sort"] or datetime.min, reverse=True)
    if len(moves) > cap:
        capped = True
        moves = moves[:cap]
    for m in moves:
        m.pop("_sort", None)
    return moves, capped


class _RegisterFacts:
    """What the register adds to the summary facts: reels / lots per item and rack, codes, last movement."""

    def __init__(self, db: Session, facts: _Facts):
        p = {"plants": facts.plants}
        # Reels / coils on hand, one row each (no cap): rack, codes for search, GSM / BF seen.
        self.reels: list[dict[str, Any]] = []
        for row in _rows(db, """
            SELECT r.id::text, r.paper_id::text, r.location_id::text, r.reel_code, r.source_reel_no, r.current_weight_kg,
                   r.physical_form, r.gsm, r.bf
            FROM paper_reels r
            WHERE r.plant_id::text = ANY(:plants) AND r.status = 'IN_STOCK' AND r.current_weight_kg > 0
              AND r.stock_status NOT IN ('SCRAP', 'RETURNED')""", p):
            self.reels.append({
                "reel_id": row[0], "item_id": row[1], "location_id": row[2], "code": row[3], "mill_no": row[4],
                "kg": _f(row[5]), "form": str(row[6] or "REEL").upper(), "gsm": row[7], "bf": row[8],
            })
        # Lots (bulk batches) with stock, one row each.
        self.lots: list[dict[str, Any]] = []
        for row in _rows(db, """
            SELECT b.id::text, b.item_id::text, b.location_id::text, b.batch_no, bal.qty
            FROM stock_batch b
            JOIN (
                SELECT batch_id, SUM(qty_change) AS qty FROM stock_transaction
                WHERE plant_id = ANY(:plants) AND batch_id IS NOT NULL GROUP BY batch_id
            ) bal ON bal.batch_id = b.id
            JOIN item_master i ON i.id = b.item_id
            WHERE b.plant_id = ANY(:plants) AND bal.qty > 0.0005 AND i.tracking_mode::text <> 'REEL'
              AND b.stock_status NOT IN ('SCRAP', 'RETURNED')""", p):
            self.lots.append({"batch_id": row[0], "item_id": row[1], "location_id": row[2], "code": row[3], "qty": _f(row[4])})
        # Last movement per item: ledger row, reel received, reel issued, reel moved.
        self.last_move: dict[str, datetime] = {}
        for sql in (
            "SELECT t.item_id::text, MAX(t.created_at) FROM stock_transaction t WHERE t.plant_id = ANY(:plants) GROUP BY 1",
            "SELECT r.paper_id::text, MAX(r.created_at) FROM paper_reels r WHERE r.plant_id::text = ANY(:plants) GROUP BY 1",
            """SELECT r.paper_id::text, MAX(ri.created_at) FROM reel_issues ri JOIN paper_reels r ON r.id = ri.reel_id
               WHERE ri.plant_id::text = ANY(:plants) GROUP BY 1""",
            """SELECT r.paper_id::text, MAX(e.timestamp) FROM reel_scan_events e JOIN paper_reels r ON r.id = e.reel_id
               WHERE e.plant_id::text = ANY(:plants) AND e.event_type::text = 'MOVE_SCAN' GROUP BY 1""",
        ):
            for item_id, at in _rows(db, sql, p):
                if isinstance(at, datetime):
                    self.last_move[item_id] = _later(self.last_move.get(item_id), at)  # type: ignore[assignment]


def _build_rows(facts: _Facts, reg: _RegisterFacts) -> list[dict[str, Any]]:
    stock = facts.item_stock()
    per_item_codes: dict[str, list[str]] = {}
    per_item_racks: dict[str, dict[str, float]] = {}
    gsm_seen: dict[str, set] = {}
    bf_seen: dict[str, set] = {}
    lot_count: dict[str, int] = {}
    for r in reg.reels:
        codes = per_item_codes.setdefault(r["item_id"], [])
        codes.append(r["code"])
        if r["mill_no"]:
            codes.append(r["mill_no"])
        if r["location_id"]:
            racks = per_item_racks.setdefault(r["item_id"], {})
            racks[r["location_id"]] = racks.get(r["location_id"], 0.0) + r["kg"]
        if r["gsm"] is not None:
            gsm_seen.setdefault(r["item_id"], set()).add(float(r["gsm"]))
        if r["bf"] is not None:
            bf_seen.setdefault(r["item_id"], set()).add(float(r["bf"]))
    for lot in reg.lots:
        per_item_codes.setdefault(lot["item_id"], []).append(lot["code"])
        lot_count[lot["item_id"]] = lot_count.get(lot["item_id"], 0) + 1
        if lot["location_id"]:
            racks = per_item_racks.setdefault(lot["item_id"], {})
            racks[lot["location_id"]] = racks.get(lot["location_id"], 0.0) + lot["qty"]

    rows: list[dict[str, Any]] = []
    for item_id, item in facts.items.items():
        if item["item_type"] == "TOOL":
            continue
        s = stock.get(item_id) or {}
        on_hand = _f(s.get("on_hand"))
        if not item["active"] and on_hand <= 0.0005:
            continue
        policy = facts.policies.get((item["plant_id"], item_id))
        level = resolve_reorder(policy[0] if policy else None, policy[1] if policy else None, item["reorder_level"], item["safety_stock"])
        usable = _f(s.get("usable"))
        per_day = _f(s.get("per_day")) if s else use_per_day(facts.issued_30d.get((item["plant_id"], item_id), 0.0))
        gsm = gsm_seen.get(item_id) or set()
        bf = bf_seen.get(item_id) or set()
        value = _f(s.get("value_inr"))
        racks = per_item_racks.get(item_id) or {}
        rows.append({
            "item_id": item_id, "plant_id": item["plant_id"], "item_code": item["item_code"], "name": item["name"],
            "type": item["type"], "type_label": TYPE_LABELS.get(item["type"], item["type"]), "item_type": item["item_type"],
            "tracking": item["tracking"], "unit": item["unit"], "uom": item["uom"],
            "grade": item["grade"] if item["type"] == "PAPER" else None,
            "gsm": next(iter(gsm)) if len(gsm) == 1 else None,
            "bf": next(iter(bf)) if len(bf) == 1 else None,
            "on_hand": round(on_hand, 3), "usable": round(usable, 3), "reserved": round(_f(s.get("reserved")), 3),
            "qc_pending": round(_f(s.get("qc_pending")), 3), "hold": round(_f(s.get("hold")), 3),
            "value_inr": round(value, 2), "no_cost_qty": round(_f(s.get("no_cost_qty")), 3),
            "unit_rate": round(value / on_hand, 2) if value > 0 and on_hand > 0.0005 else None,
            "reels": int(s.get("reels") or 0), "coils": int(s.get("coils") or 0), "lots": lot_count.get(item_id, 0),
            "reorder_level": round(level[0], 3) if level else None,
            "safety_stock": round(level[1], 3) if level else None,
            "reorder_source": level[2] if level else None,
            "low": low_stock_severity(usable, level[0], level[1]) if level else None,
            "use_per_day": round(per_day, 3),
            "cover_days": cover_days(usable, per_day),
            "last_movement_at": _iso_utc(reg.last_move.get(item_id)),
            "location_ids": sorted(racks, key=lambda loc: -racks[loc]),
            "codes": per_item_codes.get(item_id, []),
            "active": item["active"],
        })
    rows.sort(key=lambda r: (TYPE_ORDER.index(r["type"]) if r["type"] in TYPE_ORDER else 99, -r["on_hand"], str(r["name"] or "")))
    return rows


def _racks(db: Session, facts: _Facts, reg: _RegisterFacts) -> list[dict[str, Any]]:
    racks = _racks_block(db, facts)
    on_rack: dict[str, dict[str, dict[str, Any]]] = {}
    for r in reg.reels:
        if not r["location_id"]:
            continue
        cell = on_rack.setdefault(r["location_id"], {}).setdefault(r["item_id"], {"qty": 0.0, "reels": 0, "lots": 0})
        cell["qty"] += r["kg"]
        cell["reels"] += 1
    for lot in reg.lots:
        if not lot["location_id"]:
            continue
        cell = on_rack.setdefault(lot["location_id"], {}).setdefault(lot["item_id"], {"qty": 0.0, "reels": 0, "lots": 0})
        cell["qty"] += lot["qty"]
        cell["lots"] += 1
    for rack in racks:
        items = []
        for item_id, cell in (on_rack.get(rack["location_id"]) or {}).items():
            item = facts.items.get(item_id) or {}
            items.append({
                "item_id": item_id, "name": item.get("name") or "Unknown item", "item_code": item.get("item_code"),
                "type": item.get("type", "OTHER"), "unit": item.get("unit") or "", "qty": round(cell["qty"], 3),
                "reels": cell["reels"], "lots": cell["lots"],
            })
        items.sort(key=lambda i: (-(i["qty"] or 0), str(i["name"])))
        rack["items"] = items
        rack["item_count"] = len(items)
    return racks


def _detail(db: Session, facts: _Facts, item_id: str, today: date) -> Optional[dict[str, Any]]:
    item = facts.items.get(item_id)
    if item is None:
        return None
    p = {"plants": facts.plants, "item": item_id}
    reels = []
    for row in _rows(db, """
        SELECT r.id::text, r.reel_code, r.source_reel_no, r.physical_form, r.current_weight_kg, r.inward_weight_kg,
               r.gsm, r.bf, r.width_mm, r.stock_status, l.code, l.name, r.inward_date, r.unit_cost,
               COALESCE(r.supplier_name_snapshot, r.supplier_name), pr.grn_no, pr.id::text
        FROM paper_reels r
        LEFT JOIN inventory_locations l ON l.id = r.location_id
        LEFT JOIN purchase_receipt_lines pl ON pl.id = r.purchase_receipt_line_id
        LEFT JOIN purchase_receipts pr ON pr.id = pl.receipt_id
        WHERE r.plant_id::text = ANY(:plants) AND r.paper_id::text = :item AND r.status = 'IN_STOCK'
          AND r.current_weight_kg > 0 AND r.stock_status NOT IN ('SCRAP', 'RETURNED')
        ORDER BY r.inward_date, r.reel_code""", p):
        inward = _day(row[12])
        reels.append({
            "reel_id": row[0], "code": row[1], "mill_no": row[2], "form": str(row[3] or "REEL").upper(),
            "weight_kg": round(_f(row[4]), 3), "inward_kg": round(_f(row[5]), 3), "gsm": row[6], "bf": row[7], "width_mm": row[8],
            "stock_status": str(row[9] or "UNRESTRICTED").upper(), "status_word": status_word(row[9]),
            "rack": row[10], "rack_name": row[11], "inward_date": inward.isoformat() if inward else None,
            "age_days": (today - inward).days if inward else None, "unit_cost": row[13], "supplier": row[14],
            "grn_no": row[15], "receipt_id": row[16],
        })
    lots = []
    for row in _rows(db, f"""
        SELECT b.id::text, b.batch_no, bal.qty, b.stock_status, l.code, l.name, {_BATCH_DAY}, b.unit_cost, b.supplier_name_snapshot
        FROM stock_batch b
        JOIN (
            SELECT batch_id, SUM(qty_change) AS qty FROM stock_transaction
            WHERE plant_id = ANY(:plants) AND batch_id IS NOT NULL GROUP BY batch_id
        ) bal ON bal.batch_id = b.id
        LEFT JOIN inventory_locations l ON l.id = b.location_id
        WHERE b.plant_id = ANY(:plants) AND b.item_id::text = :item AND bal.qty > 0.0005
          AND b.stock_status NOT IN ('SCRAP', 'RETURNED')
        ORDER BY 7, b.batch_no""", p):
        day = _day(row[6])
        lots.append({
            "batch_id": row[0], "code": row[1], "qty": round(_f(row[2]), 3),
            "stock_status": str(row[3] or "UNRESTRICTED").upper(), "status_word": status_word(row[3]),
            "rack": row[4], "rack_name": row[5], "received_date": day.isoformat() if day else None,
            "age_days": (today - day).days if day else None, "unit_cost": row[7], "supplier": row[8],
        })
    moves, capped = _movements(db, facts, today - timedelta(days=DETAIL_MOVES_DAYS - 1), today, item_id=item_id, cap=DETAIL_MOVES_CAP)
    return {"item_id": item_id, "reels": reels, "lots": lots, "movements": moves, "movements_capped": capped, "movement_days": DETAIL_MOVES_DAYS}


def build_balances_register(
    db: Session,
    plants: list[str],
    *,
    scope_all: bool,
    item_id: Optional[str] = None,
    moves_from: Optional[date] = None,
    moves_to: Optional[date] = None,
    now_utc: Optional[datetime] = None,
) -> dict[str, Any]:
    now = now_utc or datetime.now(timezone.utc)
    today = now.astimezone(IST).date()
    # "other_materials" asks the summary facts for the 30-day use (cover) without the PO reads.
    facts = _Facts(db, plants, today, now, {"other_materials"})
    out: dict[str, Any] = {
        "calculated_at": now.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        "plant_scope": "ALL" if scope_all else plants[0],
        "plant_ids": plants,
        "today": today.isoformat(),
    }
    if item_id:
        # The drawer: one item's reels / lots and its movements only.
        out["detail"] = _detail(db, facts, item_id, today)
        return out
    reg = _RegisterFacts(db, facts)
    rows = _build_rows(facts, reg)
    start, end = window(moves_from, moves_to, today)
    moves, capped = _movements(db, facts, start, end)
    out.update({
        "rows": rows,
        "types": type_totals(rows),
        "racks": _racks(db, facts, reg),
        "movements": moves,
        "movements_window": {"from": start.isoformat(), "to": end.isoformat(), "count": len(moves), "capped": capped, "cap": MOVES_CAP},
    })
    return out
