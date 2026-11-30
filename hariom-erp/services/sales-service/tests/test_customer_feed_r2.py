"""30 Nov 2026 Reports R2: per-customer figures (Customer 360) and the sales feed's booked ₹ and lead-time spread."""
from datetime import date, datetime
from types import SimpleNamespace as NS

from src.routers.analytics_customers import customer_rows, customer_view, month_keys
from src.routers.analytics_feed import percentile, summarise

TODAY = date(2026, 11, 30)
START, END = date(2026, 9, 1), date(2026, 11, 30)


def _line(order_id, qty=100, fulfilled=100, due=date(2026, 11, 10), rate=5.0, size="125 x 137 x 120"):
    return NS(id=f"{order_id}-l", qty=qty, fulfilled_qty=fulfilled, due_date=due, rate_per_pc=rate, short_closed_qty=0.0, hold_qty=0.0,
              size_label=size, product_code=None, parchment_color="Natural")


def _order(order_id, customer="c1", status="closed", made=date(2026, 10, 1), closure_kind=None, closure_at=None, plant="A"):
    return NS(id=order_id, order_no=order_id.upper(), customer_id=customer, plant_id=plant, status=NS(value=status), closure_kind=closure_kind,
              po_date=made, internal_order_date=None, created_at=datetime(2026, 10, 1), released_at=datetime(2026, 10, 3), closure_at=closure_at,
              po_number=f"PO-{order_id}", closure_reason=None, closure_reason_code=None)


def _log(when, qty, ref="DC-1"):
    return NS(created_at=when, qty=qty, dispatch_line_ref=ref)


def test_month_keys_are_six_months_up_to_the_period_end():
    assert month_keys(date(2026, 11, 30)) == ["2026-06", "2026-07", "2026-08", "2026-09", "2026-10", "2026-11"]
    assert month_keys(date(2026, 2, 3))[0] == "2025-09"


def test_on_time_is_none_not_zero_when_nothing_closed():
    orders = [_order("open1", status="released")]
    lines = {"open1": [_line("open1", fulfilled=0, due=date(2026, 12, 20))]}
    row = customer_rows(orders, lines, {}, START, END, TODAY)[0]
    assert row["otif_percent"] is None and row["otif_measured"] == 0
    assert row["orders_open"] == 1 and row["open_value"] == 500.0 and row["orders_delayed"] == 0


def test_customer_period_figures_and_late_now():
    orders = [
        _order("on", made=date(2026, 10, 1)), _order("late", made=date(2026, 10, 5)),
        _order("open", status="released", made=date(2026, 11, 2)), _order("other", customer="c2", made=date(2026, 11, 3)),
        _order("cx", status="closed", closure_kind="CANCELLED", made=date(2026, 11, 4), closure_at=datetime(2026, 11, 6)),
    ]
    lines = {o.id: [_line(o.id)] for o in orders}
    lines["open"] = [_line("open", fulfilled=0, due=date(2026, 11, 20), rate=10.0)]
    logs = {"on-l": [_log(datetime(2026, 11, 9, 6), 100)], "late-l": [_log(datetime(2026, 11, 12, 6), 100)], "other-l": [_log(datetime(2026, 11, 8, 6), 100)]}
    rows = {r["customer_id"]: r for r in customer_rows(orders, lines, logs, START, END, TODAY)}
    c1 = rows["c1"]
    assert c1["closed_orders"] == 2 and c1["otif_measured"] == 2 and c1["otif_orders"] == 1 and c1["otif_percent"] == 50.0
    assert c1["dispatched_qty"] == 200.0 and c1["dispatched_value"] == 1000.0
    assert c1["booked_orders"] == 3 and c1["booked_value"] == 500 + 500 + 1000  # the cancelled order is not booked
    assert c1["orders_delayed"] == 1 and c1["late_value"] == 1000.0  # due 20 Nov, nothing sent
    assert c1["cancelled_orders"] == 1
    assert c1["order_to_dispatch_days"] == round((39 + 38) / 2, 1)
    nov = next(m for m in c1["months"] if m["month"] == "2026-11")
    assert nov["dispatched_value"] == 1000.0 and nov["otif_measured"] == 2 and nov["otif_percent"] == 50.0
    assert rows["c2"]["dispatched_qty"] == 100.0 and rows["c2"]["last_dispatch_day"] == "2026-11-08"


def test_customer_view_lists_late_lines_first_with_status_words():
    orders = [_order("a", status="released", made=date(2026, 11, 1)), _order("b", status="approved", made=date(2026, 11, 2))]
    lines = {"a": [_line("a", fulfilled=40, due=date(2026, 12, 5))], "b": [_line("b", fulfilled=0, due=date(2026, 11, 25))]}
    logs = {"a-l": [_log(datetime(2026, 11, 20, 6), 40, "DC-9")]}
    view = customer_view(orders, lines, logs, {}, START, END, TODAY)
    assert [row["order_no"] for row in view["open_lines"]] == ["B", "A"]
    assert view["open_lines"][0]["days_late"] == 5 and view["open_lines"][0]["status_words"] == "Not released"
    assert view["open_lines"][1]["open_qty"] == 60.0 and view["open_lines"][1]["days_to_due"] == 5
    assert view["dispatches"][0]["ref"] == "DC-9" and view["dispatches"][0]["on_time"] is True
    assert view["sizes"][0]["dispatched_qty"] == 40.0 and view["sizes"][0]["booked_qty"] == 200.0


def test_sales_feed_adds_booked_value_late_value_and_lead_spread():
    orders = [_order("x", made=date(2026, 11, 1)), _order("y", made=date(2026, 11, 2)), _order("z", status="released", made=date(2026, 11, 3))]
    lines = {o.id: [_line(o.id)] for o in orders}
    lines["z"] = [_line("z", fulfilled=0, due=date(2026, 11, 15))]
    logs = {"x-l": [_log(datetime(2026, 11, 5, 6), 100)], "y-l": [_log(datetime(2026, 11, 22, 6), 100)]}
    s = summarise(orders, lines, logs, date(2026, 11, 1), END, TODAY)
    summary = s["summary"]
    assert summary["booked_orders"] == 3 and summary["booked_value"] == 1500.0 and summary["booked_qty"] == 300.0
    assert summary["late_value"] == 500.0 and s["delayed_rows"][0]["open_value"] == 500.0
    assert summary["order_to_dispatch_p50_days"] == 4.0 and summary["order_to_dispatch_p90_days"] == 20.0
    assert sorted(row["lead_days"] for row in s["closed_rows"]) == [4, 20]
    assert sum(row["booked_value"] for row in s["series"]) == 1500.0
    # every field the reports already read is still there
    for key in ("orders_created", "closed_orders", "otif_percent", "dispatch_value", "open_value", "delayed_orders"):
        assert key in summary


def test_percentile_is_nearest_rank():
    assert percentile([], 50) is None
    assert percentile([3, 1, 2], 50) == 2.0
    assert percentile(list(range(1, 11)), 90) == 9.0
