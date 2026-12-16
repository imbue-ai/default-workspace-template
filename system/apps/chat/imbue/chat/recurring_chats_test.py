"""The recurring chats' pointer file: its models, the key's syntax, and the store that reads and writes it whole."""

import json
import subprocess
import sys
from datetime import datetime
from datetime import timezone
from pathlib import Path
from typing import Final
from uuid import uuid4

import pytest
from pydantic import ValidationError

from imbue.chat.primitives import ChatId
from imbue.chat.primitives import CreateTemplate
from imbue.chat.recurring_chats import FailedRecurrenceAnswer
from imbue.chat.recurring_chats import FileRecurringChatsStore
from imbue.chat.recurring_chats import FinishedRecurrenceRequest
from imbue.chat.recurring_chats import RECURRING_CHATS_FILENAME
from imbue.chat.recurring_chats import RecurrenceCallInFlight
from imbue.chat.recurring_chats import RecurrenceOutcome
from imbue.chat.recurring_chats import RecurrenceRecipe
from imbue.chat.recurring_chats import RecurringChatEntry
from imbue.chat.recurring_chats import RecurringChatKey
from imbue.chat.recurring_chats import RecurringChatsFile
from imbue.chat.recurring_chats import StartedRecurrenceAnswer
from imbue.chat.recurring_chats import UnreadableRecurringChatsError

# The pointer file's example, with the started answer carrying every field it has.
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
          "opening_event_id": "<event id>",
          "name": "Morning-digest",
          "display_name": "Morning digest"
        }
      },
      "in_flight": null,
      "abandoned_requests": []
    }
  }
}
"""

# A file-size limit lets the store make its temporary file but not write all of it: a stand-in for a full disk.
# It binds the whole process, so the write runs in a child of its own, which exits 0 when the store raised its
# write error.
_WRITE_UNDER_A_FILE_SIZE_LIMIT: Final[str] = """
import resource
import signal
import sys
from pathlib import Path

from imbue.chat.recurring_chats import FileRecurringChatsStore
from imbue.chat.recurring_chats import RecurringChatsFile
from imbue.chat.recurring_chats import RecurringChatsWriteError

recurring_chats = RecurringChatsFile.model_validate_json(sys.argv[2])
signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
resource.setrlimit(resource.RLIMIT_FSIZE, (int(sys.argv[3]), resource.getrlimit(resource.RLIMIT_FSIZE)[1]))
try:
    FileRecurringChatsStore(path=Path(sys.argv[1])).write(recurring_chats)
except RecurringChatsWriteError:
    raise SystemExit(0)
raise SystemExit(3)
"""
_FILE_SIZE_LIMIT_BYTES: Final[int] = 97
# An audit hook sees every rename onto the file, wherever the store made the temporary file it renames. A hook cannot
# be removed, so the two writes run in a child of their own, which writes each such rename's source to a result file.
_RENAME_SOURCES_OF_TWO_WRITES: Final[str] = """
import json
import os
import sys
from pathlib import Path

from imbue.chat.recurring_chats import FileRecurringChatsStore
from imbue.chat.recurring_chats import RecurringChatsFile

path = Path(sys.argv[1])
recurring_chats = RecurringChatsFile.model_validate_json(sys.argv[2])
sources = []


def record_renames_onto_the_file(event, args):
    if event == "os.rename" and os.fsdecode(args[1]) == str(path):
        sources.append(os.fsdecode(args[0]))


sys.addaudithook(record_renames_onto_the_file)
FileRecurringChatsStore(path=path).write(recurring_chats)
FileRecurringChatsStore(path=path).write(recurring_chats)
Path(sys.argv[3]).write_text(json.dumps(sources))
"""
_UPDATE_KEY: Final[RecurringChatKey] = RecurringChatKey("update")
_DIGEST_KEY: Final[RecurringChatKey] = RecurringChatKey("routine:morning-digest")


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
        is_busy_replaced=True,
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


def _first_call_entry() -> RecurringChatEntry:
    """A key's entry while its first call creates the chat."""
    return RecurringChatEntry(
        chat_id=ChatId(_agent_id()),
        recurrence=0,
        started_at=None,
        last_request=None,
        in_flight=_call_in_flight(handoff_id=None),
        abandoned_requests=(),
    )


def test_the_example_file_of_the_spec_parses_and_serializes_back_to_the_same_json() -> None:
    parsed = RecurringChatsFile.model_validate_json(_EXAMPLE_FILE)

    assert json.loads(parsed.model_dump_json()) == json.loads(_EXAMPLE_FILE)


