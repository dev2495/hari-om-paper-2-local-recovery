"""Job card layout as a setting (30 Nov 2026, plan section 9, owner decision 5).

A plant's printed job card is built from fixed, tested blocks with options, never a free drawing: the header's
12 boxes (2 rows of 6, each box picks a field), target ranges in the reading cells (print or blank), what the
Combination box holds, how many reading rows each stage gets, where dispatch goes, the stage close row, which
blocks the back carries, and the label language. Every save is a new version (v1, v2...) with who and when;
the card prints with the version live at print time.

This module is pure (no database): the two presets, the field catalogue, and ``normalize_layout`` which turns
whatever the page sends into a valid layout that still fits one A4 sheet front and back (row counts are capped,
and trimmed further when the front would overflow).
"""
from __future__ import annotations

import copy
from typing import Any

SCHEMA = 1

# Header fields a box can show. Labels live in the web UI (English + Hindi); the keys are the contract.
HEADER_FIELDS: tuple[str, ...] = (
    "date",
    "customer",
    "denier",
    "vendor",
    "mandrel",
    "mandrel_od",
    "lot_no",
    "size",
    "weight",
    "cs",
    "colour",
    "qty",
    "bamboo_count",
    "pcs_per_bamboo",
    "order_no",
    "due_date",
    "spec_no",
    "machine",
    "blank",
)
HEADER_BOXES = 12
LABEL_MAX = 30

# Per-box text options (client 8 Dec 2026): value size, alignment, bold, and room to write by hand under the value.
# Only a choice that differs from the default is stored, so older saved layouts read the same as before.
BOX_SIZES = ("S", "M", "L", "XL")
BOX_ALIGN = ("LEFT", "CENTER", "RIGHT")
BOX_WRITE = ("NONE", "SMALL", "LARGE")
_BOX_WRITE_MM = {"NONE": 0.0, "SMALL": 8.8, "LARGE": 14.8}
_BOX_SIZE_EXTRA_MM = {"S": 0.0, "M": 0.0, "L": 1.0, "XL": 2.5}
# A header row already leaves room for a second value line (long customer names wrap), so writing space only adds
# what goes beyond that line.
_HEADER_SPARE_MM = 4.0


def default_write(field: str) -> str:
    """The lot box keeps room to write by hand unless the layout says otherwise (client 8 Dec 2026)."""
    return "SMALL" if field == "lot_no" else "NONE"

READING_RANGES = ("BLANK", "PRINT")
COMBINATION = ("EMPTY", "RECIPE", "RECIPE_ADHESIVE")
DISPATCH = ("FRONT", "BACK", "OFF")
LANGUAGE = ("EN_HI", "EN")
BACK_BLOCKS: tuple[str, ...] = (
    "size_strip",
    "paper",
    "wet_dry",
    "adhesive",
    "parchment",
    "notch_packing",
    "drawing",
    "dispatch",
    "bamboo_allowance",
)

# Reading rows per stage (what the settings page offers) and run (output) rows, which come with the preset.
ROW_LIMITS = {"winder": (2, 8), "oven": (2, 6), "process": (2, 8)}
RUN_ROW_LIMITS = {"winder": (2, 4), "process": (2, 4)}

# Front height model in mm (matches the print CSS in JobCardDocument): fixed parts plus each row's height.
# The page is 287 mm; the print scales a slightly long front down to fit, so the budget allows a 10% squeeze.
FRONT_PAGE_MM = 287.0
FRONT_BUDGET_MM = FRONT_PAGE_MM / 0.9
_FIXED_MM = 134.5
_RANGE_ROWS_MM = 12.4  # the two "allowed" rows (winder + process) when ranges print
_DISPATCH_FRONT_MM = 35.8
_ROW_MM = {"winder": 7.0, "oven": 7.2, "process": 8.2}
_RUN_ROW_MM = 7.6

PRESET_CLIENT = "CLIENT_NOV_2026"
PRESET_PREVIOUS = "PREVIOUS_OCT_2026"

_CLIENT_LAYOUT: dict[str, Any] = {
    "schema": SCHEMA,
    "header": [
        {"field": "date"},
        {"field": "customer"},
        {"field": "denier"},
        {"field": "vendor"},
        {"field": "mandrel"},
        {"field": "lot_no"},
        {"field": "size"},
        {"field": "weight"},
        {"field": "cs"},
        {"field": "colour"},
        {"field": "qty"},
        {"field": "bamboo_count"},
    ],
    "reading_ranges": "BLANK",
    "combination": "EMPTY",
    "rows": {"winder": 5, "oven": 3, "process": 5},
    "run_rows": {"winder": 3, "process": 2},
    "dispatch": "BACK",
    "stage_close": True,
    "back_blocks": {
        "size_strip": True,
        "paper": True,
        "wet_dry": True,
        "adhesive": True,
        "parchment": True,
        "notch_packing": True,
        "drawing": True,
        "dispatch": True,
        "bamboo_allowance": False,
    },
    "language": "EN_HI",
}

