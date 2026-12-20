from itertools import pairwise

import pytest

from app.core import risk, signatures
from app.core.phone import InvalidPhoneError, mask, normalise_in
from app.core.stages import ALLOWED, TERMINAL, IllegalTransitionError, Stage, can_move, check_transition


@pytest.mark.parametrize(
    "raw",
    ["9876544459", "+91 98765 44459", "919876544459", "09876544459", "+91-98765-44459", " 98765 44459 "],
)
def test_normalise_in_accepts_common_indian_formats(raw: str) -> None:
    assert normalise_in(raw) == "+919876544459"


@pytest.mark.parametrize("raw", ["", "12345", "5876544459", "+1 415 555 0100", "98765444599", "abc"])
def test_normalise_in_rejects_invalid_numbers(raw: str) -> None:
    with pytest.raises(InvalidPhoneError):
        normalise_in(raw)


def test_mask_hides_all_but_country_code_and_last_four() -> None:
    assert mask("+919876544459") == "+91******4459"
    assert mask("+9112") == "*****"


def test_every_stage_has_a_transition_rule() -> None:
    assert set(ALLOWED) == set(Stage)


def test_terminal_stages_are_cancelled_delivered_returned() -> None:
    assert {Stage.CANCELLED, Stage.DELIVERED, Stage.RETURNED} == TERMINAL


@pytest.mark.parametrize(("current", "target"), [(c, t) for c in Stage for t in Stage])
def test_check_transition_matches_the_allowed_table(current: Stage, target: Stage) -> None:
    if target in ALLOWED[current]:
        assert check_transition(current, target) is target
    else:
        with pytest.raises(IllegalTransitionError):
            check_transition(current, target)


def test_happy_path_cod_order_reaches_delivered() -> None:
    path = [
        Stage.PLACED, Stage.AWAITING_CONFIRMATION, Stage.CONFIRMED, Stage.SHIPPED,
        Stage.OUT_FOR_DELIVERY, Stage.DELIVERY_FAILED, Stage.RESCUE_SCHEDULED, Stage.DELIVERED,
    ]
    assert all(can_move(a, b) for a, b in pairwise(path))


def test_cancelled_order_cannot_ship() -> None:
    with pytest.raises(IllegalTransitionError):
        check_transition(Stage.CANCELLED, Stage.SHIPPED)


GOOD_ADDRESS = "Flat 12B, Green Park Society, Sector 21, Noida 201301"


def test_clean_repeat_order_is_low_risk_with_no_reasons() -> None:
    result = risk.score(risk.RiskInput(order_amount=799, store_median=800, address=GOOD_ADDRESS))
    assert result == risk.RiskResult(score=0, band=risk.Band.LOW, reasons=())


def test_all_signals_add_up_to_high_risk_with_a_reason_each() -> None:
    order = risk.RiskInput(
        order_amount=5000, store_median=800, address="near temple 201301", is_first_order=True,
        pincode_rto_rate=0.35, cod_orders_last_24h=3, name_mismatch=True,
    )
    result = risk.score(order)
    assert result.score == 15 + 20 + 25 + 20 + 20 + 15
    assert result.band is risk.Band.HIGH
    assert len(result.reasons) == 6
    assert "pincode return rate 35%" in result.reasons


def test_medium_pincode_rate_adds_fewer_points() -> None:
    order = risk.RiskInput(order_amount=500, store_median=800, address=GOOD_ADDRESS, pincode_rto_rate=0.2)
    assert risk.score(order).score == risk.POINTS_PINCODE_MEDIUM


@pytest.mark.parametrize(("points", "band"), [(0, "low"), (29, "low"), (30, "medium"), (59, "medium"), (60, "high")])
def test_band_boundaries(points: int, band: str) -> None:
    assert risk.band_for(points) == band


@pytest.mark.parametrize(
    ("address", "incomplete"),
    [
        (GOOD_ADDRESS, False),
        ("near temple 201301", True),
        ("Sector 21", True),
        ("Behind the big water tank road", True),
    ],
)
def test_address_completeness(address: str, incomplete: bool) -> None:
    assert risk.address_is_incomplete(address) is incomplete


def test_zero_store_median_never_flags_high_value() -> None:
    order = risk.RiskInput(order_amount=10_000, store_median=0, address=GOOD_ADDRESS)
    assert risk.score(order).score == 0


def test_signatures_round_trip_and_reject_tampering() -> None:
    body = b'{"id": 1}'
    assert signatures.verify_base64("s3cret", body, signatures.sign_base64("s3cret", body))
    assert signatures.verify_hex("s3cret", body, signatures.sign_hex("s3cret", body).upper())
    assert not signatures.verify_base64("s3cret", b'{"id": 2}', signatures.sign_base64("s3cret", body))
    assert not signatures.verify_hex("other", body, signatures.sign_hex("s3cret", body))
    assert not signatures.verify_hex("s3cret", body, None)
    assert not signatures.verify_base64("", body, "x")
