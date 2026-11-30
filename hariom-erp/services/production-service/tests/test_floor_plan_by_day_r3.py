"""30 Nov 2026 Reports R3 (Floor): the plan per day and stage for the Production report's plan line."""
from src.routers.analytics_feed import plan_by_day


def test_plan_by_day_sums_slots_per_date_and_stage_in_the_stage_unit():
    slots = [
        {"stage": "WINDER", "plan_date": "2026-11-29", "planned_qty": 17.0, "result": "DONE"},
        {"stage": "WINDER", "plan_date": "2026-11-29", "planned_qty": 20.0, "result": "NOT_RUN"},
        {"stage": "PROCESS", "plan_date": "2026-11-29", "planned_qty": 600.0, "result": "DONE"},
        {"stage": "OVEN", "plan_date": "2026-11-30T08:00:00", "planned_qty": 18.0, "result": "UPCOMING"},
        {"stage": "OVEN", "plan_date": "2026-11-30", "planned_qty": 99.0, "result": "NOT_NEEDED"},  # stage finished earlier: not plan
        {"stage": "", "plan_date": "2026-11-30", "planned_qty": 5.0},
    ]
    rows = plan_by_day(slots)
    assert rows == [
        {"date": "2026-11-29", "stage": "PROCESS", "unit": "pcs", "planned_qty": 600.0, "slots": 1},
        {"date": "2026-11-29", "stage": "WINDER", "unit": "bamboo", "planned_qty": 37.0, "slots": 2},
        {"date": "2026-11-30", "stage": "OVEN", "unit": "bamboo", "planned_qty": 18.0, "slots": 1},
    ]
