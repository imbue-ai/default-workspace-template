"""Tests for restarting the workspace's agents after an update: which chats are asked to restart
and how each answer lands in the report, the out-of-date selection and the upgrade of the agents'
files each restart asks for, the chat list's retries, the self-restart's wait, and the pass's own
restart from a detached helper.

The chat app is the ``fake_chat_app`` fixture over loopback; ``message_chat.py`` is a recorder
installed in the workspace's tree, as the release's own copy would be.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from update_self_skill import (
    update_agent_restarts,
    update_agent_upgrade,
    update_layout,
    update_runtime,
    update_self,
)
from update_self_skill.chat_app_testing import FakeChatAppServer
from update_self_skill.messenger_testing import RecordingMessengers

_OWN_CHAT = "agent-00000000000000000000000000000001"
_UPDATE_SELF_SCRIPT = update_self.ENTRY_STUB_PATH
_DELIVERY_DEADLINE_SECONDS = 8.0
_ONLY_IF_IDLE = {"only_if_idle": True}
_ONLY_IF_IDLE_UPGRADING_FILES = {"only_if_idle": True, "upgrade_agent_files": True}


def _chat(
    chat_id: str,
    title: str,
    status: str,
    name: str = "",
    kind: str = "agent",
    agent_id: str = "",
    recurrence_id: str = "",
) -> dict[str, Any]:
    """One chat of ``GET /api/chats``, in the chat app's ``ChatSnapshot`` shape (the fields read here); its
    active agent is ``agent_id``, else the agent the chat started on, and carries ``recurrence_id`` when given."""
    return {
        "chat_id": chat_id,
        "title": title,
        "name": name or title.lower().replace(" ", "-"),
        "status": status,
        "kind": kind,
        "labels": {"recurrence_id": recurrence_id} if recurrence_id else {},
        "active_agent": {"agent_id": agent_id or chat_id},
    }


class _OutOfDateAgents:
    """Answers which agents are out of date from a fixed set, recording each question."""

    def __init__(self, out_of_date: set[str]) -> None:
        self._out_of_date = out_of_date
        self.asked: list[list[str]] = []

    def __call__(self, agent_ids: Sequence[str]) -> set[str]:
        self.asked.append(list(agent_ids))
        return self._out_of_date & set(agent_ids)


def test_every_chat_but_the_pass_its_worker_stopped_ones_and_rooms_is_asked_and_its_answer_reported(
    fake_chat_app: FakeChatAppServer,
) -> None:
    fake_chat_app.answers = [
        (
            200,
            {
                "chats": [
                    _chat(_OWN_CHAT, "Update", "idle"),
                    _chat("agent-worker", "Update worker", "idle", name="update-self"),
                    _chat("agent-idle", "Trip planning", "idle"),
                    _chat("agent-working", "Research", "working"),
                    _chat("agent-dialog", "Inbox", "attention"),
                    _chat("agent-handoff", "Notes", "working"),
                    _chat("agent-stopped", "Old chat", "stopped"),
                    _chat("agent-room", "Lounge", "idle", kind="room"),
                    _chat("agent-deleted", "Gone", "idle"),
                    _chat("agent-failing", "Budget", "idle"),
                ]
            },
        )
    ]
    fake_chat_app.interrupt_answers = {
        "agent-working": [(409, {"detail": "busy", "busy_with": "working"})],
        "agent-dialog": [(409, {"detail": "busy", "busy_with": "waiting on a dialog"})],
        "agent-handoff": [(409, {"detail": "switching", "phase": "summarizing"})],
        "agent-deleted": [(404, {"detail": "Chat 'agent-deleted' not found"})],
        "agent-failing": [
            (500, {"detail": "Failed to interrupt agent 'budget': mngr start failed"})
        ],
    }

    report = update_agent_restarts.restart_idle_agents(
        fake_chat_app.workspace,
        _OWN_CHAT,
        set(),
        update_runtime.HttpClient(),
        is_only_out_of_date=False,
        out_of_date_agents=None,
    )

    assert fake_chat_app.interrupts == [
        (chat_id, _ONLY_IF_IDLE)
        for chat_id in (
            "agent-idle",
            "agent-working",
            "agent-dialog",
            "agent-handoff",
            "agent-deleted",
            "agent-failing",
        )
    ]
    assert report == {
        "restarted": [{"chat_id": "agent-idle", "title": "Trip planning"}],
        "left_running": [
            {"chat_id": "agent-working", "title": "Research", "busy_with": "working"},
            {
                "chat_id": "agent-dialog",
                "title": "Inbox",
                "busy_with": "waiting on a dialog",
            },
            {
                "chat_id": "agent-handoff",
                "title": "Notes",
                "busy_with": "switching to another agent",
            },
        ],
        "failed": [
            {
                "chat_id": "agent-failing",
                "title": "Budget",
                "detail": "Failed to interrupt agent 'budget': mngr start failed",
            }
        ],
        "not_updated": [],
        "own_chat_out_of_date": False,
    }


def _update_chats() -> list[dict[str, Any]]:
    """The pass's chat on a successor agent, its worker, and idle, busy, stopped and room chats."""
    return [
        _chat(_OWN_CHAT, "Update", "idle", agent_id="agent-own-successor"),
        _chat("agent-worker", "Update worker", "idle", name="update-self"),
        _chat("agent-stale", "Trip planning", "idle", agent_id="agent-stale-2"),
        _chat("agent-current", "Research", "idle"),
        _chat("agent-stale-busy", "Inbox", "working"),
        _chat("agent-stopped", "Old chat", "stopped"),
        _chat("agent-room", "Lounge", "idle", kind="room"),
    ]


