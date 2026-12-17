"""Tests for the stop rule and for stopping each kind through its owner: one stand-in HTTP server answers as the
chat app, the shell and the Screen service do, found the way a live stop finds them (the app registry under the
repo root and the env overrides); a worker's archive is a real subprocess, an agent's language servers a real
process, and a chat or worker killed to free memory real processes, found through a fake ``/proc`` and the
agent-pid registry as a live stop finds them."""

import os
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from oom_priority import ledger, registry, stopping
from oom_priority import owners as owner_facts
from oom_priority.processes import Process, ProcessRole
from oom_priority.stopping import (
    CleanupAction,
    CleanupOutcome,
    StopKind,
    StopNeedsForceError,
    StopRefusedError,
)
from oom_priority.testing import (
    FakeOwnerRoutes,
    chat_app_agent,
    fake_owner_routes,
    screen_state,
    write_fake_process,
)

# Each path the stand-in refuses, with the status and reason it answers.
_REFUSALS = {
    "/api/chats/switching/stop": (409, {"detail": "This chat is switching to codex"}),
    "/api/apps/style-guide/quit": (409, {"detail": "Style guide is being updated"}),
    "/api/apps/archive/quit": (500, {"detail": "the shell failed"}),
    "/browsers/browser-2/stop": (500, {"detail": "Chromium did not exit"}),
}


def _write_registry(repo_root: Path, owners_url: str | None) -> None:
    """A registry with the chat app and the Screen at ``owners_url`` (none when it is None), a program two apps
    share, a built-in app, and a critical app."""
    registry = repo_root / "data" / ".state" / "apps.toml"
    registry.parent.mkdir(parents=True, exist_ok=True)
    owners = (
        f'[[apps]]\nname = "chat"\nprogram = "chat"\ncritical = true\nurl = "{owners_url}/"\n\n'
        f'[[apps]]\nname = "screen"\nprogram = "screen"\nurl = "{owners_url}"\n\n'
        if owners_url is not None
        else ""
    )
    registry.write_text(
        owners
        + '[[apps]]\nname = "notes"\ndisplay_name = "Notes"\nprogram = "notes-app"\npriority = "user"\n\n'
        '[[apps]]\nname = "archive"\nprogram = "notes-app"\npriority = "user"\n\n'
        '[[apps]]\nname = "files"\nprogram = "files"\npriority = "files"\n\n'
        '[[apps]]\nname = "style-guide"\ndisplay_name = "Style guide"\nprogram = "style-guide"\n'
    )


_IDLE_AGENTS = {
    "agents": [
        chat_app_agent(agent_id) for agent_id in ("chat-1", "switching", "odd/id?")
    ]
}


