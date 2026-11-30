"""User mobile (gate "Call <host>") and phone alerts by web push (30 Nov 2026, plan §10, Stream C)."""
import base64
import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from src import push_service
from src.routers import push as push_routes
from src.routers.auth import UserCreate, clean_user_mobile, serialize_user
from src.routers.users import UserUpdate


def test_indian_mobile_is_cleaned_or_refused():
    assert clean_user_mobile("+91 98765 43210") == "9876543210"
    assert clean_user_mobile("09876543210") == "9876543210"
    assert clean_user_mobile("") is None and clean_user_mobile(None) is None
    for bad in ("12345", "5876543210", "98765432101"):
        with pytest.raises(ValueError):
            clean_user_mobile(bad)


def test_user_forms_take_an_optional_mobile_and_blank_clears_it():
    made = UserCreate(name="Yash", email="yash@example.com", password="Strong-Pass1!", role_names=["Sales"], mobile="98765 43210")
    assert made.mobile == "9876543210"
    assert UserCreate(name="Yash", email="y2@example.com", password="Strong-Pass1!", role_names=["Sales"]).mobile is None
    assert UserUpdate(mobile="").model_dump(exclude_unset=True) == {"mobile": ""}
    assert UserUpdate(mobile="7000000001").mobile == "7000000001"
    with pytest.raises(ValidationError):
        UserUpdate(mobile="12345")
    user = SimpleNamespace(id="u", name="Yash", email="yash@example.com", plant_id=None, is_active=True, created_at=None, roles=[],
                           allowed_plants=[], is_owner_all_plants=False, mobile="9876543210")
    assert serialize_user(user)["mobile"] == "9876543210"


def test_only_real_push_services_are_accepted():
    assert push_service.allowed_endpoint("https://fcm.googleapis.com/fcm/send/abc")
    assert push_service.allowed_endpoint("https://web.push.apple.com/QGx")
    assert push_service.allowed_endpoint("https://updates.push.services.mozilla.com/wpush/v2/x")
    assert push_service.allowed_endpoint("https://wns2-pn1p.notify.windows.com/w/?token=x")
    for bad in ("http://fcm.googleapis.com/x", "https://169.254.169.254/latest", "https://evilfcm.googleapis.com.example.com/x",
                "https://localhost/x", "file:///etc/passwd"):
        assert not push_service.allowed_endpoint(bad)


def test_push_rules_are_by_category_and_priority():
    assert push_service.rule_for("GATE_VISIT_ASK", "critical")["category"] == "visitor"
    assert push_service.rule_for("GATE_VISIT_ARRIVED", "action")
    assert push_service.rule_for("GATE_VISIT_ANSWERED", "info") is None  # the "approved by" note stays in the bell only
    assert push_service.rule_for("QC_HOLD", "critical") is None  # not this round


def test_vapid_keys_are_a_p256_pair_and_env_overrides():
    public, private = push_service.generate_keys()
    pad = lambda value: value + "=" * (-len(value) % 4)  # noqa: E731
    assert len(base64.urlsafe_b64decode(pad(public))) == 65 and base64.urlsafe_b64decode(pad(public))[0] == 4
    assert len(base64.urlsafe_b64decode(pad(private))) == 32
    from py_vapid import Vapid
    assert Vapid.from_string(private_key=private).private_key is not None


def test_vapid_env_override(monkeypatch):
    monkeypatch.setenv("WEB_PUSH_VAPID_PUBLIC_KEY", "PUB")
    monkeypatch.setenv("WEB_PUSH_VAPID_PRIVATE_KEY", "PRIV")
    assert push_service.vapid_keys(db=None) == ("PUB", "PRIV")


def test_subscription_body_shape():
    body = push_routes.SubscriptionIn(endpoint="https://fcm.googleapis.com/fcm/send/abc", keys={"p256dh": "B" * 87, "auth": "a" * 22})
    assert body.keys.auth == "a" * 22 and json.loads(body.model_dump_json())["endpoint"].startswith("https://")
