from auth_sandbox.sign_in_program import (
    SIGN_IN_ENDING_SECONDS,
    SIGN_IN_SESSION_SECONDS,
    sign_in_deadline,
)

_STARTED_AT = 1_764_440_400.0


def test_a_sign_in_has_its_sessions_ten_minutes_less_a_margin_for_ending() -> None:
    assert SIGN_IN_SESSION_SECONDS == 600.0
    assert 0 < SIGN_IN_ENDING_SECONDS < SIGN_IN_SESSION_SECONDS
    assert (
        sign_in_deadline(_STARTED_AT, None)
        == _STARTED_AT + 600.0 - SIGN_IN_ENDING_SECONDS
    )


def test_a_claim_that_ends_after_the_session_does_not_move_the_sign_ins_end() -> None:
    assert sign_in_deadline(_STARTED_AT, _STARTED_AT + 1200.0) == sign_in_deadline(
        _STARTED_AT, None
    )


def test_a_sign_in_ends_before_a_claim_that_ends_ahead_of_its_session() -> None:
    claim_expires_at = _STARTED_AT + 240.0
    assert (
        sign_in_deadline(_STARTED_AT, claim_expires_at)
        == claim_expires_at - SIGN_IN_ENDING_SECONDS
    )
