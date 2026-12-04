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
from imbue.chat.recurring_chats import InMemoryRecurringChatsStore
from imbue.chat.recurring_chats import InvalidRecurringChatKeyError
from imbue.chat.recurring_chats import RECURRING_CHATS_FILENAME
from imbue.chat.recurring_chats import RecurrenceCallInFlight
from imbue.chat.recurring_chats import RecurrenceOutcome
from imbue.chat.recurring_chats import RecurrenceRecipe
from imbue.chat.recurring_chats import RecurringChatEntry
from imbue.chat.recurring_chats import RecurringChatKey
from imbue.chat.recurring_chats import RecurringChatsFile
from imbue.chat.recurring_chats import RecurringChatsWriteError
from imbue.chat.recurring_chats import StartedRecurrenceAnswer
from imbue.chat.recurring_chats import UnknownRecurringChatsVersionError
from imbue.chat.recurring_chats import UnreadableRecurringChatsError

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
    """A key's entry while its first call creates the chat (spec section 5.1, between steps 2 and 4)."""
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


def test_a_missing_file_reads_as_an_empty_file_of_version_1(tmp_path: Path) -> None:
    store = FileRecurringChatsStore(path=tmp_path / RECURRING_CHATS_FILENAME)

    assert store.read() == RecurringChatsFile(version=1, chats={})
    assert not (tmp_path / RECURRING_CHATS_FILENAME).exists()


def test_a_write_followed_by_a_read_returns_the_call_in_flight_with_every_field(tmp_path: Path) -> None:
    store = FileRecurringChatsStore(path=tmp_path / RECURRING_CHATS_FILENAME)
    written = RecurringChatsFile(chats={_DIGEST_KEY: _replacement_in_flight_entry()})

    store.write(written)

    assert FileRecurringChatsStore(path=tmp_path / RECURRING_CHATS_FILENAME).read() == written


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


def test_a_file_of_a_newer_version_is_neither_read_nor_overwritten(tmp_path: Path) -> None:
    """A newer file that happens to fit this build's models is still refused: its fields may mean something else."""
    path = tmp_path / RECURRING_CHATS_FILENAME
    newer = '{"version": 2, "chats": {}}'
    path.write_text(newer)
    store = FileRecurringChatsStore(path=path)

    with pytest.raises(UnknownRecurringChatsVersionError, match="version 2"):
        store.read()
    with pytest.raises(UnknownRecurringChatsVersionError, match="version 2"):
        store.write(RecurringChatsFile(chats={_UPDATE_KEY: _replacement_in_flight_entry()}))
    assert path.read_text() == newer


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


@pytest.mark.parametrize(
    "key",
    [
        pytest.param("update", id="update"),
        pytest.param("routine:morning-digest", id="routine"),
        pytest.param("routine:" + "a1_.-" * 24, id="128_characters"),
    ],
)
def test_a_key_of_lower_case_letters_digits_and_four_marks_is_accepted(key: str) -> None:
    assert RecurringChatKey(key) == key
    assert list(RecurringChatsFile.model_validate({"chats": {key: _replacement_in_flight_entry()}}).chats) == [key]


@pytest.mark.parametrize(
    "key",
    [
        pytest.param("", id="empty"),
        pytest.param("routine:" + "a1_.-" * 24 + "x", id="129_characters"),
        pytest.param("routine:Morning", id="upper_case"),
        pytest.param("routine/morning", id="slash"),
        pytest.param("routine morning", id="space"),
        pytest.param("routine%3Amorning", id="percent"),
        pytest.param("update\n", id="trailing_newline"),
    ],
)
def test_a_key_outside_the_syntax_is_refused(key: str) -> None:
    with pytest.raises(InvalidRecurringChatKeyError, match="key"):
        RecurringChatKey(key)
    with pytest.raises(ValidationError, match="key"):
        RecurringChatsFile.model_validate({"chats": {key: _replacement_in_flight_entry()}})


def test_an_entry_whose_first_call_is_in_flight_has_no_start() -> None:
    entry = _first_call_entry()

    with pytest.raises(ValidationError, match="recurrence 0"):
        entry.model_validate(
            {**entry.model_dump(), "started_at": datetime(2026, 11, 26, 9, 0, 4, tzinfo=timezone.utc)}
        )


def test_an_entry_at_recurrence_0_has_its_first_call_in_flight() -> None:
    entry = _first_call_entry()

    with pytest.raises(ValidationError, match="recurrence 0"):
        entry.model_validate({**entry.model_dump(), "in_flight": None})


