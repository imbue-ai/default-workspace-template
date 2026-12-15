"""Unit tests for what a failed turn's event says about its own text."""

import pytest

from imbue.chat.harnesses.events import FailedTurnText
from imbue.chat.harnesses.events import failed_turn_text
from imbue.chat.harnesses.events import provider_error_message


def test_a_refused_request_carries_the_providers_own_message() -> None:
    """The page shows the provider's message on the card without reading the text itself."""
    text = 'API Error: 400 {"type":"error","error":{"type":"invalid_request_error","message":"max_tokens: too large"}}'
    assert failed_turn_text(text, is_api_error=True) == FailedTurnText(api_error_message="max_tokens: too large")


def test_a_sentence_the_provider_wrote_for_people_carries_no_message() -> None:
    fields = failed_turn_text("You've hit your monthly spend limit.", is_api_error=True)
    assert fields == FailedTurnText(api_error_message=None)


def test_a_turn_that_did_not_fail_says_nothing_about_its_text() -> None:
    """An agent's own reply that quotes an error body is prose, not a failure."""
    quoted = 'The server answered `{"error": {"message": "nope"}}` to that.'
    assert failed_turn_text(quoted, is_api_error=False) == FailedTurnText(api_error_message=None)


def test_a_providers_message_is_read_from_an_openai_shaped_body_too() -> None:
    assert provider_error_message('{"error": {"message": "The model does not exist", "type": "x"}}') == (
        "The model does not exist"
    )


@pytest.mark.parametrize(
    "text",
    [
        "API Error: 529 Overloaded",
        "API Error: 400 {not json",
        'API Error: 400 {"error": {"message": "cut off',
        '{"error": "a string"}',
        '{"error": {"message": " "}}',
    ],
)
def test_a_failure_with_no_message_in_a_body_carries_none(text: str) -> None:
    assert provider_error_message(text) is None
