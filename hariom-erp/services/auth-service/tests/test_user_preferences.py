"""My shortcuts saved to the login (30 Nov 2026, Stream D): only this app's own page addresses are kept."""
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from src.routers import preferences


def test_shortcuts_keep_order_and_drop_repeats_and_blanks():
    assert preferences.clean_shortcuts(["/inventory", "", "/sales-orders?due=week", "/inventory"]) == ["/inventory", "/sales-orders?due=week"]
    assert preferences.clean_shortcuts(None) == []


@pytest.mark.parametrize("bad", ["https://evil.example/x", "//evil.example", "javascript:alert(1)", "inventory", "/a b", "/x\\y", "/" + "a" * 400])
def test_only_in_app_addresses_are_accepted(bad):
    with pytest.raises(ValueError):
        preferences.clean_shortcuts([bad])


def test_at_most_thirty_shortcuts():
    preferences.clean_shortcuts([f"/p{n}" for n in range(30)])
    with pytest.raises(ValueError):
        preferences.clean_shortcuts([f"/p{n}" for n in range(31)])


def test_update_model_validates_and_null_means_role_defaults():
    assert preferences.PreferencesUpdate(shortcuts=["/gate", "/gate"]).shortcuts == ["/gate"]
    assert preferences.PreferencesUpdate(shortcuts=None).shortcuts is None
    assert preferences.PreferencesUpdate().model_fields_set == set()
    with pytest.raises(ValidationError):
        preferences.PreferencesUpdate(shortcuts=["http://x"])


def test_payload_is_null_until_saved():
    assert preferences.preferences_payload(None) == {"shortcuts": None, "updated_at": None}
    row = SimpleNamespace(data={"shortcuts": ["/inventory"]}, updated_at=None)
    assert preferences.preferences_payload(row)["shortcuts"] == ["/inventory"]