def test_only_the_chats_whose_agents_are_out_of_date_are_restarted_and_each_upgrades_its_files(
    fake_chat_app: FakeChatAppServer,
) -> None:
    fake_chat_app.answers = [(200, {"chats": _update_chats()})]
    fake_chat_app.interrupt_answers = {
        "agent-stale": [(200, {"status": "ok", "agent_files": "upgraded"})],
        "agent-stale-busy": [(409, {"detail": "busy", "busy_with": "working"})],
    }
    out_of_date_agents = _OutOfDateAgents(
        {"agent-own-successor", "agent-stale-2", "agent-stale-busy", "agent-stopped"}
    )

    report = update_agent_restarts.restart_idle_agents(
        fake_chat_app.workspace,
        _OWN_CHAT,
        set(),
        update_runtime.HttpClient(),
        is_only_out_of_date=True,
        out_of_date_agents=out_of_date_agents,
    )

    assert out_of_date_agents.asked == [
        ["agent-own-successor", "agent-stale-2", "agent-current", "agent-stale-busy"]
    ]
    assert fake_chat_app.interrupts == [
        ("agent-stale", _ONLY_IF_IDLE_UPGRADING_FILES),
        ("agent-stale-busy", _ONLY_IF_IDLE_UPGRADING_FILES),
    ]
    assert report == {
        "restarted": [{"chat_id": "agent-stale", "title": "Trip planning"}],
        "left_running": [
            {"chat_id": "agent-stale-busy", "title": "Inbox", "busy_with": "working"}
        ],
        "failed": [],
        "not_updated": [],
        "own_chat_out_of_date": True,
    }


def test_a_harness_restart_restarts_every_idle_chat_and_asks_only_about_its_own(
    fake_chat_app: FakeChatAppServer,
) -> None:
    fake_chat_app.answers = [(200, {"chats": _update_chats()})]
    out_of_date_agents = _OutOfDateAgents({"agent-stale-2"})

    report = update_agent_restarts.restart_idle_agents(
        fake_chat_app.workspace,
        _OWN_CHAT,
        set(),
        update_runtime.HttpClient(),
        is_only_out_of_date=False,
        out_of_date_agents=out_of_date_agents,
    )

    assert out_of_date_agents.asked == [["agent-own-successor"]]
    assert fake_chat_app.interrupts == [
        (chat_id, _ONLY_IF_IDLE_UPGRADING_FILES)
        for chat_id in ("agent-stale", "agent-current", "agent-stale-busy")
    ]
    assert report["own_chat_out_of_date"] is False


