"""Doc Vault link types VEHICLE and MAINTENANCE (transport R3, 29 Nov 2026; alembic 019_vault_vehicle_links).

Run at every inventory-service start (``src/main.py``) after ``create_all``. ``document_links`` and its CHECK
``ck_document_links_entity_type`` exist since alembic 014 / create_all, so the CHECK is dropped if it exists and
added again with the same name and the full list from ``models_vault.LINK_ENTITY_TYPES``. Existing links all keep
an allowed type, so the new CHECK holds on a populated table; a second run changes nothing.
"""
from __future__ import annotations

from .models_vault import LINK_ENTITY_TYPES, _in

VAULT_LINK_SCHEMA_STATEMENTS = (
    "ALTER TABLE IF EXISTS document_links DROP CONSTRAINT IF EXISTS ck_document_links_entity_type",
    "ALTER TABLE IF EXISTS document_links ADD CONSTRAINT ck_document_links_entity_type CHECK ("
    + _in("entity_type", LINK_ENTITY_TYPES) + ")",
)
