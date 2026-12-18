"""Tests for how the run record says a run was started, the needs-decision verdict, and the
chats ``run-status stop-chats`` pauses for an apply and ``resume-chats`` brings back.

The pause and resume run through ``update_self.main`` against the ``fake_agents`` fixture: a fake
``mngr`` keeping the workspace's agents, and a recording chat messenger in the test's tree.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Sequence
from pathlib import Path

import pytest
from imbue.chat.config import DEFAULT_CHAT_DATA_DIR
from imbue.chat.main_chat import MAIN_CHAT_FILENAME, MainChatStore
from imbue.chat.primitives import ChatId

from update_self_skill import (
    update_apply_contract,
    update_chat_pause,
    update_resume_note,
    update_self,
)
from update_self_skill.agents_testing import FakeAgents, chat, worker
from update_self_skill.chat_app_testing import FakeChatAppServer

_LEAD = "update-to-minds-v0-9-0"


def _listed_agent(
    agent_id: str,
    *,
    is_worker: bool = False,
    lead_agent: str = "",
    chat_label: str = "",
) -> update_chat_pause.ListedAgent:
    """A WAITING chat, or a worker, as the listing reads it: unarchived and outside any recurrence."""
    return update_chat_pause.ListedAgent(
        id=agent_id,
        name=agent_id,
        state="WAITING",
        is_primary=False,
        is_chat=not is_worker,
        is_worker=is_worker,
        lead_agent=lead_agent,
        chat_label=chat_label,
        is_archived=False,
        recurrence_id="",
    )


def _main(tmp_path: Path, *args: str) -> int:
    return update_self.main([*args, "--repo-root", str(tmp_path)])


def _record(tmp_path: Path) -> update_apply_contract.RunStatus:
    status = update_apply_contract.read_run_status(tmp_path)
    assert status is not None
    return status


def _workspace_agents() -> list[dict[str, object]]:
    """The lead and its worker, the services agent, an automation, and other chats in every state."""
    return [
        chat("agent-lead", _LEAD, "RUNNING"),
        worker("agent-update-self", "update-self", "RUNNING", lead_agent="agent-lead"),
        worker(
            "agent-sub", "update-self-tests", "RUNNING", lead_agent="agent-update-self"
        ),
        {
            "id": "agent-services",
            "name": "main",
            "state": "RUNNING",
            "labels": {"is_primary": "true", "user_created": "true"},
        },
        {"id": "agent-nightly", "name": "nightly", "state": "RUNNING", "labels": {}},
        chat("agent-busy", "Fix-the-login", "RUNNING"),
        worker("agent-helper", "login-tests", "RUNNING", lead_agent="agent-busy"),
        chat("agent-idle", "Plan-the-trip", "WAITING"),
        chat("agent-asleep", "Old-chat", "STOPPED"),
    ]


def test_stop_chats_pauses_what_is_busy_and_resume_brings_each_back_with_one_note(
    tmp_path: Path, fake_agents: FakeAgents
) -> None:
    fake_agents.set_agents(_workspace_agents())
    assert _main(tmp_path, "run-status", "start") == 0

    assert _main(tmp_path, "run-status", "stop-chats") == 0

    # Only the busy chat and the other chat's busy worker are paused: never the lead, anything
    # in the dispatch tree under it, the services agent, an automation, or a chat that has
    # ended its turn.
    assert fake_agents.states() == {
        _LEAD: "RUNNING",
        "update-self": "RUNNING",
        "update-self-tests": "RUNNING",
        "main": "RUNNING",
        "nightly": "RUNNING",
        "Fix-the-login": "STOPPED",
        "login-tests": "STOPPED",
        "Plan-the-trip": "WAITING",
        "Old-chat": "STOPPED",
    }
    assert [
        (entry.id, entry.chat_id, entry.is_worker, entry.lead_chat_id)
        for entry in _record(tmp_path).stopped_agents
    ] == [
        ("agent-busy", "agent-busy", False, ""),
        ("agent-helper", "agent-helper", True, "agent-busy"),
    ]

    assert (
        _main(
            tmp_path,
            "run-status",
            "resume-chats",
            "--landed",
            "minds-v0.9.0",
            "--wip-commit",
            "0123abc",
        )
        == 0
    )

    assert fake_agents.states()["Fix-the-login"] == "WAITING"
    assert fake_agents.states()["login-tests"] == "WAITING"
    # One note, to the chat: its own pause, and its worker, which does not pick itself back up.
    assert fake_agents.notes() == {
        "agent-busy": update_resume_note.compose_resume_note(
            landed_ref="minds-v0.9.0",
            is_chat_paused=True,
            wip_commit="0123abc",
            interrupted_tasks=[],
            restarted_workers=["login-tests"],
        )
    }

    fake_agents.clear_calls()
    assert _main(tmp_path, "run-status", "resume-chats") == 0
    assert fake_agents.mngr_verbs() == []
    assert fake_agents.notes() == {}


def test_the_apply_pauses_the_routines_before_any_chat_and_lets_them_run_again_after_every_chat_is_back(
    tmp_path: Path, fake_agents: FakeAgents
) -> None:
    fake_agents.set_agents(_workspace_agents())
    assert _main(tmp_path, "run-status", "start") == 0

    assert _main(tmp_path, "run-status", "stop-chats") == 0
    paused = fake_agents.tools_in_order()
    fake_agents.clear_calls()
    assert _main(tmp_path, "run-status", "resume-chats") == 0
    resumed = fake_agents.tools_in_order()

    # Paused first, so a routine's run waiting on its chat stops as paused before the chat stops under it;
    # resumed last, so that run's next one finds the chat at work again.
    assert paused[0] == "routines" and paused.count("routines") == 1
    assert "mngr" in paused[1:]
    assert resumed[-1] == "routines" and resumed.count("routines") == 1
    assert fake_agents.routines_calls() == ["resume-after-update"]


def test_a_pause_for_memory_leaves_the_routines_running_and_a_resume_with_nothing_to_resume_still_lets_them_run(
    tmp_path: Path, fake_agents: FakeAgents
) -> None:
    fake_agents.set_agents(
        [chat("agent-lead", _LEAD, "RUNNING"), chat("agent-a", "Chat-A", "WAITING")]
    )
    assert _main(tmp_path, "run-status", "start") == 0

    assert _main(tmp_path, "run-status", "stop-chats", "--agent", "Chat-A") == 0
    assert fake_agents.routines_calls() == []
    fake_agents.clear_calls()
    assert _main(tmp_path, "run-status", "stop-chats") == 0
    assert _main(tmp_path, "run-status", "resume-chats") == 0

    assert fake_agents.routines_calls() == ["pause-for-update", "resume-after-update"]


def test_a_checkout_whose_routines_cannot_pause_leaves_them_running_and_the_pause_goes_on(
    tmp_path: Path, fake_agents: FakeAgents, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_agents.set_agents(
        [chat("agent-lead", _LEAD, "RUNNING"), chat("agent-a", "Chat-A", "RUNNING")]
    )
    fake_agents.fail(
        {"routines": {"pause-for-update": update_chat_pause.ROUTINES_USAGE_ERROR_EXIT}}
    )
    assert _main(tmp_path, "run-status", "start") == 0

    assert _main(tmp_path, "run-status", "stop-chats") == 0

    assert "predate pausing for an update" in capsys.readouterr().out
    assert fake_agents.states()["Chat-A"] == "STOPPED"


def test_routines_that_would_not_pause_are_an_error_and_the_chats_are_paused_all_the_same(
    tmp_path: Path, fake_agents: FakeAgents, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_agents.set_agents(
        [chat("agent-lead", _LEAD, "RUNNING"), chat("agent-a", "Chat-A", "RUNNING")]
    )
    fake_agents.fail({"routines": {"pause-for-update": 1}})
    assert _main(tmp_path, "run-status", "start") == 0

    assert _main(tmp_path, "run-status", "stop-chats") == 1

    assert "could not pause the routines" in capsys.readouterr().err
    assert fake_agents.states()["Chat-A"] == "STOPPED"


def test_a_start_the_lead_records_again_keeps_the_chats_it_has_not_resumed(
    tmp_path: Path, fake_agents: FakeAgents
) -> None:
    """Re-taking its lease, or resuming after an override, records the start again."""
    fake_agents.set_agents(
        [chat("agent-lead", _LEAD, "RUNNING"), chat("agent-a", "Chat-A", "RUNNING")]
    )
    assert _main(tmp_path, "run-status", "start") == 0
    assert _main(tmp_path, "run-status", "stop-chats") == 0

    assert _main(tmp_path, "run-status", "start") == 0
    assert _main(tmp_path, "run-status", "resume-chats") == 0

    assert fake_agents.states()["Chat-A"] == "WAITING"
    assert set(fake_agents.notes()) == {"agent-a"}


def test_the_next_run_brings_back_the_chats_a_lead_that_ended_left_paused(
    tmp_path: Path, fake_agents: FakeAgents
) -> None:
    """A lead that dies between its pause and its resume is closed out without resuming them."""
    fake_agents.set_agents(
        [chat("agent-lead", _LEAD, "RUNNING"), chat("agent-a", "Chat-A", "RUNNING")]
    )
    assert _main(tmp_path, "run-status", "start") == 0
    assert _main(tmp_path, "run-status", "stop-chats") == 0
    assert (
        _main(
            tmp_path,
            "run-status",
            "verdict",
            "STUCK",
            "--chat",
            _LEAD,
            "--detail",
            "gone",
        )
        == 0
    )

    next_lead = f"{_LEAD}-2"
    assert _main(tmp_path, "run-status", "start", "--chat", next_lead) == 0
    assert _main(tmp_path, "run-status", "resume-chats", "--chat", next_lead) == 0

    assert fake_agents.states()["Chat-A"] == "WAITING"
    assert set(fake_agents.notes()) == {"agent-a"}


def test_a_second_pause_tells_a_chat_only_about_what_it_has_not_heard() -> None:
    told = update_apply_contract.StoppedAgent(
        id="agent-a",
        name="Chat-A",
        chat_id="agent-a",
        interrupted_tasks=["Run the test suite"],
        is_restarted=True,
        is_told=True,
    )
    untold = update_apply_contract.StoppedAgent(
        id="agent-b",
        name="Chat-B",
        chat_id="agent-b",
        interrupted_tasks=["Build the docs"],
    )
    record = [told, untold]

    update_chat_pause.merge_stopped(
        record,
        update_apply_contract.StoppedAgent(
            id="agent-a", name="Chat-A", chat_id="agent-a"
        ),
    )
    update_chat_pause.merge_stopped(
        record,
        update_apply_contract.StoppedAgent(
            id="agent-b", name="Chat-B", chat_id="agent-b", interrupted_tasks=["Lint"]
        ),
    )

    assert [(entry.id, entry.interrupted_tasks, entry.is_told) for entry in record] == [
        ("agent-a", [], False),
        ("agent-b", ["Build the docs", "Lint"], False),
    ]


def test_a_chat_still_owed_a_note_and_paused_again_while_idle_is_still_told(
    tmp_path: Path, fake_agents: FakeAgents
) -> None:
    """Started again by a resume whose note never arrived, it sits idle; pausing it for memory
    must not drop the note it is still owed."""
    fake_agents.set_agents(
        [chat("agent-lead", _LEAD, "RUNNING"), chat("agent-a", "Chat-A", "RUNNING")]
    )
    assert _main(tmp_path, "run-status", "start") == 0
    assert _main(tmp_path, "run-status", "stop-chats") == 0
    fake_agents.fail({"message": ["agent-a"]})
    assert _main(tmp_path, "run-status", "resume-chats") != 0
    fake_agents.fail({})
    assert _main(tmp_path, "run-status", "stop-chats", "--agent", "Chat-A") == 0
    fake_agents.clear_calls()

    assert _main(tmp_path, "run-status", "resume-chats") == 0

    assert fake_agents.states()["Chat-A"] == "WAITING"
    assert set(fake_agents.notes()) == {"agent-a"}


def test_a_paused_chat_deleted_before_the_resume_does_not_hold_it_open(
    tmp_path: Path, fake_agents: FakeAgents
) -> None:
    fake_agents.set_agents(
        [
            chat("agent-lead", _LEAD, "RUNNING"),
            chat("agent-a", "Chat-A", "RUNNING"),
            chat("agent-b", "Chat-B", "RUNNING"),
        ]
    )
    assert _main(tmp_path, "run-status", "start") == 0
    assert _main(tmp_path, "run-status", "stop-chats") == 0
    fake_agents.set_agents(
        [chat("agent-lead", _LEAD, "RUNNING"), chat("agent-b", "Chat-B", "STOPPED")]
    )
    fake_agents.fail({"start": ["agent-a"]})

    assert _main(tmp_path, "run-status", "resume-chats") == 0

    assert set(fake_agents.notes()) == {"agent-b"}
    assert all(entry.is_told for entry in _record(tmp_path).stopped_agents)


def test_a_paused_chat_whose_recurrence_moved_on_during_the_pause_is_left_stopped_and_untold(
    tmp_path: Path, fake_agents: FakeAgents
) -> None:
    """A routine's chat paused mid-turn ends its run, and the routine's next run can start a new recurrence
    before the resume: the paused agent is then archived, never to run again, and the chat's new agent knows
    nothing of the paused work."""
    fake_agents.set_agents(
        [
            chat("agent-lead", _LEAD, "RUNNING"),
            chat(
                "agent-run-1",
                "Nightly-digest",
                "RUNNING",
                recurrence_id="recurrence-agent-run-1",
                recurrence_seq="1",
            ),
            chat("agent-b", "Chat-B", "RUNNING"),
        ]
    )
    assert _main(tmp_path, "run-status", "start") == 0
    assert _main(tmp_path, "run-status", "stop-chats") == 0
    fake_agents.set_agents(
        [
            chat("agent-lead", _LEAD, "RUNNING"),
            chat(
                "agent-run-1",
                "Nightly-digest-1-agent-run-1",
                "STOPPED",
                recurrence_id="recurrence-agent-run-1",
                recurrence_seq="1",
                chat_id="agent-run-1",
                chat_seq="1",
                archived_at="2026-12-04T10:00:00+00:00",
            ),
            chat(
                "agent-run-2",
                "Nightly-digest",
                "RUNNING",
                recurrence_id="recurrence-agent-run-2",
                recurrence_seq="2",
                chat_id="agent-run-1",
                chat_seq="2",
            ),
            chat("agent-b", "Chat-B", "STOPPED"),
        ]
    )
    fake_agents.clear_calls()

    assert _main(tmp_path, "run-status", "resume-chats") == 0

    assert fake_agents.mngr_verbs() == [["start", "agent-b"]]
    assert set(fake_agents.notes()) == {"agent-b"}
    assert all(entry.is_told for entry in _record(tmp_path).stopped_agents)


def test_stop_chats_pauses_from_a_listing_that_exited_non_zero(
    tmp_path: Path, fake_agents: FakeAgents
) -> None:
    """``--on-error continue`` exits non-zero for one provider's failure, still listing the rest."""
    fake_agents.set_agents(
        [chat("agent-lead", _LEAD, "RUNNING"), chat("agent-a", "Chat-A", "RUNNING")]
    )
    fake_agents.fail({"list": []})
    assert _main(tmp_path, "run-status", "start") == 0

    assert _main(tmp_path, "run-status", "stop-chats") == 0

    assert fake_agents.states()["Chat-A"] == "STOPPED"


