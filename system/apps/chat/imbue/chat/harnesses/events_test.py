"""Unit tests for what a failed turn's event says about its own text."""

from imbue.chat.harnesses.events import FailedTurnText
from imbue.chat.harnesses.events import failed_turn_text


def test_a_refused_request_carries_the_providers_own_message_and_is_raw_text() -> None:
    """The page shows the provider's message on the visible line and keeps the body behind See details, without
    reading the text itself."""
    text = 'API Error: 400 {"type":"error","error":{"type":"invalid_request_error","message":"max_tokens: too large"}}'
    assert failed_turn_text(text, is_api_error=True, is_auth_error=False) == FailedTurnText(
        api_error_message="max_tokens: too large", is_error_text_raw=True
    )


def test_a_sentence_the_provider_wrote_for_people_is_not_raw_text() -> None:
    fields = failed_turn_text("You've hit your monthly spend limit.", is_api_error=True, is_auth_error=False)
    assert fields == FailedTurnText(api_error_message=None, is_error_text_raw=False)


def test_a_turn_that_did_not_fail_says_nothing_about_its_text() -> None:
    """An agent's own reply that quotes an error body is prose, not a failure to hide."""
    quoted = 'The server answered `{"error": {"message": "nope"}}` to that.'
    assert failed_turn_text(quoted, is_api_error=False, is_auth_error=False) == FailedTurnText(
        api_error_message=None, is_error_text_raw=False
    )
