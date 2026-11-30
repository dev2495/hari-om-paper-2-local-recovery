"""30 Nov 2026 Reports R4: Material check honest status (server addition 1) and Suppliers & paper (addition 5).

A material whose month-end actual use is not counted is "Count needed", never "Within the limit" (the 30 Nov bug:
Kraft 350, 42,690 kg issued, nothing counted, read "Within"); issued vs recipe is a provisional gap; the reasons
are said in words; a general recipe code is matched by type; kg and pcs are never added; no variance % until
every material in use is counted. Suppliers add up per plant, with None (not 0) when the feed fails.
"""
from datetime import date

from src.feeds import Part, PartResult
from src.material_reports import enrich_variance, material_rows, merge_suppliers, short_name, suppliers_report, unit_totals
from src.report_builder import Ctx, variance_report
from src.routers.material import build_suppliers

A, B = "plant-a", "plant-b"
NAMES = {A: "Plant A", B: "Plant B"}


def _row(code, name, recipe=0.0, issued=0.0, actual=0.0, uom="KG", item_type="RAW_PAPER", over=False):
    return {"item_code": code, "item_name": name, "item_uom": uom, "item_type": item_type, "theoretical_consumption_kg": recipe,
            "ledger_issued_kg": issued, "actual_month_end_consumption_kg": actual, "variance_kg": actual - recipe, "over_tolerance": over,
            "tolerance_kg": 5.0}


CLOSE = {"rows": [
    _row("NVA-P350", "Kraft 350 350 GSM", issued=42690.0),
    _row("NVA-P300", "Kraft 300 300 GSM", recipe=196.14),
    _row("ADHESIVE", "TL4 Vinsol adhesive", recipe=130.0, uom=None, item_type=None, over=True),
    _row("ADH-TL4", "TL4 Vinsol adhesive", issued=1190.0, item_type="ADHESIVE"),
    _row("BX-E2E", "Box", recipe=246.0, uom="PCS", item_type="PACKAGING", over=True),
    _row("20100-A", "Test kraft", actual=18.5, over=True),
    _row("IDLE", "Idle paper"),
]}
MONTH_END = {"actual_known": False, "state": "RUNNING", "items": [], "checklist": [{"key": "count", "action_href": "/inventory/stock-control?tab=counts&month=2026-11"}],
             "unlinked": [{"link": "NO_STOCK_ITEM", "item_code": "ADHESIVE", "kind": "Adhesive", "uom": "KG", "fix_href": "/masters/adhesives",
                           "fix_label": "Set its stock item code in Masters › Adhesives"}]}
SLITTING = {"rows": [{"paper_code": "NVA-P350", "issued_weight_kg": 610.0, "issue_date": f"2026-11-{day}", "slitting_card": None} for day in (24, 27, 29) for _ in range(2)]
            + [{"paper_code": "NVA-P350", "issued_weight_kg": 600.0, "issue_date": "2026-11-24", "slitting_card": {"coils_made": 4}}]}


def _by_code(rows):
    return {row["code"]: row for row in rows}


def test_short_name_drops_the_repeated_gsm():
    assert short_name("Kraft 350 350 GSM") == "Kraft 350"
    assert short_name("Parchment paper 60 GSM") == "Parchment paper 60 GSM"
    assert short_name("", "X-1") == "X-1"


def test_uncounted_material_is_count_needed_never_within_the_limit():
    rows = _by_code(material_rows(A, CLOSE, MONTH_END, SLITTING, True))
    kraft = rows["NVA-P350"]
    assert kraft["counted"] is False
    assert kraft["status"] == "COUNT_NEEDED" and kraft["status_label"] == "Count needed"
    assert kraft["provisional_gap"] == 42690.0  # issued vs recipe, grey until counted
    assert kraft["gap"] is None
    texts = " | ".join(reason["text"] for reason in kraft["reasons"])
    assert "6 reels (3,660 kg) issued to the slitter on 24, 27 and 29 Nov have no slitting card" in texts
    assert "Recipe paper (Kraft 300) differs from the paper issued (Kraft 350)" in texts
    assert rows["IDLE"]["status"] == "NO_USE"


