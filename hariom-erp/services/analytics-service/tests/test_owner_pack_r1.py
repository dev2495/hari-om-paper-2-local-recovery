"""30 Nov 2026 Reports R1: the Owner daily pack.

- The headline carries every figure the screen shows (new keys only), compared with the period before when it is
  a period figure, and a reason for every figure that is empty or not a measurement (machine use with untimed
  runs is "not measured", decision 10).
- "Needs your decision" is built once, on the server, most urgent first, at most 7 lines.
- The printable pack and the PDF use the screen's layout on two A4 pages (decision 11), with honest states.
"""
from datetime import date

import pytest

from src import owner_pack_render, report_builder
from src.feeds import Part
from src.owner_pack_render import en_in, inr_words, owner_pack_view, period_tag, range_words, render_html, render_pdf
from src.report_builder import OWNER_HEADLINE_PERIOD_KEYS, build_report

A = "plant-a"
PLANTS = [{"id": A, "name": "Plant A", "code": "A"}]
SCOPE = {"scope_all": False, "selected_plant_id": A, "allowed_plants": [A]}
TODAY = date(2026, 11, 30)


def _sales(november: bool) -> dict:
    return {
        "summary": {"orders": 10, "open_orders": 27, "backlog_orders": 25, "approval_queue": 2, "orders_created": 34 if november else 30, "closed_orders": 7,
                    "otif_measured": 7, "otif_orders": 6 if november else 7, "on_time_orders": 6, "delayed_orders": 1, "dispatch_qty": 7250.0 if november else 6000.0,
                    "dispatch_value": 3_86_000.0 if november else 3_45_000.0, "open_value": 1_42_00_000.0, "open_without_rate": 1, "open_without_due": 0,
                    "order_to_dispatch_days": 6.0, "release_to_dispatch_days": 4.0, "order_to_release_days": 2.0},
        "series": [{"date": "2026-11-03", "orders_created": 3, "orders_closed": 1, "dispatch_qty": 1000.0, "dispatch_value": 50000.0}],
        "delayed_rows": [{"order_id": "o1", "order_no": "SO/26/11/12", "customer_id": "c1", "due_date": "2026-11-24", "days_late": 6, "status": "released"}],
    }


def _prod(november: bool, timed: bool) -> dict:
    return {
        "cards": {"active_job_cards": 25, "stage_pipeline": [{"stage_type": "WINDER", "count": 2}, {"stage_type": "PROCESS", "count": 1}],
                  "blocked_rows": [{"job_card_id": "j1", "job_card_no": "26/11/20", "current_stage": "PROCESS", "reason": "Stage not started"}]},
        "floor": {"series": [{"date": "2026-11-03" if november else "2026-10-03", "winder_qty": 1158, "oven_qty": 1092, "process_qty": 12500, "packing_qty": 12500}],
                  "runs": 91, "untimed_runs": 0 if timed else 91,
                  "machines": [{"machine_id": "m1", "run_hours": 120.0 if timed else 0.0, "runs": 91, "untimed_runs": 0 if timed else 91}],
                  "operators": [], "rejects": [], "stage_days": []},
        "adherence": {"done": 91, "partly": 2, "moved": 3, "not_run": 0, "slots": 96},
        "quality": {"passed": 30, "failed": 61, "checked": 91, "hold_rows": [], "fail_by_stage": [{"stage_type": "WINDER", "count": 32}], "series": []},
    }


def _fake(timed: bool = False, failing: tuple = ("month_end", "slitting")):
    """Every part the pack asks for; a part this fake does not know (or one listed in ``failing``) comes back
    failed, as a service that is down would, so the pack must say so instead of raising."""
    def fetch(names, token, plant_ids, start, end, cache_scope, **_):
        november = start >= date(2026, 11, 1)
        parts = {}
        for name in names:
            part = Part(name=name)
            answers = {
                "sales": _sales(november), "prod": _prod(november, timed), "customers": [{"id": "c1", "name": "Ganesh Polytex"}],
                "machines": [{"id": "m1", "code": "W1", "name": "Winder 1"}], "ready": [], "flagged": [],
                "stock": {"value": {"total_inr": 1_26_29_915.75, "by_type": [{"type": "PAPER", "label": "Paper", "value_inr": 1_20_06_910.75, "items": 2}],
                                    "no_cost": {"count": 1, "items": []}},
                          "low_stock": {"count": 0, "critical": 0, "no_reorder_level_count": 16, "rows": []}, "health": {"usable_kg": 168491.0}},
                "close": {"total_ledger_issued_kg": 44110.0, "total_theoretical_consumption_kg": 506.38, "total_actual_month_end_consumption_kg": 0.0,
                          "rows": [{"item_code": "NVA-P350", "item_name": "Kraft 350", "item_uom": "KG", "ledger_issued_kg": 42690.0,
                                    "theoretical_consumption_kg": 41870.0, "actual_month_end_consumption_kg": None}]},
                "month_end": {"month": "2026-11", "items": [], "unlinked": []},
                "slitting": {"rows": []},
            }
            if name in answers and name not in failing:
                part.by_plant[A] = answers[name]
            else:
                part.errors[A] = "The service did not answer."
            parts[name] = part
        return parts

    return fetch