def test_with_the_agent_upgrade_off_only_a_harness_restart_restarts_and_none_asks_for_files(
    fake_chat_app: FakeChatAppServer,
) -> None:
    fake_chat_app.answers = [(200, {"chats": _update_chats()})]

    def restart(is_only_out_of_date: bool) -> update_agent_restarts.RestartReport:
        return update_agent_restarts.restart_idle_agents(
            fake_chat_app.workspace,
            _OWN_CHAT,
            set(),
            update_runtime.HttpClient(),
            is_only_out_of_date=is_only_out_of_date,
            out_of_date_agents=None,
        )

    assert restart(is_only_out_of_date=True)["restarted"] == []
    assert fake_chat_app.interrupts == []

    report = restart(is_only_out_of_date=False)

    assert fake_chat_app.interrupts == [
        (chat_id, _ONLY_IF_IDLE)
        for chat_id in ("agent-stale", "agent-current", "agent-stale-busy")
    ]
    assert report["own_chat_out_of_date"] is False


def test_with_the_agent_upgrade_off_only_out_of_date_reads_no_chat_list(
    tmp_path: Path,
) -> None:
    """With nothing to restart it for, an unreachable chat app is no failure to report."""
    http = _ScriptedHttp([_page(503, {})])

    report = update_agent_restarts.restart_idle_agents(
        _registered_workspace(tmp_path),
        _OWN_CHAT,
        set(),
        http,
        is_only_out_of_date=True,
        out_of_date_agents=None,
    )

    assert report == {
        "restarted": [],
        "left_running": [],
        "failed": [],
        "not_updated": [],
        "own_chat_out_of_date": False,
    }
    assert http.reads == 0
    assert http.posted == []


