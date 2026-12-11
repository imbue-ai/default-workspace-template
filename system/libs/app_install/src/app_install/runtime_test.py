import os
import xmlrpc.client
from pathlib import Path

import pytest

from app_install.conftest import ChatAppStandIn
from app_install.errors import DevRepositoryError
from app_install.errors import PublishedNameTakenError
from app_install.errors import PublishError
from app_install.interfaces import FirstChatHandover
from app_install.interfaces import FirstChatHandoverResult
from app_install.runtime import CHAT_APP_FALLBACK_URL
from app_install.runtime import FIRST_CHAT_HANDOVER_PATH
from app_install.runtime import WorkspaceRuntime
from app_install.runtime import chat_app_url
from app_install.runtime import command_failure_line
from app_install.runtime import command_failure_text
from app_install.runtime import has_test_files
from app_install.testing import register_chat_app
from app_install.testing import write_workspace_file
from github_sync.testing import install_fake_latchkey
from supervisord_client.rpc import FAILED_FAULT
from supervisord_client.rpc import SUPERVISOR_SOCKET_ENV
from supervisord_client.testing import fake_supervisord

_SPAWN_ERROR_FAULT = 50

# A stand-in for latchkey that logs each request and answers GitHub's three calls of a publish: the creation
# with the content of the file beside it, the topics with the topic, and the settings with the repository.
_LATCHKEY_ANSWERING_A_PUBLISH = """\
directory="$(dirname "$0")"
printf '%s\\n' "$*" >> "$directory/requests"
case "$*" in
    *"-X POST https://api.github.com/user/repos"*) cat "$directory/creation.json" ;;
    *"-X PUT https://api.github.com/repos/octo/notes/topics"*) cat "$directory/topics.json" ;;
    *"-X PATCH https://api.github.com/repos/octo/notes"*) echo '{"name": "notes"}' ;;
    *) echo '{"message": "unexpected request"}' ;;
esac
"""


def _latchkey_answering_a_publish(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, creation: str, topics: str) -> Path:
    """Put the stand-in latchkey first on PATH; the file it logs its requests to."""
    bin_directory = tmp_path / "bin"
    install_fake_latchkey(bin_directory, _LATCHKEY_ANSWERING_A_PUBLISH)
    (bin_directory / "creation.json").write_text(creation)
    (bin_directory / "topics.json").write_text(topics)
    monkeypatch.setenv("PATH", f"{bin_directory}{os.pathsep}{os.environ['PATH']}")
    return bin_directory / "requests"


def test_a_published_repository_is_created_public_closed_to_outsiders_and_given_the_app_topic(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    requests = _latchkey_answering_a_publish(
        tmp_path,
        monkeypatch,
        '{"name": "notes", "owner": {"login": "octo"}, "private": false}',
        '{"names": ["imbue-studio-app"]}',
    )

    created = WorkspaceRuntime(repo_root=tmp_path).create_published_repository(
        "notes", "Keep short notes", is_private=False
    )

    assert created.model_dump() == {
        "url": "https://github.com/octo/notes",
        "lockdown_problem": "",
        "topic_problem": "",
    }
    creation, topic, lockdown = requests.read_text().splitlines()
    assert '"private": false' in creation and '"description": "Keep short notes"' in creation
    assert '{"names": ["imbue-studio-app"]}' in topic
    assert '"has_issues": false' in lockdown and '"pull_request_creation_policy": "collaborators_only"' in lockdown


def test_a_published_repository_is_created_private_when_asked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    requests = _latchkey_answering_a_publish(
        tmp_path,
        monkeypatch,
        '{"name": "notes", "owner": {"login": "octo"}, "private": true}',
        '{"names": ["imbue-studio-app"]}',
    )

    WorkspaceRuntime(repo_root=tmp_path).create_published_repository("notes", "Keep short notes", is_private=True)

    assert '"private": true' in requests.read_text().splitlines()[0]


# A stand-in for latchkey that logs each request and answers what GitHub says of one repository: the content of
# the file beside it.
_LATCHKEY_ANSWERING_FOR_ONE_REPOSITORY = """\
directory="$(dirname "$0")"
printf '%s\\n' "$*" >> "$directory/requests"
cat "$directory/repository.json"
"""


def _latchkey_answering_for_one_repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: str) -> Path:
    """Put the stand-in latchkey first on PATH; the file it logs its requests to."""
    bin_directory = tmp_path / "bin"
    install_fake_latchkey(bin_directory, _LATCHKEY_ANSWERING_FOR_ONE_REPOSITORY)
    (bin_directory / "repository.json").write_text(answer)
    monkeypatch.setenv("PATH", f"{bin_directory}{os.pathsep}{os.environ['PATH']}")
    return bin_directory / "requests"