def test_the_file_the_store_writes_is_the_example_file_of_the_spec_key_for_key(tmp_path: Path) -> None:
    """A later build reads the file on disk, so the names are compared there, not in what this build reads back."""
    path = tmp_path / RECURRING_CHATS_FILENAME

    FileRecurringChatsStore(path=path).write(RecurringChatsFile.model_validate_json(_EXAMPLE_FILE))

    assert json.loads(path.read_text(encoding="utf-8")) == json.loads(_EXAMPLE_FILE)


def test_a_write_that_fails_part_way_leaves_the_earlier_file_and_no_temporary_file(tmp_path: Path) -> None:
    path = tmp_path / RECURRING_CHATS_FILENAME
    FileRecurringChatsStore(path=path).write(RecurringChatsFile(chats={_UPDATE_KEY: _replacement_in_flight_entry()}))
    earlier_bytes = path.read_bytes()
    larger = RecurringChatsFile(
        chats={_UPDATE_KEY: _replacement_in_flight_entry(), _DIGEST_KEY: _replacement_in_flight_entry()}
    )

    result = subprocess.run(
        [
            sys.executable,
            "-c",
            _WRITE_UNDER_A_FILE_SIZE_LIMIT,
            str(path),
            larger.model_dump_json(),
            str(_FILE_SIZE_LIMIT_BYTES),
        ],
        capture_output=True,
        text=True,
        timeout=8,
    )

    assert result.returncode == 0, result.stderr
    assert path.read_bytes() == earlier_bytes
    assert [child.name for child in tmp_path.iterdir()] == [RECURRING_CHATS_FILENAME]


@pytest.mark.parametrize(
    "unreadable",
    [
        pytest.param('{"version": 1, "chats": {', id="not_json"),
        pytest.param('{"version": 1, "chats": {}, "owner": "routines"}', id="unknown_field"),
        pytest.param(
            '{"version": 1, "chats": {"update": {"chat_id": "agent-6105", "recurrence": 2, '
            '"started_at": "2026-11-26T09:00:04Z", "last_request": null, "in_flight": null, '
            '"abandoned_requests": [], "pinned": true}}}',
            id="unknown_field_in_an_entry",
        ),
        pytest.param('[{"version": 1}]', id="not_an_object"),
        pytest.param('{"chats": {}}', id="no_version"),
        pytest.param('{"version": "1", "chats": {}}', id="version_not_a_number"),
        pytest.param('{"version": 0, "chats": {}}', id="version_never_written"),
    ],
)
def test_a_file_that_does_not_fit_is_not_read_as_empty_and_not_replaced(tmp_path: Path, unreadable: str) -> None:
    """Read as empty, it would make the next call create a second chat for a key the chat app could not read."""
    path = tmp_path / RECURRING_CHATS_FILENAME
    path.write_text(unreadable)
    store = FileRecurringChatsStore(path=path)

    with pytest.raises(UnreadableRecurringChatsError, match=str(path)):
        store.read()
    with pytest.raises(UnreadableRecurringChatsError, match=str(path)):
        store.write(RecurringChatsFile(chats={_UPDATE_KEY: _replacement_in_flight_entry()}))
    assert path.read_text() == unreadable


def test_a_file_that_cannot_be_opened_is_not_read_as_empty_and_not_replaced(tmp_path: Path) -> None:
    path = tmp_path / RECURRING_CHATS_FILENAME
    path.mkdir()
    store = FileRecurringChatsStore(path=path)

    with pytest.raises(UnreadableRecurringChatsError, match=str(path)):
        store.read()
    with pytest.raises(UnreadableRecurringChatsError, match=str(path)):
        store.write(RecurringChatsFile(chats={_UPDATE_KEY: _replacement_in_flight_entry()}))
    assert path.is_dir() and list(path.iterdir()) == []


def test_a_file_that_is_not_utf_8_is_not_read_as_empty_and_not_replaced(tmp_path: Path) -> None:
    path = tmp_path / RECURRING_CHATS_FILENAME
    not_utf_8 = b'{"version": 1, "chats": {"\xff": null}}'
    path.write_bytes(not_utf_8)
    store = FileRecurringChatsStore(path=path)

    with pytest.raises(UnreadableRecurringChatsError, match=str(path)):
        store.read()
    with pytest.raises(UnreadableRecurringChatsError, match=str(path)):
        store.write(RecurringChatsFile(chats={_UPDATE_KEY: _replacement_in_flight_entry()}))
    assert path.read_bytes() == not_utf_8