# The card as printed by 946c740 (live 29 Nov 2026): the 21 Nov header, printed ranges, recipe + adhesive in the
# Combination box, dispatch on the front and the bamboo allowance on the back.
_PREVIOUS_LAYOUT: dict[str, Any] = {
    "schema": SCHEMA,
    "header": [
        {"field": "date"},
        {"field": "customer"},
        {"field": "mandrel_od"},
        {"field": "lot_no", "label": "Job Card / Lot No."},
        {"field": "size"},
        {"field": "colour"},
        {"field": "qty", "label": "Order Qty."},
        {"field": "denier"},
        {"field": "weight", "label": "Weight / Pc"},
        {"field": "cs", "label": "Required C.S"},
        {"field": "pcs_per_bamboo"},
        {"field": "bamboo_count"},
    ],
    "reading_ranges": "PRINT",
    "combination": "RECIPE_ADHESIVE",
    "rows": {"winder": 4, "oven": 4, "process": 4},
    "run_rows": {"winder": 2, "process": 3},
    "dispatch": "FRONT",
    "stage_close": True,
    "back_blocks": {
        "size_strip": True,
        "paper": True,
        "wet_dry": True,
        "adhesive": True,
        "parchment": True,
        "notch_packing": True,
        "drawing": True,
        "dispatch": False,
        "bamboo_allowance": True,
    },
    "language": "EN_HI",
}

PRESETS: dict[str, dict[str, Any]] = {
    PRESET_CLIENT: {"key": PRESET_CLIENT, "name": "Client design (Nov 2026)", "config": _CLIENT_LAYOUT},
    PRESET_PREVIOUS: {"key": PRESET_PREVIOUS, "name": "Previous standard (Oct 2026)", "config": _PREVIOUS_LAYOUT},
}
DEFAULT_PRESET = PRESET_CLIENT


def preset_config(key: str = DEFAULT_PRESET) -> dict[str, Any]:
    preset = PRESETS.get(key) or PRESETS[DEFAULT_PRESET]
    return copy.deepcopy(preset["config"])


def preset_list() -> list[dict[str, Any]]:
    return [{"key": row["key"], "name": row["name"], "config": copy.deepcopy(row["config"])} for row in PRESETS.values()]


def _clamp(value: Any, low: int, high: int, fallback: int) -> int:
    try:
        number = int(round(float(value)))
    except (TypeError, ValueError):
        number = fallback
    return max(low, min(high, number))


def _choice(value: Any, allowed: tuple[str, ...], fallback: str) -> str:
    text = str(value or "").strip().upper()
    return text if text in allowed else fallback


def _clean_label(value: Any) -> str:
    return " ".join(str(value or "").split())[:LABEL_MAX]


def header_extra_mm(config: dict[str, Any]) -> float:
    """Extra height of the two header rows from bigger text and writing space."""
    header = config.get("header") or []
    extra = 0.0
    for start in (0, 6):
        row_extra = 0.0
        for box in header[start:start + 6]:
            if not isinstance(box, dict):
                continue
            field = str(box.get("field") or "blank")
            write = _BOX_WRITE_MM.get(str(box.get("write") or default_write(field)).upper(), 0.0)
            size = _BOX_SIZE_EXTRA_MM.get(str(box.get("size") or "M").upper(), 0.0)
            row_extra = max(row_extra, max(0.0, write - _HEADER_SPARE_MM) + size)
        extra += row_extra
    return extra


def front_height_mm(config: dict[str, Any]) -> float:
    """Estimated printed height of the front in mm, for the one-sheet check."""
    rows = config.get("rows") or {}
    runs = config.get("run_rows") or {}
    total = _FIXED_MM + header_extra_mm(config)
    if config.get("reading_ranges") == "PRINT":
        total += _RANGE_ROWS_MM
    if config.get("dispatch") == "FRONT":
        total += _DISPATCH_FRONT_MM
    if not config.get("stage_close", True):
        total -= 7.0
    for stage, height in _ROW_MM.items():
        total += height * int(rows.get(stage) or 0)
    total += _RUN_ROW_MM * (int(runs.get("winder") or 0) + int(runs.get("process") or 0))
    return round(total, 1)


