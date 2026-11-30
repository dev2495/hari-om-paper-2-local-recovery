"""30 Nov Stream E: the Stock overview summary rules, without a database.

The SQL in ``build_stock_summary`` only reads grouped facts; every rule on top of them is checked here on
hand-made facts: grade grouping, days of cover, the low-stock rule (decision 13), stock with no cost, age
buckets and the All-plants add-up.
"""
from datetime import date

import pytest

from src.services import stock_summary as ss

A = "00000000-0000-0000-0000-0000000000a1"
B = "00000000-0000-0000-0000-0000000000b2"


def _item(item_id, plant, name, item_type="RAW_PAPER", *, uom="KG", tracking="REEL", cost=None, reorder=0.0, safety=0.0, group=None, active=True):
    return {
        "item_id": item_id, "plant_id": plant, "item_code": item_id.upper(), "name": name, "item_type": item_type,
        "type": ss.type_key(item_type), "tracking": tracking, "uom": uom, "unit": ss.unit_word(uom),
        "unit_cost": ss.positive_cost(cost), "reorder_level": reorder, "safety_stock": safety,
        "grade": ss.grade_label(group, name), "active": active,
    }


def _reel(item_id, plant, status, kg, count, *, own_cost=None, form="REEL", gsm=350.0, bf=18.0, age_b=0, qc_old=0):
    own_kg = kg if own_cost and own_cost > 0 else 0.0
    return {
        "plant_id": plant, "item_id": item_id, "status": status, "form": form, "gsm": gsm, "bf": bf, "age_b": age_b,
        "count": count, "kg": kg, "own_kg": own_kg, "own_value": own_kg * (own_cost or 0.0),
        "no_own_cost": 0 if own_kg else count, "noloc_count": 0, "noloc_kg": 0.0, "qc_old_count": qc_old,
        "qc_old_kg": kg if qc_old else 0.0, "stale_count": 0, "stale_kg": 0.0, "stale_own_value": 0.0, "stale_no_own_kg": 0.0,
    }


def _facts(items, reel_cells=(), ledger=None, batch_cells=(), reserved=None, policies=None, issued=None, arrivals=()):
    facts = object.__new__(ss._Facts)
    facts.plants = sorted({i["plant_id"] for i in items}) or [A]
    facts.today = date(2026, 11, 30)
    facts.items = {i["item_id"]: i for i in items}
    facts.reel_cells = list(reel_cells)
    facts.ledger = dict(ledger or {})
    facts.batch_cells = list(batch_cells)
    facts.reserved = dict(reserved or {})
    facts.policies = dict(policies or {})
    facts.issued_30d = dict(issued or {})
    facts.arrivals = list(arrivals)
    facts.light_reels = []
    facts.qc_old_grns = []
    return facts


# ---------------------------------------------------------------- small rules

def test_sections_parse_and_default_to_everything():
    assert ss.parse_sections("value, low_stock") == {"value", "low_stock"}
    assert ss.parse_sections(None) == set(ss.SECTIONS)
    assert ss.parse_sections("nonsense") == set(ss.SECTIONS)


def test_type_mapping():
    assert ss.type_key("RAW_PAPER") == "PAPER"
    assert ss.type_key("FINISHED_GOOD") == "FINISHED_GOODS"
    assert ss.type_key("PACKAGING") == "PACKAGING"
    assert ss.type_key("TOOL") == "OTHER"
    assert ss.type_key(None) == "OTHER"


def test_status_buckets():
    assert ss.status_bucket("UNRESTRICTED") == "usable"
    assert ss.status_bucket("QC_HOLD") == "qc_pending"
    for status in ("BLOCKED", "CONCESSION", "WIP", "DISPATCH_STAGING"):
        assert ss.status_bucket(status) == "hold"
    assert ss.status_bucket("SCRAP") is None
    assert ss.status_bucket("RETURNED") is None


def test_cover_days():
    assert ss.cover_days(1000, ss.use_per_day(3000)) == 10.0
    assert ss.cover_days(1000, 0) is None  # no use: no cover figure, never "infinite"
    assert ss.cover_days(-5, 10) == 0.0
    assert ss.use_per_day(450) == 15.0


@pytest.mark.parametrize("days,label", [(0, "0–30 days"), (30, "0–30 days"), (31, "31–60"), (60, "31–60"), (61, "61–90"), (90, "61–90"), (91, "90+"), (400, "90+")])
def test_age_buckets(days, label):
    assert ss.age_bucket(days) == label


def test_unit_cost_resolution_zero_is_no_cost():
    assert ss.resolve_unit_cost(52.5, 40) == 52.5
    assert ss.resolve_unit_cost(0, 40) == 40
    assert ss.resolve_unit_cost(-1, None) is None
    assert ss.resolve_unit_cost(None, 0) is None