def test_a_worker_whose_lead_chat_is_gone_is_resumed_without_holding_the_resume_open(
    tmp_path: Path, fake_agents: FakeAgents
) -> None:
    """No later try can tell a chat that no longer exists, so that is not left for a re-run."""
    fake_agents.set_agents(
        [
            chat("agent-lead", _LEAD, "RUNNING"),
            worker("agent-w", "orphan-tests", "RUNNING", lead_agent="agent-gone"),
        ]
    )
    assert _main(tmp_path, "run-status", "start") == 0
    assert _main(tmp_path, "run-status", "stop-chats") == 0
    fake_agents.fail({"gone": ["agent-gone"]})

    assert (
        _main(tmp_path, "run-status", "resume-chats", "--landed", "minds-v0.9.0") == 0
    )

    assert fake_agents.states()["orphan-tests"] == "WAITING"
    assert [
        (entry.is_restarted, entry.is_told)
        for entry in _record(tmp_path).stopped_agents
    ] == [(True, True)]


def test_resume_chats_finishes_only_what_an_earlier_run_left_undone(
    tmp_path: Path, fake_agents: FakeAgents
) -> None:
    fake_agents.set_agents(
        [
            chat("agent-lead", _LEAD, "RUNNING"),
            chat("agent-a", "Chat-A", "RUNNING"),
            chat("agent-b", "Chat-B", "RUNNING"),
        ]
    )
    assert _main(tmp_path, "run-status", "start") == 0
    assert _main(tmp_path, "run-status", "stop-chats") == 0
    fake_agents.fail({"start": ["agent-b"], "message": ["agent-a"]})

    assert (
        _main(tmp_path, "run-status", "resume-chats", "--landed", "minds-v0.9.0") == 1
    )

    progress = {
        entry.id: (entry.is_restarted, entry.is_told)
        for entry in _record(tmp_path).stopped_agents
    }
    assert progress == {"agent-a": (True, False), "agent-b": (False, False)}

    fake_agents.fail({})
    fake_agents.clear_calls()
    assert (
        _main(tmp_path, "run-status", "resume-chats", "--landed", "minds-v0.9.0") == 0
    )

    # Chat A, already running again, is only told; chat B is started and told.
    assert fake_agents.mngr_verbs() == [["start", "agent-b"]]
    assert set(fake_agents.notes()) == {"agent-a", "agent-b"}


