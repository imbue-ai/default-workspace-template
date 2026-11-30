"""The recurring chats' pointer file: its models, the key's syntax, and the store that reads and writes it whole."""

import json
from datetime import datetime
from datetime import timezone
from pathlib import Path
from typing import Final
from uuid import uuid4

from imbue.chat.primitives import ChatId
from imbue.chat.primitives import CreateTemplate
from imbue.chat.recurring_chats import FileRecurringChatsStore
from imbue.chat.recurring_chats import RECURRING_CHATS_FILENAME
from imbue.chat.recurring_chats import RecurrenceCallInFlight
from imbue.chat.recurring_chats import RecurrenceRecipe
from imbue.chat.recurring_chats import RecurringChatEntry
from imbue.chat.recurring_chats import RecurringChatsFile

# The example of spec section 11.1, with the started answer carrying every field it has.
_EXAMPLE_FILE: Final[str] = """
{
  "version": 1,
  "chats": {
    "routine:morning-digest": {
      "chat_id": "<chat id>",
      "recurrence": 42,
      "started_at": "2026-11-26T09:00:04Z",
      "last_request": {
        "request_id": "<id>",
        "answer": {
          "outcome": "started",
          "agent_id": "<agent id>",
          "recurrence": 42,
          "is_chat_created": false,
          "is_busy_replaced": false,
          "opening_event_id": "<event id>"
        }
      },
      "in_flight": null,
      "abandoned_requests": []
    }
  }
}
"""


def _agent_id() -> str:
    return f"agent-{uuid4().hex}"


def _call_in_flight(handoff_id: str | None) -> RecurrenceCallInFlight:
    return RecurrenceCallInFlight(
        request_id=uuid4().hex,
        handoff_id=handoff_id,
        next_agent_id=_agent_id(),
        recipe=RecurrenceRecipe(
            title="Morning digest",
            template=CreateTemplate.AUTOMATION,
            labels={"routine_id": "morning-digest", "routine_run": uuid4().hex},
        ),
        opening_message="Write today's digest.",
        account="account-2741",
        interrupt=True,
    )


def _replacement_in_flight_entry() -> RecurringChatEntry:
    """A key's entry while a call replaces its chat's third recurrence."""
    return RecurringChatEntry(
        chat_id=ChatId(_agent_id()),
        recurrence=3,
        started_at=datetime(2026, 11, 26, 9, 0, 4, tzinfo=timezone.utc),
        last_request=None,
        in_flight=_call_in_flight(handoff_id=uuid4().hex),
        abandoned_requests=("toolu_8364",),
    )


def test_the_example_file_of_the_spec_parses_and_serializes_back_to_the_same_json() -> None:
    parsed = RecurringChatsFile.model_validate_json(_EXAMPLE_FILE)

    assert json.loads(parsed.model_dump_json()) == json.loads(_EXAMPLE_FILE)


def test_a_missing_file_reads_as_an_empty_file_of_version_1(tmp_path: Path) -> None:
    store = FileRecurringChatsStore(path=tmp_path / RECURRING_CHATS_FILENAME)

    assert store.read() == RecurringChatsFile(version=1, chats={})
    assert not (tmp_path / RECURRING_CHATS_FILENAME).exists()


def test_a_write_followed_by_a_read_returns_the_call_in_flight_with_every_field(tmp_path: Path) -> None:
    store = FileRecurringChatsStore(path=tmp_path / RECURRING_CHATS_FILENAME)
    written = RecurringChatsFile(chats={"routine:morning-digest": _replacement_in_flight_entry()})

    store.write(written)

    assert FileRecurringChatsStore(path=tmp_path / RECURRING_CHATS_FILENAME).read() == written