# ---------------------------------------------------------------- low stock (decision 13)

def test_reorder_level_policy_wins_then_item_then_none():
    assert ss.resolve_reorder(5000, 1000, 8000, 0) == (5000.0, 1000.0, "POLICY")
    assert ss.resolve_reorder(None, None, 8000, 9000) == (8000.0, 8000.0, "ITEM")  # safety capped at reorder
    assert ss.resolve_reorder(0, 0, 8000, 500) == (8000.0, 500.0, "ITEM")
    assert ss.resolve_reorder(None, None, 0, 0) is None


def test_low_stock_severity():
    assert ss.low_stock_severity(4000, 5000, 1000) == "WARNING"
    assert ss.low_stock_severity(1000, 5000, 1000) == "CRITICAL"  # at safety
    assert ss.low_stock_severity(0, 5000, 0) == "CRITICAL"
    assert ss.low_stock_severity(5000, 5000, 1000) is None  # at the reorder level is not below it
    assert ss.low_stock_severity(10, None, None) is None  # no reorder level: never low


def test_low_stock_block_uses_usable_and_skips_items_without_level():
    items = [
        _item("p1", A, "Kraft 350", reorder=10000, safety=2000, group="Kraft 350"),
        _item("p2", A, "Kraft 220", group="Kraft 220"),  # no level at all: never low
        _item("g1", A, "Glue", "ADHESIVE", tracking="BULK"),
    ]
    facts = _facts(
        items,
        reel_cells=[_reel("p1", A, "UNRESTRICTED", 6000, 10), _reel("p1", A, "QC_HOLD", 8000, 12), _reel("p2", A, "UNRESTRICTED", 10, 1)],
        ledger={(A, "g1"): {"UNRESTRICTED": 300.0}},
        reserved={(A, "p1"): 500.0},
        policies={(A, "g1"): (1000.0, 200.0)},
    )
    stock = facts.item_stock()
    low = ss._low_stock_block(facts, stock)
    by_id = {r["item_id"]: r for r in low["rows"]}
    # QC pending stock is not usable, reservations come off: 6,000 - 500 = 5,500 < 10,000.
    assert by_id["p1"]["usable_qty"] == 5500 and by_id["p1"]["severity"] == "WARNING" and by_id["p1"]["source"] == "ITEM"
    assert by_id["g1"]["severity"] == "WARNING" and by_id["g1"]["source"] == "POLICY" and by_id["g1"]["reorder_level"] == 1000
    assert "p2" not in by_id
    assert low["count"] == 2 and low["warning"] == 2 and low["critical"] == 0
    assert low["no_reorder_level_count"] == 1


# ---------------------------------------------------------------- value and no cost

def test_value_excludes_no_cost_stock_and_lists_it():
    items = [
        _item("p1", A, "Kraft 350", cost=None),
        _item("p2", A, "Kraft 300", cost=40.0),
        _item("fg", A, "Tube 125", "FINISHED_GOOD", uom="PCS", tracking="BULK", cost=0),
    ]
    facts = _facts(
        items,
        reel_cells=[
            _reel("p1", A, "UNRESTRICTED", 1000, 2, own_cost=50.0),  # reel's own cost
            _reel("p1", A, "QC_HOLD", 500, 1),  # no own cost and no item cost: no cost
            _reel("p2", A, "UNRESTRICTED", 200, 1),  # falls back to the item cost
        ],
        ledger={(A, "fg"): {"UNRESTRICTED": 900.0}},
    )
    value = ss._value_block(facts, facts.item_stock())
    assert value["total_inr"] == 1000 * 50 + 200 * 40
    names = {row["item_id"]: row for row in value["no_cost"]["items"]}
    assert set(names) == {"p1", "fg"}
    assert names["p1"]["qty"] == 500 and names["p1"]["reels"] == 1
    assert names["fg"]["qty"] == 900 and names["fg"]["unit"] == "pcs"
    assert value["no_cost"]["count"] == 2
    fg = next(row for row in value["by_type"] if row["type"] == "FINISHED_GOODS")
    assert fg["value_inr"] == 0 and fg["no_cost_items"] == 1  # listed, never counted as a ₹0 value


def test_bulk_lot_cost_before_item_cost():
    items = [_item("g1", A, "Glue", "ADHESIVE", tracking="BULK", cost=30.0)]
    facts = _facts(
        items,
        ledger={(A, "g1"): {"UNRESTRICTED": 100.0}},
        batch_cells=[{"plant_id": A, "item_id": "g1", "location_id": None, "status": "UNRESTRICTED", "age_b": 0, "has_cost": True, "count": 1, "qty": 60.0, "own_value": 60 * 50.0}],
    )
    value = ss._value_block(facts, facts.item_stock())
    assert value["total_inr"] == 60 * 50 + 40 * 30


