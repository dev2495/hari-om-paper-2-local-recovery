"""COBB on one paper line (client 29 Nov 2026): "No rule for all lines" only means there is no type-wide rule.

Yash set COBB 115 ± 10 on KRAFT-230-18BF (Masters › Papers › QC band). ``resolve_band`` takes the most
specific band: the line's own, then its group's, then the rule for every line. A COBB reading of 130 on that
line is out of band and flags the lot; a line without any band only records it.
"""
from types import SimpleNamespace

from src.quality_eval import evaluate_incoming
from src.quality_standards import build_parameters, resolve_band


def tolerance(scope, key, code="cobb", mode="PLUS_MINUS", **kw):
    return SimpleNamespace(scope=scope, scope_key=key, parameter_key=code, mode=mode, min_value=kw.get("min"),
                           max_value=kw.get("max"), tolerance_value=kw.get("tol"))


def item(code, group="", nominals=None):
    return SimpleNamespace(item_code=code, material_group=group, material_subgroup=None, qc_nominals=nominals or {})


def index(*rows):
    return {(row.scope, row.scope_key, row.parameter_key): row for row in rows}


KRAFT_230 = item("KRAFT-230-18BF", group="Kraft", nominals={"cobb": 115})
OTHER = item("KRAFT-180-16BF", group="Kraft")
COBB = SimpleNamespace(parameter_key="cobb", label="COBB", unit="s", input_type="number", options=[], required=False)


def test_line_band_wins_then_group_then_type():
    only_line = index(tolerance("ITEM", "KRAFT-230-18BF", tol=10))
    band = resolve_band(KRAFT_230, "cobb", only_line)
    assert (band["min"], band["max"], band["source"]) == (105.0, 125.0, "ITEM")
    # Another line of the same variety has no band of its own and there is no type rule: recorded only.
    assert resolve_band(OTHER, "cobb", only_line)["source"] is None

    layered = index(tolerance("ITEM", "KRAFT-230-18BF", tol=10), tolerance("GROUP", "Kraft", mode="RANGE", min=90, max=140),
                    tolerance("TYPE", "", mode="RANGE", min=80, max=160))
    assert resolve_band(KRAFT_230, "cobb", layered)["source"] == "ITEM"
    assert (resolve_band(OTHER, "cobb", layered)["source"], resolve_band(OTHER, "cobb", layered)["max"]) == ("GROUP", 140.0)
    no_group = index(tolerance("TYPE", "", mode="RANGE", min=80, max=160))
    assert resolve_band(OTHER, "cobb", no_group)["source"] == "TYPE"


def test_cobb_130_on_kraft_230_is_out_of_band():
    rows = build_parameters(KRAFT_230, [COBB], index(tolerance("ITEM", "KRAFT-230-18BF", tol=10)))
    assert rows[0]["min"] == 105.0 and rows[0]["max"] == 125.0 and not rows[0].get("record_only")
    profile = {"parameters": rows, "status": "approved", "inspection_required": True}
    high = evaluate_incoming(profile=profile, readings={"cobb": 130}, reasons={}, require_reasons_on_fail=True)
    assert high.verdict == "FAIL"
    assert [row.get("code") or row.get("parameter") for row in high.failures] == ["cobb"]
    inside = evaluate_incoming(profile=profile, readings={"cobb": 118}, reasons={}, require_reasons_on_fail=True)
    assert inside.verdict in {"PASS", "OBSERVATION_ONLY"}
