"""30 Nov: the Stock balances register rules, without a database.

The register reads the same facts as the Stock overview and adds reels / lots, racks and the last movement
per item; these tests build hand-made facts and check the row maths, the per-unit type totals (kg and pcs
never added), the movement words and the window.
"""
from datetime import date, datetime

from src.services import stock_register as sr
from src.services import stock_summary as ss

from tests.test_stock_summary import A, B, _facts, _item, _reel


def _reg(reels=(), lots=(), last_move=None):
    reg = object.__new__(sr._RegisterFacts)
    reg.reels = list(reels)
    reg.lots = list(lots)
    reg.last_move = dict(last_move or {})
    return reg


def test_rows_split_value_cover_low_and_racks():
    paper = _item("p1", A, "Kraft 350", cost=None, reorder=5000.0, safety=1000.0, group="Kraft 350")
    glue = _item("g1", A, "TL4 adhesive", "ADHESIVE", tracking="BULK", cost=48.0)
    box = _item("b1", A, "Box 24x16", "PACKAGING", uom="PCS", tracking="BULK")
    tool = _item("t1", A, "Mandrel", "TOOL", uom="PCS", tracking="BULK")
    facts = _facts(
        [paper, glue, box, tool],
        reel_cells=[_reel("p1", A, "UNRESTRICTED", 3000.0, 5, own_cost=62.0), _reel("p1", A, "QC_HOLD", 600.0, 1, own_cost=62.0)],
        ledger={(A, "g1"): {"UNRESTRICTED": 400.0, "QC_HOLD": 100.0}, (A, "b1"): {"UNRESTRICTED": 120.0}},
        reserved={(A, "p1"): 500.0},
        issued={(A, "p1"): 3000.0},
    )
    reg = _reg(
        reels=[
            {"reel_id": "r1", "item_id": "p1", "location_id": "L1", "code": "AIT 00001", "mill_no": "SPM-1", "kg": 600.0, "form": "REEL", "gsm": 350.0, "bf": 18.0},
            {"reel_id": "r2", "item_id": "p1", "location_id": "L2", "code": "AIT 00002", "mill_no": None, "kg": 900.0, "form": "REEL", "gsm": 350.0, "bf": 18.0},
        ],
        lots=[{"batch_id": "x1", "item_id": "g1", "location_id": "L1", "code": "AIT 00009", "qty": 500.0}],
        last_move={"p1": datetime(2026, 11, 29, 6, 0)},
    )
    rows = {r["item_id"]: r for r in sr._build_rows(facts, reg)}
    assert "t1" not in rows  # tools are not stock
    p = rows["p1"]
    assert p["on_hand"] == 3600.0 and p["usable"] == 2500.0 and p["reserved"] == 500.0 and p["qc_pending"] == 600.0
    assert p["value_inr"] == 3600.0 * 62.0 and p["no_cost_qty"] == 0.0
    assert p["reels"] == 6 and p["gsm"] == 350.0 and p["bf"] == 18.0
    assert p["cover_days"] == 25.0  # 2500 usable / (3000 / 30) a day
    assert p["low"] == "WARNING" and p["reorder_level"] == 5000.0
    assert p["location_ids"] == ["L2", "L1"]  # heaviest rack first
    assert "AIT 00001" in p["codes"] and "SPM-1" in p["codes"]
    assert p["last_movement_at"] == "2026-11-29T06:00:00Z"
    g = rows["g1"]
    assert g["usable"] == 400.0 and g["qc_pending"] == 100.0 and g["lots"] == 1 and g["value_inr"] == 500.0 * 48.0
    assert g["reorder_level"] is None and g["low"] is None
    b = rows["b1"]
    assert b["unit"] == "pcs" and b["value_inr"] == 0.0 and b["no_cost_qty"] == 120.0 and b["unit_rate"] is None


def test_type_totals_keep_units_apart():
    rows = [
        {"type": "OTHER", "unit": "kg", "on_hand": 10.0, "usable": 10.0, "reserved": 0.0, "qc_pending": 0.0, "hold": 0.0, "value_inr": 100.0, "no_cost_qty": 0.0, "low": None, "reels": 0, "coils": 0, "lots": 1},
        {"type": "OTHER", "unit": "pcs", "on_hand": 50.0, "usable": 40.0, "reserved": 10.0, "qc_pending": 0.0, "hold": 0.0, "value_inr": 0.0, "no_cost_qty": 50.0, "low": "WARNING", "reels": 0, "coils": 0, "lots": 2},
        {"type": "PAPER", "unit": "kg", "on_hand": 0.0, "usable": 0.0, "reserved": 0.0, "qc_pending": 0.0, "hold": 0.0, "value_inr": 0.0, "no_cost_qty": 0.0, "low": None, "reels": 0, "coils": 0, "lots": 0},
    ]
    totals = sr.type_totals(rows)
    assert [t["type"] for t in totals] == ["PAPER", "OTHER"]  # the page's type order
    other = totals[1]
    assert [(u["unit"], u["on_hand"]) for u in other["units"]] == [("kg", 10.0), ("pcs", 50.0)]
    assert other["items"] == 2 and other["items_in_stock"] == 2 and other["no_cost_items"] == 1 and other["low_count"] == 1
    assert other["value_inr"] == 100.0 and other["lots"] == 3
    assert totals[0]["items_in_stock"] == 0


def test_movement_words_and_window():
    assert sr.move_group("INWARD") == "receipt" and sr.move_group("REEL_ISSUE") == "issue"
    assert sr.move_group("DISPATCH") == "dispatch" and sr.move_group("MOVE") == "transfer"
    assert sr.move_group("PRODUCTION_RETURN") == "return" and sr.move_group("whatever") == "adjust"
    assert sr.direction(5) == "in" and sr.direction(-0.5) == "out" and sr.direction(0) == "none"
    assert sr.status_word("QC_HOLD") == "Waiting for QC" and sr.status_word(None) == "Usable"
    today = date(2026, 11, 30)
    assert sr.window(None, None, today) == (date(2026, 11, 1), today)
    assert sr.window(date(2026, 11, 20), date(2026, 11, 10), today) == (date(2026, 11, 10), date(2026, 11, 20))
    assert sr.window(None, date(2027, 1, 1), today)[1] == today


def test_documents_link_to_their_pages():
    assert sr._document("P/26/001", None, None, None, None, None, "rid", None) == ("GRN P/26/001", "/purchase/receipts/rid")
    assert sr._document(None, "26/11/01", "DC-1", None, None, None, None, "jid") == ("Dispatch DC-1", "/logistics/dispatch/jid")
    assert sr._document(None, "26/11/01", None, None, None, None, None, "jid") == ("Job card 26/11/01", "/production/job-cards/jid")
    assert sr._document(None, "26/11/01", None, None, None, None, None, None) == ("Job card 26/11/01", None)
    assert sr._document(None, None, None, None, None, "B1", None, None) == ("Box B1", None)


def test_all_plants_rows_keep_their_plant():
    pa = _item("pa", A, "Kraft 350", group="Kraft 350")
    pb = _item("pb", B, "Kraft 350", group="Kraft 350")
    facts = _facts([pa, pb], reel_cells=[_reel("pa", A, "UNRESTRICTED", 100.0, 1), _reel("pb", B, "UNRESTRICTED", 200.0, 1)])
    rows = sr._build_rows(facts, _reg())
    assert sorted((r["plant_id"], r["on_hand"]) for r in rows) == [(A, 100.0), (B, 200.0)]
    assert ss.TYPE_LABELS[rows[0]["type"]] == "Paper"