def test_a_restart_that_kept_the_agents_old_files_is_reported_not_updated(
    fake_chat_app: FakeChatAppServer, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed upgrade is named for the results message; an agent mngr has no upgrade for is only told
    on stderr, since nothing later would change it."""
    fake_chat_app.answers = [
        (
            200,
            {
                "chats": [
                    _chat("agent-failed", "Budget", "idle"),
                    _chat("agent-pi", "Notes", "idle"),
                    _chat("agent-current", "Research", "idle"),
                ]
            },
        )
    ]
    fake_chat_app.interrupt_answers = {
        "agent-failed": [
            (
                200,
                {
                    "status": "ok",
                    "agent_files": "failed",
                    "agent_files_detail": "swap: disk full",
                },
            )
        ],
        "agent-pi": [
            (
                200,
                {
                    "status": "ok",
                    "agent_files": "unsupported",
                    "agent_files_detail": "agent type 'pi' has no upgrade support",
                },
            )
        ],
        "agent-current": [
            (200, {"status": "ok", "agent_files": "current", "agent_files_detail": ""})
        ],
    }

    report = update_agent_restarts.restart_idle_agents(
        fake_chat_app.workspace,
        _OWN_CHAT,
        set(),
        update_runtime.HttpClient(),
        is_only_out_of_date=False,
        out_of_date_agents=_OutOfDateAgents(set()),
    )

    assert [entry["chat_id"] for entry in report["restarted"]] == [
        "agent-failed",
        "agent-pi",
        "agent-current",
    ]
    assert report["not_updated"] == [
        {"chat_id": "agent-failed", "title": "Budget", "detail": "swap: disk full"}
    ]
    assert capsys.readouterr().err == (
        "agent upgrade: skipped Notes: agent type 'pi' has no upgrade support\n"
    )


class _ScriptedHttp(update_runtime.HttpClient):
    """Answers the chat-list reads and the interrupt posts from scripts, one page (or None for no
    answer) per call, the last one repeating."""

    def __init__(
        self,
        pages: list[update_runtime.FetchedPage | None],
        posts: list[update_runtime.FetchedPage | None] | None = None,
    ) -> None:
        self._pages = pages
        self._posts = posts or [None]
        self.reads = 0
        self.posted: list[str] = []

    def get_page(self, url: str, timeout: float) -> update_runtime.FetchedPage | None:
        self.reads += 1
        return self._pages.pop(0) if len(self._pages) > 1 else self._pages[0]

    def post_json(
        self, url: str, body: Any, timeout: float
    ) -> update_runtime.FetchedPage | None:
        self.posted.append(url)
        return self._posts.pop(0) if len(self._posts) > 1 else self._posts[0]


class _FakeClock:
    """A clock that advances by ``step`` on every read."""

    def __init__(self, step: float) -> None:
        self.now = 0.0
        self.step = step

    def __call__(self) -> float:
        self.now += self.step
        return self.now


def _registered_workspace(tmp_path: Path) -> Path:
    registry = tmp_path / update_layout.APPS_REGISTRY_PATH
    registry.parent.mkdir(parents=True)
    registry.write_text('[[apps]]\nname = "chat"\nurl = "http://127.0.0.1:9"\n')
    return tmp_path


def _page(status: int, body: object) -> update_runtime.FetchedPage:
    return update_runtime.FetchedPage(
        status=status,
        body=json.dumps(body),
        headers={"content-type": "application/json"},
    )


def test_a_restart_the_chat_app_cannot_take_is_reported_failed_not_forced(
    tmp_path: Path,
) -> None:
    """Nothing here restarts an agent behind the chat app's back: with the app gone between the
    list and the restart, the chat is reported failed for the user to decide about."""
    http = _ScriptedHttp(
        [_page(200, {"chats": [_chat("agent-idle", "Trip", "idle")]})], [None]
    )

    report = update_agent_restarts.restart_idle_agents(
        _registered_workspace(tmp_path),
        _OWN_CHAT,
        set(),
        http,
        is_only_out_of_date=False,
        out_of_date_agents=None,
    )

    assert report["restarted"] == [] and report["left_running"] == []
    assert [entry["chat_id"] for entry in report["failed"]] == ["agent-idle"]
    assert "did not answer" in report["failed"][0]["detail"]


def test_the_chat_list_is_retried_while_the_restarted_chat_app_comes_back(
    tmp_path: Path,
) -> None:
    http = _ScriptedHttp(
        [
            None,
            _page(503, {}),
            _page(200, {"chats": [_chat("agent-idle", "Trip", "idle")]}),
        ]
    )
    slept: list[float] = []

    chats = update_agent_restarts.fetch_chat_list(
        _registered_workspace(tmp_path), http, _FakeClock(0.0), slept.append
    )

    assert [chat.chat_id for chat in chats] == ["agent-idle"]
    assert slept == [update_agent_restarts.CHAT_LIST_RETRY_INTERVAL_SECONDS] * 2


def test_a_chat_app_that_never_answers_restarts_nothing_and_says_why(
    tmp_path: Path,
) -> None:
    http = _ScriptedHttp([_page(503, {})])

    with pytest.raises(
        update_agent_restarts.ChatListUnavailableError, match="HTTP 503"
    ):
        update_agent_restarts.fetch_chat_list(
            _registered_workspace(tmp_path),
            http,
            _FakeClock(update_agent_restarts.CHAT_LIST_RETRY_WINDOW_SECONDS / 3),
            lambda _: None,
        )
    assert http.reads > 1
    assert http.posted == []


def test_the_pass_is_restarted_once_the_chat_app_finds_it_idle(tmp_path: Path) -> None:
    """Busy and unanswered restarts are asked again; the chat app decides when the turn is over."""
    http = _ScriptedHttp(
        [_page(200, {"chats": []})],
        [_page(409, {"busy_with": "working"}), None, _page(200, {"status": "ok"})],
    )

    restart = update_agent_restarts.restart_when_idle(
        _registered_workspace(tmp_path),
        _OWN_CHAT,
        http,
        False,
        None,
        _FakeClock(0.0),
        lambda _: None,
    )

    assert isinstance(restart, update_agent_restarts.InterruptOutcome)
    assert restart.verdict is update_agent_restarts.InterruptVerdict.RESTARTED
    assert len(http.posted) == 3


def test_a_pass_still_busy_at_the_deadline_is_not_restarted(tmp_path: Path) -> None:
    http = _ScriptedHttp(
        [_page(200, {"chats": []})], [_page(409, {"busy_with": "working"})]
    )

    problem = update_agent_restarts.restart_when_idle(
        _registered_workspace(tmp_path),
        _OWN_CHAT,
        http,
        False,
        None,
        _FakeClock(update_agent_restarts.SELF_RESTART_DEADLINE_SECONDS),
        lambda _: None,
    )

    assert problem == "it was still working after 30 minutes"


@pytest.mark.parametrize(
    "restart_report, expected_line",
    [
        (
            {
                "restarted": [],
                "left_running": [
                    {
                        "chat_id": "agent-working",
                        "title": "Research",
                        "busy_with": "working",
                    }
                ],
                "failed": [
                    {"chat_id": "agent-failing", "title": "Budget", "detail": "x"}
                ],
                "not_updated": [],
                "own_chat_out_of_date": False,
            },
            'still running the previous version: "Research" (agent-working), "Budget" (agent-failing).',
        ),
        (None, "Restarting the workspace's other chats did not run"),
    ],
    ids=["some-not-restarted", "restart-agents-failed"],
)
def test_the_note_names_every_chat_not_restarted_or_that_none_were(
    restart_report: update_agent_restarts.RestartReport | None, expected_line: str
) -> None:
    note = update_agent_restarts.compose_self_restart_note(
        "Claude Code  2.1.300\n", restart_report
    )

    assert note.startswith(
        "<background-task-report>\n<summary>Restarted to finish the update</summary>\n"
    )
    assert "what the update installed: Claude Code 2.1.300." in note
    assert expected_line in note


def test_the_note_ends_a_reason_that_already_ends_in_a_period_with_just_that_one() -> (
    None
):
    note = update_agent_restarts.compose_self_restart_note(
        "Picks up Claude Code 2.1.311 and the updated pi task extension. ", None
    )

    assert (
        "what the update installed: Picks up Claude Code 2.1.311 and the updated pi task "
        "extension.\n" in note
    )


def _turn_the_agent_upgrade_off(workspace: Path) -> None:
    config = workspace / update_agent_upgrade.UPDATES_CONFIG_PATH
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text("upgrade_agents = false\n")


@pytest.mark.parametrize(
    ("is_agent_upgrade_on", "expected_request"),
    [(True, _ONLY_IF_IDLE_UPGRADING_FILES), (False, _ONLY_IF_IDLE)],
    ids=["upgrade-on", "upgrade-off"],
)
def test_restart_self_restarts_the_chat_from_a_helper_the_restart_cannot_kill(
    fake_chat_app: FakeChatAppServer,
    recording_messengers: RecordingMessengers,
    is_agent_upgrade_on: bool,
    expected_request: dict[str, bool],
) -> None:
    """The helper is detached and carries no agent id, so the stop half of the restart, which
    kills every process carrying the chat's agent id, leaves it alive to send the note. It asks
    the restart to upgrade the chat's agent files unless the template turns that off."""
    workspace = fake_chat_app.workspace
    recording_messengers.install_message_chat(workspace)
    if not is_agent_upgrade_on:
        _turn_the_agent_upgrade_off(workspace)
    report_path = workspace / "agent-restarts.json"
    report_path.write_text(
        json.dumps(
            {
                "restarted": [],
                "left_running": [
                    {
                        "chat_id": "agent-working",
                        "title": "Research",
                        "busy_with": "working",
                    }
                ],
                "failed": [],
            }
        )
    )
    env = {key: value for key, value in os.environ.items() if key != "MINDS_CHAT_ID"}
    env["MNGR_AGENT_ID"] = _OWN_CHAT

    started = subprocess.run(
        [
            sys.executable,
            str(_UPDATE_SELF_SCRIPT),
            "restart-self",
            "--reason",
            "Claude Code 2.1.300",
            "--restart-report",
            str(report_path),
            "--repo-root",
            str(workspace),
        ],
        cwd=workspace,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert started.returncode == 0, started.stderr

    deadline = time.monotonic() + _DELIVERY_DEADLINE_SECONDS
    while not recording_messengers.calls():
        assert time.monotonic() < deadline, "the helper never sent the note"
        time.sleep(0.1)
    assert fake_chat_app.interrupts == [(_OWN_CHAT, expected_request)]
    [note_call] = recording_messengers.calls()
    assert note_call["messenger"] == "message_chat.py"
    assert note_call["argv"][:2] == [_OWN_CHAT, "--message-file"]
    assert note_call["agent_id"] is None
    assert "Claude Code 2.1.300" in note_call["text"]
    assert '"Research" (agent-working)' in note_call["text"]


def test_a_self_restart_that_never_happens_tells_the_chat_so(
    fake_chat_app: FakeChatAppServer, recording_messengers: RecordingMessengers
) -> None:
    """The results message has told the user this chat restarts; when it does not, the chat
    is told so instead of the success note."""
    workspace = fake_chat_app.workspace
    recording_messengers.install_message_chat(workspace)
    fake_chat_app.interrupt_answers = {
        _OWN_CHAT: [(500, {"detail": "mngr start failed"})]
    }

    rc = update_agent_restarts.restart_self_when_idle(
        workspace,
        _OWN_CHAT,
        update_runtime.HttpClient(),
        update_runtime.Runner(),
        True,
        None,
        _FakeClock(update_agent_restarts.SELF_RESTART_DEADLINE_SECONDS),
        lambda _: None,
    )

    assert rc == 1
    [failure_call] = recording_messengers.calls()
    assert failure_call["messenger"] == "message_chat.py"
    assert failure_call["argv"][:2] == [_OWN_CHAT, "--message-file"]
    assert "the restart kept failing (mngr start failed)" in failure_call["text"]


def test_a_self_restart_that_kept_its_old_agent_files_is_logged_and_still_confirmed(
    fake_chat_app: FakeChatAppServer,
    recording_messengers: RecordingMessengers,
    capsys: pytest.CaptureFixture[str],
) -> None:
    workspace = fake_chat_app.workspace
    recording_messengers.install_message_chat(workspace)
    note_dir = workspace / update_agent_restarts.SELF_RESTART_DIR_REL
    note_dir.mkdir(parents=True)
    (note_dir / update_agent_restarts.SELF_RESTART_NOTE_NAME).write_text("the note")
    fake_chat_app.interrupt_answers = {
        _OWN_CHAT: [
            (
                200,
                {
                    "status": "ok",
                    "agent_files": "failed",
                    "agent_files_detail": "swap: disk full",
                },
            )
        ]
    }

    rc = update_agent_restarts.restart_self_when_idle(
        workspace,
        _OWN_CHAT,
        update_runtime.HttpClient(),
        update_runtime.Runner(),
        True,
        None,
        _FakeClock(0.0),
        lambda _: None,
    )

    assert rc == 0
    assert fake_chat_app.interrupts == [(_OWN_CHAT, _ONLY_IF_IDLE_UPGRADING_FILES)]
    assert [call["text"] for call in recording_messengers.calls()] == ["the note"]
    assert (
        f"Chat {_OWN_CHAT}'s agent files were not upgraded (failed): swap: disk full"
        in capsys.readouterr().out
    )


def test_a_self_restart_leaves_the_chat_alone_once_it_runs_another_recurrence(
    fake_chat_app: FakeChatAppServer, recording_messengers: RecordingMessengers
) -> None:
    """Every update runs in the one Updates chat, so a helper still waiting when the next update's lead has taken
    the chat would restart that lead mid-run: it tells its own update's lead by the recurrence id."""
    workspace = fake_chat_app.workspace
    recording_messengers.install_message_chat(workspace)
    fake_chat_app.answers = [
        (
            200,
            {
                "chats": [
                    _chat(
                        _OWN_CHAT,
                        "Updates",
                        "idle",
                        agent_id="agent-next-lead",
                        recurrence_id="recurrence-agent-next-lead",
                    )
                ]
            },
        )
    ]

    rc = update_agent_restarts.restart_self_when_idle(
        repo_root=workspace,
        chat_id=_OWN_CHAT,
        http=update_runtime.HttpClient(),
        runner=update_runtime.Runner(),
        is_agent_files_upgrade_asked=True,
        recurrence_id="recurrence-agent-lead",
        monotonic=_FakeClock(0.0),
        sleep=lambda _: None,
    )

    assert fake_chat_app.interrupts == []
    assert recording_messengers.calls() == []
    assert rc == 0


def test_a_self_restart_restarts_its_own_lead_while_the_chat_runs_its_recurrence(
    fake_chat_app: FakeChatAppServer, recording_messengers: RecordingMessengers
) -> None:
    workspace = fake_chat_app.workspace
    recording_messengers.install_message_chat(workspace)
    note_dir = workspace / update_agent_restarts.SELF_RESTART_DIR_REL
    note_dir.mkdir(parents=True)
    (note_dir / update_agent_restarts.SELF_RESTART_NOTE_NAME).write_text("the note")
    fake_chat_app.answers = [
        (
            200,
            {
                "chats": [
                    _chat(
                        _OWN_CHAT,
                        "Updates",
                        "idle",
                        agent_id="agent-lead",
                        recurrence_id="recurrence-agent-lead",
                    )
                ]
            },
        )
    ]

    rc = update_agent_restarts.restart_self_when_idle(
        repo_root=workspace,
        chat_id=_OWN_CHAT,
        http=update_runtime.HttpClient(),
        runner=update_runtime.Runner(),
        is_agent_files_upgrade_asked=True,
        recurrence_id="recurrence-agent-lead",
        monotonic=_FakeClock(0.0),
        sleep=lambda _: None,
    )

    assert rc == 0
    assert fake_chat_app.interrupts == [(_OWN_CHAT, _ONLY_IF_IDLE_UPGRADING_FILES)]
    assert [call["text"] for call in recording_messengers.calls()] == ["the note"]


def test_restart_self_helper_holds_the_recurrence_id_of_the_lead_that_started_it(
    fake_chat_app: FakeChatAppServer, recording_messengers: RecordingMessengers
) -> None:
    workspace = fake_chat_app.workspace
    recording_messengers.install_message_chat(workspace)
    fake_chat_app.answers = [
        (
            200,
            {
                "chats": [
                    _chat(
                        _OWN_CHAT,
                        "Updates",
                        "idle",
                        agent_id="agent-next-lead",
                        recurrence_id="recurrence-agent-next-lead",
                    )
                ]
            },
        )
    ]
    env = {key: value for key, value in os.environ.items() if key != "MINDS_CHAT_ID"}
    env["MNGR_AGENT_ID"] = _OWN_CHAT
    env["MINDS_RECURRENCE_ID"] = "recurrence-agent-lead"

    started = subprocess.run(
        [
            sys.executable,
            str(_UPDATE_SELF_SCRIPT),
            "restart-self",
            "--reason",
            "Claude Code 2.1.300",
            "--restart-report",
            str(workspace / "no-report.json"),
            "--repo-root",
            str(workspace),
        ],
        cwd=workspace,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert started.returncode == 0, started.stderr

    helper_log = (
        workspace
        / update_agent_restarts.SELF_RESTART_DIR_REL
        / update_agent_restarts.SELF_RESTART_LOG_NAME
    )
    deadline = time.monotonic() + _DELIVERY_DEADLINE_SECONDS
    while not any(
        ending in helper_log.read_text()
        for ending in ("left it alone", "Restarted chat", "was not restarted")
    ):
        assert time.monotonic() < deadline, "the helper never ended"
        time.sleep(0.1)
    assert "now runs recurrence-agent-next-lead" in helper_log.read_text()
    assert fake_chat_app.interrupts == []
    assert recording_messengers.calls() == []
