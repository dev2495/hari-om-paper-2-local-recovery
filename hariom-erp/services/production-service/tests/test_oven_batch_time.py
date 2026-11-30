"""Oven batch time from the oven log (30 Nov 2026, plan section 6): rules without a database."""
from src.routers.oven_batch_time import batch_hours, summarise


def test_a_batch_is_end_minus_start_or_the_typed_cycle_hours():
    assert batch_hours({"start_time": "2026-11-20T08:00:00+05:30", "end_time": "2026-11-20T13:54:00+05:30"}) == 5.9
    assert batch_hours({"cycle_time_hours": 5.5}) == 5.5
    # Reversed, zero, over a day or missing: a writing slip, not a batch time.
    assert batch_hours({"start_time": "2026-11-20T13:00:00", "end_time": "2026-11-20T08:00:00"}) is None
    assert batch_hours({"start_time": "2026-11-20T08:00:00", "end_time": "2026-11-20T08:00:00"}) is None
    assert batch_hours({"start_time": "2026-11-20T08:00:00", "end_time": "2026-11-22T08:00:00"}) is None
    assert batch_hours({"time_reversed": {"message": "x"}, "cycle_time_hours": 5}) is None
    assert batch_hours({}) is None and batch_hours(None) is None


def test_average_per_oven_counts_batches_and_left_out_rows():
    rows = [("oven-1", {"cycle_time_hours": 5.5}), ("oven-1", {"cycle_time_hours": 6.3}), ("oven-1", {}),
            ("oven-2", {"start_time": "2026-11-20T08:00:00", "end_time": "2026-11-20T14:00:00"}), (None, {"cycle_time_hours": 5})]
    out = summarise(rows)
    assert out["oven-1"] == {"machine_id": "oven-1", "batches": 2, "left_out": 1, "average_hours": 5.9, "shortest_hours": 5.5, "longest_hours": 6.3}
    assert out["oven-2"]["average_hours"] == 6.0 and out["oven-2"]["batches"] == 1
    assert set(out) == {"oven-1", "oven-2"}