# ---------------------------------------------------------------- grades and tiles

def test_grades_group_by_material_group_with_split_and_cover():
    items = [
        _item("p1", A, "Kraft 350 350 GSM", group="Kraft 350", reorder=30000),
        _item("p2", A, "Kraft 220 220 GSM", group="Kraft 220"),
        _item("c1", A, "Parchment", "PARCHMENT"),
    ]
    facts = _facts(
        items,
        reel_cells=[
            _reel("p1", A, "UNRESTRICTED", 20000, 30),
            _reel("p1", A, "QC_HOLD", 4000, 6, qc_old=2),
            _reel("p1", A, "BLOCKED", 1000, 1),
            _reel("p1", A, "UNRESTRICTED", 500, 4, form="COIL"),
            _reel("p2", A, "UNRESTRICTED", 900, 2, gsm=220.0),
            _reel("c1", A, "UNRESTRICTED", 300, 3, gsm=None),
        ],
        reserved={(A, "p1"): 1500.0},
        issued={(A, "p1"): 30000.0, (A, "p2"): 2700.0},
    )
    stock = facts.item_stock()
    grades = {g["grade"]: g for g in ss._grades_block(facts, stock)}
    assert set(grades) == {"Kraft 350", "Kraft 220"}  # parchment is not a paper grade
    k350 = grades["Kraft 350"]
    assert k350["usable_kg"] == 19000 and k350["reserved_kg"] == 1500
    assert k350["qc_pending_kg"] == 4000 and k350["hold_kg"] == 1000 and k350["on_hand_kg"] == 25500
    assert k350["usable_kg"] + k350["reserved_kg"] + k350["qc_pending_kg"] + k350["hold_kg"] == k350["on_hand_kg"]
    assert k350["reels"] == 37 and k350["coils"] == 4 and k350["gsm"] == 350.0
    assert k350["use_per_day_kg"] == 1000 and k350["cover_days"] == 19.0
    assert k350["reorder_level_kg"] == 30000 and k350["below_reorder"] is True
    assert grades["Kraft 220"]["cover_days"] == 10.0 and grades["Kraft 220"]["reorder_level_kg"] is None
    tiles = ss._tiles_for(facts, stock, ss._value_block(facts, stock), list(grades.values()))
    assert tiles["paper_on_hand"] == {"kg": 26400.0, "reels": 39, "coils": 4, "grades": 2}
    assert tiles["usable_now"]["kg"] == 19900 and tiles["qc_or_held"] == {"kg": 5000.0, "waiting_kg": 4000.0, "held_kg": 1000.0, "reels_waiting_over_2_days": 2}
    assert tiles["paper_cover"]["use_per_day_kg"] == 1090 and tiles["paper_cover"]["days"] == round(19900 / 1090, 1)
    assert tiles["paper_cover"]["grades_under_10_days"] == 0


def test_po_arrivals_follow_schedule_then_expected_date():
    arrivals = ss.allocate_po_arrivals(1000, [(date(2026, 12, 5), 300), (date(2026, 12, 1), 400)], date(2026, 12, 20))
    assert arrivals == [(date(2026, 12, 1), 400.0), (date(2026, 12, 5), 300.0), (date(2026, 12, 20), 300.0)]
    assert ss.allocate_po_arrivals(100, [(date(2026, 12, 1), 400)], None) == [(date(2026, 12, 1), 100.0)]
    assert ss.allocate_po_arrivals(50, [], date(9999, 12, 31)) == [(None, 50.0)]  # placeholder date = undated
    window = ss.coming_in_window([
        {"po_id": "a", "due": date(2026, 11, 28), "qty": 100},  # overdue: still expected
        {"po_id": "b", "due": date(2026, 12, 3), "qty": 200},
        {"po_id": "b", "due": date(2026, 12, 7), "qty": 50},
        {"po_id": "c", "due": date(2026, 12, 8), "qty": 999},  # past 7 days
        {"po_id": "d", "due": None, "qty": 999},  # undated
    ], date(2026, 11, 30))
    assert window == {"kg": 350.0, "dated_pos": 2, "overdue_pos": 1, "overdue_kg": 100.0}


# ---------------------------------------------------------------- All plants

