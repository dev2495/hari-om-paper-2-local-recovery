"""Job card layout versions on a real PostgreSQL database (30 Nov 2026, Stream B).

v1 is the client preset until a plant saves; the first save writes v1 then v2; a stale save is refused; plants
never see each other's layout; "All plants" is a read-only list."""
import os
import uuid

import pytest
from fastapi import HTTPException

pytestmark = pytest.mark.skipif("hariom_nverify" not in os.getenv("DATABASE_URL", ""), reason="disposable database only")


@pytest.fixture
def api():
    from src.main import app  # noqa: F401  (creates the tables)
    from src.database import SessionLocal
    from src.routers import job_card_layout as module

    db = SessionLocal()
    yield module, db
    db.rollback()
    db.close()


def test_versions_start_at_the_client_preset_and_each_save_adds_one(api):
    module, db = api
    plant_a, plant_b = str(uuid.uuid4()), str(uuid.uuid4())
    owner = {"sub": "layout-owner", "name": "Layout Owner", "roles": ["Owner"], "allowed_plants": [plant_a, plant_b]}

    first = module.get_layout(db=db, plant_scope={"scope_all": False, "selected_plant_id": plant_a, "allowed_plants": [plant_a]}, _user=owner)
    assert first["live"]["version"] == 1 and first["live"]["stored"] is False
    assert first["live"]["config"]["combination"] == "EMPTY"

    config = dict(first["live"]["config"], reading_ranges="PRINT")
    saved = module.save_layout(module.LayoutSave(config=config, base_version=1, note="ranges back"), db=db, plant=plant_a, user=owner)
    assert saved["live"]["version"] == 2 and saved["live"]["created_by_name"] == "Layout Owner"
    versions = module.list_versions(db=db, plant=plant_a, _user=owner)
    assert [row["version"] for row in versions["versions"]] == [2, 1]
    assert versions["versions"][1]["preset_key"] == "CLIENT_NOV_2026"

    with pytest.raises(HTTPException) as stale:
        module.save_layout(module.LayoutSave(config=config, base_version=1), db=db, plant=plant_a, user=owner)
    assert stale.value.status_code == 409

    other = module.list_versions(db=db, plant=plant_b, _user=owner)
    assert [row["version"] for row in other["versions"]] == [1] and other["versions"][0]["stored"] is False

    everything = module.get_layout(db=db, plant_scope={"scope_all": True, "allowed_plants": [plant_a, plant_b]}, _user=owner)
    assert everything["read_only"] is True
    assert {row["plant_id"]: row["version"] for row in everything["plants"]} == {plant_a: 2, plant_b: 1}
    assert module.live_layout(db, plant_a)["config"]["reading_ranges"] == "PRINT"