def test_a_worker_naming_no_lead_chat_is_resumed_without_holding_the_resume_open(
    tmp_path: Path, fake_agents: FakeAgents
) -> None:
    """A worker from before the lead_agent label has no chat to tell; that is not left for a re-run."""
    fake_agents.set_agents(
        [
            chat("agent-lead", _LEAD, "RUNNING"),
            {
                "id": "agent-orphan",
                "name": "old-worker",
                "state": "RUNNING",
                "labels": {"agent_created": "true"},
            },
        ]
    )
    assert _main(tmp_path, "run-status", "start") == 0
    assert _main(tmp_path, "run-status", "stop-chats") == 0
    assert fake_agents.states()["old-worker"] == "STOPPED"

    assert _main(tmp_path, "run-status", "resume-chats") == 0

    assert fake_agents.states()["old-worker"] == "WAITING"
    assert fake_agents.notes() == {}
    fake_agents.clear_calls()
    assert _main(tmp_path, "run-status", "resume-chats") == 0
    assert fake_agents.mngr_verbs() == []


def test_stop_chats_pauses_a_named_agent_for_memory_and_refuses_one_it_may_not(
    tmp_path: Path, fake_agents: FakeAgents
) -> None:
    fake_agents.set_agents(_workspace_agents())
    assert _main(tmp_path, "run-status", "start") == 0

    # A chat that ended its turn is paused when named, the way the lead frees memory mid-run.
    assert _main(tmp_path, "run-status", "stop-chats", "--agent", "Plan-the-trip") == 0
    assert fake_agents.states()["Plan-the-trip"] == "STOPPED"

    # The update's own worker and a name nothing carries are refused outright, pausing nothing.
    fake_agents.clear_calls()
    assert _main(tmp_path, "run-status", "stop-chats", "--agent", "update-self") == 1
    assert _main(tmp_path, "run-status", "stop-chats", "--agent", "no-such-chat") == 1
    assert fake_agents.mngr_verbs() == []
    assert [entry.id for entry in _record(tmp_path).stopped_agents] == ["agent-idle"]