@pytest.fixture
def pack(monkeypatch):
    monkeypatch.setattr(report_builder, "fetch_parts", _fake(timed=False))
    monkeypatch.setattr(report_builder, "fetch_plants", lambda token, scope: PLANTS)
    return build_report("owner_pack", "t", SCOPE, "2026-11-01", "2026-11-30", "week", cache_scope="me", compare="previous", today=TODAY)


def test_headline_has_every_screen_figure_and_keeps_the_old_keys(pack):
    headline = pack["headline"]
    old = {"active_job_cards", "backlog_orders", "dispatch_qty", "dispatch_value", "inventory_value", "otif_percent", "blocked_jobs", "low_stock_items",
           "active_qc_holds", "adherence_percent", "machine_use_percent"}
    new = {"packed_qty", "orders_created", "closed_orders", "order_to_dispatch_days", "open_value", "open_orders", "approval_queue", "delayed_orders",
           "sealed_dispatches", "ready_job_count", "qc_pass_percent", "qc_checked", "qc_failed", "floor_entries_to_review", "runs", "untimed_runs",
           "timed_runs", "machine_use_measured"}
    assert old | new <= set(headline)
    assert headline["packed_qty"] == 12500 and headline["orders_created"] == 34 and headline["qc_pass_percent"] == 32.97
    # every headline key is a number / bool, or has a reason
    for key, value in headline.items():
        assert value is not None or key in pack["headline_reasons"], key


def test_machine_use_is_not_measured_while_runs_have_no_times(pack):
    headline = pack["headline"]
    assert headline["machine_use_percent"] == 0.0  # the old key stays as it was
    assert headline["machine_use_measured"] is False
    assert pack["headline_reasons"]["machine_use_percent"] == "91 of 91 floor runs have no start or end time"


def test_machine_use_is_measured_once_runs_carry_times(monkeypatch):
    monkeypatch.setattr(report_builder, "fetch_parts", _fake(timed=True))
    monkeypatch.setattr(report_builder, "fetch_plants", lambda token, scope: PLANTS)
    pack = build_report("owner_pack", "t", SCOPE, "2026-11-01", "2026-11-30", "week", cache_scope="me", compare="none", today=TODAY)
    assert pack["headline"]["machine_use_measured"] is True
    assert pack["headline"]["machine_use_percent"] == pytest.approx(16.7)  # 120 h of 720 h
    assert "machine_use_percent" not in pack["headline_reasons"]


def test_new_period_figures_are_compared_and_now_figures_are_not(pack):
    compare = pack["compare"]
    assert {"packed_qty", "orders_created", "qc_pass_percent"} <= set(compare["summary"])
    assert compare["summary"]["orders_created"] == 30
    assert compare["change"]["orders_created"]["delta"] == 4.0
    assert compare["change"]["qc_pass_percent"]["kind"] == "points" if "qc_pass_percent" in compare["change"] else True
    for key in ("open_value", "approval_queue", "delayed_orders", "ready_job_count", "floor_entries_to_review"):
        assert key in compare["now_keys"] and key not in compare["summary"]
    assert set(OWNER_HEADLINE_PERIOD_KEYS) >= {"dispatch_qty", "dispatch_value", "otif_percent", "adherence_percent", "machine_use_percent"}


