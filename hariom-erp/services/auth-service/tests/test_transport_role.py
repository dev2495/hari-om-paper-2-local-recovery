"""Transport role (R3, 29 Nov 2026): seeded, assignable in user management, its own landing desk."""
from src.workspace import (BUSINESS_ROLE_ORDER, LANDING_LABELS, OVERRIDE_RIGHTS, ROLE_CAPABILITIES, canonical_role_name,
                           resolve_landing_role, seeded_role_groups)


def test_transport_is_a_business_role_with_its_own_landing():
    assert "Transport" in BUSINESS_ROLE_ORDER  # seed_rbac_defaults creates the role row; _assign_roles accepts it
    assert canonical_role_name("Transport") == "Transport"
    assert resolve_landing_role(["Transport"]) == "Transport"
    assert LANDING_LABELS["Transport"] == "Transport"
    assert "transport:manage" in ROLE_CAPABILITIES["Transport"]["permissions"]
    assert any(group["landing_role"] == "Transport" for group in seeded_role_groups())
    assert any(right["roles"] == ["Transport"] for right in OVERRIDE_RIGHTS)


def test_a_person_with_dispatch_and_transport_lands_on_dispatch_and_watchman_stays_last():
    assert resolve_landing_role(["Transport", "Dispatch"]) == "Dispatch"
    assert resolve_landing_role(["Watchman", "Transport"]) == "Transport"


def test_accounts_is_a_business_role_that_lands_on_the_transport_reports():
    assert "Accounts" in BUSINESS_ROLE_ORDER
    assert BUSINESS_ROLE_ORDER.index("Accounts") == BUSINESS_ROLE_ORDER.index("Transport") + 1
    assert canonical_role_name("Accounts") == "Accounts"
    assert resolve_landing_role(["Accounts"]) == "Accounts"
    assert ROLE_CAPABILITIES["Accounts"]["permissions"] == ["reports:view"]
    assert any(group["landing_role"] == "Accounts" for group in seeded_role_groups())
    assert resolve_landing_role(["Accounts", "Transport"]) == "Transport"