def test_a_chat_paused_for_memory_while_idle_is_left_stopped_and_told_nothing(
    tmp_path: Path, fake_agents: FakeAgents, capsys: pytest.CaptureFixture[str]
) -> None:
    """Starting it would take back the memory its pause freed, and a note would start a turn in a
    chat with nothing to carry on with; the user's next message starts it."""
    fake_agents.set_agents(_workspace_agents())
    assert _main(tmp_path, "run-status", "start") == 0
    assert _main(tmp_path, "run-status", "stop-chats", "--agent", "Plan-the-trip") == 0
    assert _main(tmp_path, "run-status", "stop-chats") == 0
    fake_agents.clear_calls()
    capsys.readouterr()

    assert (
        _main(tmp_path, "run-status", "resume-chats", "--landed", "minds-v0.9.0") == 0
    )

    assert fake_agents.states()["Plan-the-trip"] == "STOPPED"
    assert ["start", "agent-idle"] not in fake_agents.mngr_verbs()
    assert fake_agents.states()["Fix-the-login"] == "WAITING"
    assert set(fake_agents.notes()) == {"agent-busy"}
    assert "Left Plan-the-trip stopped" in capsys.readouterr().out

    # Nothing is left for a later resume or the next run to bring back.
    fake_agents.clear_calls()
    assert _main(tmp_path, "run-status", "resume-chats") == 0
    assert fake_agents.mngr_verbs() == []
    assert _main(tmp_path, "run-status", "start", "--chat", f"{_LEAD}-2") == 0
    assert _record(tmp_path).stopped_agents == []


def test_a_resume_whose_only_pause_was_idle_still_names_the_chat_it_left_stopped(
    tmp_path: Path, fake_agents: FakeAgents, capsys: pytest.CaptureFixture[str]
) -> None:
    """The results message names each chat left stopped from the resume's own lines."""
    fake_agents.set_agents(_workspace_agents())
    assert _main(tmp_path, "run-status", "start") == 0
    assert _main(tmp_path, "run-status", "stop-chats", "--agent", "Plan-the-trip") == 0
    fake_agents.clear_calls()
    capsys.readouterr()

    assert _main(tmp_path, "run-status", "resume-chats") == 0

    assert "Left Plan-the-trip stopped" in capsys.readouterr().out
    assert fake_agents.mngr_verbs() == []
    assert fake_agents.notes() == {}


