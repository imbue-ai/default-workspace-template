"""``opening_message_turn`` on the transcripts of the harnesses besides Claude that a recurring chat can run on: codex,
pi and antigravity (an account's lane names the harness, ``accounts.harness_for``).

Each transcript is what the harness's own parser makes of the records the harness writes for a typed message, in the
shape of real ones: codex's rollout lines as codex 0.146 and 0.154 wrote them (mngr_codex's captured rollouts), pi's
session record as pi writes it (``harnesses/pi_coding/testdata/session_simple.jsonl``), and agy's ``steps`` row,
encoded from the field map ``agy_transcript`` decodes, since no captured agy store holds a typed message.
"""

from collections.abc import Callable
from typing import Any
from typing import Final

import pytest

from imbue.chat.authors import AUTHOR_NAME_FIELD
from imbue.chat.authors import author_prefix
from imbue.chat.chat_handoffs import is_genuine_user_turn
from imbue.chat.chat_recurrences import opening_message_turn
from imbue.chat.harnesses.antigravity.agy_transcript import STEP_TYPE_USER_INPUT
from imbue.chat.harnesses.antigravity.agy_transcript import decode_step
from imbue.chat.harnesses.antigravity.session_parser import parse_step
from imbue.chat.harnesses.antigravity.testing import build_metadata
from imbue.chat.harnesses.antigravity.testing import build_step_payload
from imbue.chat.harnesses.antigravity.testing import len_field
from imbue.chat.harnesses.antigravity.testing import str_field
from imbue.chat.harnesses.codex.session_parser import parse_lines as parse_codex_line
from imbue.chat.harnesses.pi_coding.session_parser import parse_record as parse_pi_record

_TIMESTAMP: Final[str] = "2026-12-01T09:30:15.250Z"
_EPOCH_SECONDS: Final[int] = 1_796_117_415
_PLAIN_OPENING: Final[str] = "Remember this made-up word: zorblat. Answer with the word alone."
# A routine's opening leads with its skill's command; an update's puts a blank line between the command and its notes.
_SKILL_OPENING: Final[str] = (
    "/word-probe\n\nWhat made-up word were you asked to remember?\nAnswer with the word alone."
)
# agy's step status for a settled step, and the source of a message a person typed (``agy_transcript``).
_AGY_DONE: Final[int] = 3
_AGY_USER_EXPLICIT: Final[int] = 4


