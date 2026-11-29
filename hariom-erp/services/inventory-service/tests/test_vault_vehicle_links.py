"""Doc Vault link types for transport (R3, 29 Nov 2026): VEHICLE and MAINTENANCE, and Transport may upload bills."""
from src.models_vault import LINK_ENTITY_TYPES
from src.schema_vault_links import VAULT_LINK_SCHEMA_STATEMENTS
from src.services import doc_vault


def test_vehicle_and_maintenance_are_link_types_and_the_check_is_rebuilt_with_them():
    assert {"VEHICLE", "MAINTENANCE"} <= set(LINK_ENTITY_TYPES)
    drop, add = VAULT_LINK_SCHEMA_STATEMENTS
    assert drop.endswith("DROP CONSTRAINT IF EXISTS ck_document_links_entity_type")
    assert "ADD CONSTRAINT ck_document_links_entity_type" in add and "'VEHICLE','MAINTENANCE'" in add
    assert all(f"'{kind}'" in add for kind in LINK_ENTITY_TYPES)  # old types stay allowed


def test_transport_role_uploads_bill_photos_only():
    assert "Transport" in doc_vault.VAULT_ROLES
    assert doc_vault.ROLE_KINDS["Transport"] == frozenset({"EXPENSE_BILL", "OTHER"})
