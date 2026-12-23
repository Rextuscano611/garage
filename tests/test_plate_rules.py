from garage.plate_rules import clean_plate
from garage.voting import vote


def test_standard_plate():
    r = clean_plate("MH 12 AB 1234")
    assert r.valid and r.plate == "MH12AB1234"


def test_ocr_confusions_fixed_by_position():
    assert clean_plate("MHI2AB I234").plate == "MH12AB1234"
    assert clean_plate("KA01CD5O67").plate == "KA01CD5067"


def test_no_series_letters_and_three_letters():
    assert clean_plate("DL01 1234").plate == "DL011234"
    assert clean_plate("TN09ABC1234").valid


def test_unknown_state_is_invalid():
    assert not clean_plate("XX12AB1234").valid


def test_bh_series():
    r = clean_plate("22BH1234AA")
    assert r.valid and r.fmt == "bh"


def test_garbage():
    assert clean_plate("???").plate is None


def test_voting_picks_consensus():
    v = vote([("MH12AB1234", 0.9), ("MH12A81234", 0.5), ("MH12AB1234", 0.8)])
    assert v.plate == "MH12AB1234" and not v.needs_review


def test_voting_low_confidence_flagged():
    assert vote([("MH12AB1234", 0.3)]).needs_review


def test_voting_nothing_valid():
    v = vote([("12", 0.9)])
    assert v.plate is None and v.needs_review


def test_state_fix_any_state_unique_swap_only():
    assert clean_plate("HH12AB1234").plate == "MH12AB1234"   # H->M is the only valid fix
    assert clean_plate("GJ05AB1234").plate == "GJ05AB1234"   # valid state is never touched
    assert clean_plate("KA01AB1234").plate == "KA01AB1234"
    assert clean_plate("TG09AB1234").valid                   # Telangana
