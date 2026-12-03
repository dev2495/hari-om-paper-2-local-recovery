"""Unit tests for Paper, Adhesive, and Parchment serial parsing, custom prefixes, and opening stock checks."""
from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import uuid

from src import number_series
from src.services import opening_stock, parchment_serial, reel_serial, tank_serial


def test_parchment_series_registered_with_distinct_default():
    assert "PARCHMENT_SERIAL" in number_series.INVENTORY_SERIES_DEFAULTS
    spec = number_series.INVENTORY_SERIES_DEFAULTS["PARCHMENT_SERIAL"]
    assert (spec["prefix"], spec["separator"], spec["padding"], spec["reset_period"]) == (
        "AIT-P",
        " ",
        5,
        "FINANCIAL_YEAR",
    )
    fake_cfg = SimpleNamespace(series_key="PARCHMENT_SERIAL", reset_period="FINANCIAL_YEAR")
    assert number_series._counter_key_for(fake_cfg, date(2026, 12, 3)) == ("PARCHMENT_SERIAL", "P-26")


def test_kept_serial_accepts_bare_numbers_default_ait_and_configured_prefix():
    assert reel_serial.kept_serial_number("546") == 546
    assert reel_serial.kept_serial_number("00546") == 546
    assert reel_serial.kept_serial_number("ait546") == 546
    assert reel_serial.kept_serial_number("AIT-00546") == 546
    assert reel_serial.kept_serial_number("GL-00546", prefix="GL") == 546
    assert reel_serial.kept_serial_number("gl 12", prefix="GL") == 12
    assert reel_serial.kept_serial_number("tank 5") is None
    assert reel_serial.kept_serial_number("AIT 06243-1") is None


def test_parchment_opening_serial_allows_manual_non_ait_and_series_numbers():
    assert parchment_serial.normalize_opening_serial("12") == ("AIT-P 00012", 12, False)
    assert parchment_serial.normalize_opening_serial("ait-p 12") == ("AIT-P 00012", 12, False)
    assert parchment_serial.normalize_opening_serial("p-12") == ("AIT-P 00012", 12, False)
    assert parchment_serial.normalize_opening_serial("42", prefix="PRC", separator="-", padding=4) == (
        "PRC-0042",
        42,
        False,
    )
    assert parchment_serial.normalize_opening_serial("GREEN-01") == ("GREEN-01", None, True)
    assert parchment_serial.normalize_opening_serial("B/26/05") == ("B/26/05", None, True)
    assert parchment_serial.normalize_opening_serial("LOT 99A") == ("LOT 99A", None, True)
    assert parchment_serial.normalize_opening_serial("   ") == (None, None, False)
    assert parchment_serial.normalize_opening_serial("bad$char!") == (None, None, False)


def test_keep_parchment_serial_preserves_counter_on_manual_and_advances_on_numeric():
    db = MagicMock()
    counter = SimpleNamespace(next_value=5, version=1)
    with patch.object(parchment_serial, "format_for_plant", return_value=("AIT-P", " ", 5)), \
         patch.object(parchment_serial, "_lock"), \
         patch.object(parchment_serial, "_counter", return_value=counter), \
         patch.object(parchment_serial, "_number_used", return_value=False), \
         patch.object(parchment_serial, "_batch_no_for", side_effect=lambda _db, _p, _fy, s: s):
        manual = parchment_serial.keep_parchment_serial(db, "plant-1", date(2026, 12, 3), "GREEN-01")
        assert manual["serial"] == "GREEN-01"
        assert manual["batch_no"] == "GREEN-01"
        assert manual["metadata"]["serial_custom"] is True
        assert counter.next_value == 5

        numeric = parchment_serial.keep_parchment_serial(db, "plant-1", date(2026, 12, 3), "12")
        assert numeric["serial"] == "AIT-P 00012"
        assert numeric["metadata"]["serial_no"] == 12
        assert counter.next_value == 13

        auto = parchment_serial.next_parchment_serial(db, "plant-1", date(2026, 12, 3))
        assert auto["serial"] == "AIT-P 00013"
        assert counter.next_value == 14


