"""Full parchment colour name on job card and box labels (client 29 Nov 2026).

Colour labels read "NAME / VENDOR". Only a trailing " / <vendor>" that is a real parchment vendor is dropped, so
a master colour whose own name has a slash prints in full (the 21 Nov rule cut at the first " / ").
"""
from src import boxes
from src.boxes import clean_colour, remember_vendor_names


def test_vendor_is_dropped_only_by_matching_its_name():
    vendors = ["SAGAR POLYFILMS", "Shree Coaters"]
    assert clean_colour("BLACK ZIG ZAG / SAGAR POLYFILMS", vendors) == "BLACK ZIG ZAG"
    assert clean_colour("RED / WHITE STRIPE", vendors) == "RED / WHITE STRIPE"
    assert clean_colour("RED / WHITE STRIPE / shree  coaters", vendors) == "RED / WHITE STRIPE"
    assert clean_colour("  GOLD   ", vendors) == "GOLD"
    assert clean_colour(None, vendors) == ""
    assert clean_colour("BLUE/GREEN", vendors) == "BLUE/GREEN"


def test_without_a_list_it_uses_the_names_seen_and_never_cuts_blindly(monkeypatch):
    monkeypatch.setattr(boxes, "_KNOWN_VENDORS", set())
    assert clean_colour("RED / WHITE") == "RED / WHITE"
    remember_vendor_names(["White"])
    assert clean_colour("RED / WHITE") == "RED"
    assert clean_colour("PINK / PEARL") == "PINK / PEARL"


def test_vendor_list_is_read_once_then_served_from_cache_and_refreshed_in_the_background(monkeypatch):
    import threading
    import time

    monkeypatch.setattr(boxes, "_KNOWN_VENDORS", set())
    monkeypatch.setattr(boxes, "_VENDOR_CACHE", {})
    monkeypatch.setattr(boxes, "_VENDOR_REFRESHING", set())
    assert boxes.VENDOR_READ_TIMEOUT <= 1.0
    reads = []
    answers = iter([{"SAGAR POLYFILMS"}, None])
    gate = threading.Event()

    def read(plant):
        reads.append(plant)
        if len(reads) == 2:
            gate.wait(5)
        return next(answers)

    monkeypatch.setattr(boxes, "_read_vendor_names", read)
    assert "SAGAR POLYFILMS" in boxes.vendor_names_for("p1")          # first read waits for masterdata
    assert "SAGAR POLYFILMS" in boxes.vendor_names_for("p1") and len(reads) == 1   # cached
    boxes._VENDOR_CACHE["p1"] = (time.monotonic() - 1, boxes._VENDOR_CACHE["p1"][1])
    started = time.monotonic()
    assert "SAGAR POLYFILMS" in boxes.vendor_names_for("p1")          # expired: last good list at once
    assert time.monotonic() - started < 0.5
    gate.set()
    for _ in range(50):
        if "p1" not in boxes._VENDOR_REFRESHING:
            break
        time.sleep(0.02)
    assert len(reads) == 2 and boxes._VENDOR_CACHE["p1"][1] == {"SAGAR POLYFILMS"}   # a failed refresh keeps it
