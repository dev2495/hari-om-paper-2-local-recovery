"""Masters are the materials: active masters create/update stock items and disabled masters soft-deactivate them."""
from src.services.master_items import master_lines, master_sync_payload, parchment_item_code


def test_master_lines_cover_every_master_with_its_qc_values():
    payload = master_sync_payload(
        papers=[{"code": "351", "variety": "Kraft", "gsm": 350, "bf": 20, "thickness_mm": 0.525, "ply_bond": 400, "bulk_factor": 1.5, "active": True},
                {"code": "OLD", "variety": "Kraft", "gsm": 300, "active": False}],
        adhesives=[{"internal_code": "20100", "name": "PVA", "variety": "Glue", "viscosity": 1800, "active": True},
                   {"internal_code": "20100-OLD", "name": "Old PVA", "active": False}],
        colors=[{"color_name": "Blue / Black strip", "vendor_id": "v1", "active": True},
                {"color_name": "Disabled Red", "vendor_id": "v1", "active": False},
                {"color_name": "Green", "vendor_id": "v2", "active": True}],
        vendors=[{"id": "v1", "name": "Ahlstrom", "active": True},
                 {"id": "v2", "name": "Old Mill", "active": False}],
        boxes=[{"code": "R-150_3PLY", "size_label": "400x300", "weight_kg": 0.75, "active": True},
               {"code": "R-150", "size_label": "400x300", "active": False}],
        sheets=[{"sku": "PS-1", "size_label": "1 m", "weight_kg": 0.05, "active": True},
                {"sku": "PS-OLD", "active": False}],
        faddas=[{"sku": "FD-3", "weight_kg": 0.12, "active": True},
                {"sku": "FD-OLD", "active": False}],
        tools=[{"id": "11111111-1111-1111-1111-111111111111", "category": "NOTCH_BLADE", "name": "Blade A", "status": "ACTIVE", "active": True},
               {"id": "22222222-2222-2222-2222-222222222222", "category": "NOTCH_BLADE", "name": "Blade Old", "status": "DISCONTINUED", "active": True},
               {"id": "33333333-3333-3333-3333-333333333333", "category": "NOTCH_BLADE", "name": "Blade Off", "status": "ACTIVE", "active": False}],
    )
    by_code = {line["item_code"]: line for line in payload["lines"]}
    assert set(by_code) == {
        "351",
        "20100",
        "PARCH-BLUE-BLACK-STRIP-AHLSTROM",
        "R-150_3PLY",
        "PS-1",
        "FD-3",
        "TOOL-NOTCH-BLADE-11111111",
    }
    assert by_code["351"]["type"] == "RAW_PAPER" and by_code["351"]["uom"] == "KG" and by_code["351"]["group"] == "Kraft"
    assert by_code["351"]["nominals"] == {"gsm": 350.0, "bf": 20.0, "caliper_mm": 0.525, "ply_bond": 400.0, "bulk": 1.5}
    assert by_code["R-150_3PLY"]["type"] == "PACKAGING" and by_code["R-150_3PLY"]["uom"] == "PCS"
    assert by_code["R-150_3PLY"]["nominals"] == {"unit_weight_kg": 0.75}
    # Packing rules: boxes in PCS; plastic sheets and fadda in KG.
    assert by_code["PS-1"]["type"] == "PACKAGING" and by_code["PS-1"]["uom"] == "KG"
    assert by_code["FD-3"]["type"] == "PACKAGING" and by_code["FD-3"]["uom"] == "KG"
    assert parchment_item_code("Red") == "PARCHMENT-RED"
    assert parchment_item_code("Red", "Ahlstrom") == "PARCH-RED-AHLSTROM"

    inactive_pairs = {(row["item_code"], row["type"]) for row in payload["inactive_lines"]}
    assert inactive_pairs == {
        ("OLD", "RAW_PAPER"),
        ("20100-OLD", "ADHESIVE"),
        ("PARCH-DISABLED-RED-AHLSTROM", "PARCHMENT"),
        ("PARCH-GREEN-OLD-MILL", "PARCHMENT"),
        ("R-150", "PACKAGING"),
        ("PS-OLD", "PACKAGING"),
        ("FD-OLD", "PACKAGING"),
        ("TOOL-NOTCH-BLADE-22222222", "TOOL"),
        ("TOOL-NOTCH-BLADE-33333333", "TOOL"),
    }
    assert payload["authoritative_types"] == ["RAW_PAPER", "ADHESIVE", "PARCHMENT", "PACKAGING"]
    assert master_lines(
        papers=[{"code": "351", "variety": "Kraft", "gsm": 350, "active": True}],
        adhesives=[], colors=[], vendors=[], boxes=[], sheets=[], faddas=[],
    )[0]["item_code"] == "351"