def test_a_published_repository_is_made_public_or_the_refusal_is_raised(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    requests = _latchkey_answering_for_one_repository(tmp_path, monkeypatch, '{"name": "notes", "private": false}')
    runtime = WorkspaceRuntime(repo_root=tmp_path)

    runtime.make_published_repository_public("https://github.com/octo/notes")

    (request,) = requests.read_text().splitlines()
    assert "-X PATCH https://api.github.com/repos/octo/notes" in request and '{"private": false}' in request

    (tmp_path / "bin" / "repository.json").write_text('{"error": "request not permitted by the user"}')
    with pytest.raises(PublishError, match="octo/notes was not made public"):
        runtime.make_published_repository_public("https://github.com/octo/notes")


def test_a_dev_repository_is_created_private_and_closed_to_outsiders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    requests = _latchkey_answering_a_publish(
        tmp_path, monkeypatch, '{"name": "notes", "owner": {"login": "octo"}, "private": true}', "{}"
    )
    runtime = WorkspaceRuntime(repo_root=tmp_path)

    created = runtime.create_private_repository("notes", "Private development history of the notes app")

    assert created.model_dump() == {
        "url": "https://github.com/octo/notes",
        "lockdown_problem": "",
        "topic_problem": "",
    }
    creation, lockdown = requests.read_text().splitlines()
    assert '"private": true' in creation and '"name": "notes"' in creation
    assert '"has_issues": false' in lockdown and '"pull_request_creation_policy": "collaborators_only"' in lockdown

    (tmp_path / "bin" / "creation.json").write_text('{"errors": [{"message": "name already exists on this account"}]}')
    with pytest.raises(DevRepositoryError, match="name already exists"):
        runtime.create_private_repository("notes", "Private development history of the notes app")


def test_a_topic_that_is_not_set_is_a_problem_of_a_repository_that_was_created(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _latchkey_answering_a_publish(
        tmp_path,
        monkeypatch,
        '{"name": "notes", "owner": {"login": "octo"}, "private": false}',
        '{"message": "Not Found"}',
    )

    created = WorkspaceRuntime(repo_root=tmp_path).create_published_repository(
        "notes", "Keep short notes", is_private=False
    )

    assert created.url == "https://github.com/octo/notes"
    assert "the topic was not set" in created.topic_problem


def test_a_name_the_account_already_uses_is_told_apart_from_every_other_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    requests = _latchkey_answering_a_publish(
        tmp_path, monkeypatch, '{"errors": [{"message": "name already exists on this account"}]}', "{}"
    )
    runtime = WorkspaceRuntime(repo_root=tmp_path)

    with pytest.raises(PublishedNameTakenError, match="name already exists"):
        runtime.create_published_repository("notes", "Keep short notes", is_private=False)
    # Nothing is asked of a repository that was not created.
    assert len(requests.read_text().splitlines()) == 1

    (tmp_path / "bin" / "creation.json").write_text('{"error": "request not permitted by the user"}')
    with pytest.raises(PublishError, match="github-rest-api") as refused:
        runtime.create_published_repository("notes", "Keep short notes", is_private=False)
    assert not isinstance(refused.value, PublishedNameTakenError)


@pytest.mark.parametrize("test_file", ["src/notes/server_test.py", "test_notes_ratchets.py"])
def test_an_app_with_a_test_file_of_its_own_has_tests_to_run(tmp_path: Path, test_file: str) -> None:
    write_workspace_file(tmp_path, "src/notes/server.py")
    write_workspace_file(tmp_path, test_file)

    assert has_test_files(tmp_path)


def test_the_tests_of_the_packages_an_app_installs_are_not_its_own(tmp_path: Path) -> None:
    write_workspace_file(tmp_path, "src/notes/server.py")
    write_workspace_file(tmp_path, ".venv/lib/python3.12/site-packages/flask/test_flask.py")
    write_workspace_file(tmp_path, "frontend/node_modules/some-package/helper_test.py")

    assert not has_test_files(tmp_path)


# A loopback port nothing listens on, which refuses a connection at once.
_NOTHING_LISTENS_URL = "http://127.0.0.1:1"


def _impatient_runtime(repo_root: Path) -> WorkspaceRuntime:
    """A runtime that tries a chat app that is not ready once more, at once, and then gives up."""
    return WorkspaceRuntime(repo_root=repo_root, chat_app_wait_seconds=0.0, chat_app_retry_seconds=0.0)


def test_the_chat_app_is_found_through_its_registry_row_and_else_at_its_fixed_port(tmp_path: Path) -> None:
    unregistered = chat_app_url(tmp_path)
    register_chat_app(tmp_path, "http://127.0.0.1:8123/")

    assert unregistered == CHAT_APP_FALLBACK_URL
    assert chat_app_url(tmp_path) == "http://127.0.0.1:8123"


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (
            {"outcome": "taken", "chat_id": "agent-1"},
            FirstChatHandover(result=FirstChatHandoverResult.TAKEN, chat_id="agent-1"),
        ),
        ({"outcome": "kept", "chat_id": None}, FirstChatHandover(result=FirstChatHandoverResult.KEPT)),
        ({"outcome": "not_taken", "chat_id": None}, FirstChatHandover(result=FirstChatHandoverResult.NOT_TAKEN)),
    ],
)
def test_what_is_left_for_the_first_chat_is_posted_to_the_chat_app_and_its_answer_reported(
    answer: dict[str, object], expected: FirstChatHandover, tmp_path: Path, chat_app: ChatAppStandIn
) -> None:
    register_chat_app(tmp_path, chat_app.url)
    chat_app.answers = [(200, answer)]

    handover = _impatient_runtime(tmp_path).hand_over_to_first_chat("**Notes** is installed.", "/install-app the-url")

    assert handover == expected
    assert chat_app.posted == [
        (FIRST_CHAT_HANDOVER_PATH, {"turn_text": "**Notes** is installed.", "first_message": "/install-app the-url"})
    ]