def _codex_events(lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    tool_names_by_call_id: dict[str, str] = {}
    return [event for line in lines for event in parse_codex_line(line, tool_names_by_call_id)]


def _codex_model_facing_turn(text: str) -> dict[str, Any]:
    """The ``response_item`` codex writes beside every user turn, which the parser does not show."""
    return {
        "timestamp": _TIMESTAMP,
        "type": "response_item",
        "payload": {
            "type": "message",
            "id": "msg_019fec66-c9df-7930-887c-3b6e96d5f1f9",
            "role": "user",
            "content": [{"type": "input_text", "text": text}],
            "internal_chat_message_metadata_passthrough": {"turn_id": "019fec66-c5a8-7320-bd45-5a63475e71bf"},
        },
    }


def codex_0146_transcript(text: str) -> list[dict[str, Any]]:
    """A user turn as codex 0.146 records it: the model-facing line, then an ``event_msg`` ``user_message``."""
    return _codex_events(
        [
            _codex_model_facing_turn(text),
            {
                "timestamp": _TIMESTAMP,
                "type": "event_msg",
                "payload": {
                    "type": "user_message",
                    "message": text,
                    "images": [],
                    "local_images": [],
                    "audio": [],
                    "local_audio": [],
                    "text_elements": [],
                },
            },
        ]
    )


def codex_0154_transcript(text: str) -> list[dict[str, Any]]:
    """A user turn as codex 0.154 records it: the model-facing line, then an ``item_completed`` ``UserMessage``
    carrying the id the chat app sent it under."""
    return _codex_events(
        [
            _codex_model_facing_turn(text),
            {
                "timestamp": _TIMESTAMP,
                "type": "event_msg",
                "payload": {
                    "type": "item_completed",
                    "thread_id": "01a09da5-ae18-7931-92fd-c23ef7ee3732",
                    "turn_id": "01a09da5-ae20-7541-b0ce-af592732f0ac",
                    "item": {
                        "type": "UserMessage",
                        "id": "01a09da5-b08d-75e3-81a8-864b2990c9ac",
                        "client_id": "recurrence-opening-0b7c",
                        "content": [{"type": "text", "text": text, "text_elements": []}],
                    },
                    "started_at_ms": 1_796_117_415_250,
                    "completed_at_ms": 1_796_117_415_250,
                },
            },
        ]
    )


def pi_transcript(text: str) -> list[dict[str, Any]]:
    """A user turn as pi records it in its session file: one ``message`` record whose message has the user's role."""
    return parse_pi_record(
        {
            "type": "message",
            "id": "ad8f4796",
            "parentId": "d7572caa",
            "timestamp": _TIMESTAMP,
            "message": {"role": "user", "content": [{"type": "text", "text": text}], "timestamp": 1_796_117_415_250},
        }
    )


def antigravity_transcript(text: str) -> list[dict[str, Any]]:
    """A user turn as agy stores it: a settled ``USER_INPUT`` step from the person, the text as its query."""
    payload = build_step_payload(
        build_metadata(_EPOCH_SECONDS, source=_AGY_USER_EXPLICIT), len_field(19, str_field(1, text))
    )
    return parse_step(decode_step("conv-1", 0, STEP_TYPE_USER_INPUT, _AGY_DONE, payload))


_TRANSCRIPT_OF_HARNESS: Final[dict[str, Callable[[str], list[dict[str, Any]]]]] = {
    "codex-0.146": codex_0146_transcript,
    "codex-0.154": codex_0154_transcript,
    "pi": pi_transcript,
    "antigravity": antigravity_transcript,
}


@pytest.mark.parametrize("harness", list(_TRANSCRIPT_OF_HARNESS))
@pytest.mark.parametrize("opening_message", [_PLAIN_OPENING, _SKILL_OPENING], ids=["plain", "skill-command"])
def test_an_opening_message_the_harness_recorded_as_a_turn_of_its_own_is_the_opening_taken(
    harness: str, opening_message: str
) -> None:
    """Spec section 5.2, step 7: each harness's parser keeps the text of a message the harness recorded as typed in
    the person's turn, a leading skill command and its blank line included, so the turn carries the opening's words.
    Whether agy records a line led by a command it does not know is not established here (the module's note)."""
    events = _TRANSCRIPT_OF_HARNESS[harness](opening_message)

    (turn,) = [event for event in events if event["type"] == "user_message"]
    assert opening_message_turn(events, opening_message) == turn


@pytest.mark.parametrize("harness", list(_TRANSCRIPT_OF_HARNESS))
def test_a_transcript_whose_only_turn_is_another_message_has_not_taken_the_opening(harness: str) -> None:
    """A person's turn is the opening taken only when its words are the opening's: the same skill command with other
    words after it is another message."""
    events = _TRANSCRIPT_OF_HARNESS[harness]("/word-probe\n\nWhat made-up word were you asked to forget?")

    assert opening_message_turn(events, _SKILL_OPENING) is None


@pytest.mark.parametrize("harness", list(_TRANSCRIPT_OF_HARNESS))
def test_a_participants_message_carrying_the_opening_words_behind_an_author_prefix_is_not_the_opening_taken(
    harness: str,
) -> None:
    """The chat app hands a recurrence's next agent its opening message as written, never behind the ``[from: <name>] ``
    prefix a send from someone other than the owner carries on these harnesses. Each harness keeps the prefix in the
    turn it records, so the same words sent by a participant are their own turn, not the opening."""
    events = _TRANSCRIPT_OF_HARNESS[harness](author_prefix("Alex") + _PLAIN_OPENING)

    (turn,) = [event for event in events if event["type"] == "user_message"]
    assert (is_genuine_user_turn(turn), turn[AUTHOR_NAME_FIELD]) == (True, "Alex")
    assert opening_message_turn(events, _PLAIN_OPENING) is None