@pytest.fixture
def owners(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[FakeOwnerRoutes]:
    monkeypatch.setenv("OOM_PRIORITY_RUNTIME_DIR", str(tmp_path / "runtime"))
    monkeypatch.delenv("MINDS_APPS_FILE", raising=False)
    monkeypatch.delenv("MINDS_SCREEN_SERVICE_URL", raising=False)
    documents = {
        owner_facts.AGENTS_ROUTE: _IDLE_AGENTS,
        owner_facts.SCREEN_STATE_ROUTE: screen_state(),
    }
    with fake_owner_routes(_REFUSALS, documents) as routes:
        monkeypatch.setenv("MINDS_WORKSPACE_SERVER_URL", routes.url)
        _write_registry(tmp_path, routes.url)
        yield routes


class _AgentProcesses:
    """A real process tree standing in for an agent: a main process registered for it in the agent-pid registry
    and a child under it, both laid out in a fake ``/proc`` so the stop finds them as it finds a live agent's."""

    def __init__(self, proc_dir: Path, agent_id: str, name: str) -> None:
        self.proc_dir = proc_dir
        self.main = subprocess.Popen(["sleep", "60"])
        self.child = subprocess.Popen(["sleep", "60"])
        write_fake_process(proc_dir, self.main.pid, start_ticks=self.main.pid)
        write_fake_process(
            proc_dir, self.child.pid, start_ticks=self.child.pid, comm="node"
        )
        children = (
            proc_dir / str(self.main.pid) / "task" / str(self.main.pid) / "children"
        )
        children.parent.mkdir(parents=True, exist_ok=True)
        children.write_text(f"{self.child.pid} ")
        registry.record_agent_pid(self.main.pid, name, False, agent_id, proc_dir)

    def exited(self) -> tuple[int | None, int | None]:
        """Wait for both processes, drop them from the fake ``/proc`` as the kernel drops them from the real one,
        and answer how each ended: minus the signal that ended it."""
        ended = (self.main.wait(timeout=10), self.child.wait(timeout=10))
        for process in (self.main, self.child):
            shutil.rmtree(self.proc_dir / str(process.pid))
        return ended


@pytest.fixture
def proc_dir(tmp_path: Path) -> Path:
    return tmp_path / "proc"


def test_each_kind_is_stopped_through_its_own_owner(
    tmp_path: Path, owners: FakeOwnerRoutes
) -> None:
    stopping.stop(StopKind.APP, "files", tmp_path)
    stopping.stop(StopKind.BROWSER, "browser-1", tmp_path)

    assert owners.asked == ["/api/apps/files/quit", "/browsers/browser-1/stop"]


def test_a_chat_or_worker_is_killed_at_once_and_recorded_with_no_owner_asked(
    tmp_path: Path, owners: FakeOwnerRoutes, proc_dir: Path
) -> None:
    owners.documents[owner_facts.AGENTS_ROUTE] = {
        "agents": [
            chat_app_agent("agent-chat", name="trip", chat_id="chat-trip"),
            chat_app_agent("agent-worker", name="fix-login", kind="worker"),
        ]
    }
    chat = _AgentProcesses(proc_dir, "agent-chat", "trip")
    worker = _AgentProcesses(proc_dir, "agent-worker", "fix-login")

    stopping.stop(StopKind.CHAT, "chat-trip", tmp_path, proc_dir=proc_dir)
    stopping.stop(StopKind.WORKER, "fix-login", tmp_path, proc_dir=proc_dir)

    killed = -signal.SIGKILL
    assert chat.exited() == (killed, killed)
    assert worker.exited() == (killed, killed)
    assert owners.asked == []
    assert [
        (stop.kind, stop.agent_id, stop.agent_name, stop.chat_id)
        for stop in ledger.pending_memory_stops(ledger.read_records())
    ] == [
        ("chat", "agent-chat", "trip", "chat-trip"),
        ("worker", "agent-worker", "fix-login", "agent-worker"),
    ]


def test_a_chat_with_no_process_running_is_refused_and_nothing_recorded(
    tmp_path: Path, owners: FakeOwnerRoutes, proc_dir: Path
) -> None:
    with pytest.raises(StopRefusedError) as refused:
        stopping.stop(StopKind.CHAT, "chat-1", tmp_path, proc_dir=proc_dir)

    assert (refused.value.status, refused.value.detail) == (
        404,
        "That chat is not running",
    )
    assert ledger.read_records() == []


def _clean_up(
    tmp_path: Path, proc_dir: Path, exit_code: int = 0
) -> list[CleanupOutcome]:
    return stopping.clean_up(
        tmp_path,
        proc_dir=proc_dir,
        worker_stop_argv=_fake_worker_stop(tmp_path, exit_code),
    )


def test_clean_up_finishes_each_stop_through_its_owner_and_only_once(
    tmp_path: Path, owners: FakeOwnerRoutes, proc_dir: Path
) -> None:
    owners.documents[owner_facts.AGENTS_ROUTE] = {
        "agents": [
            chat_app_agent("agent-chat", name="trip", chat_id="chat-trip"),
            chat_app_agent("agent-worker", name="fix-login", kind="worker"),
        ]
    }
    chat = _AgentProcesses(proc_dir, "agent-chat", "trip")
    worker = _AgentProcesses(proc_dir, "agent-worker", "fix-login")
    stopping.stop(StopKind.CHAT, "chat-trip", tmp_path, proc_dir=proc_dir)
    stopping.stop(StopKind.WORKER, "fix-login", tmp_path, proc_dir=proc_dir)
    chat.exited()
    worker.exited()
    # What the chat app reports once the killed processes are gone.
    owners.documents[owner_facts.AGENTS_ROUTE] = {
        "agents": [
            chat_app_agent(
                "agent-chat", name="trip", chat_id="chat-trip", state="DONE"
            ),
            chat_app_agent(
                "agent-worker", name="fix-login", kind="worker", state="DONE"
            ),
        ]
    }

    first = _clean_up(tmp_path, proc_dir)
    # Run again while the chat app still lists them as it did before the stops.
    stale = _clean_up(tmp_path, proc_dir)
    owners.documents[owner_facts.AGENTS_ROUTE] = {
        "agents": [
            chat_app_agent(
                "agent-chat", name="trip", chat_id="chat-trip", state="STOPPED"
            ),
            chat_app_agent(
                "agent-worker",
                name="fix-login",
                kind="worker",
                state="STOPPED",
                is_archived=True,
            ),
        ]
    }
    second = _clean_up(tmp_path, proc_dir)

    assert first == [
        CleanupOutcome("chat", "trip", CleanupAction.STOPPED, True, None),
        CleanupOutcome("worker", "fix-login", CleanupAction.ARCHIVED, True, None),
    ]
    # The chat through the chat app's own stop, the worker archived by create_worker from the repo root.
    assert owners.asked == ["/api/chats/chat-trip/stop"]
    assert (tmp_path / "asked").read_text() == f"fix-login {tmp_path}\n"
    # Each agent with a recorded stop is finished as that stop, not stopped a second time as one that ended.
    assert stale == []
    assert second == []
    assert ledger.pending_memory_stops(ledger.read_records()) == []


def test_clean_up_leaves_alone_a_chat_running_again_and_finishes_one_gone(
    tmp_path: Path, owners: FakeOwnerRoutes, proc_dir: Path
) -> None:
    owners.documents[owner_facts.AGENTS_ROUTE] = {
        "agents": [
            chat_app_agent("agent-back", name="trip"),
            chat_app_agent("agent-gone", name="old"),
        ]
    }
    back = _AgentProcesses(proc_dir, "agent-back", "trip")
    gone = _AgentProcesses(proc_dir, "agent-gone", "old")
    stopping.stop(StopKind.CHAT, "agent-back", tmp_path, proc_dir=proc_dir)
    stopping.stop(StopKind.CHAT, "agent-gone", tmp_path, proc_dir=proc_dir)
    back.exited()
    gone.exited()
    # A message started the chat again, and the other was destroyed.
    _AgentProcesses(proc_dir, "agent-back", "trip")
    owners.documents[owner_facts.AGENTS_ROUTE] = {
        "agents": [chat_app_agent("agent-back", name="trip", state="RUNNING")]
    }

    outcomes = _clean_up(tmp_path, proc_dir)

    assert [(outcome.name, outcome.action) for outcome in outcomes] == [
        ("trip", CleanupAction.RUNNING_AGAIN),
        ("old", CleanupAction.GONE),
    ]
    assert owners.asked == []


def test_a_chat_stopped_twice_before_a_cleanup_is_finished_through_its_owner_once(
    tmp_path: Path, owners: FakeOwnerRoutes, proc_dir: Path
) -> None:
    owners.documents[owner_facts.AGENTS_ROUTE] = {
        "agents": [chat_app_agent("agent-chat", name="trip", chat_id="chat-trip")]
    }
    first = _AgentProcesses(proc_dir, "agent-chat", "trip")
    stopping.stop(StopKind.CHAT, "chat-trip", tmp_path, proc_dir=proc_dir)
    first.exited()
    # A message started it again, and it was stopped again before any cleanup ran.
    again = _AgentProcesses(proc_dir, "agent-chat", "trip")
    stopping.stop(StopKind.CHAT, "chat-trip", tmp_path, proc_dir=proc_dir)
    again.exited()
    owners.documents[owner_facts.AGENTS_ROUTE] = {
        "agents": [
            chat_app_agent("agent-chat", name="trip", chat_id="chat-trip", state="DONE")
        ]
    }

    outcomes = _clean_up(tmp_path, proc_dir)

    assert outcomes == [
        CleanupOutcome("chat", "trip", CleanupAction.STOPPED, True, None)
    ]
    assert owners.asked == ["/api/chats/chat-trip/stop"]
    assert ledger.pending_memory_stops(ledger.read_records()) == []


def test_clean_up_keeps_a_stop_its_owner_refused_for_the_next_run(
    tmp_path: Path, owners: FakeOwnerRoutes, proc_dir: Path
) -> None:
    owners.documents[owner_facts.AGENTS_ROUTE] = {
        "agents": [
            chat_app_agent("agent-1", name="trip", chat_id="switching"),
            chat_app_agent("agent-worker", name="fix-login", kind="worker"),
        ]
    }
    chat = _AgentProcesses(proc_dir, "agent-1", "trip")
    worker = _AgentProcesses(proc_dir, "agent-worker", "fix-login")
    stopping.stop(StopKind.CHAT, "switching", tmp_path, proc_dir=proc_dir)
    stopping.stop(StopKind.WORKER, "fix-login", tmp_path, proc_dir=proc_dir)
    chat.exited()
    worker.exited()
    owners.documents[owner_facts.AGENTS_ROUTE] = {
        "agents": [
            chat_app_agent("agent-1", name="trip", chat_id="switching", state="DONE"),
            chat_app_agent(
                "agent-worker", name="fix-login", kind="worker", state="DONE"
            ),
        ]
    }

    outcomes = _clean_up(tmp_path, proc_dir, exit_code=1)

    assert outcomes == [
        CleanupOutcome(
            "chat",
            "trip",
            CleanupAction.FAILED,
            True,
            "This chat is switching to codex",
        ),
        CleanupOutcome(
            "worker",
            "fix-login",
            CleanupAction.FAILED,
            True,
            "Could not stop the worker fix-login: create_worker: no agent named fix-login",
        ),
    ]
    assert [
        stop.agent_name for stop in ledger.pending_memory_stops(ledger.read_records())
    ] == [
        "trip",
        "fix-login",
    ]


def test_clean_up_stops_a_chat_or_worker_whose_process_ended_by_itself_but_not_the_main_chat(
    tmp_path: Path, owners: FakeOwnerRoutes, proc_dir: Path
) -> None:
    owners.documents[owner_facts.AGENTS_ROUTE] = {
        "agents": [
            chat_app_agent(
                "agent-shed", name="trip", chat_id="chat-trip", state="DONE"
            ),
            chat_app_agent(
                "agent-crashed", name="fix-login", kind="worker", state="DONE"
            ),
            chat_app_agent("agent-main", is_main_chat=True, state="DONE"),
            chat_app_agent("agent-stopped", state="STOPPED"),
            chat_app_agent("agent-idle", state="WAITING"),
            chat_app_agent("agent-room", kind="room", state="DONE"),
        ]
    }

    outcomes = _clean_up(tmp_path, proc_dir)

    assert outcomes == [
        CleanupOutcome("chat", "trip", CleanupAction.STOPPED, False, None),
        CleanupOutcome("worker", "fix-login", CleanupAction.STOPPED, False, None),
    ]
    # A plain stop, not an archive: a worker that crashed stays one its lead may restart.
    assert owners.asked == [
        "/api/chats/chat-trip/stop",
        "/api/chats/agent-crashed/stop",
    ]
    assert not (tmp_path / "asked").exists()


def test_an_agent_the_cleanup_stopped_is_not_stopped_again_until_something_uses_it(
    tmp_path: Path, owners: FakeOwnerRoutes, proc_dir: Path
) -> None:
    engaged_long_ago = time.time() - 3600
    # The chat app keeps listing a stopped agent DONE until it next rereads the agents.
    owners.documents[owner_facts.AGENTS_ROUTE] = {
        "agents": [
            chat_app_agent(
                "agent-shed",
                name="trip",
                state="DONE",
                last_engaged_at=engaged_long_ago,
            )
        ]
    }

    first = _clean_up(tmp_path, proc_dir)
    stale = _clean_up(tmp_path, proc_dir)
    # A message ran it again, and its process ended again.
    owners.documents[owner_facts.AGENTS_ROUTE] = {
        "agents": [
            chat_app_agent(
                "agent-shed",
                name="trip",
                state="DONE",
                last_engaged_at=time.time() + 60,
            )
        ]
    }
    after_use = _clean_up(tmp_path, proc_dir)

    assert [outcome.action for outcome in first] == [CleanupAction.STOPPED]
    assert stale == []
    assert [outcome.action for outcome in after_use] == [CleanupAction.STOPPED]
    assert owners.asked == ["/api/chats/agent-shed/stop"] * 2


def test_a_chat_left_alone_as_running_again_is_stopped_once_its_process_ends_by_itself(
    tmp_path: Path, owners: FakeOwnerRoutes, proc_dir: Path
) -> None:
    engaged_long_ago = time.time() - 3600
    owners.documents[owner_facts.AGENTS_ROUTE] = {
        "agents": [
            chat_app_agent("agent-back", name="trip", last_engaged_at=engaged_long_ago)
        ]
    }
    killed = _AgentProcesses(proc_dir, "agent-back", "trip")
    stopping.stop(StopKind.CHAT, "agent-back", tmp_path, proc_dir=proc_dir)
    killed.exited()
    # A message started it again before the cleanup ran, which leaves it alone.
    restarted = _AgentProcesses(proc_dir, "agent-back", "trip")
    left_alone = _clean_up(tmp_path, proc_dir)
    # The memory guard then shed it, with no message since.
    restarted.main.kill()
    restarted.child.kill()
    restarted.exited()
    owners.documents[owner_facts.AGENTS_ROUTE] = {
        "agents": [
            chat_app_agent(
                "agent-back",
                name="trip",
                state="DONE",
                last_engaged_at=engaged_long_ago,
            )
        ]
    }

    ended = _clean_up(tmp_path, proc_dir)

    assert [outcome.action for outcome in left_alone] == [CleanupAction.RUNNING_AGAIN]
    assert ended == [CleanupOutcome("chat", "trip", CleanupAction.STOPPED, False, None)]
    assert owners.asked == ["/api/chats/agent-back/stop"]


def test_clean_up_without_the_chat_app_finishes_nothing(
    tmp_path: Path, owners: FakeOwnerRoutes, proc_dir: Path
) -> None:
    del owners.documents[owner_facts.AGENTS_ROUTE]

    with pytest.raises(owner_facts.OwnerUnreadableError):
        _clean_up(tmp_path, proc_dir)


def test_an_owners_refusal_is_relayed_with_its_reason_and_a_server_error_as_bad_gateway(
    tmp_path: Path, owners: FakeOwnerRoutes
) -> None:
    refusals = []
    for kind, target in (
        (StopKind.APP, "style-guide"),
        (StopKind.BROWSER, "browser-2"),
    ):
        with pytest.raises(StopRefusedError) as refused:
            stopping.stop(kind, target, tmp_path)
        refusals.append((refused.value.status, refused.value.detail))

    assert refusals == [
        (409, "Style guide is being updated"),
        (502, "Chromium did not exit"),
    ]


def test_a_program_two_apps_share_quits_both_and_says_which_quit_when_one_will_not(
    tmp_path: Path, owners: FakeOwnerRoutes
) -> None:
    with pytest.raises(StopRefusedError) as refused:
        stopping.stop(StopKind.APP, "notes-app", tmp_path)

    # Each app by its name, not its program: quitting closes its windows, which would otherwise start it again.
    assert owners.asked == ["/api/apps/notes/quit", "/api/apps/archive/quit"]
    assert (refused.value.status, refused.value.detail) == (
        502,
        "the shell failed (Notes already quit)",
    )


def test_a_program_no_app_may_be_quit_on_is_refused_before_the_shell_is_asked(
    tmp_path: Path, owners: FakeOwnerRoutes
) -> None:
    refusals = []
    for program in ("chat", "no-such-program"):
        with pytest.raises(StopRefusedError) as refused:
            stopping.stop(StopKind.APP, program, tmp_path)
        refusals.append((refused.value.status, refused.value.detail))

    assert refusals == [
        (403, "chat cannot be quit to free memory"),
        (404, "No app runs as no-such-program"),
    ]
    assert owners.asked == []


def test_a_busy_chat_or_worker_stops_only_when_forced_and_the_main_chat_and_services_agent_never(
    tmp_path: Path, owners: FakeOwnerRoutes, proc_dir: Path
) -> None:
    owners.documents[owner_facts.AGENTS_ROUTE] = {
        "agents": [
            # A chat that handed off: its earlier agent is stopped, its live one mid-turn.
            chat_app_agent("agent-old", state="STOPPED", chat_id="busy-chat"),
            chat_app_agent("agent-new", chat_id="busy-chat", is_busy=True),
            chat_app_agent(
                "agent-worker", name="fix-login", kind="worker", is_busy=True
            ),
            chat_app_agent("main", is_main_chat=True),
            chat_app_agent("agent-services", name="services", kind="primary"),
        ]
    }

    refusals = []
    for kind, target in (
        (StopKind.CHAT, "busy-chat"),
        (StopKind.WORKER, "fix-login"),
        (StopKind.CHAT, "main"),
        (StopKind.WORKER, "services"),
    ):
        with pytest.raises(StopRefusedError) as refused:
            stopping.stop(kind, target, tmp_path, proc_dir=proc_dir)
        refusals.append(
            (type(refused.value), refused.value.status, refused.value.detail)
        )
    with pytest.raises(StopRefusedError) as main_forced:
        stopping.stop(
            StopKind.CHAT, "main", tmp_path, is_forced=True, proc_dir=proc_dir
        )
    busy = _AgentProcesses(proc_dir, "agent-new", "busy-chat")
    stopping.stop(
        StopKind.CHAT, "busy-chat", tmp_path, is_forced=True, proc_dir=proc_dir
    )

    in_use = "In use: mid-turn or waiting on a background task"
    assert refusals == [
        (StopNeedsForceError, 409, in_use),
        (StopNeedsForceError, 409, in_use),
        (
            StopRefusedError,
            403,
            "Cannot be stopped: the main chat: the chat app starts it again as soon as it stops",
        ),
        (
            StopRefusedError,
            403,
            "Cannot be stopped: the workspace's own services agent",
        ),
    ]
    assert main_forced.value.status == 403
    assert busy.exited() == (-signal.SIGKILL, -signal.SIGKILL)
    assert [
        stop.agent_id for stop in ledger.pending_memory_stops(ledger.read_records())
    ] == ["agent-new"]


def test_while_an_agent_drives_the_screen_it_and_its_browser_stop_only_when_forced(
    tmp_path: Path, owners: FakeOwnerRoutes
) -> None:
    # Nobody driving: the Screen quits like any app, through the shell.
    stopping.stop(StopKind.APP, "screen", tmp_path)
    owners.documents[owner_facts.SCREEN_STATE_ROUTE] = screen_state(
        "agent", "researcher"
    )

    for kind, target in ((StopKind.APP, "screen"), (StopKind.BROWSER, "browser-1")):
        with pytest.raises(StopNeedsForceError) as refused:
            stopping.stop(kind, target, tmp_path)
        assert refused.value.detail == "In use: agent researcher is using the Screen"
    stopping.stop(StopKind.BROWSER, "browser-1", tmp_path, is_forced=True)

    assert owners.asked == ["/api/apps/screen/quit", "/browsers/browser-1/stop"]


def test_an_owner_that_cannot_be_read_leaves_its_stop_needing_force(
    tmp_path: Path, owners: FakeOwnerRoutes
) -> None:
    del owners.documents[owner_facts.AGENTS_ROUTE]
    del owners.documents[owner_facts.SCREEN_STATE_ROUTE]

    details = []
    for kind, target in ((StopKind.CHAT, "chat-1"), (StopKind.BROWSER, "browser-1")):
        with pytest.raises(StopNeedsForceError) as refused:
            stopping.stop(kind, target, tmp_path)
        details.append(refused.value.detail)

    assert details == [
        "In use: the chat app did not answer, so it may be mid-turn",
        "In use: the Screen did not answer, so an agent may be using it",
    ]
    assert owners.asked == []


def test_an_unreachable_owner_or_an_unregistered_chat_app_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MINDS_APPS_FILE", raising=False)
    monkeypatch.setenv("MINDS_WORKSPACE_SERVER_URL", "http://127.0.0.1:1")
    _write_registry(tmp_path, None)

    with pytest.raises(StopRefusedError) as unreachable:
        stopping.stop(StopKind.APP, "files", tmp_path)
    with pytest.raises(StopRefusedError) as no_chat_app:
        stopping.stop(StopKind.CHAT, "chat-1", tmp_path, is_forced=True)

    assert unreachable.value.status == 502
    assert unreachable.value.detail.startswith("Could not reach the workspace")
    assert no_chat_app.value.status == 503


def _fake_worker_stop(tmp_path: Path, exit_code: int) -> list[str]:
    """A stand-in for ``create_worker.py stop --name``: records the name it was given and the directory it ran
    in, says why when it fails, and exits ``exit_code``."""
    script = tmp_path / "create_worker.py"
    script.write_text(
        "import os, sys\n"
        f"open({str(tmp_path / 'asked')!r}, 'a').write(sys.argv[-1] + ' ' + os.getcwd() + '\\n')\n"
        f"if {exit_code}:\n"
        "    print('create_worker: no agent named ' + sys.argv[-1], file=sys.stderr)\n"
        f"sys.exit({exit_code})\n"
    )
    return [sys.executable, str(script), "stop", "--name"]


def test_a_worker_is_stopped_by_create_worker_from_the_repo_root(
    tmp_path: Path,
) -> None:
    stopping.stop_worker("fix-tests", tmp_path, _fake_worker_stop(tmp_path, 0))

    assert (tmp_path / "asked").read_text() == f"fix-tests {tmp_path}\n"


def test_a_worker_stop_that_fails_is_refused_with_what_create_worker_said(
    tmp_path: Path,
) -> None:
    with pytest.raises(StopRefusedError) as refused:
        stopping.stop_worker("gone", tmp_path, _fake_worker_stop(tmp_path, 1))

    assert (refused.value.status, refused.value.detail) == (
        502,
        "Could not stop the worker gone: create_worker: no agent named gone",
    )


def test_an_agents_language_servers_are_told_to_stop_and_an_agent_without_any_is_refused() -> (
    None
):
    # A real process to signal, under a made-up chat whose pid exists only in the walk.
    server = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import signal; signal.pause()  # fake pyright-langserver",
        ]
    )
    try:
        procs = {
            99901: Process(
                99901,
                1,
                0,
                ["claude", "--settings", "/home/user/.mngr/agents/agent-abc/x"],
            ),
            server.pid: Process(
                server.pid, 99901, 0, ["node", "pyright-langserver", "--stdio"]
            ),
        }

        stopped = stopping.stop_agent_role(
            "agent-abc", ProcessRole.LANGUAGE_SERVER, procs, {}
        )

        assert stopped == 1
        assert server.wait(timeout=10) == -15
    finally:
        if server.poll() is None:
            server.kill()
    with pytest.raises(StopRefusedError) as refused:
        stopping.stop_agent_role("agent-abc", ProcessRole.CHECK, procs, {})
    assert (refused.value.status, refused.value.detail) == (
        404,
        "That agent has no checks running",
    )


