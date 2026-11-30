"""Quality figures (30 Nov 2026: counted by the production database, see the production analytics feed)."""
from datetime import date

from src.feeds import Part
from src.report_builder import Ctx, quality_report

A = "plant-a"


def _ctx(quality: dict | None, error: str | None = None) -> Ctx:
    part = Part(name="prod")
    if error:
        part.errors[A] = error
    else:
        part.by_plant[A] = {"quality": quality, "parts": {"quality": {"ok": True}}}
    return Ctx({"prod": part}, [A], [{"id": A, "name": "Plant A"}], date(2026, 9, 1), date(2026, 9, 17), "day",
               {"scope_all": False, "selected_plant_id": A}, date(2026, 9, 17))


def test_quality_report_empty_inspections_are_not_one_hundred_percent():
    report = quality_report(_ctx({"checked": 0, "passed": 0, "failed": 0, "pending_or_record_only": 0, "series": [], "fail_by_stage": [], "hold_rows": []}))
    assert report["summary"]["checked"] == 0
    assert report["summary"]["pass_rate"] is None
    assert report["summary"]["has_inspection_data"] is False


def test_pending_and_record_only_readings_are_not_failures():
    report = quality_report(_ctx({"checked": 4, "passed": 1, "failed": 1, "pending_or_record_only": 2, "hold_rows": [],
                                  "series": [{"date": "2026-09-02", "checked": 4, "passed": 1, "failed": 1, "pending": 2}],
                                  "fail_by_stage": [{"stage_type": "WINDER", "count": 1}]}))
    assert report["summary"]["checked"] == 4
    assert report["summary"]["failed"] == 1
    assert report["summary"]["pass_rate"] == 50
    assert report["fail_by_stage"] == [{"stage_type": "WINDER", "count": 1}]
    assert next(row for row in report["series"] if row["bucket"] == "2026-09-02")["checked"] == 4


def test_a_failed_quality_part_reads_none_with_its_reason_never_zero():
    report = quality_report(_ctx(None, error="Not available for your role (Operation not permitted for your role)."))
    assert report["summary"]["checked"] is None and report["summary"]["pass_rate"] is None
    status = report["meta"]["parts"]["pass_rate"]
    assert status["ok"] is False and "Not available for your role" in status["error"]
