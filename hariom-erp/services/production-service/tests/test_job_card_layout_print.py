"""Job card layout setting and print facts (30 Nov 2026, Stream B).

Layout: presets, the field catalogue, caps so the card fits one A4 sheet. Print facts: the back uses the front's
frozen BOM (problem 1: never 0.00 g), vendor = the parchment maker of the colour, moisture bands or None.
"""
import copy

from src import job_card_layout as layouts
from src.job_card_print import band_of, build_print_facts, mandrel_facts, paper_rows, resolve_vendor, short_mandrel_code


# ── Layout ────────────────────────────────────────────────────────────────────────────────────────────────────

def test_presets_are_valid_as_they_stand():
    for key in (layouts.PRESET_CLIENT, layouts.PRESET_PREVIOUS):
        config = layouts.preset_config(key)
        normalized, notes = layouts.normalize_layout(config)
        assert normalized == config, key
        assert notes == []
        assert layouts.front_height_mm(normalized) <= layouts.FRONT_BUDGET_MM


def test_client_preset_is_the_marked_card():
    config = layouts.preset_config(layouts.PRESET_CLIENT)
    assert [box["field"] for box in config["header"]] == [
        "date", "customer", "denier", "vendor", "mandrel", "lot_no",
        "size", "weight", "cs", "colour", "qty", "bamboo_count",
    ]
    assert config["reading_ranges"] == "BLANK"
    assert config["combination"] == "EMPTY"
    assert config["dispatch"] == "BACK" and config["back_blocks"]["dispatch"] is True
    assert config["back_blocks"]["bamboo_allowance"] is False
    assert config["rows"] == {"winder": 5, "oven": 3, "process": 5}


def test_previous_preset_keeps_the_946c740_card():
    config = layouts.preset_config(layouts.PRESET_PREVIOUS)
    assert config["reading_ranges"] == "PRINT"
    assert config["combination"] == "RECIPE_ADHESIVE"
    assert config["dispatch"] == "FRONT" and config["back_blocks"]["dispatch"] is False
    assert "pcs_per_bamboo" in [box["field"] for box in config["header"]]
    assert config["back_blocks"]["bamboo_allowance"] is True


def test_unknown_values_fall_back_and_header_is_always_twelve_boxes():
    config, notes = layouts.normalize_layout({
        "header": [{"field": "date"}, {"field": "nonsense"}, {"field": "blank", "label": "  Remarks   by   QC  " + "x" * 40}],
        "reading_ranges": "maybe", "combination": "recipe", "dispatch": "back", "language": "fr",
        "rows": {"winder": 99, "oven": 0, "process": "4"}, "extra": 1,
    })
    assert len(config["header"]) == 12
    assert config["header"][1] == {"field": "blank"}
    assert config["header"][2]["field"] == "blank" and len(config["header"][2]["label"]) <= layouts.LABEL_MAX
    assert config["header"][2]["label"].startswith("Remarks by QC")
    assert config["reading_ranges"] == "BLANK"  # from the client preset
    assert config["combination"] == "RECIPE"
    assert config["language"] == "EN_HI"
    assert config["rows"]["winder"] <= 8 and config["rows"]["oven"] == 2 and config["rows"]["process"] == 4
    assert "extra" not in config
    assert any("unknown field" in note for note in notes)


def test_dispatch_block_follows_the_dispatch_choice():
    config, _ = layouts.normalize_layout({"dispatch": "FRONT", "back_blocks": {"dispatch": True}})
    assert config["back_blocks"]["dispatch"] is False
    config, _ = layouts.normalize_layout({"dispatch": "OFF"})
    assert config["back_blocks"]["dispatch"] is False
    config, _ = layouts.normalize_layout({"dispatch": "BACK", "back_blocks": {"dispatch": False}})
    assert config["back_blocks"]["dispatch"] is True