def normalize_layout(raw: Any, base: dict[str, Any] | None = None) -> tuple[dict[str, Any], list[str]]:
    """A valid layout from what was sent, plus plain notes on anything changed to make it fit or valid.

    Missing keys take the value of ``base`` (default: the client preset). Unknown keys are dropped.
    """
    fallback = copy.deepcopy(base) if isinstance(base, dict) else preset_config(DEFAULT_PRESET)
    data = raw if isinstance(raw, dict) else {}
    notes: list[str] = []

    header_raw = data.get("header") if isinstance(data.get("header"), list) else fallback["header"]
    header: list[dict[str, Any]] = []
    for index in range(HEADER_BOXES):
        box = header_raw[index] if index < len(header_raw) and isinstance(header_raw[index], dict) else None
        if box is None:
            box = fallback["header"][index] if index < len(fallback["header"]) else {"field": "blank"}
            if index >= len(header_raw):
                notes.append(f"Header box {index + 1} was empty; it shows {box.get('field', 'blank')}.")
        field = str(box.get("field") or "").strip().lower()
        if field not in HEADER_FIELDS:
            notes.append(f"Header box {index + 1}: unknown field {field or '(none)'} became a blank box.")
            field = "blank"
        clean: dict[str, Any] = {"field": field}
        label = _clean_label(box.get("label"))
        if label:
            clean["label"] = label
        size = _choice(box.get("size"), BOX_SIZES, "M")
        if size != "M":
            clean["size"] = size
        align = _choice(box.get("align"), BOX_ALIGN, "LEFT")
        if align != "LEFT":
            clean["align"] = align
        if box.get("bold") is False:
            clean["bold"] = False
        write = _choice(box.get("write"), BOX_WRITE, default_write(field))
        if write != default_write(field):
            clean["write"] = write
        header.append(clean)
    if isinstance(header_raw, list) and len(header_raw) > HEADER_BOXES:
        notes.append(f"Only {HEADER_BOXES} header boxes fit; the rest were dropped.")

    rows_raw = data.get("rows") if isinstance(data.get("rows"), dict) else {}
    rows = {}
    for stage, (low, high) in ROW_LIMITS.items():
        wanted = rows_raw.get(stage, fallback["rows"][stage])
        rows[stage] = _clamp(wanted, low, high, fallback["rows"][stage])
        try:
            if int(round(float(wanted))) != rows[stage]:
                notes.append(f"{stage.title()} rows must be {low}–{high}; set to {rows[stage]}.")
        except (TypeError, ValueError):
            notes.append(f"{stage.title()} rows set to {rows[stage]}.")
    runs_raw = data.get("run_rows") if isinstance(data.get("run_rows"), dict) else {}
    run_rows = {
        stage: _clamp(runs_raw.get(stage, fallback["run_rows"][stage]), low, high, fallback["run_rows"][stage])
        for stage, (low, high) in RUN_ROW_LIMITS.items()
    }

    dispatch = _choice(data.get("dispatch"), DISPATCH, fallback["dispatch"])
    blocks_raw = data.get("back_blocks") if isinstance(data.get("back_blocks"), dict) else {}
    back_blocks = {key: bool(blocks_raw.get(key, fallback["back_blocks"].get(key, False))) for key in BACK_BLOCKS}
    # Dispatch is one choice: the back's Dispatch block is on exactly when dispatch prints on the back.
    back_blocks["dispatch"] = dispatch == "BACK"

    config: dict[str, Any] = {
        "schema": SCHEMA,
        "header": header,
        "reading_ranges": _choice(data.get("reading_ranges"), READING_RANGES, fallback["reading_ranges"]),
        "combination": _choice(data.get("combination"), COMBINATION, fallback["combination"]),
        "rows": rows,
        "run_rows": run_rows,
        "dispatch": dispatch,
        "stage_close": bool(data.get("stage_close", fallback.get("stage_close", True))),
        "back_blocks": back_blocks,
        "language": _choice(data.get("language"), LANGUAGE, fallback["language"]),
    }

    # One A4 sheet: trim the stage with the most reading rows until the front fits.
    trimmed = False
    while front_height_mm(config) > FRONT_BUDGET_MM:
        stage = max(ROW_LIMITS, key=lambda key: (config["rows"][key] - ROW_LIMITS[key][0], key))
        if config["rows"][stage] <= ROW_LIMITS[stage][0]:
            break
        config["rows"][stage] -= 1
        trimmed = True
    if trimmed:
        notes.append(
            "Rows trimmed so the card fits one A4 sheet: "
            f"Winder {config['rows']['winder']}, Oven {config['rows']['oven']}, Process {config['rows']['process']}."
        )
    return config, notes


def layout_summary(config: dict[str, Any]) -> str:
    """One line in words for the versions list."""
    words = {
        "BLANK": "blank reading cells",
        "PRINT": "ranges printed",
        "EMPTY": "empty combination",
        "RECIPE": "recipe in combination",
        "RECIPE_ADHESIVE": "recipe + adhesive in combination",
    }
    rows = config.get("rows") or {}
    return " · ".join(
        [
            words.get(config.get("reading_ranges"), ""),
            words.get(config.get("combination"), ""),
            f"rows W{rows.get('winder')}/O{rows.get('oven')}/P{rows.get('process')}",
            f"dispatch {str(config.get('dispatch', '')).lower()}",
            "English" if config.get("language") == "EN" else "English + Hindi",
        ]
    )