def test_a_chat_left_stopped_that_the_user_started_again_is_not_named_as_stopped(
    tmp_path: Path, fake_agents: FakeAgents, capsys: pytest.CaptureFixture[str]
) -> None:
    """Paused for memory early in the run, it is started by the user's next message long
    before the resume, and idle again by 5b, which pauses only busy chats."""
    fake_agents.set_agents(_workspace_agents())
    assert _main(tmp_path, "run-status", "start") == 0
    assert _main(tmp_path, "run-status", "stop-chats", "--agent", "Plan-the-trip") == 0
    fake_agents.set_agents(_workspace_agents())
    fake_agents.clear_calls()
    capsys.readouterr()

    assert _main(tmp_path, "run-status", "resume-chats") == 0

    out = capsys.readouterr().out
    assert "Left Plan-the-trip as it is" in out
    assert "Left Plan-the-trip stopped" not in out
    assert fake_agents.mngr_verbs() == []
    assert fake_agents.notes() == {}


def test_an_agent_still_being_created_is_never_paused_and_reads_as_started(
    tmp_path: Path, fake_agents: FakeAgents, capsys: pytest.CaptureFixture[str]
) -> None:
    """A stop mid-create would break the create, so neither a pause for memory nor the apply's pause stops an agent
    mngr is still creating; at the resume, a chat left stopped that reads STARTING is not named as stopped."""
    fake_agents.set_agents(
        [
            *_workspace_agents(),
            chat("agent-new", "New-chat", "STARTING"),
            worker("agent-new-tests", "new-tests", "STARTING", lead_agent="agent-busy"),
        ]
    )
    assert _main(tmp_path, "run-status", "start") == 0
    capsys.readouterr()

    assert _main(tmp_path, "run-status", "stop-chats", "--agent", "New-chat") == 0
    assert "Nothing to pause" in capsys.readouterr().out
    assert fake_agents.mngr_verbs() == []

    assert _main(tmp_path, "run-status", "stop-chats", "--agent", "Plan-the-trip") == 0
    assert _main(tmp_path, "run-status", "stop-chats") == 0
    assert fake_agents.states()["New-chat"] == "STARTING"
    assert fake_agents.states()["new-tests"] == "STARTING"
    assert [entry.id for entry in _record(tmp_path).stopped_agents] == [
        "agent-idle",
        "agent-busy",
        "agent-helper",
    ]

    fake_agents.set_agents(
        [
            {**agent, "state": "STARTING"} if agent["id"] == "agent-idle" else agent
            for agent in _workspace_agents()
        ]
    )
    capsys.readouterr()
    assert _main(tmp_path, "run-status", "resume-chats") == 0
    out = capsys.readouterr().out
    assert "Left Plan-the-trip as it is" in out
    assert "Left Plan-the-trip stopped" not in out


def test_a_chat_named_for_memory_mid_turn_is_brought_back_like_any_busy_chat(
    tmp_path: Path, fake_agents: FakeAgents
) -> None:
    fake_agents.set_agents(_workspace_agents())
    assert _main(tmp_path, "run-status", "start") == 0
    assert _main(tmp_path, "run-status", "stop-chats", "--agent", "Fix-the-login") == 0

    assert _main(tmp_path, "run-status", "resume-chats") == 0

    assert fake_agents.states()["Fix-the-login"] == "WAITING"
    assert set(fake_agents.notes()) == {"agent-busy"}


def test_the_main_chat_is_interrupted_for_the_apply_and_never_paused_for_memory(
    tmp_path: Path, fake_agents: FakeAgents, capsys: pytest.CaptureFixture[str]
) -> None:
    """The chat app starts the main chat again as soon as it stops, idle, so a stop interrupts it
    rather than holding it: the resume tells it what happened without starting it."""
    fake_agents.set_agents(
        [
            *_workspace_agents(),
            # The main chat has handed off once, so its live agent carries the chat's id.
            chat("agent-main-2", "Main", "RUNNING", chat_id="agent-main-1"),
        ]
    )
    # Written by the chat app's own store, so the file's place and shape are the ones it keeps.
    MainChatStore(path=tmp_path / DEFAULT_CHAT_DATA_DIR / MAIN_CHAT_FILENAME).write(
        ChatId("agent-main-1")
    )
    assert _main(tmp_path, "run-status", "start") == 0

    # Named to free memory, it is refused along with everything named beside it.
    capsys.readouterr()
    assert (
        _main(
            tmp_path,
            "run-status",
            "stop-chats",
            "--agent",
            "Main",
            "--agent",
            "Plan-the-trip",
        )
        == 1
    )
    assert "Main is the main chat" in capsys.readouterr().err
    assert fake_agents.mngr_verbs() == []

    assert _main(tmp_path, "run-status", "stop-chats") == 0
    assert "Interrupted the main chat Main" in capsys.readouterr().out
    assert fake_agents.states()["Main"] == "STOPPED"
    assert fake_agents.states()["Fix-the-login"] == "STOPPED"

    fake_agents.clear_calls()
    assert (
        _main(tmp_path, "run-status", "resume-chats", "--landed", "minds-v0.9.0") == 0
    )
    assert ["start", "agent-main-2"] not in fake_agents.mngr_verbs()
    assert ["start", "agent-busy"] in fake_agents.mngr_verbs()
    assert fake_agents.notes()[
        "agent-main-1"
    ] == update_resume_note.compose_resume_note(
        landed_ref="minds-v0.9.0",
        is_chat_paused=True,
        wip_commit="",
        interrupted_tasks=[],
        restarted_workers=[],
    )