def test_sync_master_items_posts_even_when_all_masters_are_disabled():
    import asyncio
    from unittest.mock import AsyncMock, MagicMock, patch

    import jwt

    from src.services import master_items

    tok = jwt.encode({"sub": "admin@hariom.com", "roles": ["Admin"], "plant_id": "plant-a"}, "test-secret", algorithm="HS256")
    master_items._synced_plants.clear()

    def fake_get(url, headers=None, params=None):
        resp = MagicMock(status_code=200)
        if url.endswith("/packaging/boxes"):
            resp.json.return_value = [{"code": "I-200", "size_label": "BLACK", "active": False}]
        else:
            resp.json.return_value = []
        return resp

    post_resp = MagicMock(status_code=200)
    post_resp.json.return_value = {"created": [], "refreshed": 0, "deactivated": ["I-200"], "reactivated": [], "conflicts": []}

    with patch.object(master_items.http_client, "get", new=AsyncMock(side_effect=fake_get)) as reads, \
         patch.object(master_items.http_client, "post", new=AsyncMock(return_value=post_resp)) as writes:
        result = asyncio.run(master_items.sync_master_items(tok, "plant-a"))

    assert writes.call_count == 1
    sent_json = writes.call_args.kwargs["json"]
    assert sent_json["lines"] == []
    assert sent_json["inactive_lines"] == [{"item_code": "I-200", "type": "PACKAGING"}]
    assert sent_json["authoritative_types"] == ["RAW_PAPER", "ADHESIVE", "PARCHMENT", "PACKAGING"]
    assert result["deactivated"] == ["I-200"]
    assert all(call.kwargs.get("params", {}).get("include_inactive") == "true" for call in reads.call_args_list)


def test_roles_that_do_not_keep_the_material_list_skip_the_sync_quietly():
    """Operators, QC and sales open rack and count pages too: the catch-up sync is skipped for them
    (no master reads, no inventory 403 turned into a 502 on every visit)."""
    import asyncio
    from unittest.mock import AsyncMock, patch

    import jwt

    from src.services import master_items

    def token(**claims):
        return jwt.encode({"sub": "someone@hariom.com", **claims}, "test-secret-for-the-master-item-sync-roles", algorithm="HS256")

    assert master_items.can_sync(token(roles=["Store"]))
    assert master_items.can_sync(token(roles=["Operator"], acting_role="Owner"))
    assert master_items.can_sync(token(effective_roles=["RMIssue"]))
    assert not master_items.can_sync(token(roles=["Operator"]))
    assert not master_items.can_sync(token(roles=["QC", "Sales"]))

    with patch.object(master_items.http_client, "get", new=AsyncMock()) as reads, patch.object(master_items.http_client, "post", new=AsyncMock()) as writes:
        result = asyncio.run(master_items.sync_master_items(token(roles=["Operator"], plant_id="plant-a"), "plant-a"))
    assert result == {"plants": [], "created": [], "conflicts": [], "skipped": "ROLE"}
    reads.assert_not_called()
    writes.assert_not_called()
