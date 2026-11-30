"""The call of ``newRecurrence``, its answers, and the runner that orders a call's steps."""

from typing import Any

import pytest
from pydantic import ValidationError

from imbue.chat.chat_recurrences import RecurrenceCall
from imbue.chat.chat_recurrences import RecurrenceRefusalReason
from imbue.chat.primitives import CreateTemplate
from imbue.chat.recurring_chats import RecurrenceRecipe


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


@pytest.mark.parametrize("empty_field", ["opening_message", "request_id"])
def test_a_call_with_no_opening_message_or_no_request_id_is_not_a_call(empty_field: str) -> None:
    """Spec section 4.1: the opening message is required, and a repeat is known only by its request id."""
    arguments: dict[str, Any] = {
        "recipe": RecurrenceRecipe(title="Updates", template=CreateTemplate.CHAT, labels={}),
        "opening_message": "/update-self",
        "request_id": "attempt-1",
        "interrupt": False,
        "account": None,
    }
    assert RecurrenceCall(**arguments).request_id == "attempt-1"

    with pytest.raises(ValidationError, match=empty_field):
        RecurrenceCall(**{**arguments, empty_field: ""})