def test_a_chat_app_that_is_not_ready_yet_is_asked_again(tmp_path: Path, chat_app: ChatAppStandIn) -> None:
    register_chat_app(tmp_path, chat_app.url)
    not_ready = (503, {"detail": "The chat app has not read its agent list from mngr yet; try again shortly."})
    chat_app.answers = [not_ready, not_ready, (200, {"outcome": "kept", "chat_id": None})]
    patient = WorkspaceRuntime(repo_root=tmp_path, chat_app_wait_seconds=30.0, chat_app_retry_seconds=0.0)

    handover = patient.hand_over_to_first_chat("a turn", "/install-app the-url")

    assert handover == FirstChatHandover(result=FirstChatHandoverResult.KEPT)
    assert len(chat_app.posted) == 3


def test_a_chat_app_that_stays_unready_or_does_not_listen_is_reported_as_unreachable(
    tmp_path: Path, chat_app: ChatAppStandIn
) -> None:
    unready_workspace = tmp_path / "unready"
    register_chat_app(unready_workspace, chat_app.url)
    chat_app.answers = [(503, {"detail": "not ready"})]
    silent_workspace = tmp_path / "silent"
    register_chat_app(silent_workspace, _NOTHING_LISTENS_URL)

    unready = _impatient_runtime(unready_workspace).hand_over_to_first_chat("a turn", "/install-app the-url")
    silent = _impatient_runtime(silent_workspace).hand_over_to_first_chat("a turn", "/install-app the-url")

    assert unready == FirstChatHandover(result=FirstChatHandoverResult.UNREACHABLE, detail="not ready")
    assert silent.result is FirstChatHandoverResult.UNREACHABLE
    assert silent.detail.startswith(f"could not connect to the chat app at {_NOTHING_LISTENS_URL}")


@pytest.mark.parametrize(
    ("answer", "detail"),
    [
        ((403, {"detail": "Only a program inside this workspace can call this."}), "Only a program inside"),
        ((404, None), "the chat app answered HTTP 404"),
        ((200, {"outcome": "something new"}), "the chat app answered HTTP 200"),
        ((200, ["not", "an", "object"]), "the chat app answered HTTP 200"),
    ],
)
def test_an_answer_the_installer_does_not_know_is_a_failed_handover_and_is_not_posted_again(
    answer: tuple[int, object], detail: str, tmp_path: Path, chat_app: ChatAppStandIn
) -> None:
    register_chat_app(tmp_path, chat_app.url)
    chat_app.answers = [answer]
    patient = WorkspaceRuntime(repo_root=tmp_path, chat_app_wait_seconds=30.0, chat_app_retry_seconds=0.0)

    handover = patient.hand_over_to_first_chat("a turn", "/install-app the-url")

    assert handover.result is FirstChatHandoverResult.FAILED
    assert handover.detail.startswith(detail)
    assert len(chat_app.posted) == 1


