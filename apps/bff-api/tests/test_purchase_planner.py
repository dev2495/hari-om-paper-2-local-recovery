"""Purchase planner read model (R2, 29 Nov 2026): shortage chips, 30-day need per grade, cheapest open PO."""
from src.services.purchase_planner import WIDTH_NOTE, build_planner

DAYS = [f"2026-12-{day:02d}" for day in range(1, 32)] + ["2027-01-01"]


def material(item_id, need, arrive=None, short=None, **extra):
    return {"item_id": item_id, "item_code": item_id.upper(), "item_name": f"Kraft {item_id}", "material_class": "PAPER", "uom": "KG",
            "need": need + [0] * (len(DAYS) - len(need)), "arrive": (arrive or []) + [0] * (len(DAYS) - len(arrive or [])),
            "stock_now": 100, "qc_pending": 20, "first_short": short, **extra}


def test_grades_need_and_cheapest_open_po():
    calendar = {"today": DAYS[0], "days": DAYS, "warnings": [{"order_no": "SO-1", "line_id": "l1", "not_counted": True, "reason": "x"},
                                                             {"order_no": "SO-1", "line_id": "l1", "not_counted": True, "reason": "y"},
                                                             {"order_no": "SO-2", "line_id": "l2", "reason": "note"}],
                "materials": [material("p351", [50] * 40, [0, 0, 30], {"date": "2026-12-03", "qty": 1900, "kind": "BELOW_ZERO"}),
                              material("p300", [10]), material("idle", [0])]}
    carriers = {"p351": [{"open_order_id": "o1", "open_order_no": "U-II/17", "rate": 35.35, "balance_kg": 86000},
                         {"open_order_id": "o2", "open_order_no": "U-II/21", "rate": 36.0, "balance_kg": 48000}]}
    supply = {"today": DAYS[0], "carriers": carriers, "deliveries": [{"po_no": "U-II/17/03"}],
              "open_orders": [{"open_po_no": "U-II/17", "supplier_name": "Urvashi", "status_label": "Active", "total_qty_kg": 150000, "balance_kg": 86000,
                               "lines": [{"item_code": "351", "rate": 35.35, "qty_kg": None, "called_off_kg": 64000, "received_kg": 40000, "balance_kg": None}]}]}
    out = build_planner(calendar, supply)
    first = out["grades"][0]
    assert first["item_id"] == "p351" and first["need_30"] == 1500 and first["coming_30"] == 30
    assert first["short_from"] == "2026-12-03" and first["short_qty"] == 1900 and first["cheapest"]["open_order_no"] == "U-II/17"
    assert first["width_note"] == WIDTH_NOTE
    assert [row["item_id"] for row in out["grades"]] == ["p351", "p300"]  # nothing needed, nothing carried: left out
    assert out["shortages"] == [{"item_id": "p351", "item_code": "P351", "item_name": "Kraft p351", "uom": "KG", "date": "2026-12-03",
                                 "qty_kg": 1900, "kind": "BELOW_ZERO", "carried_by": 2}]
    assert out["spec_note"] == {"count": 1, "text": "1 order line has no approved spec; its paper is not counted."}
    assert out["excel"]["open_orders"][0]["open_po_no"] == "U-II/17" and out["deliveries"] == supply["deliveries"]
    assert out["calendar"] is calendar


def test_a_short_after_thirty_days_shows_on_the_calendar_but_not_as_a_30_day_short():
    calendar = {"today": DAYS[0], "days": DAYS, "materials": [material("p1", [], short={"date": "2027-01-01", "qty": 5, "kind": "BELOW_MIN"})]}
    out = build_planner(calendar, {"carriers": {"p1": [{"open_order_no": "OPO/1", "rate": None, "balance_kg": 10}]}})
    assert out["shortages"][0]["date"] == "2027-01-01"
    assert out["grades"][0]["short_from"] is None and out["grades"][0]["cheapest"]["open_order_no"] == "OPO/1"
    assert out["spec_note"] is None