@pytest.mark.parametrize(
    "landed_args, expected_restarts",
    [
        # Started again after the update landed, the paused chat and worker already run what it
        # installed; the main chat was started again by the chat app before the apply.
        (
            ["--landed", "minds-v0.9.0"],
            ["agent-idle", "agent-main-1"],
        ),
        # A resume before the apply (its exit 1) started them on the previous version.
        (
            [],
            ["agent-busy", "agent-helper", "agent-idle", "agent-main-1"],
        ),
    ],
)
def test_restart_agents_leaves_out_what_the_resume_started_after_the_update_landed(
    tmp_path: Path,
    fake_agents: FakeAgents,
    fake_chat_app: FakeChatAppServer,
    capsys: pytest.CaptureFixture[str],
    landed_args: list[str],
    expected_restarts: list[str],
) -> None:
    fake_agents.set_agents(
        [
            *_workspace_agents(),
            chat("agent-main-2", "Main", "RUNNING", chat_id="agent-main-1"),
        ]
    )
    MainChatStore(path=tmp_path / DEFAULT_CHAT_DATA_DIR / MAIN_CHAT_FILENAME).write(
        ChatId("agent-main-1")
    )
    listed = [
        ("agent-lead", _LEAD),
        ("agent-busy", "Fix-the-login"),
        ("agent-helper", "login-tests"),
        ("agent-idle", "Plan-the-trip"),
        ("agent-main-1", "Main"),
    ]
    fake_chat_app.answers = [
        (
            200,
            {
                "chats": [
                    {"chat_id": chat_id, "title": name, "name": name, "status": "idle"}
                    for chat_id, name in listed
                ]
            },
        )
    ]
    assert _main(tmp_path, "run-status", "start") == 0
    assert _main(tmp_path, "run-status", "stop-chats") == 0
    assert _main(tmp_path, "run-status", "resume-chats", *landed_args) == 0
    capsys.readouterr()

    assert _main(tmp_path, "restart-agents") == 0

    assert [chat_id for chat_id, _ in fake_chat_app.interrupts] == expected_restarts
    report = json.loads(capsys.readouterr().out)
    assert [entry["chat_id"] for entry in report["restarted"]] == expected_restarts


@pytest.mark.parametrize(
    ("updates_config", "expected_restarts", "is_own_chat_out_of_date"),
    [
        (None, ["agent-stale"], True),
        ("upgrade_agents = false\n", [], False),
    ],
    ids=["upgrade-on", "upgrade-off"],
)
def test_restart_agents_only_out_of_date_restarts_the_chats_whose_agent_files_mngr_would_rewrite(
    tmp_path: Path,
    fake_agents: FakeAgents,
    fake_chat_app: FakeChatAppServer,
    capsys: pytest.CaptureFixture[str],
    updates_config: str | None,
    expected_restarts: list[str],
    is_own_chat_out_of_date: bool,
) -> None:
    fake_agents.set_agents(
        [
            {**chat("agent-lead", _LEAD, "RUNNING"), "is_out_of_date": True},
            {**chat("agent-stale", "Plan-the-trip", "WAITING"), "is_out_of_date": True},
            chat("agent-current", "Fix-the-login", "WAITING"),
        ]
    )
    fake_chat_app.answers = [
        (
            200,
            {
                "chats": [
                    {
                        "chat_id": chat_id,
                        "title": name,
                        "name": name,
                        "status": "idle",
                        "active_agent": {"agent_id": chat_id},
                    }
                    for chat_id, name in [
                        ("agent-lead", _LEAD),
                        ("agent-stale", "Plan-the-trip"),
                        ("agent-current", "Fix-the-login"),
                    ]
                ]
            },
        )
    ]
    if updates_config is not None:
        config = tmp_path / "system" / "config" / "updates.toml"
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(updates_config)

    assert _main(tmp_path, "restart-agents", "--only-out-of-date") == 0

    assert fake_chat_app.interrupts == [
        (chat_id, {"only_if_idle": True, "upgrade_agent_files": True})
        for chat_id in expected_restarts
    ]
    report = json.loads(capsys.readouterr().out)
    assert [entry["chat_id"] for entry in report["restarted"]] == expected_restarts
    assert report["own_chat_out_of_date"] is is_own_chat_out_of_date
    dry_runs = [
        call
        for call in fake_agents.calls()
        if call["tool"] == "mngr" and call["argv"][0] == "upgrade"
    ]
    if updates_config is None:
        [dry_run] = dry_runs
        assert dry_run["argv"][:5] == [
            "upgrade",
            "agent-lead",
            "agent-stale",
            "agent-current",
            "--dry-run",
        ]
        assert dry_run["caller"] is None
    else:
        assert dry_runs == []


