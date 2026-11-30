"""The recurring chats' pointer file: its models, the key's syntax, and the store that reads and writes it whole."""

import json
from pathlib import Path
from typing import Final

from imbue.chat.recurring_chats import FileRecurringChatsStore
from imbue.chat.recurring_chats import RECURRING_CHATS_FILENAME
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


def test_the_example_file_of_the_spec_parses_and_serializes_back_to_the_same_json() -> None:
    parsed = RecurringChatsFile.model_validate_json(_EXAMPLE_FILE)

    assert json.loads(parsed.model_dump_json()) == json.loads(_EXAMPLE_FILE)


def test_a_missing_file_reads_as_an_empty_file_of_version_1(tmp_path: Path) -> None:
    store = FileRecurringChatsStore(path=tmp_path / RECURRING_CHATS_FILENAME)

    assert store.read() == RecurringChatsFile(version=1, chats={})
    assert not (tmp_path / RECURRING_CHATS_FILENAME).exists()
