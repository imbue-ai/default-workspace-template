"""Tests for the secret-request store: the env file it writes is exactly what the wrapper
reads back, the request lifecycle, and the values' absence from everything observable."""

import json
import stat
import subprocess
import sys
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path

import pytest

from imbue.chat.secret_requests import InvalidSecretRequestError
from imbue.chat.secret_requests import SecretFileName
from imbue.chat.secret_requests import SecretFileWriteError
from imbue.chat.secret_requests import SecretRequest
from imbue.chat.secret_requests import SecretRequestId
from imbue.chat.secret_requests import SecretRequestNotPendingError
from imbue.chat.secret_requests import SecretRequestStatus
from imbue.chat.secret_requests import SecretRequestStore
from imbue.chat.secret_requests import SecretValuesMismatchError
from imbue.chat.secret_requests import SecretVariableName
from imbue.chat.secret_requests import UnknownSecretRequestError
from imbue.chat.secret_requests import env_variable_names
from imbue.chat.secret_requests import merge_env_text

# The wrapper the written file is read back through: the one reader that matters.
_WITH_SECRETS = Path(__file__).resolve().parents[4] / "scripts" / "with_secrets.py"

# Every shell-significant character at once, plus a newline and trailing whitespace.
_AWKWARD_VALUE = "it's $HOME `x` \\ a=b#c\nline two  "
_CHAT = "agent-00000000000000000000000000000001"
_OTHER_CHAT = "agent-00000000000000000000000000000002"
_FIRST_FILED_AT = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)


def _store(tmp_path: Path) -> SecretRequestStore:
    workspace = tmp_path / "workspace"
    return SecretRequestStore(
        requests_directory=workspace / "data" / ".apps" / "chat" / "secret-requests",
        secrets_directory=workspace / "data" / ".secrets",
    )


