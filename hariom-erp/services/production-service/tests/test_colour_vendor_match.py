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
