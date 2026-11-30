"""The call of ``newRecurrence``, its answers, and the runner that orders a call's steps."""

from imbue.chat.chat_recurrences import RecurrenceRefusalReason


def test_the_refusal_reasons_are_exactly_the_codes_of_the_spec() -> None:
    """Spec section 6.1: a caller branches on these strings, so none may be added, dropped or respelled unnoticed."""
    assert sorted(reason.value for reason in RecurrenceRefusalReason) == [
        "account_unavailable",
        "busy",
        "converging",
        "no_account",
        "not_adoptable",
        "room",
        "signed_out",
        "unavailable",
    ]