def test_all_plants_tiles_add_up_per_plant():
    items = [
        _item("pa", A, "Kraft 350 A", group="Kraft 350", cost=50.0),
        _item("pb", B, "Kraft 350 B", group="Kraft 350"),
        _item("pb2", B, "Kraft 300 B", group="Kraft 300", cost=45.0),
    ]
    facts = _facts(
        items,
        reel_cells=[
            _reel("pa", A, "UNRESTRICTED", 1000, 2), _reel("pa", A, "QC_HOLD", 200, 1, qc_old=1),
            _reel("pb", B, "UNRESTRICTED", 700, 1), _reel("pb2", B, "BLOCKED", 300, 1),
        ],
        issued={(A, "pa"): 300.0, (B, "pb"): 600.0},
        arrivals=[{"plant_id": A, "po_id": "x", "po_no": "RP-PM/01", "item_id": "pa", "due": date(2026, 12, 2), "qty": 500.0},
                  {"plant_id": B, "po_id": "y", "po_no": "RP-PM/02", "item_id": "pb", "due": date(2026, 11, 25), "qty": 250.0}],
    )
    per_plant = []
    for plant in (A, B):
        stock = facts.item_stock(plant)
        per_plant.append(ss._tiles_for(facts, stock, ss._value_block(facts, stock), ss._grades_block(facts, stock, plant), plant))
    all_stock = facts.item_stock()
    merged_grades = ss._grades_block(facts, all_stock)
    total = ss.add_up_tiles(per_plant, {g["grade"] for g in merged_grades if g["on_hand_kg"] > 0})
    direct = ss._tiles_for(facts, all_stock, ss._value_block(facts, all_stock), merged_grades)
    for block, key in [("value", "total_inr"), ("value", "no_cost_count"), ("paper_on_hand", "kg"), ("paper_on_hand", "reels"),
                       ("usable_now", "kg"), ("qc_or_held", "kg"), ("qc_or_held", "reels_waiting_over_2_days"),
                       ("coming_in_7_days", "kg"), ("coming_in_7_days", "overdue_pos")]:
        assert total[block][key] == sum(t[block][key] for t in per_plant) == direct[block][key], (block, key)
    assert total["value"]["total_inr"] == 1200 * 50 + 300 * 45
    assert total["paper_on_hand"]["grades"] == 2  # Kraft 350 in both plants counts once
    assert total["paper_cover"]["days"] == ss.cover_days(1700, 30.0)  # worked out again, never added
    assert total["coming_in_7_days"] == {"kg": 750.0, "dated_pos": 2, "overdue_pos": 1, "overdue_kg": 250.0}


def test_en_in_grouping_in_words():
    assert ss._fmt(150000) == "1,50,000"
    assert ss._fmt(1234567) == "12,34,567"
    assert ss._fmt(999) == "999"


def test_attention_lines_name_the_problem_and_link_to_it():
    items = [
        _item("p1", A, "Kraft 400 400 GSM", group="Kraft 400", reorder=4000, safety=500),
        _item("p2", A, "Kraft 300 300 GSM", group="Kraft 300"),
        _item("bx", A, "Box R-150", "PACKAGING", uom="PCS", tracking="BULK"),
    ]
    facts = _facts(
        items,
        reel_cells=[
            _reel("p1", A, "UNRESTRICTED", 2800, 6, own_cost=50.0),
            _reel("p2", A, "UNRESTRICTED", 1000, 2, own_cost=45.0),
            _reel("p2", A, "QC_HOLD", 600, 1, own_cost=45.0, qc_old=1),
        ],
        ledger={(A, "bx"): {"UNRESTRICTED": 2400.0}},
        issued={(A, "p1"): 12000.0, (A, "p2"): 6000.0},
        arrivals=[{"plant_id": A, "po_id": "po-9", "po_no": "RP-PM/09", "item_id": "p1", "due": date(2026, 12, 3), "qty": 6000.0}],
    )
    facts.qc_old_grns = ["P/26/016"]
    stock = facts.item_stock()
    value = ss._value_block(facts, stock)
    low = ss._low_stock_block(facts, stock)
    grades = ss._grades_block(facts, stock)
    lines = {row["key"].split(":")[0]: row for row in ss._attention_block(facts, stock, value, low, grades)}
    assert lines["below_reorder"]["title"] == "Kraft 400 400 GSM is below reorder"
    assert "2,800 of 4,000 kg usable" in lines["below_reorder"]["detail"] and "6,000 kg due 3 Dec (PO RP-PM/09)" in lines["below_reorder"]["detail"]
    assert lines["below_reorder"]["href"] == "/purchase/po-9" and lines["below_reorder"]["type"] == "PAPER"
    assert lines["low_cover"]["title"] == "Kraft 300: 5 days of cover" and "nothing booked" in lines["low_cover"]["detail"]
    assert lines["qc_waiting"]["count"] == 1 and "GRN P/26/016" in lines["qc_waiting"]["detail"]
    assert lines["no_cost"]["title"] == "1 item has no cost" and "Box R-150" in lines["no_cost"]["detail"]
    assert lines["no_cost"]["href"] == "/inventory/rm-costing"