@pytest.mark.parametrize("recurrence", [1, 42])
def test_an_entry_from_recurrence_1_on_has_started(recurrence: int) -> None:
    entry = _replacement_in_flight_entry()

    with pytest.raises(ValidationError, match=f"recurrence {recurrence}"):
        entry.model_validate({**entry.model_dump(), "recurrence": recurrence, "started_at": None})


def test_an_entry_with_a_negative_recurrence_is_refused() -> None:
    """With no start and nothing in flight, only the lower bound can refuse the entry."""
    entry = _first_call_entry()

    with pytest.raises(ValidationError, match="recurrence\n  Input should be greater than or equal to 0"):
        entry.model_validate({**entry.model_dump(), "recurrence": -1, "started_at": None, "in_flight": None})


def test_an_entry_keeps_at_most_64_abandoned_requests() -> None:
    entry = _replacement_in_flight_entry()
    request_ids = [f"toolu_{uuid4().hex}" for _ in range(65)]

    assert (
        len(entry.model_validate({**entry.model_dump(), "abandoned_requests": request_ids[:64]}).abandoned_requests)
        == 64
    )
    with pytest.raises(ValidationError, match="abandoned_requests"):
        entry.model_validate({**entry.model_dump(), "abandoned_requests": request_ids})


def test_two_keys_that_point_at_one_chat_are_refused() -> None:
    entry = _replacement_in_flight_entry()

    with pytest.raises(ValidationError, match=entry.chat_id):
        RecurringChatsFile(chats={_UPDATE_KEY: entry, _DIGEST_KEY: entry})


def test_the_key_that_points_at_a_chat_is_found_and_a_chat_no_key_points_at_has_none() -> None:
    update_entry, digest_entry = _replacement_in_flight_entry(), _first_call_entry()
    recurring_chats = RecurringChatsFile(chats={_UPDATE_KEY: update_entry, _DIGEST_KEY: digest_entry})

    assert recurring_chats.key_for_chat(update_entry.chat_id) == _UPDATE_KEY
    assert recurring_chats.key_for_chat(digest_entry.chat_id) == _DIGEST_KEY
    assert recurring_chats.key_for_chat(ChatId(_agent_id())) is None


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


def test_setting_an_entry_refuses_a_second_key_for_a_chat() -> None:
    update_entry = _replacement_in_flight_entry()
    recurring_chats = RecurringChatsFile(chats={_UPDATE_KEY: update_entry})

    with pytest.raises(ValidationError, match=update_entry.chat_id):
        recurring_chats.with_entry(_DIGEST_KEY, update_entry)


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


@pytest.mark.parametrize("outcome", ["refused", "invalid", ""])
def test_a_stored_answer_whose_outcome_is_neither_started_nor_failed_is_refused(outcome: str) -> None:
    with pytest.raises(ValidationError, match="outcome"):
        FinishedRecurrenceRequest.model_validate(
            {"request_id": uuid4().hex, "answer": {"outcome": outcome, "detail": "the chat is busy"}}
        )


@pytest.mark.parametrize("template", ["worker", "CHAT", ""])
def test_a_recipe_whose_template_is_neither_chat_nor_automation_is_refused(template: str) -> None:
    with pytest.raises(ValidationError, match="template"):
        RecurrenceRecipe.model_validate({"title": "Morning digest", "template": template, "labels": {}})


@pytest.mark.parametrize("template", [CreateTemplate.CHAT, CreateTemplate.AUTOMATION])
def test_a_recipe_takes_the_chat_and_the_automation_templates(template: CreateTemplate) -> None:
    recipe = RecurrenceRecipe.model_validate({"title": "Morning digest", "template": template.value, "labels": {}})

    assert recipe.template is template


def test_the_store_in_memory_starts_empty_and_reads_back_what_was_written() -> None:
    store = InMemoryRecurringChatsStore()
    written = RecurringChatsFile(chats={_UPDATE_KEY: _replacement_in_flight_entry(), _DIGEST_KEY: _first_call_entry()})

    assert store.read() == RecurringChatsFile(version=1, chats={})
    store.write(written)
    assert store.read() == written


def test_a_write_whose_directory_cannot_be_made_raises_the_write_error(tmp_path: Path) -> None:
    not_a_directory = tmp_path / "chat"
    not_a_directory.write_text("")
    store = FileRecurringChatsStore(path=not_a_directory / RECURRING_CHATS_FILENAME)

    with pytest.raises(RecurringChatsWriteError, match=str(not_a_directory)):
        store.write(RecurringChatsFile(chats={_UPDATE_KEY: _replacement_in_flight_entry()}))
    assert not_a_directory.read_text() == ""


