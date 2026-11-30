"""The call of ``newRecurrence``, its answers, and the runner that orders a call's steps."""

from collections.abc import Callable
from typing import Any

import pytest
from pydantic import ValidationError

from imbue.chat.chat_recurrences import RecurrenceCall
from imbue.chat.chat_recurrences import RecurrenceDeps
from imbue.chat.chat_recurrences import RecurrenceFailed
from imbue.chat.chat_recurrences import RecurrenceInterruptedError
from imbue.chat.chat_recurrences import RecurrenceRefusalReason
from imbue.chat.chat_recurrences import RecurrenceRunner
from imbue.chat.errors import ChatAppError
from imbue.chat.models import AgentCreationError
from imbue.chat.models import ChatCreationOutcome
from imbue.chat.primitives import ChatId
from imbue.chat.primitives import CreateTemplate
from imbue.chat.recurring_chats import FailedRecurrenceAnswer
from imbue.chat.recurring_chats import RecurrenceOutcome
from imbue.chat.recurring_chats import RecurrenceRecipe
from imbue.chat.recurring_chats import RecurringChatKey
from imbue.concurrency_group.event_utils import ShutdownEvent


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

    arguments_with_one_empty: dict[str, Any] = {**arguments, empty_field: ""}
    with pytest.raises(ValidationError, match=empty_field):
        RecurrenceCall(**arguments_with_one_empty)


def _updates_call() -> RecurrenceCall:
    return RecurrenceCall(
        recipe=RecurrenceRecipe(title="Updates", template=CreateTemplate.CHAT, labels={}),
        opening_message="/update-self",
        request_id="attempt-1",
        interrupt=False,
        account=None,
    )


def _runner_recording_its_steps(
    steps: list[tuple[Any, ...]], create_chat: Callable[[RecurrenceCall, ChatId], None]
) -> RecurrenceRunner:
    """A runner over a manager that only writes down what it is asked to do, whose every create settles as one
    that made nothing, and whose every undo finds nothing it cannot remove."""

    def discard_created_chat(chat_id: ChatId) -> bool:
        steps.append(("discard_created_chat", chat_id))
        return True

    return RecurrenceRunner.build(
        RecurrenceDeps(
            shutdown_event=ShutdownEvent.build_root(),
            create_chat=create_chat,
            wait_for_chat_creation=lambda chat_id: ChatCreationOutcome(is_created=False, error="mngr said no"),
            record_message_sent=lambda chat_id: steps.append(("record_message_sent", chat_id)),
            close_started=lambda key, request_id, chat_id, answer: steps.append(
                ("close_started", key, request_id, chat_id, answer)
            ),
            discard_created_chat=discard_created_chat,
            close_undone_first_call=lambda key, ending: steps.append(("close_undone_first_call", key, ending)),
            leave_first_call_in_flight=lambda key, ending: steps.append(("leave_first_call_in_flight", key, ending)),
        )
    )


def test_a_create_that_cannot_start_is_undone_and_answered_failed_with_its_reason() -> None:
    """A title no agent can be named after, or a folder that cannot be written, refuses the create before any
    ``mngr create`` runs. The key's entry is on disk by then, so the call is undone as a failed create is."""
    steps: list[tuple[Any, ...]] = []
    key = RecurringChatKey("update")
    chat_id = ChatId("agent-1f0e")

    def refuse_the_create(call: RecurrenceCall, chat_id: ChatId) -> None:
        raise AgentCreationError("Chat name '!!!' contains no usable characters")

    _runner_recording_its_steps(steps, refuse_the_create).create_recurring_chat(key, _updates_call(), chat_id)

    assert steps == [
        ("discard_created_chat", chat_id),
        (
            "close_undone_first_call",
            key,
            RecurrenceFailed(
                answer=FailedRecurrenceAnswer(
                    outcome=RecurrenceOutcome.FAILED, detail="Chat name '!!!' contains no usable characters"
                )
            ),
        ),
    ]


def test_a_call_cut_short_by_the_stop_raises_an_error_of_the_chat_apps_own() -> None:
    """Every error the chat app raises has its base, so that a caller can tell the chat app's errors from any other."""
    with pytest.raises(ChatAppError):
        raise RecurrenceInterruptedError("The chat app stopped while the recurrence was starting")