def test_setting_an_entry_adds_a_new_key_or_replaces_an_existing_one_and_leaves_the_others() -> None:
    update_entry, digest_entry = _replacement_in_flight_entry(), _first_call_entry()
    recurring_chats = RecurringChatsFile(chats={_UPDATE_KEY: update_entry})
    started_digest_entry = digest_entry.model_validate(
        {**digest_entry.model_dump(), "recurrence": 1, "started_at": datetime.now(timezone.utc), "in_flight": None}
    )

    with_digest = recurring_chats.with_entry(_DIGEST_KEY, digest_entry)
    with_digest_started = with_digest.with_entry(_DIGEST_KEY, started_digest_entry)

    assert with_digest.chats == {_UPDATE_KEY: update_entry, _DIGEST_KEY: digest_entry}
    assert with_digest_started.chats == {_UPDATE_KEY: update_entry, _DIGEST_KEY: started_digest_entry}
    assert recurring_chats.chats == {_UPDATE_KEY: update_entry}


def test_removing_a_key_drops_its_entry_alone_and_a_key_with_no_entry_changes_nothing() -> None:
    update_entry, digest_entry = _replacement_in_flight_entry(), _first_call_entry()
    recurring_chats = RecurringChatsFile(chats={_UPDATE_KEY: update_entry, _DIGEST_KEY: digest_entry})

    without_digest = recurring_chats.without_key(_DIGEST_KEY)

    assert without_digest.chats == {_UPDATE_KEY: update_entry}
    assert without_digest.without_key(_DIGEST_KEY) == without_digest
    assert recurring_chats.chats == {_UPDATE_KEY: update_entry, _DIGEST_KEY: digest_entry}


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(
            StartedRecurrenceAnswer(
                outcome=RecurrenceOutcome.STARTED,
                agent_id=_agent_id(),
                recurrence=1,
                is_chat_created=True,
                is_busy_replaced=False,
                opening_event_id=None,
            ),
            id="started_creating_the_chat",
        ),
        pytest.param(
            StartedRecurrenceAnswer(
                outcome=RecurrenceOutcome.STARTED,
                agent_id=_agent_id(),
                recurrence=7,
                is_chat_created=False,
                is_busy_replaced=True,
                opening_event_id=f"evt-{uuid4().hex}",
            ),
            id="started_replacing_a_busy_recurrence",
        ),
        pytest.param(
            FailedRecurrenceAnswer(outcome=RecurrenceOutcome.FAILED, detail="mngr create exited 1"), id="failed"
        ),
    ],
)
def test_each_shape_of_a_stored_answer_round_trips(
    tmp_path: Path, answer: StartedRecurrenceAnswer | FailedRecurrenceAnswer
) -> None:
    entry = _replacement_in_flight_entry()
    finished = FinishedRecurrenceRequest(request_id=uuid4().hex, answer=answer)
    written = RecurringChatsFile(
        chats={_UPDATE_KEY: entry.model_validate({**entry.model_dump(), "last_request": finished})}
    )
    store = FileRecurringChatsStore(path=tmp_path / RECURRING_CHATS_FILENAME)

    store.write(written)

    assert store.read() == written
    assert store.read().chats[_UPDATE_KEY].last_request == finished


def test_each_write_renames_a_temporary_file_of_its_own_from_beside_the_file(tmp_path: Path) -> None:
    """A rename is atomic, and certain to work, only within one filesystem."""
    path = tmp_path / "chat" / RECURRING_CHATS_FILENAME
    result_path = tmp_path / "rename_sources.json"
    recurring_chats = RecurringChatsFile(chats={_UPDATE_KEY: _replacement_in_flight_entry()})

    result = subprocess.run(
        [
            sys.executable,
            "-c",
            _RENAME_SOURCES_OF_TWO_WRITES,
            str(path),
            recurring_chats.model_dump_json(),
            str(result_path),
        ],
        capture_output=True,
        text=True,
        timeout=8,
    )

    assert result.returncode == 0, result.stderr
    first_source, second_source = json.loads(result_path.read_text())
    assert Path(first_source).parent == path.parent and Path(second_source).parent == path.parent
    assert first_source != second_source
    assert [child.name for child in path.parent.iterdir()] == [RECURRING_CHATS_FILENAME]


def test_a_recipe_naming_the_worker_template_does_not_validate() -> None:
    """A worker's template is built only for a handoff's successor; a routine's recurrence cannot ask for it."""
    with pytest.raises(ValidationError, match="not 'worker'"):
        RecurrenceRecipe.model_validate({"title": "Morning digest", "template": "worker", "labels": {}})