def test_rows_are_trimmed_so_the_front_fits_one_sheet():
    config, notes = layouts.normalize_layout({
        "reading_ranges": "PRINT", "dispatch": "FRONT",
        "rows": {"winder": 8, "oven": 6, "process": 8}, "run_rows": {"winder": 4, "process": 4},
    })
    assert layouts.front_height_mm(config) <= layouts.FRONT_BUDGET_MM
    assert any("fits one A4 sheet" in note for note in notes)
    for stage, (low, _high) in layouts.ROW_LIMITS.items():
        assert config["rows"][stage] >= low


def test_box_text_options_store_only_changes_and_count_in_the_height():
    base = layouts.preset_config(layouts.PRESET_CLIENT)
    header = copy.deepcopy(base["header"])
    header[0].update({"size": "xl", "align": "center", "bold": False, "write": "large", "label": "Card date"})
    header[1].update({"size": "M", "align": "LEFT", "bold": True, "write": "NONE"})
    header[5].update({"write": "NONE"})
    config, _ = layouts.normalize_layout({**base, "header": header})
    assert config["header"][0] == {"field": "date", "label": "Card date", "size": "XL", "align": "CENTER", "bold": False, "write": "LARGE"}
    assert config["header"][1] == {"field": "customer"}
    # The lot box keeps writing room by default; turning it off is stored.
    assert config["header"][5] == {"field": "lot_no", "write": "NONE"}
    assert layouts.normalize_layout(base)[0]["header"][5] == {"field": "lot_no"}
    assert layouts.front_height_mm(config) > layouts.front_height_mm(base)
    bad, _ = layouts.normalize_layout({**base, "header": [{"field": "date", "size": "huge", "align": "up", "write": "x"}]})
    assert bad["header"][0] == {"field": "date"}


def test_large_text_everywhere_still_fits_one_sheet():
    base = layouts.preset_config(layouts.PRESET_PREVIOUS)
    header = [{**box, "size": "XL", "write": "LARGE"} for box in base["header"]]
    config, notes = layouts.normalize_layout({**base, "header": header})
    assert layouts.front_height_mm(config) <= layouts.FRONT_BUDGET_MM
    assert any("fits one A4 sheet" in note for note in notes)


# ── Print facts ───────────────────────────────────────────────────────────────────────────────────────────────

VENDORS = [{"id": "v1", "name": "AMMA"}, {"id": "v2", "name": "Sagar Polyfilms"}]
COLOURS = [
    {"id": "c1", "vendor_id": "v1", "color_name": "VIOLET DOT"},
    {"id": "c2", "vendor_id": "v2", "color_name": "BLACK ZIG ZAG"},
    {"id": "c3", "vendor_id": "v2", "color_name": "RED / WHITE STRIPE"},
]


def test_vendor_is_the_parchment_maker_of_the_colour():
    assert resolve_vendor("VIOLET DOT", VENDORS, COLOURS)["name"] == "AMMA"
    assert resolve_vendor("violet  dot", VENDORS, COLOURS)["name"] == "AMMA"
    hit = resolve_vendor("BLACK ZIG ZAG / Sagar Polyfilms", VENDORS, COLOURS)
    assert hit["name"] == "Sagar Polyfilms" and hit["colour"] == "BLACK ZIG ZAG"
    assert resolve_vendor("AMMA · VIOLET DOT", VENDORS, COLOURS)["name"] == "AMMA"
    assert resolve_vendor("RED / WHITE STRIPE", VENDORS, COLOURS)["name"] == "Sagar Polyfilms"
    assert resolve_vendor("GOLD", VENDORS, COLOURS)["name"] == ""
    assert resolve_vendor("", VENDORS, COLOURS)["name"] == ""
    assert resolve_vendor("VIOLET DOT", None, None)["name"] == ""


