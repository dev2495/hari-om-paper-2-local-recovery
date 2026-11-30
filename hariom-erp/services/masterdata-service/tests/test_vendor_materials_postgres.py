"""Materials a vendor supplies (30 Nov 2026, plan section 3; decision 4): link, unlink, the vendor's own name, the
day-one seed (idempotent, count per vendor) and plant isolation."""
import os
import uuid

import pytest
from fastapi import HTTPException

if 'hardening_test' not in os.environ.get('DATABASE_URL', ''):
    pytest.skip('Requires isolated hardening_test PostgreSQL database', allow_module_level=True)

import src.main  # noqa: F401,E402  create_all + start-up seed
from src import models  # noqa: E402
from src.database import SessionLocal  # noqa: E402
from src.models_vendor_material import VendorMaterialLink  # noqa: E402
from src.routers import vendor_materials as vm  # noqa: E402

STORE = {"sub": "store@example.com", "roles": ["Store"]}
OWNER = {"sub": "owner@example.com", "roles": ["Owner"]}


@pytest.fixture()
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _vendor(db, plant, name="Akshat Papers Ltd."):
    row = models.Supplier(supplier_code=f"AP-{uuid.uuid4().hex[:5]}", name=f"{name} {uuid.uuid4().hex[:4]}", plant_id=plant)
    db.add(row)
    db.commit()
    return row


def _scope(plant):
    return {"selected_plant_id": plant, "scope_all": False, "allowed_plants": [plant], "is_owner": False}


def test_link_is_idempotent_keeps_the_first_source_and_unlinks(db):
    plant = f"PLANT-VM-{uuid.uuid4().hex[:6]}"
    vendor = _vendor(db, plant)
    body = vm.LinkRequest(items=[{"item_code": "KRAFT-230-100BF", "item_id": str(uuid.uuid4()), "material_type": "RAW_PAPER"},
                                 {"item_code": "KRAFT-301-400PB"}], source="HAND")
    first = vm.add_vendor_materials(vendor.id, body, db=db, plant_id=plant, current_user=STORE)
    assert len(first["linked"]) == 2 and first["already_linked"] == 0 and first["count"] == 2
    again = vm.add_vendor_materials(vendor.id, vm.LinkRequest(items=[{"item_code": "kraft-230-100bf", "vendor_item_name": "KRAFT 230 NS"}], source="PROMPT"),
                                    db=db, plant_id=plant, current_user=STORE)
    assert again["linked"] == [] and again["already_linked"] == 1
    row = next(item for item in again["items"] if item["item_code"] == "KRAFT-230-100BF")
    assert (row["source"], row["vendor_item_name"], row["added_by"]) == ("HAND", "KRAFT 230 NS", "store@example.com")
    listed = vm.list_vendor_materials(vendor.id, db=db, plant_scope=_scope(plant))
    assert [item["item_code"] for item in listed["items"]] == ["KRAFT-230-100BF", "KRAFT-301-400PB"]
    gone = vm.unlink_vendor_material(vendor.id, uuid.UUID(row["id"]), db=db, plant_id=plant, current_user=STORE)
    assert gone["unlinked"] is True
    assert vm.list_vendor_materials(vendor.id, db=db, plant_scope=_scope(plant))["count"] == 1


def test_another_plants_vendor_is_not_found(db):
    plant, other = f"PLANT-VM-{uuid.uuid4().hex[:6]}", f"PLANT-VM-{uuid.uuid4().hex[:6]}"
    vendor = _vendor(db, other)
    with pytest.raises(HTTPException) as error:
        vm.add_vendor_materials(vendor.id, vm.LinkRequest(items=[{"item_code": "X"}]), db=db, plant_id=plant, current_user=STORE)
    assert error.value.status_code == 404


def test_seed_links_history_once_and_counts_per_vendor(db):
    plant, other = f"PLANT-VM-{uuid.uuid4().hex[:6]}", f"PLANT-VM-{uuid.uuid4().hex[:6]}"
    akshat, seema, elsewhere = _vendor(db, plant), _vendor(db, plant, "Seema Paper Mills"), _vendor(db, other)
    vm.add_vendor_materials(akshat.id, vm.LinkRequest(items=[{"item_code": "KRAFT-230"}]), db=db, plant_id=plant, current_user=STORE)
    rows = [{"supplier_id": akshat.id, "item_code": "KRAFT-230"}, {"supplier_id": akshat.id, "item_code": "KRAFT-301"},
            {"supplier_id": seema.id, "item_code": "NVA-P350", "material_type": "RAW_PAPER"},
            {"supplier_id": elsewhere.id, "item_code": "NVA-P350"}]
    result = vm.seed_vendor_materials(vm.SeedRequest(rows=rows), db=db, plant_id=plant, current_user=OWNER)
    counts = {row["supplier_id"]: (row["linked_now"], row["already_linked"], row["total_linked"]) for row in result["vendors"]}
    assert counts[str(akshat.id)] == (1, 1, 2) and counts[str(seema.id)] == (1, 0, 1)
    assert result["skipped_rows"] == 1 and result["linked_now"] == 2
    assert db.query(VendorMaterialLink).filter(VendorMaterialLink.supplier_id == seema.id).one().source == "HISTORY"
    second = vm.seed_vendor_materials(vm.SeedRequest(rows=rows), db=db, plant_id=plant, current_user=OWNER)
    assert second["linked_now"] == 0 and second["already_linked"] == 3