def test_stop_chats_warns_when_it_cannot_read_which_chat_is_the_main_chat(
    tmp_path: Path, fake_agents: FakeAgents, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_agents.set_agents(_workspace_agents())
    main_chat_file = tmp_path / update_chat_pause.MAIN_CHAT_FILE
    main_chat_file.parent.mkdir(parents=True)
    main_chat_file.write_text("{not json", encoding="utf-8")
    assert _main(tmp_path, "run-status", "start") == 0
    capsys.readouterr()

    assert _main(tmp_path, "run-status", "stop-chats") == 0

    assert "the main chat is treated like any other chat" in capsys.readouterr().err
    assert fake_agents.states()["Fix-the-login"] == "STOPPED"


def test_stop_chats_refuses_to_run_without_the_leads_identity(
    tmp_path: Path, fake_agents: FakeAgents, monkeypatch
) -> None:
    """Without its own id the lead cannot tell itself from the chats to pause."""
    fake_agents.set_agents(_workspace_agents())
    monkeypatch.delenv("MNGR_AGENT_ID")

    assert _main(tmp_path, "run-status", "stop-chats") == 1
    assert fake_agents.mngr_verbs() == []


def _runner_cmdline(*options: str) -> bytes:
    return b"\0".join(
        word.encode()
        for word in (
            "/usr/bin/python3",
            "/home/user/workspace/system/scripts/run_in_background.py",
            *options,
            "--",
            "uv",
            "run",
            "pytest",
        )
    )


def test_a_waiting_agent_whose_background_command_still_runs_is_paused_with_it(
    tmp_path: Path,
) -> None:
    """The command's report would start the agent's next turn mid-apply, so the agent is busy; its
    runner is stopped before the agent, and the command goes into the resume note."""
    proc = tmp_path / "proc"
    for pid, cmdline in {
        "4242": _runner_cmdline(
            "--foreground",
            "--task-dir",
            "data/.tasks/run-in-background/x",
            "--chat-id",
            "agent-idle",
            "--description",
            "Run the test suite",
        ),
        # The caller's copy, which exits at once and runs nothing.
        "4243": _runner_cmdline("--description", "Build", "--chat-id", "agent-other"),
        "4244": b"\0".join([b"python3", b"serve.py", b"--chat-id", b"agent-other"]),
    }.items():
        (proc / pid).mkdir(parents=True)
        (proc / pid / "cmdline").write_bytes(cmdline)
    (proc / "self").mkdir()

    runners = update_chat_pause.read_background_runners(proc)
    assert runners == [
        update_chat_pause.BackgroundRunner(4242, "agent-idle", "Run the test suite")
    ]

    lead = update_chat_pause.LeadIdentity("agent-lead", _LEAD, "agent-lead")
    targets = update_chat_pause.select_pause_targets(
        [_listed_agent("agent-idle"), _listed_agent("agent-other")],
        runners,
        lead,
        [],
        None,
    )
    assert [target.agent.id for target in targets] == ["agent-idle"]

    events: list[object] = []

    def run(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
        events.append(list(argv))
        return subprocess.CompletedProcess(list(argv), 0, "", "")

    stopped: list[update_apply_contract.StoppedAgent] = []
    problems = update_chat_pause.pause(
        targets, run, lambda pid: events.append(("kill", pid)), stopped.append
    )

    assert problems == []
    assert events == [("kill", 4242), ["mngr", "stop", "agent-idle"]]
    assert stopped[0].interrupted_tasks == ["Run the test suite"]

    delivered: dict[str, str] = {}

    def deliver(chat_id: str, note: str) -> subprocess.CompletedProcess[str]:
        delivered[chat_id] = note
        return subprocess.CompletedProcess([], 0, "", "")

    assert (
        update_chat_pause.resume(
            stopped, run, deliver, landed_ref=None, wip_commit="", save=lambda: None
        )
        == []
    )
    assert delivered == {
        "agent-idle": update_resume_note.compose_resume_note(
            landed_ref=None,
            is_chat_paused=True,
            wip_commit="",
            interrupted_tasks=["Run the test suite"],
            restarted_workers=[],
        )
    }


def _write_last_dispatch(
    tmp_path: Path, chat_agent_name: str, started_by: str, chat_id: str = "agent-lead"
) -> None:
    path = update_apply_contract.last_dispatch_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "schema": 1,
                "chat_agent_name": chat_agent_name,
                "chat_id": chat_id,
                "started_by": started_by,
                "ceiling": "minds-v0.9.0",
                "target_ref": "minds-v0.9.0",
                "dispatched_at": 1760000000.0,
            }
        )
    )