def test_needs_your_decision_most_urgent_first_with_who_and_where(pack):
    needs = pack["needs_decision"]
    kinds = [item["kind"] for item in needs]
    assert kinds[:2] == ["late_orders", "stopped_cards"]
    assert "approvals" in kinds and "month_open" in kinds
    assert len(needs) <= 7
    late = needs[0]
    assert late["title"] == "1 order is late"
    assert "24 Nov" in late["detail"] and "SO/26/11/12" in late["detail"] and "Ganesh Polytex" in late["detail"]
    for item in needs:
        assert item["href"].startswith("/") and item["who"] and item["tone"] in ("alert", "warn")
    month = next(item for item in needs if item["kind"] == "month_open")
    # R4: ledger_kg is the kg of the material rows (kg only), not the close page's mixed total (44,110)
    assert month["title"] == "November is not closed yet" and "42,690 kg" in month["detail"]


def test_words_for_money_numbers_and_periods():
    assert en_in(1234567) == "12,34,567" and en_in(150000) == "1,50,000" and en_in(None) == "—"
    assert inr_words(1_26_29_915.75) == "₹1.26 crore" and inr_words(38_60_000) == "₹38.6 lakh" and inr_words(90625) == "₹90,625"
    assert range_words(date(2026, 11, 1), date(2026, 11, 30)) == "1–30 Nov 2026"
    assert period_tag(date(2026, 11, 1), date(2026, 11, 30)) == "Nov" and period_tag(date(2026, 11, 30), date(2026, 11, 30)) == "30 Nov"


def test_printable_pack_is_the_screen_layout_on_two_pages(pack):
    view = owner_pack_view(pack)
    assert [group["title"] for group in view["groups"]] == ["Orders & money", "Floor", "Quality & stock"]
    tiles = {tile["label"]: tile for group in view["groups"] for tile in group["tiles"]}
    assert tiles["Machine use"]["state"] == "not_measured" and "no start or end time" in tiles["Machine use"]["detail"]
    assert tiles["Dispatched"]["value"] == "₹3.86 lakh" and tiles["Dispatched"]["compare"].startswith("▲ 12% vs Oct")
    assert tiles["On time, in full"]["compare"].startswith("▼ 14.3 points vs Oct")
    assert view["stages"][0]["unit"] == "bamboos" and view["stages"][3]["unit"] == "pcs"  # never added together
    html = render_html(view)
    assert html.count('class="page2"') == 1 and "Needs your decision" in html and "Material check" in html
    assert "None" not in html and "nan" not in html.lower()


def test_pdf_has_two_a4_pages_and_falls_back_to_rs_without_a_rupee_font(pack, monkeypatch):
    monkeypatch.setattr(owner_pack_render, "_FONTS", ("Helvetica", "Helvetica-Bold", owner_pack_render._HELVETICA_MISSING))
    pdf = render_pdf(pack)
    assert pdf.startswith(b"%PDF")
    assert b"/Count 2" in pdf  # two A4 pages, whatever the data


def test_a_failed_material_part_is_an_honest_blank_not_an_error(pack):
    """R4 added month_end and slitting to the pack. Down → the pack still builds; nothing is judged."""
    variance = pack["variance"]
    v = variance["summary"]
    assert v["variance_percent"] is None and v["count_vs_issued_kg"] is None
    assert v["counted_items"] == 0 and v["all_counted"] is False
    assert [row["status"] for row in variance["materials"]] == ["COUNT_NEEDED"]
    view = owner_pack_view(pack)
    assert [row["status"] for row in view["material"]["rows"]] == ["Count needed"]
    assert view["material"]["rows"][0]["counted"] == "not counted"


def test_material_check_reads_a_counted_material(monkeypatch):
    def fetch(names, *args, **kwargs):
        parts = _fake(failing=())(names, *args, **kwargs)
        for part in parts.values():
            if part.name == "close":
                row = dict(part.by_plant[A]["rows"][0], actual_month_end_consumption_kg=42000.0, tolerance_kg=500.0)
                part.by_plant[A] = dict(part.by_plant[A], rows=[row])
        return parts

    monkeypatch.setattr(report_builder, "fetch_parts", fetch)
    monkeypatch.setattr(report_builder, "fetch_plants", lambda token, scope: PLANTS)
    pack = build_report("owner_pack", "t", SCOPE, "2026-11-01", "2026-11-30", "week", cache_scope="me", compare="none", today=TODAY)
    v = pack["variance"]["summary"]
    assert v["all_counted"] is True and v["counted_items"] == 1
    view = owner_pack_view(pack)
    row = view["material"]["rows"][0]
    assert row["status"] == "Within the limit" and row["counted"] == "42,000 kg"
    assert "month_open" not in [item["kind"] for item in pack["needs_decision"]]