def test_a_call_in_flight_always_says_whether_it_stopped_a_busy_recurrence() -> None:
    """A call committed after a restart answers from what the file kept, so the file cannot leave this out."""
    call = _call_in_flight(handoff_id=uuid4().hex).model_dump(mode="json")
    without_busy_replaced = {name: value for name, value in call.items() if name != "is_busy_replaced"}

    with pytest.raises(ValidationError, match="is_busy_replaced"):
        RecurrenceCallInFlight.model_validate(without_busy_replaced)


def test_a_call_in_flight_written_before_it_kept_abandoned_requests_or_a_failure_reads_as_holding_neither() -> None:
    """The pointer file stays version 1: a call written down without the two fields reads as one whose stop noted
    nothing pending and which has no failure to keep."""
    call = _call_in_flight(handoff_id=uuid4().hex).model_dump(mode="json")
    written_before = {name: value for name, value in call.items() if name not in ("abandoned_requests", "failure")}

    read = RecurrenceCallInFlight.model_validate(written_before)

    assert (read.abandoned_requests, read.failure) == ((), None)


def test_a_call_in_flight_written_with_an_interrupt_and_an_account_reads_without_them() -> None:
    """A build of this branch from before the two fields went wrote them into the file, where nothing read them: a
    file that still carries them reads, and is written back without them."""
    call = _call_in_flight(handoff_id=uuid4().hex)
    written_before = {**call.model_dump(mode="json"), "interrupt": True, "account": "account-2741"}

    read = RecurrenceCallInFlight.model_validate(written_before)

    assert read == call
    assert not {"interrupt", "account"}.intersection(read.model_dump(mode="json"))


@pytest.mark.parametrize(
    ("entry", "handoff_id"),
    [
        pytest.param(_first_call_entry(), uuid4().hex, id="creating_the_chat_with_a_replacement"),
        pytest.param(_replacement_in_flight_entry(), None, id="replacing_with_no_replacement"),
    ],
)
def test_a_call_in_flight_names_a_replacement_exactly_when_the_chat_exists(
    entry: RecurringChatEntry, handoff_id: str | None
) -> None:
    """The replacement's id is minted before either file is written, and a chat being created has no record."""
    assert entry.in_flight is not None
    call = {**entry.in_flight.model_dump(), "handoff_id": handoff_id}

    with pytest.raises(ValidationError, match="handoff_id"):
        entry.model_validate({**entry.model_dump(), "in_flight": call})


def test_a_started_answer_that_created_its_chat_opens_on_no_event() -> None:
    """A chat the call created has no boundary event before recurrence 1: the caller reads it from the start."""
    with pytest.raises(ValidationError, match="opening_event_id"):
        StartedRecurrenceAnswer(
            outcome=RecurrenceOutcome.STARTED,
            agent_id=_agent_id(),
            recurrence=1,
            is_chat_created=True,
            is_busy_replaced=False,
            opening_event_id=f"evt-{uuid4().hex}",
        )


def test_a_started_answer_that_replaced_its_chats_agent_opens_on_no_event_when_the_transcript_holds_no_switch() -> (
    None
):
    """A recurrence whose next agent no listed agent precedes has no switch event in the chat's transcript, and its
    answer names none."""
    answer = StartedRecurrenceAnswer(
        outcome=RecurrenceOutcome.STARTED,
        agent_id=_agent_id(),
        recurrence=2,
        is_chat_created=False,
        is_busy_replaced=False,
        opening_event_id=None,
    )

    assert answer.opening_event_id is None


@pytest.mark.parametrize(
    ("recurrence", "is_busy_replaced", "refused_field"),
    [
        pytest.param(2, False, "recurrence", id="created_at_recurrence_2"),
        pytest.param(1, True, "is_busy_replaced", id="created_over_a_busy_recurrence"),
    ],
)
def test_a_started_answer_that_created_the_chat_is_recurrence_1_and_replaced_nothing(
    recurrence: int, is_busy_replaced: bool, refused_field: str
) -> None:
    with pytest.raises(ValidationError, match=refused_field):
        StartedRecurrenceAnswer(
            outcome=RecurrenceOutcome.STARTED,
            agent_id=_agent_id(),
            recurrence=recurrence,
            is_chat_created=True,
            is_busy_replaced=is_busy_replaced,
            opening_event_id=None,
        )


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
