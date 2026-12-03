"""What the printed job card shows, worked out once on the server (30 Nov 2026, plan sections 7 and 8).

Problem 1 of the 29 Nov plan: the card's back (the embedded spec sheet) printed 0.00 g for every paper ply, the
total paper and the wet/dry bamboo weight, while the front of the same card said "Paper 241.34 g, Glue 27.5 g".
The front reads the BOM frozen on the card at release (``material_plan_snapshot.bom_snapshot``, worked out by
spec-service from the recipe's own GSM / bulk snapshot). The old back recomputed everything in the browser from
the live spec form, taking each ply's GSM from the *current* paper master list (active papers of the current
plant only) and ignoring the GSM saved on the recipe row; a paper missing from that list (switched off, replaced,
or a copy under another plant) went in as GSM 0, which makes every ply 0 g, the paper total 0 g and, with no
paper, the whole tube and bamboo 0 g. The new back prints these facts instead: the same frozen BOM as the front.

Anything that is not known prints as ``None`` with a short note, never as 0.

Everything here is pure: the router passes in the card, its document snapshot (``planning._build_document_snapshot``)
and whatever masterdata / spec-service answered (or ``None`` when they did not).
"""
from __future__ import annotations

import math
import re
from typing import Any, Iterable, Optional


def _num(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _pos(value: Any) -> Optional[float]:
    number = _num(value)
    return number if number is not None and number > 0 else None


def _round(value: Optional[float], digits: int = 2) -> Optional[float]:
    return round(value, digits) if value is not None else None


def _text(value: Any) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return "" if text in {"-", "—"} else text


def _squash_upper(value: Any) -> str:
    return _text(value).upper()


# ── Header ────────────────────────────────────────────────────────────────────────────────────────────────────

def short_mandrel_code(code: Any) -> str:
    """"OD112P5-L2200" → "OD112": the pitch / length suffix is a system code (same rule as the spec print)."""
    text = _text(code)
    short = re.sub(r"(?:[-\s]?P\d+(?:\.\d+)?)?(?:[-\s]?L\d+(?:\.\d+)?)?$", "", text, flags=re.IGNORECASE).strip()
    return short or text


def mandrel_od_from_code(code: Any) -> Optional[float]:
    """"OD125P55-L1600" → 125.55 (P is the decimal point), as the job card front reads it."""
    match = re.search(r"OD\s*(\d+)(?:P(\d+))?", _text(code), flags=re.IGNORECASE)
    if not match:
        return None
    return _num(f"{match.group(1)}.{match.group(2) or 0}")


def _fmt(value: Optional[float]) -> str:
    if value is None:
        return ""
    return f"{value:.3f}".rstrip("0").rstrip(".")


def mandrel_facts(mandrel: Optional[dict], header: dict) -> dict[str, Any]:
    code = _text((mandrel or {}).get("mandrel_code") or (mandrel or {}).get("code") or header.get("mandrel_label"))
    od = _pos((mandrel or {}).get("outer_diameter_mm")) or mandrel_od_from_code(code)
    short = short_mandrel_code(code)
    od_text = _fmt(od)
    if short and od_text and _num(short) is not None and abs((_num(short) or 0) - (od or 0)) < 1e-6:
        text = f"{od_text} mm"
    elif short and od_text:
        text = f"{short} · {od_text}"
    else:
        text = short or (f"{od_text} mm" if od_text else "")
    return {"code": code, "short_code": short, "od_mm": od, "text": text, "od_text": f"{od_text} mm" if od_text else ""}


def resolve_vendor(colour: Any, vendors: Optional[Iterable[dict]], colours: Optional[Iterable[dict]], family: Any = None) -> dict[str, Any]:
    """Who makes the card's parchment (owner decision 1): the vendor of the colour, e.g. AMMA for VIOLET DOT.

    In order: a colour label that ends " / <vendor>"; a "<vendor> · <pattern>" colour; the colour master (the
    vendor whose colour has this name; several vendors with the same colour name are all named).
    """
    vendor_rows = [row for row in (vendors or []) if isinstance(row, dict) and _text(row.get("name"))]
    by_upper = {_squash_upper(row.get("name")): _text(row.get("name")) for row in vendor_rows}
    by_id = {str(row.get("id")): _text(row.get("name")) for row in vendor_rows}
    text = _text(colour)
    if not text:
        return {"name": "", "source": None, "colour": ""}
    if " / " in text:
        head, _, tail = text.rpartition(" / ")
        if _squash_upper(tail) in by_upper and head.strip():
            return {"name": by_upper[_squash_upper(tail)], "source": "colour label", "colour": head.strip()}
    if "·" in text:
        parts = [part.strip() for part in text.split("·") if part.strip()]
        if len(parts) > 1 and _squash_upper(parts[0]) in by_upper:
            return {"name": by_upper[_squash_upper(parts[0])], "source": "colour label", "colour": parts[-1]}
    fam = _squash_upper(family)
    if fam and fam in by_upper and fam != _squash_upper(text):
        return {"name": by_upper[fam], "source": "colour label", "colour": text}
    wanted = _squash_upper(text)
    names: list[str] = []
    for row in colours or []:
        if not isinstance(row, dict) or _squash_upper(row.get("color_name")) != wanted:
            continue
        name = _text(row.get("vendor_name")) or by_id.get(str(row.get("vendor_id")), "")
        if name and name not in names:
            names.append(name)
    if names:
        return {"name": ", ".join(names), "source": "colour master", "colour": text}
    return {"name": "", "source": None, "colour": text}


# ── Back: paper, moisture, adhesive ───────────────────────────────────────────────────────────────────────────

def _recipe_key_rows(recipe_rows: list[dict]) -> list[dict]:
    rows = []
    for row in recipe_rows or []:
        if not isinstance(row, dict) or not _text(row.get("paper_id")):
            continue
        rows.append(row)
    return rows


def paper_rows(doc: dict, bom: dict, papers_master: Optional[Iterable[dict]]) -> dict[str, Any]:
    """The paper combination with the front's weights (the card's frozen BOM)."""
    recipe = (doc.get("recipe_summary") or {})
    recipe_rows = _recipe_key_rows(recipe.get("rows") or [])
    masters = {str(row.get("id")): row for row in (papers_master or []) if isinstance(row, dict)}
    bom_rows = [row for row in ((bom.get("raw_materials") or {}).get("papers") or []) if isinstance(row, dict)]
    layers = [row for row in (bom.get("paper_layers") or []) if isinstance(row, dict)]
    notes: list[str] = []
    used: set[int] = set()

    def match_recipe(paper_id: str, plies: Optional[int]) -> dict:
        for strict in (True, False):
            for index, row in enumerate(recipe_rows):
                if index in used or str(row.get("paper_id")) != paper_id:
                    continue
                if strict and plies is not None and int(_num(row.get("plyCount") or row.get("ply_count")) or 0) != plies:
                    continue
                used.add(index)
                return row
        return {}

    source_rows = bom_rows or layers
    out: list[dict[str, Any]] = []
    for row in source_rows:
        paper_id = str(row.get("paper_id") or "")
        plies = int(_num(row.get("ply_count")) or 0) or None
        sheet = match_recipe(paper_id, plies)
        master = masters.get(paper_id) or {}
        gsm = _pos(row.get("gsm")) or _pos(row.get("gsm_snapshot")) or _pos(sheet.get("gsm")) or _pos(master.get("gsm"))
        bulk = _pos(row.get("bulk")) or _pos(row.get("bulk_snapshot")) or _pos(sheet.get("bulkFactor")) or _pos(master.get("bulk_factor"))
        weight = _num(row.get("finished_tube_weight_g")) if bom_rows else None
        out.append(
            {
                "paper_id": paper_id,
                "code": _text(sheet.get("code")) or _text(master.get("code")),
                "variety": _text(sheet.get("variety")) or _text(master.get("variety")),
                "gsm": _round(gsm, 1),
                "ply_bond": _pos(sheet.get("plyBond")) or _pos(master.get("ply_bond")),
                "bulk": _round(bulk, 3),
                "plies": plies,
                "weight_g": _round(weight) if weight is not None and weight > 0 else None,
            }
        )
    if not out and recipe_rows:
        # A card released before the BOM was frozen: the recipe rows only, weights left to write in.
        for row in recipe_rows:
            master = masters.get(str(row.get("paper_id"))) or {}
            out.append(
                {
                    "paper_id": str(row.get("paper_id")),
                    "code": _text(row.get("code")) or _text(master.get("code")),
                    "variety": _text(row.get("variety")) or _text(master.get("variety")),
                    "gsm": _round(_pos(row.get("gsm")) or _pos(master.get("gsm")), 1),
                    "ply_bond": _pos(row.get("plyBond")) or _pos(master.get("ply_bond")),
                    "bulk": _round(_pos(row.get("bulkFactor")) or _pos(master.get("bulk_factor")), 3),
                    "plies": int(_num(row.get("plyCount")) or 0) or None,
                    "weight_g": None,
                }
            )
    weights_known = bool(out) and all(row["weight_g"] is not None for row in out)
    total_weight = _pos(recipe.get("paper_total_g")) or (sum(row["weight_g"] for row in out) if weights_known else None)
    if not out:
        notes.append("No paper recipe on this card's release record: write the combination in.")
    elif not weights_known:
        notes.append("Paper weights are not on this card's release record: write them in.")
    total_gsm = sum((row["gsm"] or 0) * (row["plies"] or 0) for row in out) if out else None
    return {
        "rows": out,
        "paper_count": len(out),  # rows of the combination, as the spec print counts "4 papers"
        "total_plies": sum(row["plies"] or 0 for row in out) if out else None,
        "total_gsm": _round(total_gsm, 0) if total_gsm else None,
        "total_weight_g": _round(total_weight),
        "notes": notes,
    }


def wall_mm(rows: list[dict]) -> Optional[float]:
    """Wound wall = Σ GSM × bulk / 1000 per ply (spec_math.thickness_mm)."""
    if not rows or any(not row.get("gsm") or not row.get("bulk") or not row.get("plies") for row in rows):
        return None
    return sum(float(row["gsm"]) * float(row["bulk"]) / 1000.0 * int(row["plies"]) for row in rows)


def _profile_parameters(profile: Any, stage: str) -> list[dict]:
    if not isinstance(profile, dict):
        return []
    stages = profile.get("stages") if isinstance(profile.get("stages"), dict) else profile
    block = stages.get(stage) if isinstance(stages, dict) else None
    if isinstance(block, dict):
        block = block.get("parameters") or block.get("rules") or []
    return [row for row in (block or []) if isinstance(row, dict)]


def band_of(profile: Any, stage: str, code: str) -> Optional[dict[str, Optional[float]]]:
    """A resolved min–max band from the card's frozen QC profile, or None when only recorded / not set."""
    for row in _profile_parameters(profile, stage):
        if str(row.get("code") or row.get("parameter") or "").lower() != code:
            continue
        if row.get("applicable") is False or str(row.get("mode") or "").upper() == "RECORD_ONLY":
            return None
        low = _num(row.get("min")) if row.get("min") is not None else _num(row.get("min_value"))
        high = _num(row.get("max")) if row.get("max") is not None else _num(row.get("max_value"))
        if low is None and high is None:
            return None
        return {"min": low, "max": high}
    return None


def moisture_band(low: Any, high: Any, source: str) -> Optional[dict[str, Any]]:
    lo, hi = _num(low), _num(high)
    if lo is None and hi is None:
        return None
    mid = (lo + hi) / 2 if lo is not None and hi is not None else (lo if lo is not None else hi)
    return {"min": lo, "max": hi, "mid": _round(mid, 1), "source": source}


def moisture_loss_percent(spec_snapshot: dict, bom: dict) -> Optional[float]:
    """The spec's moisture loss, as the BOM used it (globals), else the oven divisor, else the shrink %."""
    globals_ = ((bom.get("weight_summary") or {}).get("globals") or {})
    loss = _num(globals_.get("moisture_loss_percent"))
    if loss is None:
        divisor = _num((bom.get("weight_bridge") or {}).get("pre_oven_divisor"))
        loss = round((1 - divisor) * 100, 4) if divisor and 0 < divisor <= 1 else None
    if loss is None:
        loss = _num(spec_snapshot.get("moisture_loss_percent")) or _num(spec_snapshot.get("shrink_percent"))
    return loss if loss is not None and 0 <= loss < 100 else None


def adhesive_rows(doc: dict, bom: dict) -> dict[str, Any]:
    recipe = doc.get("recipe_summary") or {}
    components = [row for row in (recipe.get("adhesive_components") or []) if isinstance(row, dict)]
    if not components:
        components = [row for row in (((bom.get("raw_materials") or {}).get("adhesives") or {}).get("components") or []) if isinstance(row, dict)]
    total = _pos(recipe.get("adhesive_total_g"))
    ratio_sum = sum(_num(row.get("ratio_percent")) or 0 for row in components)
    rows = []
    for row in components:
        ratio = _num(row.get("ratio_percent"))
        weight = total * ratio / ratio_sum if total and ratio is not None and ratio_sum > 0 else None
        rows.append(
            {
                "code": _text(row.get("item_code") or row.get("internal_code") or row.get("code") or row.get("name")) or "Adhesive",
                "name": _text(row.get("name")),
                "ratio_pct": _round(ratio),
                "weight_g": _round(weight),
            }
        )
    return {"rows": rows, "total_ratio_pct": _round(ratio_sum) if rows else None, "total_weight_g": _round(total)}


def _tool_name(usage: list[dict], field: str) -> str:
    for row in usage or []:
        if isinstance(row, dict) and str(row.get("field_key") or "") == field:
            return _text(row.get("tool_name") or row.get("name"))
    return ""


def _date_only(value: Any) -> str:
    text = _text(value)
    return text[:10] if re.match(r"^\d{4}-\d{2}-\d{2}", text) else text


# ── Everything the card prints ────────────────────────────────────────────────────────────────────────────────

def build_print_facts(
    *,
    card: dict,
    doc: dict,
    vendors: Optional[list[dict]] = None,
    colours: Optional[list[dict]] = None,
    papers: Optional[list[dict]] = None,
    mandrel: Optional[dict] = None,
    spec: Optional[dict] = None,
) -> dict[str, Any]:
    header = doc.get("header") or {}
    client = doc.get("client_spec") or {}
    manufacturing = doc.get("manufacturing_spec") or {}
    setup = doc.get("setup_tooling") or {}
    recipe = doc.get("recipe_summary") or {}
    snap = card.get("spec_snapshot") or {}
    bom = ((card.get("material_plan_snapshot") or {}).get("bom_snapshot") or {})
    notes: list[str] = []

    def avg(key: str) -> Optional[float]:
        return _pos((client.get(key) or {}).get("avg"))

    # Header (front)
    raw_colour = card.get("parchment_color") or header.get("color") or snap.get("parchment_color") or ""
    vendor = resolve_vendor(raw_colour, vendors, colours, header.get("parchment_family"))
    if not vendor["name"] and _text(raw_colour):
        notes.append("Vendor: no parchment maker found for this colour in Masters › Parchment.")
    mandrel_info = mandrel_facts(mandrel, header)
    release_qty = _pos(header.get("release_qty_pcs")) or _pos(card.get("released_qty")) or _pos(card.get("planned_qty"))
    pcs_per_bamboo = int(_num(header.get("pcs_per_bamboo")) or 0) or None
    bamboo_count = math.ceil(release_qty / pcs_per_bamboo) if release_qty and pcs_per_bamboo else None
    weight_pc = avg("tube_weight") or _pos(snap.get("target_tube_weight")) or _pos(manufacturing.get("tube_dry_weight_g"))
    cs = _pos(header.get("required_cs")) or avg("cs")
    size_parts = [part.strip() for part in _text(header.get("product_size_label")).replace("mm", "").split("x")]
    spec_no = _text(header.get("spec_reference") or setup.get("spec_reference") or snap.get("spec_reference"))
    if not spec_no and mandrel_info["code"] and len(size_parts) == 3 and all(part and part != "-" for part in size_parts):
        spec_no = f"{mandrel_info['code']}-" + "X".join(str(int(round(float(p)))) if _num(p) is not None else p for p in size_parts)
    head = {
        "date": _date_only(header.get("date")),
        "customer": _text(header.get("customer_name")),
        "denier": _text(header.get("denier")),
        "remark": _text(header.get("release_remark") or snap.get("release_remark")),
        "vendor": vendor["name"],
        "vendor_source": vendor["source"],
        "mandrel": mandrel_info["text"],
        "mandrel_code": mandrel_info["code"],
        "mandrel_od_mm": mandrel_info["od_mm"],
        "mandrel_od": mandrel_info["od_text"],
        "lot_no": _text(card.get("job_card_no") or header.get("job_card_number")),
        "job_card_no": _text(card.get("job_card_no") or header.get("job_card_number")),
        "size": _text(header.get("product_size_label")),
        "weight_g": _round(weight_pc),
        "cs_kgf": _round(cs),
        "colour": vendor["colour"] or _text(raw_colour),
        "qty_pcs": _round(release_qty, 0),
        "bamboo_count": bamboo_count,
        "pcs_per_bamboo": pcs_per_bamboo,
        "order_no": _text(snap.get("sales_order_order_no") or header.get("sales_order_no")),
        "due_date": _date_only(snap.get("sales_order_line_due_date")),
        "spec_no": spec_no,
        "machine_id": _text(header.get("assigned_winder_machine_id") or header.get("line_machine_id")),
    }

    # Back: size strip
    id_mm, od_mm = avg("id"), avg("od")
    length_mm = avg("length") or _pos(header.get("tube_length_mm"))
    thickness = _pos((client.get("thickness") or {}).get("avg")) or (round((od_mm - id_mm) / 2, 3) if id_mm and od_mm else None)
    loss = moisture_loss_percent(snap, bom)
    size_strip = {
        "mandrel": f"{mandrel_info['short_code']} · {_fmt(id_mm)} mm" if mandrel_info["short_code"] and id_mm else (f"{_fmt(id_mm)} mm" if id_mm else mandrel_info["short_code"]),
        "id_mm": _round(id_mm),
        "od_mm": _round(od_mm),
        "length_mm": _round(length_mm),
        "dry_weight_g": _round(weight_pc),
        "cs_kgf": _round(cs),
        "thickness_mm": _round(thickness, 3),
        "moisture_loss_pct": _round(loss),
        "pcs_per_bamboo": pcs_per_bamboo,
    }

    paper = paper_rows(doc, bom, papers)
    notes.extend(paper["notes"])

    # Wet / dry: dry = the spec's final moisture band; wet = the oven pre-moisture band of the card's stage rules.
    profile = snap.get("qc_profile") if isinstance(snap.get("qc_profile"), dict) else doc.get("qc_profile")
    dry_band = moisture_band((client.get("moisture") or {}).get("min"), (client.get("moisture") or {}).get("max"), "spec final")
    wet_rule = band_of(profile, "OVEN", "pre_moisture")
    wet_band = moisture_band(wet_rule["min"], wet_rule["max"], "oven pre-moisture") if wet_rule else None
    if dry_band is None:
        notes.append("Dry moisture: the spec has no final moisture band, so the cell is left to write in.")
    if wet_band is None:
        notes.append("Wet moisture: the oven pre-moisture rule has no band (recorded only), so the cell is left to write in.")
    wall = wall_mm(paper["rows"])
    mandrel_od = mandrel_info["od_mm"]
    wet_weight = round(weight_pc / (1 - loss / 100.0), 2) if weight_pc and loss is not None and loss < 100 else None
    wet_dry = {
        "wet": {"id_mm": _round(mandrel_od), "od_mm": _round(mandrel_od + 2 * wall) if mandrel_od and wall else None, "moisture": wet_band},
        "dry": {"id_mm": _round(id_mm), "od_mm": _round(od_mm), "moisture": dry_band},
        "moisture_loss_pct": _round(loss),
        "dry_weight_g": _round(weight_pc),
        "wet_weight_g": wet_weight,
    }
    weight_table = {
        "wet": {"weight_g": wet_weight, "moisture": wet_band, "cs_kgf": _round(_pos(manufacturing.get("winder_pre_dry_cs")))},
        "dry": {"weight_g": _round(weight_pc), "moisture": dry_band, "cs_kgf": _round(cs)},
    }

    usage = setup.get("tooling_usage") if isinstance(setup.get("tooling_usage"), list) else []
    tooling = {
        "notch_type": _text(setup.get("notch_type")),
        "blade": _tool_name(usage, "notching_blade") or _text(setup.get("blade")),
        "holder": _tool_name(usage, "notching_holder") or _text(setup.get("notching_holder")),
        "direction": _text(setup.get("notch_direction") or setup.get("tube_direction")),
        "notch_tool": _tool_name(usage, "notch_type"),
        "distance_mm": _pos(setup.get("notch_distance")),
        "depth_mm": _pos(setup.get("notch_depth")),
        "v_flat": _tool_name(usage, "v_flat") or _text(setup.get("v_flat")),
        "punch": _tool_name(usage, "punch") or _text(setup.get("punch")),
    }
    packing = {
        "box": " · ".join(part for part in (_text(setup.get("box_code") or setup.get("box")), _text(setup.get("box_size"))) if part),
        "qty_per_box": int(_num(setup.get("qty_per_box")) or 0) or None,
        "plastic": " · ".join(part for part in (_text(setup.get("plastic_sku")), _text(setup.get("plastic_size"))) if part),
        "plastic_per_box": int(_num(setup.get("plastic_per_box")) or 0) or None,
        "plastic_weight_per_box_kg": _pos(setup.get("plastic_weight_per_box_kg")),
        "fadda": _text(setup.get("fadda_sku")),
        "fadda_per_box": int(_num(setup.get("fadda_per_box")) or 0) or None,
        "bopp": None if _text(setup.get("bopp_required")) == "" else _text(setup.get("bopp_required")).lower() in {"true", "yes", "1", "y"},
    }
    selected_bamboo = _pos(header.get("selected_bamboo_length_mm"))
    finished = (pcs_per_bamboo * length_mm) if pcs_per_bamboo and length_mm else None
    bamboo_allowance = {
        "usable_length_mm": _round(_pos(header.get("usable_length_mm"))),
        "finished_length_mm": _round(finished, 0),
        "trim_length_mm": _round(selected_bamboo - finished, 0) if selected_bamboo and finished else None,
        "finished_wet_g": _round(_pos(manufacturing.get("bamboo_wet_weight_g"))),
        "finished_dry_g": _round(_pos(manufacturing.get("bamboo_dry_weight_g"))),
        "trim_wet_g": _round(_pos(manufacturing.get("bamboo_trim_wet_weight_g"))),
        "trim_dry_g": _round(_pos(manufacturing.get("bamboo_trim_dry_weight_g"))),
    }
    spec = spec or {}
    status = _text(spec.get("status") or snap.get("status")).lower()
    dynamic = {str(row.get("field_key")): row.get("value") for row in (spec.get("dynamic_fields") or []) if isinstance(row, dict)}
    footer = {
        "spec_no": spec_no,
        "version": f"V{int(_num(spec.get('version') or snap.get('version')) or 1)}",
        "date": _date_only(dynamic.get("prepared_date") or spec.get("created_at")),
        "last_updated": _date_only(spec.get("updated_at")),
        "status": "LIVE / APPROVED" if status == "approved" else status.upper(),
        "job_card_no": head["job_card_no"],
    }
    return {
        "job_card_id": str(card.get("id") or ""),
        "plant_id": str(card.get("plant_id") or ""),
        "header": head,
        "back": {
            "size_strip": size_strip,
            "paper": paper,
            "wet_dry": wet_dry,
            "adhesive": adhesive_rows(doc, bom),
            "parchment": {
                "colour": head["colour"],
                "bamboo_length_mm": _round(selected_bamboo, 0),
                "tube_length_mm": _round(length_mm),
                "dry_basis_g": _round(_pos(recipe.get("parchment_weight_g"))),
            },
            "tooling": tooling,
            "packing": packing,
            "drawing": {
                "notch_type": tooling["notch_type"],
                "direction": tooling["direction"],
                "distance_mm": tooling["distance_mm"],
                "depth_mm": tooling["depth_mm"],
                "tube_length_mm": _round(length_mm),
                "od_mm": _round(od_mm),
            },
            "weight_table": weight_table,
            "bamboo_allowance": bamboo_allowance,
            "footer": footer,
        },
        "front_totals": {
            "paper_g": _round(_pos(recipe.get("paper_total_g"))),
            "adhesive_g": _round(_pos(recipe.get("adhesive_total_g"))),
        },
        "notes": notes,
    }
