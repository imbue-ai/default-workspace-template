"""A skill routine's run, twice, against the chat app's real process and a real Claude harness.

The runner calls the chat app's route as it does in a workspace, through ``HttpChatApp`` and the app registry. The
chat app is its own process (``imbue.chat.main``), creating and replacing the routine's agents through a real
``mngr`` on a private tmux server under an isolated host dir, with the pinned ``claude``. Only the model is a
stand-in (the chat app's ``MadeUpWordModel``), which names the made-up word exactly when the request it answers
carries it. The skill's text changes between the two runs, as a routine's skill may: the first run gives the agent
the word, the second asks for it, so the second run's agent names the word if and only if something of the first
run reached it.

Marked ``real_claude`` as well: it runs the pinned ``claude``, and skips where that, ``mngr``, ``tmux`` or ``git``
is missing, as the chat app's real-harness tests do.
"""

import json
import os
import subprocess
import sys
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from typing import Final
from uuid import uuid4

import httpx
import pytest

from imbue.chat.accounts import commit_account
from imbue.chat.accounts import mint_account_dir
from imbue.chat.agent_discovery import discover_agents
from imbue.chat.testing import MADE_UP_WORD_FIRST_ASK
from imbue.chat.testing import MADE_UP_WORD_SECOND_ASK
from imbue.chat.testing import MADE_UP_WORD_UNKNOWN_ANSWER
from imbue.chat.testing import MadeUpWordModel
from imbue.chat.testing import StandInAnthropicApi
from imbue.chat.testing import destroy_every_listed_agent
from imbue.chat.testing import environment_without_own_agent_identity
from imbue.chat.testing import keep_isolated_mngr_out_of_the_keychain
from imbue.chat.testing import make_workspace_checkout
from imbue.chat.testing import prepare_stand_in_claude_profile
from imbue.chat.testing import private_tmux_server
from imbue.chat.testing import skip_unless_real_claude_agent_can_start
from imbue.chat.testing import write_project_config_for_pytest
from imbue.mngr.utils.polling import wait_for
from imbue.system_interface.testing import find_free_port
from routines.chat_app import HttpChatApp
from routines.clock import SystemClock
from routines.definitions import FileDefinitionStore
from routines.ledger import FileLedger
from routines.mock_notifier_test import RecordingNotifier
from routines.paths import RoutinesPaths
from routines.primitives import RoutineId
from routines.primitives import RunOutcome
from routines.primitives import RunTrigger
from routines.runner import Runner
from routines.state import FileStateStore
from routines.testing import update_watch_of

pytestmark = [pytest.mark.acceptance, pytest.mark.real_claude]

_STAND_IN_API_KEY: Final[str] = "sk-ant-api03-stand-in-skill-runs"
_SKILL: Final[str] = "word-probe"
_ROUTINE_ID: Final[RoutineId] = RoutineId("word-probe")
_SKILL_PATH: Final[str] = f".claude/skills/{_SKILL}/SKILL.md"
_CHAT_APP_START_SECONDS: Final[float] = 120.0


def _skill_text(instruction: str) -> str:
    return f"---\nname: {_SKILL}\ndescription: Answers about a made-up word.\n---\n\n{instruction}\n"


def _commit_skill(workspace: Path, instruction: str) -> None:
    (workspace / _SKILL_PATH).write_text(_skill_text(instruction))
    git_env = {**os.environ, "GIT_AUTHOR_NAME": "test", "GIT_AUTHOR_EMAIL": "test@test.com"}
    git_env.update({"GIT_COMMITTER_NAME": "test", "GIT_COMMITTER_EMAIL": "test@test.com"})
    subprocess.run(["git", "-C", str(workspace), "add", _SKILL_PATH], check=True, timeout=30)
    subprocess.run(["git", "-C", str(workspace), "commit", "-q", "-m", "skill"], check=True, env=git_env, timeout=30)


def _is_answering_recurrence_calls(chat_url: str) -> bool:
    """Whether the chat app has read mngr's agents: before that its recurring chats' routes answer 503."""
    try:
        response = httpx.get(f"{chat_url}/api/recurring-chats/routine:{_ROUTINE_ID}", timeout=5)
    except httpx.HTTPError:
        return False
    return response.status_code != 503


@contextmanager
def _chat_app_process(workspace: Path, log_path: Path) -> Generator[str, None, None]:
    """The chat app's own process, run from the workspace as supervisord runs it; yields its URL once it answers.

    Stopped with SIGTERM, which its handler turns into a clean shutdown, and killed if that does not end it.
    """
    port = find_free_port()
    environment = environment_without_own_agent_identity()
    environment.update({"CHAT_HOST": "127.0.0.1", "CHAT_PORT": str(port), "MNGR_AGENT_WORK_DIR": str(workspace)})
    chat_url = f"http://127.0.0.1:{port}"
    with log_path.open("wb") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "imbue.chat.main", "--no-register"],
            cwd=workspace,
            env=environment,
            stdout=log,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
        )
    try:
        wait_for(
            lambda: process.poll() is not None or _is_answering_recurrence_calls(chat_url),
            timeout=_CHAT_APP_START_SECONDS,
            poll_interval=0.5,
            error_message=f"the chat app never answered:\n{log_path.read_text()[-4000:]}",
        )
        assert process.poll() is None, f"the chat app exited:\n{log_path.read_text()[-4000:]}"
        yield chat_url
    finally:
        process.terminate()
        try:
            process.wait(timeout=60)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=30)


