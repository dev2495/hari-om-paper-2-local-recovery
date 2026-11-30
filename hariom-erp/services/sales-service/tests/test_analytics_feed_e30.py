"""30 Nov 2026 Stream E: sales figures follow the period and OTIF means on time AND in full."""
from datetime import date, datetime
from types import SimpleNamespace as NS

from src.routers.analytics_feed import summarise


def _line(order_id, qty=100, fulfilled=100, due=date(2026, 11, 10), rate=5.0, short=0.0):
    return NS(id=f"{order_id}-l", qty=qty, fulfilled_qty=fulfilled, due_date=due, rate_per_pc=rate, short_closed_qty=short, hold_qty=0.0)


def _order(order_id, status="closed", created=datetime(2026, 10, 1), closure_kind=None):
    return NS(id=order_id, order_no=order_id.upper(), customer_id="c1", plant_id="A", status=NS(value=status), closure_kind=closure_kind,
              po_date=None, internal_order_date=None, created_at=created, released_at=datetime(2026, 10, 3), closure_at=None)


def _log(when, qty):
    return NS(created_at=when, qty=qty)


def test_period_otif_closed_and_lead_time():
    orders = [_order("on"), _order("late"), _order("short"), _order("before"), _order("open", status="released"), _order("cx", closure_kind="CANCELLED")]
    lines = {o.id: [_line(o.id)] for o in orders}
    lines["short"] = [_line("short", fulfilled=80)]
    lines["open"] = [_line("open", fulfilled=0, due=date(2026, 11, 20))]
    logs = {"on-l": [_log(datetime(2026, 11, 9, 6), 100)], "late-l": [_log(datetime(2026, 11, 12, 6), 100)],
            "short-l": [_log(datetime(2026, 11, 5, 6), 80)], "before-l": [_log(datetime(2026, 10, 20, 6), 100)]}
    result = summarise(orders, lines, logs, date(2026, 11, 1), date(2026, 11, 30), date(2026, 11, 30))
    s = result["summary"]
    assert s["closed_orders"] == 3  # "before" closed in October; cancelled never counts
    assert s["otif_measured"] == 3 and s["otif_orders"] == 1  # late is not on time, short is not in full
    assert s["otif_percent"] == 33.33
    assert s["dispatch_qty"] == 280.0  # dispatch logs in the period only
    assert s["delayed_orders"] == 1 and result["delayed_rows"][0]["order_id"] == "open"
    assert s["cancelled_orders"] == 1
    assert s["order_to_dispatch_days"] == round((39 + 42 + 35) / 3, 2)


def test_orders_without_rate_are_counted_for_the_data_line():
    order = _order("norate", status="approved")
    result = summarise([order], {"norate": [_line("norate", fulfilled=0, rate=None)]}, {}, date(2026, 11, 1), date(2026, 11, 30), date(2026, 11, 30))
    assert result["summary"]["open_without_rate"] == 1


def test_feed_refuses_roles_that_open_no_report_built_from_it():
    import pytest
    from fastapi import HTTPException

    from src.routers.analytics_feed import FEED_ROLES, sales_feed

    for role in ("Operator", "Watchman", "GRN", "Transport", "Accounts"):
        with pytest.raises(HTTPException) as caught:
            sales_feed(date_from=None, date_to=None, db=None, plant_scope={}, current_user={"roles": [role]})
        assert caught.value.status_code == 403
    assert {"Sales", "Dispatch", "Planner", "Store", "PlantManager"} <= FEED_ROLES
