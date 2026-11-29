"""Doc Vault link types VEHICLE and MAINTENANCE (transport R3, 29 Nov 2026; alembic 019_vault_vehicle_links).

Run at every inventory-service start (``src/main.py``) after ``create_all``. ``document_links`` and its CHECK
``ck_document_links_entity_type`` exist since alembic 014 / create_all. One idempotent DO block reads the CHECK with
``pg_get_constraintdef`` and compares its allowed values with ``models_vault.LINK_ENTITY_TYPES``: when they already
match (every start after the first), nothing is touched, so no exclusive lock and no revalidation of the table on
boot (review 29 Nov 2026). Only a missing or different CHECK is dropped and added again with the full list.
Existing links all keep an allowed type, so the new CHECK holds on a populated table.
"""
from __future__ import annotations

from .models_vault import LINK_ENTITY_TYPES, _in

CONSTRAINT = "ck_document_links_entity_type"


def _array(values: tuple[str, ...]) -> str:
    return "ARRAY[" + ",".join(f"'{value}'" for value in values) + "]::text[]"


VAULT_LINK_SCHEMA_STATEMENTS = (
    f"""
DO $vault_links$
DECLARE
    current_def text;
    found text[];
    wanted text[] := (SELECT array_agg(value ORDER BY value) FROM unnest({_array(tuple(sorted(set(LINK_ENTITY_TYPES))))}) AS value);
BEGIN
    IF to_regclass('document_links') IS NULL THEN
        RETURN;
    END IF;
    SELECT pg_get_constraintdef(c.oid) INTO current_def
      FROM pg_constraint c
     WHERE c.conrelid = to_regclass('document_links') AND c.conname = '{CONSTRAINT}';
    IF current_def IS NOT NULL THEN
        SELECT array_agg(DISTINCT m[1] ORDER BY m[1]) INTO found FROM regexp_matches(current_def, '''([^'']*)''', 'g') AS m;
        IF found = wanted AND current_def LIKE '%entity_type%' THEN
            RETURN;
        END IF;
        ALTER TABLE document_links DROP CONSTRAINT {CONSTRAINT};
    END IF;
    ALTER TABLE document_links ADD CONSTRAINT {CONSTRAINT} CHECK ({_in("entity_type", LINK_ENTITY_TYPES)});
END
$vault_links$
""",
)