def test_language_servers_stop_as_asked_and_a_test_run_only_when_forced(
    tmp_path: Path, owners: FakeOwnerRoutes
) -> None:
    assert (
        stopping.verdict_for(StopKind.CODE_HELPERS, "agent-abc", tmp_path)
        == stopping.STOPPABLE
    )
    with pytest.raises(StopNeedsForceError) as refused:
        stopping.stop(StopKind.CHECKS, "agent-abc", tmp_path)
    assert refused.value.detail == (
        "In use: a test or check in progress: the agent sees it fail"
    )


def _wait_until_gone(pid: int) -> bool:
    """Whether ``pid`` is gone (or only a zombie awaiting its parent) within a few seconds."""
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        status = subprocess.run(
            ["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, check=False
        ).stdout.strip()
        if not status or status.startswith("Z"):
            return True
        time.sleep(0.05)
    return False


def test_a_chats_background_commands_are_killed_with_it_and_named_in_its_record(
    tmp_path: Path, owners: FakeOwnerRoutes, proc_dir: Path
) -> None:
    owners.documents[owner_facts.AGENTS_ROUTE] = {
        "agents": [chat_app_agent("agent-chat", name="trip", chat_id="chat-trip")]
    }
    chat = _AgentProcesses(proc_dir, "agent-chat", "trip")
    # A runner leads a session of its own, outside the agent's tree, with its command under it. The command is
    # left out of the fake /proc tree, so only a kill of the runner's process group reaches it.
    runner = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import subprocess, time; command = subprocess.Popen(['sleep', '61437']); "
            "print(command.pid, flush=True); time.sleep(60)",
        ],
        start_new_session=True,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert runner.stdout is not None
    command_pid = int(runner.stdout.readline())
    write_fake_process(
        proc_dir,
        runner.pid,
        start_ticks=runner.pid,
        comm="python3",
        argv=[
            sys.executable,
            "/home/user/workspace/system/scripts/workspace_bare_scripts/run_in_background.py",
            "--foreground",
            "--chat-id",
            "chat-trip",
            "--description",
            "Run the tests",
            "--agent-id",
            "agent-chat",
            "--",
            "sleep",
            "61437",
        ],
    )

    stopping.stop(StopKind.CHAT, "chat-trip", tmp_path, proc_dir=proc_dir)

    assert runner.wait(timeout=10) == -signal.SIGKILL
    assert _wait_until_gone(command_pid)
    assert chat.exited() == (-signal.SIGKILL, -signal.SIGKILL)
    [record] = [
        record
        for record in ledger.read_records()
        if record["type"] == ledger.RECORD_TYPE_MEMORY_STOP
    ]
    assert record["background_tasks"] == ["Run the tests"]
    assert runner.pid in record["pids"]