def test_general_recipe_code_is_matched_to_the_issued_item_by_type():
    rows = _by_code(material_rows(A, CLOSE, MONTH_END, SLITTING, True))
    assert rows["ADHESIVE"]["status"] == "MATCHED" and rows["ADHESIVE"]["matched_to"] == "ADH-TL4"
    assert rows["ADH-TL4"]["recipe"] == 130.0 and rows["ADH-TL4"]["matched_from"] == ["ADHESIVE"]
    assert rows["ADH-TL4"]["provisional_gap"] == 1060.0
    assert "matched to ADH-TL4 by type" in rows["ADH-TL4"]["reasons"][0]["text"]


def test_general_code_without_month_end_page_is_matched_by_its_name():
    rows = _by_code(material_rows(A, CLOSE, None, None, False))
    assert rows["ADHESIVE"]["matched_to"] == "ADH-TL4"


def test_counted_material_gets_a_verdict_and_month_end_count_wins():
    rows = _by_code(material_rows(A, CLOSE, MONTH_END, SLITTING, True))
    assert rows["20100-A"]["counted"] and rows["20100-A"]["status"] == "OVER" and rows["20100-A"]["gap"] == 18.5
    counted = dict(MONTH_END, actual_known=True, items=[{"item_code": "NVA-P350", "actual_used": 42000.0, "status": "OK", "material_type": "RAW_PAPER", "uom": "KG"}])
    kraft = _by_code(material_rows(A, CLOSE, counted, SLITTING, True))["NVA-P350"]
    assert kraft["counted"] and kraft["count_source"] == "month_end_count" and kraft["status"] == "WITHIN"


def test_kg_and_pcs_are_never_added():
    totals = {group["unit"]: group for group in unit_totals(material_rows(A, CLOSE, MONTH_END, SLITTING, True))}
    assert set(totals) == {"kg", "pcs"}
    assert totals["pcs"]["recipe"] == 246.0
    assert totals["kg"]["recipe"] == 196.14 + 130.0  # boxes are not in the kg total
    assert totals["kg"]["actual"] is None  # not every kg material is counted


def _variance_ctx(parts):
    scope = {"scope_all": False, "selected_plant_id": A, "allowed_plants": [A]}
    return Ctx(parts, [A], [{"id": A, "name": "Plant A"}], date(2026, 11, 1), date(2026, 11, 30), "day", scope, date(2026, 11, 30))


def _part(name, by_plant, errors=None):
    part = Part(name=name)
    part.by_plant.update(by_plant)
    part.errors.update(errors or {})
    return part


def test_variance_report_has_no_percent_until_everything_in_use_is_counted():
    close = dict(CLOSE, total_theoretical_consumption_kg=572.14, total_ledger_issued_kg=43880.0, total_actual_month_end_consumption_kg=18.5,
                 total_variance_kg=-553.64, total_variance_cost=0.0)
    report = variance_report(_variance_ctx({"close": _part("close", {A: close}), "prod": _part("prod", {A: {"floor": {"rejects": []}}}),
                                            "month_end": _part("month_end", {A: MONTH_END}), "slitting": _part("slitting", {A: SLITTING})}))
    summary = report["summary"]
    assert summary["variance_percent"] is None and summary["variance_kg"] is None  # one test item counted is no verdict
    assert summary["counted_items"] == 1 and summary["total_items"] == 6 and summary["active_items"] == 5
    assert summary["theoretical_kg"] == 326.14  # kg only (the old total added 246 boxes)
    assert summary["month_state"] == "RUNNING" and summary["close_href"] == "/production/reconciliation?month=2026-11"
    kraft = next(item for item in report["items"] if item["item_code"] == "NVA-P350")
    assert kraft["status"] == "COUNT_NEEDED"  # the 30 Nov bug: it read "Within the limit"
    keys = [note["key"] for note in report["meta"]["data_notes"]]
    assert "actual_missing" in keys and any(key.startswith("slitting:") for key in keys)
    assert {"theoretical", "ledger", "actual", "over_tolerance"} <= set(kraft)  # existing fields stay


def test_month_end_part_refused_falls_back_and_says_so():
    close = dict(CLOSE, total_theoretical_consumption_kg=1.0, total_ledger_issued_kg=1.0, total_actual_month_end_consumption_kg=0.0, total_variance_kg=0.0,
                 total_variance_cost=0.0)
    report = variance_report(_variance_ctx({"close": _part("close", {A: close}), "prod": _part("prod", {A: {"floor": {"rejects": []}}}),
                                            "month_end": _part("month_end", {}, {A: "Not available for your role."}), "slitting": _part("slitting", {A: {}})}))
    assert report["summary"]["count_source"] == "month_end_actuals"
    assert report["meta"]["parts"]["month_end"]["ok"] is False
    assert any(note["key"] == "month_end_unavailable" for note in report["meta"]["data_notes"])