def test_opening_stock_check_lines_for_paper_adhesive_parchment_and_box():
    plant = str(uuid.uuid4())
    paper = SimpleNamespace(id=uuid.uuid4(), item_code="351", name="Kraft 350", type=SimpleNamespace(value="RAW_PAPER"), tracking_mode=SimpleNamespace(value="REEL"), uom=SimpleNamespace(value="KG"), active="true", unit_cost=40.0)
    glue = SimpleNamespace(id=uuid.uuid4(), item_code="GLUE-1", name="PVA Glue", type=SimpleNamespace(value="ADHESIVE"), tracking_mode=SimpleNamespace(value="BULK"), uom=SimpleNamespace(value="KG"), active="true", unit_cost=90.0)
    parch = SimpleNamespace(id=uuid.uuid4(), item_code="PARCH-BLUE-AHLSTROM", name="Parchment BLUE · Ahlstrom", type=SimpleNamespace(value="PARCHMENT"), tracking_mode=SimpleNamespace(value="BULK"), uom=SimpleNamespace(value="KG"), active="true", unit_cost=195.0)
    box = SimpleNamespace(id=uuid.uuid4(), item_code="BOX-1", name="Box 1", type=SimpleNamespace(value="PACKAGING"), tracking_mode=SimpleNamespace(value="BULK"), uom=SimpleNamespace(value="PCS"), active="true", unit_cost=25.0)
    loc = SimpleNamespace(id=uuid.uuid4(), code="RM-STORE", name="RM store", active="true", purpose="STORAGE", is_receiving_default=True, created_at=None)

    db = MagicMock()

    def q_side_effect(model, *args):
        m = MagicMock()
        if model is opening_stock.ItemMaster:
            m.filter.return_value.all.return_value = [paper, glue, parch, box]
        elif model is opening_stock.InventoryLocation:
            m.filter.return_value.all.return_value = [loc]
        else:
            m.filter.return_value.all.return_value = []
            m.filter.return_value.first.return_value = None
        return m

    db.query.side_effect = q_side_effect
    lines = [
        SimpleNamespace(item_id=str(paper.id), qty=500, serial="6243", on_hold=False),
        SimpleNamespace(item_id=str(glue.id), qty=220, serial="546", on_hold=False),
        SimpleNamespace(item_id=str(glue.id), qty=220, serial="ait546", on_hold=False),
        SimpleNamespace(item_id=str(glue.id), qty=220, serial="tank 5", on_hold=False),
        SimpleNamespace(item_id=str(parch.id), qty=150, serial="12", on_hold=False),
        SimpleNamespace(item_id=str(parch.id), qty=180, serial="GREEN-01", on_hold=False),
        SimpleNamespace(item_id=str(parch.id), qty=90, serial="green-01", on_hold=False),
        SimpleNamespace(item_id=str(parch.id), qty=120, serial=None, on_hold=False),
        SimpleNamespace(item_id=str(box.id), qty=50, serial="AIT 00700", on_hold=False),
    ]

    with patch.object(reel_serial, "format_for_plant", return_value=("AIT", " ", 5)), \
         patch.object(tank_serial, "format_for_plant", return_value=("AIT", " ", 5)), \
         patch.object(parchment_serial, "format_for_plant", return_value=("AIT-P", " ", 5)), \
         patch.object(reel_serial, "serials_in_use", return_value=set()), \
         patch.object(tank_serial, "serials_in_use", return_value=set()), \
         patch.object(parchment_serial, "serials_in_use", return_value=set()):
        res = opening_stock.check_lines(db, plant, lines, on_date=date(2026, 12, 3))

    rows = res["lines"]
    assert rows[0]["ok"] and rows[0]["serial"] == "AIT 06243"
    assert rows[1]["ok"] and rows[1]["serial"] == "AIT 00546"
    assert rows[2]["errors"] == [{"field": "serial", "message": "AIT 00546 is also on row 2."}]
    assert rows[3]["errors"] == [{"field": "serial", "message": "tank 5 is not an AIT number like AIT 00546."}]
    assert rows[4]["ok"] and rows[4]["serial"] == "AIT-P 00012"
    assert rows[5]["ok"] and rows[5]["serial"] == "GREEN-01"
    assert rows[6]["errors"] == [{"field": "serial", "message": "GREEN-01 is also on row 6."}]
    assert rows[7]["ok"] and rows[7]["serial"] is None
    assert rows[8]["errors"] == [{"field": "serial", "message": "Only reels, coils, adhesive barrels and parchment lots carry a serial number."}]
