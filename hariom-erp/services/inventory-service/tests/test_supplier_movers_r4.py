"""30 Nov 2026 Reports R4: the Suppliers & paper feed rules and the Stock overview movers (decision 5)."""
from datetime import date

from src.services.stock_movers import classify
from src.services.stock_summary import SECTIONS
from src.services.supplier_report import first_pass_and_rejected, grade_name, month_key, months_back


def test_grade_name_says_the_gsm_once():
    assert grade_name("Kraft 350 350 GSM") == "Kraft 350"
    assert grade_name("Parchment paper 60 GSM") == "Parchment paper 60 GSM"
    assert grade_name(None, 350.0, 18.0) == "350 GSM · BF 18"


def test_first_pass_counts_the_first_inspection_and_rejected_the_latest():
    assert first_pass_and_rejected("PASS", "PASS", None, "UNRESTRICTED") == (True, False, False)
    assert first_pass_and_rejected("FAIL", "PASS", "ACCEPT", "UNRESTRICTED") == (False, False, False)  # fixed after a re-check
    assert first_pass_and_rejected("FAIL", "FAIL", "BLOCK", "BLOCKED") == (False, True, False)
    assert first_pass_and_rejected("PASS", "PASS", None, "RETURNED") == (True, True, True)  # sent back to the mill


def test_rate_trend_months():
    assert months_back(date(2026, 11, 30), 6) == date(2026, 6, 1)
    assert months_back(date(2026, 2, 10), 6) == date(2025, 9, 1)
    assert month_key(date(2026, 11, 5)) == "2026-11"


def test_movers_groups():
    assert classify(1000.0, 900.0, 300.0) == ("fast", 10.0, 90.0)  # 10 kg/day, 90 days of cover
    assert classify(5000.0, 5000.0, 300.0)[0] == "slow"  # 500 days at that pace
    assert classify(80000.0, 80000.0, 0.0) == ("not_moving", None, None)
    assert classify(0.0, 0.0, 0.0) == (None, None, None)
    assert classify(0.0, 0.0, 30.0) == ("fast", 1.0, 0.0)  # used up: no cover left


def test_movers_is_a_stock_summary_section():
    assert "movers" in SECTIONS