def _events(chat_url: str, chat_id: str) -> list[dict[str, Any]]:
    response = httpx.get(f"{chat_url}/api/chats/{chat_id}/events?limit=1000", timeout=30)
    assert response.status_code == 200, response.text
    return response.json()["events"]


def _assistant_texts(events: list[dict[str, Any]], agent_id: str) -> list[str]:
    return [
        event["text"] for event in events if event["type"] == "assistant_message" and event.get("agent_id") == agent_id
    ]


@pytest.mark.timeout(1500, func_only=False)
def test_a_skill_routines_second_run_answers_its_own_skill_knowing_nothing_of_the_first_run(
    git_paths: RoutinesPaths,
    definitions: FileDefinitionStore,
    states: FileStateStore,
    ledger: FileLedger,
    notifier: RecordingNotifier,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    skip_unless_real_claude_agent_can_start()
    word = f"zorblat{uuid4().hex}"
    workspace = tmp_path / "workspace-checkout"
    make_workspace_checkout(workspace, ((_SKILL_PATH, _skill_text("placeholder")),))
    host_dir = tmp_path / "mngr-host"
    project_config_dir = tmp_path / "mngr-project-config"
    registry_path = tmp_path / "apps.toml"
    for name, value in (
        ("MNGR_HOST_DIR", host_dir),
        ("MNGR_PROJECT_CONFIG_DIR", project_config_dir),
        ("MINDS_ACCOUNTS_ROOT", tmp_path / "accounts"),
        ("MINDS_APPS_FILE", tmp_path / "chat-app-registry.toml"),
    ):
        monkeypatch.setenv(name, str(value))
    monkeypatch.setenv("MINDS_WORKSPACE_SERVER_URL", "http://127.0.0.1:1")
    # mngr approves the key it finds in its own environment, so claude asks nothing about it.
    monkeypatch.setenv("ANTHROPIC_API_KEY", _STAND_IN_API_KEY)
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    (git_paths.definitions_dir / f"{_ROUTINE_ID}.toml").write_text(
        f'title = "Word probe"\nwhat = "Answers about a made-up word."\nevery = "1d"\nskill = "{_SKILL}"\n'
        'timeout = "10m"\n'
    )
    with StandInAnthropicApi(reply_for=MadeUpWordModel(word)) as api, private_tmux_server(monkeypatch):
        prepare_stand_in_claude_profile(host_dir, api, _STAND_IN_API_KEY)
        keep_isolated_mngr_out_of_the_keychain(host_dir)
        write_project_config_for_pytest(project_config_dir)
        assert discover_agents() == [], "the isolated mngr host lists agents before the test created any"
        account_id, _ = mint_account_dir()
        commit_account(account_id, "anthropic", "Anthropic")
        try:
            with _chat_app_process(workspace, tmp_path / "chat-app.log") as chat_url:
                registry_path.write_text(f'[[apps]]\nname = "chat"\nurl = "{chat_url}"\n')
                clock = SystemClock()
                runner = Runner(
                    paths=git_paths,
                    definitions=definitions,
                    states=states,
                    ledger=ledger,
                    chat_app=HttpChatApp(
                        repo_root=git_paths.repo_root, registry_path=registry_path, environ={}, clock=clock
                    ),
                    notifier=notifier,
                    clock=clock,
                    update_watch=update_watch_of(git_paths),
                )

                _commit_skill(workspace, f"{MADE_UP_WORD_FIRST_ASK}: {word}. Answer with the word alone.")
                first = runner.run(_ROUTINE_ID, RunTrigger.MANUAL, None, None)
                _commit_skill(
                    workspace,
                    f"{MADE_UP_WORD_SECOND_ASK} Answer with the word alone, or say that you were given none.",
                )
                second = runner.run(_ROUTINE_ID, RunTrigger.MANUAL, None, None)

                assert (first.outcome, first.summary) == (RunOutcome.SUCCEEDED, word), first
                assert (second.outcome, second.summary) == (RunOutcome.SUCCEEDED, MADE_UP_WORD_UNKNOWN_ANSWER), second
                assert first.chat_id is not None
                assert second.chat_id == first.chat_id
                events = _events(chat_url, first.chat_id)
                transcript = json.dumps(events, indent=1)
                (switch,) = [event for event in events if event["type"] == "agent_switch"]
                assert switch["from_agent_id"] == first.chat_id, transcript
                assert switch["recurrence_start"]["recurrence"] == 2, transcript
                second_agent_id = switch["to_agent_id"]
                assert {event.get("agent_id") for event in events} == {first.chat_id, second_agent_id}, transcript
                assert _assistant_texts(events, first.chat_id) == [word], transcript
                assert _assistant_texts(events, second_agent_id) == [MADE_UP_WORD_UNKNOWN_ANSWER], transcript
                assert word not in json.dumps(events[events.index(switch) + 1 :]), transcript
        finally:
            destroy_every_listed_agent()