def _read_back_through_the_wrapper(env_file: Path, *names: str) -> dict[str, str | None]:
    reporter = "import json, os, sys; print(json.dumps({n: os.environ.get(n) for n in sys.argv[1:]}))"
    completed = subprocess.run(
        [sys.executable, str(_WITH_SECRETS), str(env_file), "--", sys.executable, "-c", reporter, *names],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


def test_a_submitted_value_round_trips_byte_for_byte_through_the_wrapper(tmp_path: Path) -> None:
    store = _store(tmp_path)
    filed = store.file_request(_CHAT, "svc", ["SVC_TOKEN", "SVC_URL"], "to call the widget API")
    stored = store.submit(filed.request.request_id, {"SVC_TOKEN": _AWKWARD_VALUE, "SVC_URL": "https://x.example/"})

    env_file = tmp_path / "workspace" / stored.env_path
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600
    assert _read_back_through_the_wrapper(env_file, "SVC_TOKEN", "SVC_URL") == {
        "SVC_TOKEN": _AWKWARD_VALUE,
        "SVC_URL": "https://x.example/",
    }
    assert stored.status is SecretRequestStatus.STORED


def test_a_submit_merges_into_an_existing_file_keeping_unrelated_entries_and_order(tmp_path: Path) -> None:
    store = _store(tmp_path)
    first = store.file_request(_CHAT, "svc", ["A", "B"], "first")
    store.submit(first.request.request_id, {"A": "1", "B": "2"})
    # A hand-written comment survives too; the merge keeps everything it does not replace.
    env_file = tmp_path / "workspace" / first.request.env_path
    env_file.write_text("# keep me\n" + env_file.read_text())

    second = store.file_request(_CHAT, "svc", ["B", "C"], "second")
    assert second.existing_variables == ("A", "B")
    assert second.overwrites == ("B",)
    store.submit(second.request.request_id, {"B": "two", "C": "3"})

    assert env_file.read_text() == "# keep me\nA='1'\nB='two'\nC='3'\n"
    assert _read_back_through_the_wrapper(env_file, "A", "B", "C") == {"A": "1", "B": "two", "C": "3"}


def test_a_multi_line_value_is_replaced_whole_on_a_later_merge() -> None:
    existing = "A='one\ntwo'\nB='x'\n"
    assert env_variable_names(existing) == ("A", "B")
    assert merge_env_text(existing, {"A": "flat"}) == "A='flat'\nB='x'\n"


def test_a_second_pending_request_for_the_same_file_supersedes_the_first(tmp_path: Path) -> None:
    store = _store(tmp_path)
    first = store.file_request(_CHAT, "svc", ["A"], "first")
    other_file = store.file_request(_CHAT, "other", ["A"], "another file")
    second = store.file_request("agent-00000000000000000000000000000002", "svc", ["A"], "second")

    assert [request.request_id for request in second.superseded] == [first.request.request_id]
    superseded = store.get(first.request.request_id)
    assert superseded is not None
    assert superseded.status is SecretRequestStatus.SUPERSEDED
    assert superseded.superseded_by == second.request.request_id
    # A pending request for another file is untouched.
    untouched = store.get(other_file.request.request_id)
    assert untouched is not None and untouched.status is SecretRequestStatus.PENDING
    with pytest.raises(SecretRequestNotPendingError):
        store.submit(first.request.request_id, {"A": "1"})


def test_a_decline_records_the_note_and_writes_no_file(tmp_path: Path) -> None:
    store = _store(tmp_path)
    filed = store.file_request(_CHAT, "svc", ["A"], "why")
    declined = store.decline(filed.request.request_id, "not now")
    assert declined.status is SecretRequestStatus.DECLINED
    assert declined.note == "not now"
    assert not (tmp_path / "workspace" / declined.env_path).exists()
    with pytest.raises(SecretRequestNotPendingError):
        store.decline(filed.request.request_id, None)


def test_requests_survive_a_new_store_over_the_same_directory(tmp_path: Path) -> None:
    filed = _store(tmp_path).file_request(_CHAT, "svc", ["A"], "why")
    reopened = _store(tmp_path).get(filed.request.request_id)
    assert reopened is not None
    assert reopened.status is SecretRequestStatus.PENDING
    assert reopened.variables == ("A",)


def test_a_submit_must_name_exactly_the_requested_variables(tmp_path: Path) -> None:
    store = _store(tmp_path)
    filed = store.file_request(_CHAT, "svc", ["A", "B"], "why")
    with pytest.raises(SecretValuesMismatchError):
        store.submit(filed.request.request_id, {"A": "1"})
    with pytest.raises(SecretValuesMismatchError):
        store.submit(filed.request.request_id, {"A": "1", "B": ""})
    with pytest.raises(UnknownSecretRequestError):
        store.submit("secret-00000000000000000000000000000000", {"A": "1"})
    assert store.get("not-an-id") is None


@pytest.mark.parametrize(
    ("file", "variables", "rationale"),
    [
        ("../etc", ["A"], "why"),
        ("Svc", ["A"], "why"),
        ("svc", [], "why"),
        ("svc", ["1A"], "why"),
        ("svc", ["A", "A"], "why"),
        ("svc", ["A"], "   "),
        # `$` also matches before a trailing newline, so the anchors are not enough
        # on their own: a name ending in one would become a path, or an env line,
        # that nothing downstream can read.
        ("svc\n", ["A"], "why"),
        ("svc", ["A\n"], "why"),
    ],
)
def test_malformed_filings_are_refused(tmp_path: Path, file: str, variables: list[str], rationale: str) -> None:
    with pytest.raises(InvalidSecretRequestError):
        _store(tmp_path).file_request(_CHAT, file, variables, rationale)


def test_the_value_appears_nowhere_but_the_env_file(tmp_path: Path, loguru_records: list[str]) -> None:
    store = _store(tmp_path)
    filed = store.file_request(_CHAT, "svc", ["A"], "why")
    value = "hunter2-" + "z" * 24
    store.submit(filed.request.request_id, {"A": value})
    record = (
        tmp_path / "workspace" / "data" / ".apps" / "chat" / "secret-requests" / f"{filed.request.request_id}.json"
    ).read_text()
    assert value not in record
    assert all(value not in line for line in loguru_records)


def test_a_failed_env_write_leaves_no_temporary_copy_of_the_values(tmp_path: Path) -> None:
    # The temporary already holds every value by the time the rename runs, so a failure
    # there must not leave it beside the real file. A directory in the env file's place
    # is the cheapest way to make the rename fail.
    store = _store(tmp_path)
    filed = store.file_request(_CHAT, "svc", ["A"], "why")
    secrets_directory = tmp_path / "workspace" / "data" / ".secrets"
    (secrets_directory / "svc.env" / "occupied").mkdir(parents=True)

    with pytest.raises(SecretFileWriteError):
        store.submit(filed.request.request_id, {"A": "hunter2"})

    assert [entry.name for entry in secrets_directory.iterdir()] == ["svc.env"]


def _write_request_record(
    store: SecretRequestStore,
    chat_id: str,
    status: SecretRequestStatus,
    minutes_after_the_first_filing: int,
    # Every digit of the id's hex part, which sets where the record's file sorts by name.
    id_digit: str,
) -> SecretRequest:
    """A request record on disk as the store writes one."""
    request = SecretRequest(
        request_id=SecretRequestId(f"secret-{id_digit * 32}"),
        chat_id=chat_id,
        file=SecretFileName("svc"),
        variables=(SecretVariableName("A"),),
        rationale="why",
        status=status,
        filed_at=_FIRST_FILED_AT + timedelta(minutes=minutes_after_the_first_filing),
    )
    store.requests_directory.mkdir(parents=True, exist_ok=True)
    (store.requests_directory / f"{request.request_id}.json").write_text(request.model_dump_json(), encoding="utf-8")
    return request


def test_a_chats_pending_requests_are_its_own_pending_ones_oldest_first(tmp_path: Path) -> None:
    store = _store(tmp_path)
    # By name the pending files sort 0, 8, f: neither the order they were filed in nor its reverse.
    second = _write_request_record(store, _CHAT, SecretRequestStatus.PENDING, 2, id_digit="0")
    first = _write_request_record(store, _CHAT, SecretRequestStatus.PENDING, 1, id_digit="8")
    third = _write_request_record(store, _CHAT, SecretRequestStatus.PENDING, 6, id_digit="f")
    _write_request_record(store, _CHAT, SecretRequestStatus.STORED, 3, id_digit="5")
    _write_request_record(store, _CHAT, SecretRequestStatus.DECLINED, 4, id_digit="6")
    _write_request_record(store, _CHAT, SecretRequestStatus.SUPERSEDED, 5, id_digit="7")
    _write_request_record(store, _OTHER_CHAT, SecretRequestStatus.PENDING, 0, id_digit="4")
    (store.requests_directory / f"secret-{'9' * 32}.json").write_text("{not a record", encoding="utf-8")

    assert store.pending_requests(_CHAT) == (first, second, third)


def test_a_store_that_has_filed_nothing_has_no_pending_requests(tmp_path: Path) -> None:
    store = _store(tmp_path)

    assert store.pending_requests(_CHAT) == ()
    assert not store.requests_directory.exists()
