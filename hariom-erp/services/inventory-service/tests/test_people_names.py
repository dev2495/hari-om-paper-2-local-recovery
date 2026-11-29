"""People by name, never by login or id (29 Nov 2026 polish)."""
from src.utils.people import actor_name, person_name

NAMES = {"nverify.qc.a@example.com": "Qc A", "owner2.e2e@hariom.com": "Owner two"}


def test_a_known_login_shows_the_directory_name():
    assert person_name("nverify.qc.a@example.com", NAMES) == "Qc A"
    assert person_name("NVERIFY.QC.A@example.com", NAMES) == "Qc A"
    assert person_name("owner2.e2e", NAMES) == "Owner two"


def test_an_unknown_login_shows_its_title_cased_local_part_and_a_user_id_never_shows():
    assert person_name("store.maker@hariom.com") == "Store Maker"
    assert person_name("Harish Shah") == "Harish Shah"
    assert person_name("3f2b8c1e-1d2a-4c5b-9e8f-0a1b2c3d4e5f", NAMES, "Someone") == "Someone"
    assert person_name(None) == ""


def test_the_token_name_is_stored_beside_the_login():
    assert actor_name({"sub": "qc@example.com", "name": " Qc A "}) == "Qc A"
    assert actor_name({"sub": "qc@example.com"}) is None