def test_run_status_start_takes_how_it_was_started_from_the_dispatch_that_made_this_chat(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("MNGR_AGENT_NAME", _LEAD)
    _write_last_dispatch(tmp_path, _LEAD, "scheduled")

    assert _main(tmp_path, "run-status", "start") == 0
    assert _record(tmp_path).started_by == "scheduled"

    # A start the lead names wins over the file.
    assert _main(tmp_path, "run-status", "start", "--started-by", "immediate") == 0
    assert _record(tmp_path).started_by == "immediate"

    # The last dispatch made some other chat: this run was not started by it, and the
    # record says nothing rather than guessing.
    _write_last_dispatch(tmp_path, "update-to-minds-v0-8-0", "scheduled")
    assert _main(tmp_path, "run-status", "start") == 0
    assert _record(tmp_path).started_by is None
    raw = json.loads(update_apply_contract.run_status_path(tmp_path).read_text())
    assert "started_by" not in raw


def test_started_by_reads_the_dispatch_through_either_identifier(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """The licence a scheduled run carries hangs on this answer, so a rename must not lose it:
    renaming a chat renames its agent, and the dispatch's name goes stale under a live chat."""
    monkeypatch.setenv("MNGR_AGENT_NAME", _LEAD)
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-lead")
    monkeypatch.setenv("MINDS_CHAT_ID", "agent-lead")
    _write_last_dispatch(tmp_path, _LEAD, "scheduled")

    assert _main(tmp_path, "run-status", "started-by") == 0
    assert capsys.readouterr().out.strip() == "scheduled"

    # The chat was renamed mid-pass: the name no longer matches, the chat id still does.
    monkeypatch.setenv("MNGR_AGENT_NAME", "update-to-v0-9-0-take-2")
    assert _main(tmp_path, "run-status", "started-by") == 0
    assert capsys.readouterr().out.strip() == "scheduled"
    # And the run record agrees with it, rather than falling to None on the stale name.
    assert _main(tmp_path, "run-status", "start") == 0
    assert _record(tmp_path).started_by == "scheduled"
    capsys.readouterr()

    # Someone else's dispatch is not this run's, by either identifier.
    _write_last_dispatch(
        tmp_path, "update-to-minds-v0-8-0", "scheduled", chat_id="agent-other"
    )
    assert _main(tmp_path, "run-status", "started-by") == 0
    assert capsys.readouterr().out.strip() == "unknown"


def test_started_by_never_matches_a_dispatch_on_two_absent_identifiers(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """Both sides defaulting to nothing must not read as the same chat: that would hand a run the
    app never dispatched the broader licence a scheduled run carries."""
    monkeypatch.delenv("MNGR_AGENT_NAME", raising=False)
    monkeypatch.delenv("MNGR_AGENT_ID", raising=False)
    monkeypatch.delenv("MINDS_CHAT_ID", raising=False)
    path = update_apply_contract.last_dispatch_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schema": 1, "started_by": "scheduled"}))

    assert _main(tmp_path, "run-status", "started-by") == 0
    assert capsys.readouterr().out.strip() == "unknown"


def test_a_needs_decision_verdict_ends_the_run_and_the_resume_still_follows_it(
    tmp_path: Path, fake_agents: FakeAgents
) -> None:
    """Step 4's order: the verdict, the worker stopped, then the chats the run paused come back."""
    fake_agents.set_agents(
        [chat("agent-lead", _LEAD, "RUNNING"), chat("agent-a", "Chat-A", "RUNNING")]
    )
    assert _main(tmp_path, "run-status", "start") == 0
    assert _main(tmp_path, "run-status", "delegate", "update-self") == 0
    assert _main(tmp_path, "run-status", "stop-chats", "--agent", "Chat-A") == 0

    assert (
        _main(
            tmp_path,
            "run-status",
            "verdict",
            "NEEDS_DECISION",
            "--detail",
            "Your weather widget has no place in the new layout.",
        )
        == 0
    )
    ended = _record(tmp_path)
    assert ended.verdict == update_apply_contract.RUN_VERDICT_NEEDS_DECISION
    assert ended.detail == "Your weather widget has no place in the new layout."
    assert ended.worker_agent_name is None

    assert _main(tmp_path, "run-status", "resume-chats") == 0
    assert fake_agents.states()["Chat-A"] == "WAITING"
    assert set(fake_agents.notes()) == {"agent-a"}
    assert _record(tmp_path).verdict == update_apply_contract.RUN_VERDICT_NEEDS_DECISION


def test_a_run_record_from_before_the_additions_still_reads(tmp_path: Path) -> None:
    """The app and older passes write records without these fields, or with values this
    release does not know; the read takes what it can and drops the rest."""
    path = update_apply_contract.run_status_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text(
        json.dumps(
            {
                "chat_agent_name": _LEAD,
                "started_at": 1.0,
                "updated_at": 2.0,
                "started_by": "by-hand",
                "stopped_agents": [
                    {"name": "no id"},
                    {"id": "agent-a", "name": "Chat-A"},
                ],
            }
        )
    )

    status = _record(tmp_path)
    assert status.started_by is None
    assert [(entry.id, entry.is_restarted) for entry in status.stopped_agents] == [
        ("agent-a", False)
    ]


def test_a_lead_whose_chat_moved_to_a_new_agent_keeps_its_workers_running() -> None:
    """A worker names its lead's chat. Once a switch has handed that chat to a new agent, the lead runs as the new
    agent, and a busy worker naming the chat is still the lead's own, so the pause leaves it alone."""

    worker = _listed_agent("agent-worker", is_worker=True, lead_agent="agent-lead-chat")
    lead = update_chat_pause.LeadIdentity(
        "agent-lead-successor", _LEAD, "agent-lead-chat"
    )

    targets = update_chat_pause.select_pause_targets(
        [
            _listed_agent("agent-lead-successor", chat_label="agent-lead-chat"),
            worker,
        ],
        [
            update_chat_pause.BackgroundRunner(
                4242, "agent-worker", "Run the test suite"
            )
        ],
        lead,
        [],
        None,
    )

    assert targets == []


def test_a_worker_whose_older_label_names_an_earlier_agent_of_the_leads_chat_keeps_running() -> (
    None
):
    """An older launch named the agent it ran from, which may be neither the lead chat's first agent (whose id is the
    chat's) nor its current one; the worker is still the lead's own."""
    worker = _listed_agent(
        "agent-worker", is_worker=True, lead_agent="agent-lead-second"
    )
    lead = update_chat_pause.LeadIdentity(
        "agent-lead-successor", _LEAD, "agent-lead-chat"
    )

    targets = update_chat_pause.select_pause_targets(
        [
            _listed_agent("agent-lead-second", chat_label="agent-lead-chat"),
            _listed_agent("agent-lead-successor", chat_label="agent-lead-chat"),
            worker,
        ],
        [
            update_chat_pause.BackgroundRunner(
                4242, "agent-worker", "Run the test suite"
            )
        ],
        lead,
        [],
        None,
    )

    assert targets == []