def test_mandrel_prints_code_and_od():
    assert short_mandrel_code("OD112P5-L2200") == "OD112"
    assert mandrel_facts({"mandrel_code": "OD112P5-L2200", "outer_diameter_mm": 112.5}, {})["text"] == "OD112 · 112.5"
    assert mandrel_facts({"mandrel_code": "OD125P55-L1600"}, {})["od_mm"] == 125.55
    assert mandrel_facts({"mandrel_code": "125.55", "outer_diameter_mm": 125.55}, {})["text"] == "125.55 mm"
    assert mandrel_facts(None, {})["text"] == ""


BOM = {
    "paper_layers": [],
    "raw_materials": {
        "papers": [
            {"paper_id": "p220", "gsm": 220, "bulk": 1.5, "ply_count": 1, "finished_tube_weight_g": 12.2913},
            {"paper_id": "p300", "gsm": 300, "bulk": 1.5, "ply_count": 2, "finished_tube_weight_g": 33.52},
            {"paper_id": "p350", "gsm": 350, "bulk": 1.55, "ply_count": 3, "finished_tube_weight_g": 58.66},
            {"paper_id": "p350", "gsm": 350, "bulk": 1.5, "ply_count": 7, "finished_tube_weight_g": 136.87},
        ],
        "adhesives": {"components": [{"name": "Adhesive", "ratio_percent": 100}]},
    },
    "weight_summary": {"globals": {"moisture_loss_percent": 9.0}},
    "weight_bridge": {"pre_oven_divisor": 0.91},
}


def _doc(**overrides):
    doc = {
        "header": {
            "date": "2026-11-28", "customer_name": "Sumeet Industries Ltd", "denier": "", "color": "VIOLET DOT",
            "release_qty_pcs": 5000, "pcs_per_bamboo": 10, "product_size_label": "112 x 124 x 150",
            "required_cs": 450, "selected_bamboo_length_mm": 1540, "usable_length_mm": 1500, "spec_reference": "",
        },
        "client_spec": {
            "id": {"avg": 112.0}, "od": {"avg": 124.0}, "length": {"avg": 150.0}, "tube_weight": {"avg": 250.0},
            "cs": {"avg": 450.0}, "moisture": {"min": 6.0, "max": 8.0}, "thickness": {"avg": 6.0},
        },
        "manufacturing_spec": {"winder_pre_dry_cs": 180.0},
        "setup_tooling": {"notch_type": "Bottom-RHS-7-step", "notch_distance": "10.5", "notch_depth": "4", "tooling_usage": []},
        "recipe_summary": {
            "rows": [
                {"paper_id": "p220", "code": "KRAFT-220", "variety": "Kraft", "plyCount": 1},
                {"paper_id": "p300", "code": "KRAFT-300", "variety": "Kraft", "plyCount": 2},
                {"paper_id": "p350", "code": "KRAFT-350-A", "variety": "Kraft", "plyCount": 3},
                {"paper_id": "p350", "code": "KRAFT-350-B", "variety": "Kraft", "plyCount": 7},
            ],
            "adhesive_components": [
                {"name": "TL4LV", "ratio_percent": 8.33}, {"name": "Synthetic", "ratio_percent": 41.67},
                {"name": "China clay", "ratio_percent": 50.0},
            ],
            "paper_total_g": 241.34, "adhesive_total_g": 27.5, "parchment_weight_g": 3.75,
        },
        "qc_profile": {},
    }
    doc.update(overrides)
    return doc


def _card(**overrides):
    card = {
        "id": "card-1", "plant_id": "plant-a", "job_card_no": "26/11/89", "released_qty": 5000, "planned_qty": 5000,
        "parchment_color": None,
        "spec_snapshot": {"version": 1, "status": "approved", "qc_profile": {"stages": {"OVEN": {"parameters": [
            {"code": "pre_moisture", "mode": "BAND", "min": 14.0, "max": 18.0},
        ]}}}},
        "material_plan_snapshot": {"bom_snapshot": copy.deepcopy(BOM)},
    }
    card.update(overrides)
    return card