FEED = {"suppliers": [{"supplier_key": "s1", "supplier_id": "s1", "supplier_name": "Seema", "reels": 10, "kg": 6000.0, "value_inr": 360000.0, "rated_kg": 6000.0,
                       "lots": 10, "first_pass": 9, "rejected": 1, "returned": 0, "weighed_lots": 10, "short_kg": 30.0, "reel_short_kg": 30.0, "bills": 2,
                       "bills_short": 1, "due": 4, "on_time_in_full": 3, "late": 0, "short": 0, "not_delivered": 0, "open": 0,
                       "grades": [{"grade": "Kraft 350", "kg": 6000.0, "reels": 10}]}],
        "grades": [{"grade": "Kraft 350", "gsm": 350, "bf": 18, "suppliers": ["Seema"], "reels": 10, "kg": 6000.0, "value_inr": 360000.0, "rated_kg": 6000.0,
                    "lots": 10, "first_pass": 9, "rejected": 1, "short_kg": 30.0}],
        "rate_by_month": [{"month": "2026-11", "grade": "Kraft 350", "rated_kg": 6000.0, "value_inr": 360000.0}],
        "reels": [{"reel_code": "AIT 1", "received_date": "2026-11-29"}], "grns": [], "notes": {"reels_without_rate": 0}}


def test_suppliers_add_up_per_plant():
    merged = merge_suppliers({A: FEED, B: FEED}, NAMES)
    row = merged["suppliers"][0]
    assert row["kg"] == 12000.0 and row["reels"] == 20 and row["first_pass_percent"] == 90.0
    assert row["on_time_percent"] == 75.0 and row["rate_per_kg"] == 60.0 and row["plants"] == ["Plant A", "Plant B"]
    assert merged["rate_trend"] == [{"month": "2026-11", "Kraft 350": 60.0}]


def test_one_mill_with_an_id_per_plant_is_one_supplier():
    other = dict(FEED, suppliers=[dict(FEED["suppliers"][0], supplier_key="s2", supplier_id="s2")], reels=[{"reel_code": "AIT 9", "supplier_key": "s2"}])
    merged = merge_suppliers({A: dict(FEED, reels=[{"reel_code": "AIT 1", "supplier_key": "s1"}]), B: other}, NAMES)
    assert len(merged["suppliers"]) == 1 and merged["suppliers"][0]["supplier_ids"] == ["s1", "s2"]
    assert {reel["supplier_key"] for reel in merged["reels"]} == {merged["suppliers"][0]["supplier_key"]}


def test_suppliers_report_reads_none_when_a_plant_fails():
    part = _part("suppliers", {A: FEED}, {B: "Not available for your role."})
    report = suppliers_report({"suppliers": part}, [A, B], NAMES, date(2026, 11, 1), date(2026, 11, 30))
    assert report["summary"]["received_kg"] is None  # never a false 0
    assert report["meta"]["parts"]["summary"]["ok"] is False and "Plant B" in report["meta"]["parts"]["summary"]["error"]


def test_suppliers_endpoint_compares_with_the_period_before():
    calls = []

    def fake(url, token, params=None, plant_id=None, cache_scope="", timeout=0):
        calls.append(params["date_from"])
        feed = FEED if params["date_from"] == "2026-11-01" else dict(FEED, suppliers=[dict(FEED["suppliers"][0], kg=3000.0, rated_kg=3000.0, value_inr=165000.0)])
        return PartResult(ok=True, data=feed)

    scope = {"scope_all": False, "selected_plant_id": A, "allowed_plants": [A]}
    report = build_suppliers("t", scope, "2026-11-01", "2026-11-30", "previous", "", today=date(2026, 11, 30), fetch=fake, plants=[{"id": A, "name": "Plant A"}])
    assert sorted(calls) == ["2026-10-01", "2026-11-01"]
    assert report["compare"]["period"] == {"start_date": "2026-10-01", "end_date": "2026-10-31"}
    assert report["compare"]["summary"]["received_kg"] == 3000.0
    assert report["compare"]["change"]["rate_per_kg"]["previous"] == 55.0
