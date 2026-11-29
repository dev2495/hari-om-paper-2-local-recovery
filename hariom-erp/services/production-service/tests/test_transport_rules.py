"""Transport rules that need no database: vehicle numbers, the mode-aware seal rule, trip numbers' FY."""
from datetime import date

import pytest
from fastapi import HTTPException

from src.services import transport as svc


@pytest.mark.parametrize("raw, display, key", [
    ("GJ15AV7527", "GJ-15AV-7527", "GJ15AV7527"),
    ("gj 15 av 7527", "GJ-15AV-7527", "GJ15AV7527"),
    ("GJ-15-AV-7527", "GJ-15AV-7527", "GJ15AV7527"),
    (" GJ-15AV-7527 ", "GJ-15AV-7527", "GJ15AV7527"),
    ("GJ06Z6070", "GJ-06Z-6070", "GJ06Z6070"),
    ("GJ15AV569", "GJ-15AV-0569", "GJ15AV0569"),
    ("Forklift 1", "FORKLIFT-1", "FORKLIFT1"),
])
def test_vehicle_numbers_are_normalised(raw, display, key):
    assert svc.normalise_vehicle_no(raw) == (display, key)


def test_blank_vehicle_number_is_refused_in_words():
    with pytest.raises(HTTPException) as error:
        svc.normalise_vehicle_no("  - ")
    assert error.value.status_code == 422 and error.value.detail == "Type the vehicle number."


def test_legacy_snapshot_keeps_the_old_seal_rule():
    assert svc.transport_seal_gaps({"transporter": {"vehicle_no": "GJ15AV7527", "name": "Own vehicle"}}) == []
    assert svc.transport_seal_gaps({"transporter": {"vehicle_no": "", "name": ""}}) == ["the vehicle number is empty", "the transporter name is empty"]
    assert svc.transport_seal_gaps({}) == ["the vehicle number is empty", "the transporter name is empty"]


def test_seal_rule_is_mode_aware_when_the_transport_block_is_there():
    gaps = svc.transport_seal_gaps
    # A new challan does not need the old free-text transporter name.
    assert gaps({"transport": {"mode": "COMPANY", "vehicle_id": "x", "driver_name": "Anil Kumar"}}) == []
    assert gaps({"transport": {"mode": "COMPANY", "vehicle_id": "x", "driver_id": "d"}}) == []
    # Review 29 Nov 2026 (M4): a company vehicle not in the master seals with its typed number and a typed driver.
    assert gaps({"transport": {"mode": "COMPANY", "vehicle_no": "GJ15AV7527", "driver_name": "Ramesh"}}) == []
    assert gaps({"transport": {"mode": "COMPANY", "vehicle_no": "GJ15AV7527"}}) == ["pick the driver or type the driver's name"]
    assert gaps({"transport": {"mode": "COMPANY"}}) == ["pick the company vehicle or type its number", "pick the driver or type the driver's name"]
    assert gaps({"transport": {"mode": "TRANSPORTER", "transporter_name": "Shree Logistics", "vehicle_no": "GJ05AB1234", "driver_name": "Ramesh"}}) == []
    assert gaps({"transport": {"mode": "TRANSPORTER", "vehicle_no": "GJ05AB1234"}}) == ["pick or type the transporter", "type the name of the transporter's driver"]
    assert gaps({"transport": {"mode": "TWO_FOUR_WHEELER", "vehicle_no": "GJ15AB1"}}) == []
    assert gaps({"transport": {"mode": "TWO_FOUR_WHEELER"}}) == ["pick the vehicle or type its number"]
    assert gaps({"transport": {"mode": "CUSTOMER_PICKUP", "vehicle_no": "MH04XY9999"}}) == []
    assert gaps({"transport": {"mode": "CUSTOMER_PICKUP"}}) == ["type the customer's vehicle number"]
    assert gaps({"transport": {"mode": "BULLOCK_CART"}})[0].startswith("pick how the goods go")


def test_financial_year_starts_on_1_april():
    assert svc.fy_start_year(date(2026, 3, 31)) == 2025
    assert svc.fy_start_year(date(2026, 4, 1)) == 2026
    assert svc.fy_start_year(date(2027, 1, 15)) == 2026


def test_net_kg_is_the_sum_of_item_net_weights():
    assert svc.challan_net_kg({"items": [{"net_weight": 700}, {"net_weight": "500.5"}, {"net_weight": None}, "bad"]}) == svc.Decimal("1200.5")