def test_back_paper_weights_are_the_fronts_frozen_bom_not_zero():
    facts = build_print_facts(card=_card(), doc=_doc(), vendors=VENDORS, colours=COLOURS,
                              mandrel={"mandrel_code": "OD112P5-L2200", "outer_diameter_mm": 112.5})
    paper = facts["back"]["paper"]
    assert [row["code"] for row in paper["rows"]] == ["KRAFT-220", "KRAFT-300", "KRAFT-350-A", "KRAFT-350-B"]
    assert [row["weight_g"] for row in paper["rows"]] == [12.29, 33.52, 58.66, 136.87]
    assert paper["total_weight_g"] == 241.34 == facts["front_totals"]["paper_g"]
    assert paper["total_gsm"] == 220 + 600 + 1050 + 2450
    assert paper["total_plies"] == 13
    assert all(row["weight_g"] for row in paper["rows"])
    assert facts["header"]["vendor"] == "AMMA"
    assert facts["header"]["mandrel"] == "OD112 · 112.5"
    assert facts["header"]["bamboo_count"] == 500
    assert facts["back"]["adhesive"]["total_weight_g"] == 27.5
    assert facts["back"]["adhesive"]["rows"][2]["weight_g"] == 13.75


def test_paper_from_a_switched_off_master_still_has_its_weight():
    # The old back took GSM from the live paper list; a master not in that list printed 0.00 g.
    out = paper_rows(_doc(), BOM, papers_master=[])
    assert all(row["weight_g"] and row["gsm"] for row in out["rows"])


def test_missing_bom_weights_are_blank_with_a_note_never_zero():
    card = _card(material_plan_snapshot={})
    doc = _doc()
    doc["recipe_summary"] = {**doc["recipe_summary"], "paper_total_g": None}
    facts = build_print_facts(card=card, doc=doc)
    paper = facts["back"]["paper"]
    assert paper["rows"] and all(row["weight_g"] is None for row in paper["rows"])
    assert paper["total_weight_g"] is None
    assert any("Paper weights" in note for note in facts["notes"])


def test_moisture_bands_and_the_wet_weight():
    facts = build_print_facts(card=_card(), doc=_doc(), mandrel={"mandrel_code": "OD112P5-L2200", "outer_diameter_mm": 112.5})
    wet_dry = facts["back"]["wet_dry"]
    assert wet_dry["dry"]["moisture"] == {"min": 6.0, "max": 8.0, "mid": 7.0, "source": "spec final"}
    assert wet_dry["wet"]["moisture"]["min"] == 14.0 and wet_dry["wet"]["moisture"]["max"] == 18.0
    assert wet_dry["moisture_loss_pct"] == 9.0
    assert wet_dry["wet_weight_g"] == round(250 / 0.91, 2) == 274.73
    assert wet_dry["wet"]["id_mm"] == 112.5
    assert wet_dry["wet"]["od_mm"] and wet_dry["wet"]["od_mm"] > 112.5
    assert facts["back"]["weight_table"]["dry"]["cs_kgf"] == 450
    assert facts["back"]["footer"]["status"] == "LIVE / APPROVED"
    assert facts["back"]["footer"]["version"] == "V1"


def test_bands_not_set_are_none():
    card = _card(spec_snapshot={"qc_profile": {"stages": {"OVEN": {"parameters": [{"code": "pre_moisture", "mode": "RECORD_ONLY"}]}}}})
    doc = _doc(client_spec={**_doc()["client_spec"], "moisture": {"min": None, "max": None}})
    facts = build_print_facts(card=card, doc=doc)
    assert facts["back"]["wet_dry"]["wet"]["moisture"] is None
    assert facts["back"]["wet_dry"]["dry"]["moisture"] is None
    assert band_of({}, "OVEN", "pre_moisture") is None
    assert band_of({"OVEN": [{"parameter": "pre_moisture", "min": 12, "max": None}]}, "OVEN", "pre_moisture") == {"min": 12.0, "max": None}
