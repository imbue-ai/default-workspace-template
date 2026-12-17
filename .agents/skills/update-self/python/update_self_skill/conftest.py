import os
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from update_self_skill.agents_testing import FakeAgents
from update_self_skill.chat_app_testing import FakeChatAppServer
from update_self_skill.git_gateway_testing import (
    RefusingGitGateway,
    write_gateway_gitconfig,
)
from update_self_skill.machine_gateway_testing import FakeMachineGateway
from update_self_skill.messenger_testing import RecordingMessengers
from update_self_skill.update_layout import APPS_REGISTRY_PATH


@pytest.fixture(autouse=True, scope="module")
def _isolate_git_config() -> Iterator[None]:
    """Keep the developer's git config out of the real-git tests.

    The ledger and recovery tests drive real ``git`` (in the test and in the
    scripts under test), and a global ``commit.gpgsign`` or ``core.hooksPath``
    would reach into every one of them. Identity is set per repo by the
    helpers, so nothing here needs the global file. Module-scoped so the repos
    a module's shared fixtures build are covered too.
    """
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
        monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
        yield


@pytest.fixture(autouse=True)
def _isolate_tool_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Point the pinned tool home at a temporary directory for every test.

    The apply falls back to the home the build pins when it cannot resolve an
    installation from PATH, and its tests drive it with a fake PATH that
    resolves nothing -- so the fallback would otherwise read (and name in the
    argv it records) the real ``/root`` of whatever machine runs the suite.
    That is live workspace state, which is how a test came to delete the
    installation it was validating a release against.
    """
    monkeypatch.setenv("TOOL_ENV_HOME", str(tmp_path / "pinned-tool-home"))


@pytest.fixture(autouse=True)
def _isolate_shed_ledger(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Keep the pre-flight boot's read of the memory guard's shed ledger off the live one.

    A workspace agent's environment pins ``OOM_PRIORITY_RUNTIME_DIR`` to the workspace's own
    ledger, which a real shed of a pid a fake boot reports would turn into the test's verdict.
    """
    monkeypatch.setenv(
        "OOM_PRIORITY_RUNTIME_DIR", str(tmp_path / "oom-priority-runtime")
    )


@pytest.fixture(autouse=True)
def _isolate_recurrence_id(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the recurrence of the agent running the suite out of every run record a test writes.

    An agent of a recurring chat carries its recurrence's id in its environment, and every write
    of the run record stamps it, so a test run from the Updates chat would otherwise decide whose
    record is whose by an id the test never set.
    """
    monkeypatch.delenv("MINDS_RECURRENCE_ID", raising=False)


@pytest.fixture
def recording_messengers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> RecordingMessengers:
    bin_dir = tmp_path / "fake-bin"
    messengers = RecordingMessengers(bin_dir, tmp_path / "messenger-calls.jsonl")
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    return messengers


@pytest.fixture
def fake_chat_app(tmp_path: Path) -> Iterator[FakeChatAppServer]:
    """A chat app over loopback, registered under the ``chat`` row of ``tmp_path``'s registry.

    ``server.answers`` is the sequence of ``(status, body)`` its chat list gives, the last one
    repeating. ``server.interrupt_answers`` maps a chat id to the sequence its interrupt route
    gives (default a 200), and ``server.interrupts`` records each ``(chat_id, body)`` posted
    there. ``server.workspace`` is the workspace root, the same ``tmp_path`` the other fixtures
    here use.
    """
    server = FakeChatAppServer(tmp_path)
    registry = server.workspace / APPS_REGISTRY_PATH
    registry.parent.mkdir(parents=True, exist_ok=True)
    registry.write_text(
        f'[[apps]]\nname = "chat"\nurl = "http://127.0.0.1:{server.server_address[1]}"\n'
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture
def fake_machine_gateway() -> Iterator[FakeMachineGateway]:
    """The agent side of a machine's doorway over loopback, answering its update route from the
    scripts a test sets (``server.reads``, ``server.starts``) and recording each request
    (``server.requests``). Until a test scripts an answer it does not serve the route."""
    server = FakeMachineGateway()
    # A short poll, so that shutting the server down does not hold each test up.
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    )
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture
def refusing_git_gateway(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[RefusingGitGateway]:
    """A latchkey gateway whose GitHub connection has expired, with the global git config
    (``GIT_CONFIG_GLOBAL``, at ``tmp_path / "gitconfig"``) routing GitHub through it."""
    server = RefusingGitGateway()
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    )
    thread.start()
    gitconfig = tmp_path / "gitconfig"
    write_gateway_gitconfig(gitconfig, server.url)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(gitconfig))
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture
def fake_agents(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeAgents:
    """The workspace's agents behind a fake ``mngr`` on PATH, with a recording chat messenger
    in the ``tmp_path`` tree; the lead is ``update-to-minds-v0-9-0`` (``agent-lead``)."""
    bin_dir = tmp_path / "fake-agents-bin"
    agents = FakeAgents(bin_dir, tmp_path, tmp_path)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-lead")
    monkeypatch.setenv("MNGR_AGENT_NAME", "update-to-minds-v0-9-0")
    monkeypatch.setenv("MINDS_CHAT_ID", "agent-lead")
    return agents