def test_a_failed_command_is_reported_by_what_it_printed_on_both_streams_ending_with_the_test_summary() -> None:
    uv_warning = (
        "warning: `VIRTUAL_ENV=/home/user/workspace/.venv` does not match the project environment path `.venv` "
        "and will be ignored; use `--active` to target the active environment instead"
    )
    pytest_output = (
        "".join(f"test_shell_modules.py::test_module_{index} PASSED\n" for index in range(400))
        + "=========================== short test summary info ===========================\n"
        + "FAILED test_shell_modules.py::test_the_contract_loads - FileNotFoundError: _static/app_contract.js\n"
        + "1 failed, 400 passed in 3.21s\n"
    )

    said = command_failure_text(["uv", "run", "--no-sync", "pytest"], 1, pytest_output, uv_warning + "\n")

    assert "FAILED test_shell_modules.py::test_the_contract_loads - FileNotFoundError" in said
    assert said.endswith("1 failed, 400 passed in 3.21s")
    assert len(said) < len(pytest_output)
    assert command_failure_text(["uv", "sync"], 2, "", "") == "`uv sync` exited 2"


def test_a_package_that_did_not_install_is_reported_by_the_last_error_line_not_the_last_progress_line() -> None:
    apt_progress = "Reading package lists...\nBuilding dependency tree...\nReading state information...\n"
    apt_error = "E: Unable to locate package notes-cli\n"

    reason = command_failure_line(["apt-get", "install", "-y", "notes-cli"], 100, apt_progress, apt_error)

    assert reason == "E: Unable to locate package notes-cli"
    assert command_failure_line(["npm", "install"], 1, "npm warn old\nnpm error 404\n", "") == "npm error 404"


def test_a_reload_applies_supervisords_reread_and_reports_a_gone_program_it_could_not_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, str]] = []

    def stop_group(name: str) -> list[dict[str, object]]:
        calls.append(("stop", name))
        return [{"name": name, "group": name, "status": FAILED_FAULT, "description": "FAILED"}]

    def add_group(name: str) -> bool:
        calls.append(("add", name))
        return True

    with fake_supervisord(
        reloadConfig=lambda: [[["notes"], [], ["digest"]]], stopProcessGroup=stop_group, addProcessGroup=add_group
    ) as sock:
        monkeypatch.setenv(SUPERVISOR_SOCKET_ENV, str(sock))
        failure = WorkspaceRuntime(repo_root=tmp_path).reload_programs()

    assert calls == [("stop", "digest"), ("add", "notes")]
    assert failure == "could not stop the programs of digest, so they were left running"


def test_a_restart_waits_for_each_program_to_start_and_goes_on_past_one_that_did_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started: list[tuple[str, bool]] = []

    def start_process(name: str, wait: bool) -> bool:
        started.append((name, wait))
        if name == "notes-indexer":
            raise xmlrpc.client.Fault(_SPAWN_ERROR_FAULT, "SPAWN_ERROR: notes-indexer")
        return True

    with fake_supervisord(
        getProcessInfo=lambda name: {"name": name, "statename": "STOPPED"}, startProcess=start_process
    ) as sock:
        monkeypatch.setenv(SUPERVISOR_SOCKET_ENV, str(sock))
        failure = WorkspaceRuntime(repo_root=tmp_path).restart_programs(["notes", "notes-indexer", "notes-mailer"])

    assert started == [("notes", True), ("notes-indexer", True), ("notes-mailer", True)]
    assert failure == "notes-indexer: supervisord refused startProcess: SPAWN_ERROR: notes-indexer"


def test_a_restart_stops_at_a_supervisord_it_cannot_reach(tmp_path: Path) -> None:
    failure = WorkspaceRuntime(repo_root=tmp_path).restart_programs(["notes", "notes-indexer"])

    assert failure is not None
    assert failure.startswith("notes: cannot reach supervisord at ")
    assert "notes-indexer" not in failure
