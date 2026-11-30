"""Vendor materials in the BFF (30 Nov 2026, plan section 3): each link gets its last rate from the GRN lines."""
from src.routes.vendor_materials import merge_facts


def test_links_take_last_rate_by_item_id_else_by_code():
    links = [{"id": "l1", "item_code": "KRAFT-230", "item_id": "i1"}, {"id": "l2", "item_code": "kraft-301", "item_id": None},
             {"id": "l3", "item_code": "ADH-TL4", "item_id": "i9"}]
    facts = [{"item_id": "i1", "item_code": "KRAFT-230", "last_rate": 46.5, "last_rate_grn_no": "P/26/011", "last_received_date": "2026-11-12", "uom": "KG"},
             {"item_id": "i2", "item_code": "KRAFT-301", "last_rate": 49.0, "last_received_date": "2026-11-29", "uom": "KG"}]
    merged = {row["id"]: row for row in merge_facts(links, facts)}
    assert (merged["l1"]["last_rate"], merged["l1"]["last_rate_grn_no"]) == (46.5, "P/26/011")
    assert merged["l2"]["last_rate"] == 49.0 and merged["l2"]["last_received_date"] == "2026-11-29"
    assert merged["l3"]["last_rate"] is None and merged["l3"]["item_code"] == "ADH-TL4"
