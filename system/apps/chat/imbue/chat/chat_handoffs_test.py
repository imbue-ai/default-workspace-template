import os
import threading
from collections.abc import Callable
from collections.abc import Mapping
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from chat_background_tasks.markers import TaskSource
from mngr_cli_contract.contract import assert_mngr_argv_valid
from pydantic import Field
from pydantic import PrivateAttr

from imbue.chat.accounts import Account
from imbue.chat.accounts import UnknownAccountError
from imbue.chat.agent_discovery import AgentInfo
from imbue.chat.agent_discovery import SendFailedError
from imbue.chat.agent_manager import _account_binding_args
from imbue.chat.agent_manager import _build_chat_create_command
from imbue.chat.background_tasks import BackgroundTask
from imbue.chat.chat_autocompact import ChatAutocompactState
from imbue.chat.chat_handoffs import HandoffCancelledError
from imbue.chat.chat_handoffs import HandoffDeps
from imbue.chat.chat_handoffs import HandoffRunner
from imbue.chat.chat_handoffs import HandoffStepError
from imbue.chat.chat_handoffs import HeldSendDelivery
from imbue.chat.chat_handoffs import INLINE_SUMMARY_MAX_BYTES
from imbue.chat.chat_handoffs import ReplacementDeps
from imbue.chat.chat_handoffs import ReplacementStepError
from imbue.chat.chat_handoffs import ReplacementSteps
from imbue.chat.chat_handoffs import SuccessorAccountError
from imbue.chat.chat_handoffs import SuccessorCreateError
from imbue.chat.chat_handoffs import SuccessorCreateSpec
from imbue.chat.chat_handoffs import SuccessorCreation
from imbue.chat.chat_handoffs import SuccessorModelError
from imbue.chat.chat_handoffs import SuccessorUntrackedError
from imbue.chat.chat_handoffs import UNDELIVERED_HELD_SEND_DETAIL
from imbue.chat.chat_handoffs import archive_rename_command
from imbue.chat.chat_handoffs import archived_agent_name
from imbue.chat.chat_handoffs import deliver_held_send
from imbue.chat.chat_handoffs import has_user_turn
from imbue.chat.chat_handoffs import is_duplicate_id_refusal
from imbue.chat.chat_handoffs import is_summary_fresh
from imbue.chat.chat_handoffs import is_summary_written
from imbue.chat.chat_handoffs import last_user_turn_epoch
from imbue.chat.chat_handoffs import mngr_failure_reason
from imbue.chat.chat_handoffs import prompt_message_id
from imbue.chat.chat_handoffs import summary_path
from imbue.chat.chat_handoffs import summary_request_message
from imbue.chat.chat_records import ChatAgentEntry
from imbue.chat.chat_records import ChatHandoffRecord
from imbue.chat.chat_records import ChatRecord
from imbue.chat.chat_records import InMemoryChatRecordStore
from imbue.chat.chat_transcript import AGENT_SWITCH_EVENT_TYPE
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.message_display import HANDOFF_SUMMARY_COMMAND
from imbue.chat.harnesses.mock_transcript_reader_test import ListTranscriptReader
from imbue.chat.harnesses.session import SendOutcome
from imbue.chat.models import ActivityState
from imbue.chat.models import AgentStateItem
from imbue.chat.models import AgentStopError
from imbue.chat.models import HandoffFailedStep
from imbue.chat.models import HandoffPhase
from imbue.chat.models import HeldSend
from imbue.chat.models import HeldSendOrigin
from imbue.chat.models import ModelApplyError
from imbue.chat.models import ModelPick
from imbue.chat.models import SummaryOutcome
from imbue.chat.primitives import ChatId
from imbue.chat.primitives import CreateTemplate
from imbue.chat.testing import CONTINUE_CHAT_TEMPLATE_PATH
from imbue.chat.testing import write_summary_for_request
from imbue.concurrency_group.event_utils import ShutdownEvent
from imbue.concurrency_group.subprocess_utils import FinishedProcess
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.model_update import to_update
from imbue.imbue_common.mutable_model import MutableModel
from imbue.mngr.utils.polling import wait_for

_NOW = datetime(2026, 9, 13, 12, 0, tzinfo=timezone.utc)
_OPENAI_ACCOUNT = Account(id="acct-openai", lane="openai", seq=1, display="OpenAI")
_PICK = ModelPick(model_id="gpt-6-astra", effort="high", fast=False)


class _EventsReader(ListTranscriptReader):
    """A transcript double whose events carry the fields the summary freshness rule reads."""

    def __init__(self, events: list[dict[str, Any]]) -> None:
        super().__init__([str(event["event_id"]) for event in events])
        self._full_events = events

    def get_all_events(self, session_id: str | None = None) -> list[dict[str, Any]]:
        return list(self._full_events)


class _FakeWorkspace(MutableModel):
    """The manager's side of a handoff, in memory: the record, the tracked agents, the sends, the mngr log.

    Every ``HandoffDeps`` callable is bound to a method here, so a test reads what the runner
    did off one object.
    """

    model_config = {"arbitrary_types_allowed": True}

    tmp_path: Path
    chat_id: ChatId
    store: InMemoryChatRecordStore = Field(default_factory=InMemoryChatRecordStore)
    agents: dict[str, AgentStateItem] = Field(default_factory=dict)
    activity_by_agent: dict[str, ActivityState | None] = Field(default_factory=dict)
    events_by_agent: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)
    delivered: list[tuple[str, str, str]] = Field(default_factory=list)
    applied: list[tuple[str, ModelPick]] = Field(default_factory=list)
    launch_fast_applied: list[tuple[ChatId, str]] = Field(default_factory=list)
    # Every deliver and apply in the order they happened, so a test can assert the pick landed
    # before the successor's first message.
    steps: list[str] = Field(default_factory=list)
    broadcasts: list[tuple[str, list[dict[str, Any]]]] = Field(default_factory=list)
    drained: list[str] = Field(default_factory=list)
    stopped: list[str] = Field(default_factory=list)
    drain_block: str = ""
    # What ``deliver`` does with the summary request: write the file, or nothing.
    is_summary_written_on_request: bool = True
    # Whether the summary request is refused (the agent is blocked on a dialog, say); every other
    # send lands, so the successor's prompt can still be read off ``delivered``.
    is_summary_request_refused: bool = False
    is_model_apply_refused: bool = False
    _lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)
    mngr_log: Path
    fail_dir: Path
    clock: float = 0.0
    # Each held send reported as never landing, as ``(chat_id, message_id, detail, kind)``.
    undelivered: list[tuple[str, str, str, str]] = Field(default_factory=list)

    def record(self) -> ChatRecord:
        record = self.store.read(self.chat_id)
        assert record is not None
        return record

    def read_record(self, chat_id: ChatId) -> ChatRecord | None:
        return self.store.read(chat_id)

    def _require(self, chat_id: ChatId, handoff_id: str) -> ChatRecord:
        record = self.store.read(chat_id)
        if record is None or record.handoff is None or record.handoff.handoff_id != handoff_id:
            raise HandoffCancelledError("not this handoff")
        return record

    def update_record(self, chat_id: ChatId, handoff_id: str, apply: Callable[[ChatRecord], ChatRecord]) -> ChatRecord:
        with self._lock:
            updated = apply(self._require(chat_id, handoff_id))
            self.store.write(updated)
            return updated

    def take_next_held_send(self, chat_id: ChatId, handoff_id: str) -> HeldSend | None:
        with self._lock:
            record = self._require(chat_id, handoff_id)
            handoff = record.handoff
            assert handoff is not None
            if handoff.held_sends:
                self.store.write(
                    record.model_copy_update(
                        to_update(record.field_ref().handoff, handoff.with_oldest_held_send_delivered())
                    )
                )
                return handoff.held_sends[0]
            self.store.write(record.model_copy_update(to_update(record.field_ref().handoff, None)))
            return None

    def get_agent_state(self, agent_id: str) -> AgentStateItem | None:
        state = self.agents.get(agent_id)
        if state is None:
            return None
        return state.model_copy_update(
            to_update(state.field_ref().activity_state, self.activity_by_agent.get(agent_id))
        )

    def get_agent_info(self, agent_id: str) -> AgentInfo | None:
        state = self.agents.get(agent_id)
        if state is None:
            return None
        return AgentInfo(
            id=agent_id,
            name=state.name,
            state=state.state,
            agent_state_dir=self.tmp_path / "agents" / agent_id,
            claude_config_dir=self.tmp_path / "claude",
            labels=state.labels,
            harness=state.harness,
        )

    def deliver(self, agent_info: AgentInfo, text: str, message_id: str) -> SendOutcome:
        if self.is_summary_request_refused and text.startswith(HANDOFF_SUMMARY_COMMAND):
            raise SendFailedError("the agent is in shell mode", kind="INPUT_BLOCKED")
        self.delivered.append((agent_info.id, text, message_id))
        self.steps.append(f"deliver:{message_id}")
        if self.is_summary_written_on_request:
            write_summary_for_request(text)
        return SendOutcome.OK

    def apply_model(self, agent_info: AgentInfo, pick: ModelPick) -> None:
        if self.is_model_apply_refused:
            raise ModelApplyError(f"Unknown model '{pick.model_id}'")
        self.applied.append((agent_info.id, pick))
        self.steps.append("apply")

    def apply_launch_fast_mode(self, chat_id: ChatId, agent_info: AgentInfo) -> None:
        self.launch_fast_applied.append((chat_id, agent_info.id))

    def delivered_prompt(self, handoff_id: str = "h-1") -> str:
        """The handoff prompt the successor received, the one send under the prompt's own id."""
        texts = [text for _agent, text, message_id in self.delivered if message_id == prompt_message_id(handoff_id)]
        assert len(texts) == 1, texts
        return texts[0]

    def drain_to_composer(self, agent_info: AgentInfo) -> str:
        self.drained.append(agent_info.id)
        return self.drain_block

    def ensure_watcher(self, agent_info: AgentInfo) -> _EventsReader:
        return _EventsReader(self.events_by_agent.get(agent_info.id, []))

    def stop_agent(self, agent_info: AgentInfo) -> None:
        self.stopped.append(agent_info.id)
        state = self.agents[agent_info.id]
        self.agents[agent_info.id] = state.model_copy_update(to_update(state.field_ref().state, "STOPPED"))

    def destroy_agent(self, agent_id: str) -> None:
        # Logged in the fake mngr's own line shape, so a test reads the whole switch off one log.
        with self.mngr_log.open("a") as log:
            log.write(f"destroy {agent_id} --force\n")
        self.agents.pop(agent_id, None)

    def note_agent_renamed(self, agent_id: str, name: str, labels: Mapping[str, str]) -> None:
        state = self.agents[agent_id]
        self.agents[agent_id] = state.model_copy_update(
            to_update(state.field_ref().name, name), to_update(state.field_ref().labels, {**state.labels, **labels})
        )

    def note_agent_created(self, agent_state: AgentStateItem) -> None:
        self.agents[agent_state.id] = agent_state

    def build_create_command(self, spec: SuccessorCreateSpec) -> list[str]:
        return _build_chat_create_command(
            str(self.tmp_path / "fake-mngr"),
            spec.name,
            spec.chat_id,
            spec.agent_id,
            {},
            spec.harness,
            (),
            spec.project_id,
            _account_binding_args(spec.harness, spec.account_id, self.tmp_path / "agents" / spec.agent_id),
            extra_labels=spec.extra_labels,
        )

    def broadcast(self, chat_id: ChatId, events: list[dict[str, Any]]) -> None:
        self.broadcasts.append((str(chat_id), events))

    def monotonic(self) -> float:
        return self.clock

    def report_undelivered(self, chat_id: ChatId, message_id: str, detail: str, kind: str) -> None:
        self.undelivered.append((str(chat_id), message_id, detail, kind))

    def sleep(self, seconds: float) -> None:
        self.clock += seconds

    def argv_lines(self) -> list[str]:
        return self.mngr_log.read_text().splitlines() if self.mngr_log.exists() else []


def _write_fake_mngr(tmp_path: Path) -> tuple[Path, Path]:
    """A stand-in ``mngr`` that logs its argv; ``create`` fails while ``fail-create`` exists in the
    fail dir and refuses the id once while ``dup-once`` does."""
    log = tmp_path / "mngr-argv.log"
    fail_dir = tmp_path / "fail"
    fail_dir.mkdir()
    script = tmp_path / "fake-mngr"
    script.write_text(
        "#!/bin/sh\n"
        f'printf "%s\\n" "$*" >> "{log}"\n'
        f'if [ "$1" = "rename" ] && [ -f "{fail_dir}/fail-rename" ]; then echo "host lock held" >&2; exit 3; fi\n'
        'if [ "$1" = "create" ]; then\n'
        f'  if [ -f "{fail_dir}/fail-create" ]; then echo "No provider account is signed in" >&2; exit 3; fi\n'
        f'  if [ -f "{fail_dir}/dup-once" ]; then rm "{fail_dir}/dup-once"; '
        'echo "DuplicateAgentIdOnHostError: an agent with that id exists" >&2; exit 1; fi\n'
        "fi\n"
        "exit 0\n"
    )
    script.chmod(0o755)
    return log, fail_dir


def _workspace(tmp_path: Path, *, phase: HandoffPhase = HandoffPhase.DRAINING) -> tuple[_FakeWorkspace, str, str]:
    """A claude chat of one agent with a handoff to codex written in ``phase``; returns it with the two agent ids."""
    log, fail_dir = _write_fake_mngr(tmp_path)
    # The successor's create runs in the primary agent's work dir, which has to exist.
    (tmp_path / "work").mkdir()
    first = f"agent-{uuid4().hex}"
    successor = f"agent-{uuid4().hex}"
    chat_id = ChatId(first)
    workspace = _FakeWorkspace(tmp_path=tmp_path, chat_id=chat_id, mngr_log=log, fail_dir=fail_dir)
    workspace.agents[first] = AgentStateItem(
        id=first,
        name="Chat-1",
        state="RUNNING",
        labels={"display_name": "Chat 1", "account": "acct-anthropic", "project": "inbox"},
        work_dir=str(tmp_path / "work"),
        harness=HarnessType.CLAUDE,
    )
    workspace.events_by_agent[first] = [
        {"event_id": "u-1", "type": "user_message", "timestamp": "2026-09-13T11:00:00+00:00"},
        {"event_id": "a-1", "type": "assistant_message", "timestamp": "2026-09-13T11:00:05+00:00"},
        {"event_id": "u-2", "type": "user_message", "timestamp": "2026-09-13T11:30:00+00:00"},
    ]
    handoff = ChatHandoffRecord(
        handoff_id="h-1",
        phase=phase,
        started_at=_NOW,
        target_lane="openai",
        target_account_id=_OPENAI_ACCOUNT.id,
        target_harness=HarnessType.CODEX,
        retiring_seq=1,
        next_agent_id=successor,
        next_seq=2,
        chat_name="Chat-1",
        chat_title="Chat 1",
        project_label="inbox",
        trigger_message_id="m-trigger",
        trigger_text="Now do it in Codex",
        held_sends=(
            HeldSend(
                message_id="m-trigger", text="Now do it in Codex", origin=HeldSendOrigin.CLIENT, received_at=_NOW
            ),
        ),
    )
    workspace.store.write(
        ChatRecord(
            chat_id=chat_id,
            agents=(
                ChatAgentEntry(
                    seq=1,
                    agent_id=first,
                    lane="anthropic",
                    account_id="acct-anthropic",
                    harness=HarnessType.CLAUDE,
                    started_at=_NOW,
                ),
            ),
            handoff=handoff,
        )
    )
    return workspace, first, successor


def _runner(workspace: _FakeWorkspace, **overrides: Any) -> HandoffRunner:
    bound: dict[str, Any] = dict(
        mngr_binary=str(workspace.tmp_path / "fake-mngr"),
        host_dir=workspace.tmp_path,
        work_dir=workspace.tmp_path / "work",
        chat_files_root=workspace.tmp_path / "chats",
        prompt_template_path=CONTINUE_CHAT_TEMPLATE_PATH,
        shutdown_event=ShutdownEvent.build_root(),
        read_record=workspace.read_record,
        update_record=workspace.update_record,
        take_next_held_send=workspace.take_next_held_send,
        get_agent_state=workspace.get_agent_state,
        get_agent_info=workspace.get_agent_info,
        resolve_account=lambda account_id: _OPENAI_ACCOUNT,
        deliver=workspace.deliver,
        apply_model=workspace.apply_model,
        apply_launch_fast_mode=workspace.apply_launch_fast_mode,
        drain_to_composer=workspace.drain_to_composer,
        ensure_watcher=workspace.ensure_watcher,
        get_background_tasks=lambda chat_id: (),
        stop_agent=workspace.stop_agent,
        destroy_agent=workspace.destroy_agent,
        note_agent_renamed=workspace.note_agent_renamed,
        note_agent_created=workspace.note_agent_created,
        build_create_command=workspace.build_create_command,
        get_autocompact_state=lambda chat_id: ChatAutocompactState(is_enabled=False),
        broadcast_transcript_events=workspace.broadcast,
        now=lambda: _NOW,
        monotonic=workspace.monotonic,
        sleep=workspace.sleep,
        report_undelivered=workspace.report_undelivered,
        summary_poll_interval_seconds=1.0,
        summary_idle_grace_seconds=3.0,
        summary_timeout_seconds=20.0,
    )
    return HandoffRunner.build(HandoffDeps(**{**bound, **overrides}))


def test_the_archival_rename_argv_is_accepted_by_the_live_cli() -> None:
    """The archive is one rename carrying every label, checked against mngr like the manager's argvs."""
    argv = archive_rename_command(
        "mngr",
        "agent-123",
        archived_agent_name(1, "Chat-1", "agent-123"),
        {
            "display_name": "Chat 1 (archived 1)",
            "chat_id": "agent-123",
            "chat_seq": "1",
            "archived_at": _NOW.isoformat(),
        },
    )
    assert_mngr_argv_valid(argv)
    assert argv[:4] == ["mngr", "rename", "agent-123", "archived-1-Chat-1-agent-123"]
    assert [argv[i + 1] for i, token in enumerate(argv) if token == "--label"] == [
        "display_name=Chat 1 (archived 1)",
        "chat_id=agent-123",
        "chat_seq=1",
        f"archived_at={_NOW.isoformat()}",
    ]


def _finished_rename(returncode: int, stderr: str = "", is_timed_out: bool = False) -> FinishedProcess:
    return FinishedProcess(
        returncode=returncode,
        stdout="",
        stderr=stderr,
        command=("mngr", "rename"),
        is_timed_out=is_timed_out,
        is_output_already_logged=False,
    )


def test_a_failed_mngr_verb_names_its_reason_even_when_mngr_printed_nothing() -> None:
    """The step error is the one trace of why a switch stalled, so a timeout or a signal is named
    rather than reported as an empty stderr."""
    assert mngr_failure_reason("rename", _finished_rename(1, stderr="No agent named x\n"), 30.0) == "No agent named x"
    assert mngr_failure_reason("rename", _finished_rename(-15, is_timed_out=True, stderr="killed\n"), 30.0) == (
        "mngr rename did not finish within 30s and was stopped"
    )
    assert mngr_failure_reason("rename", _finished_rename(-9), 30.0) == "mngr rename was stopped by signal 9"
    assert mngr_failure_reason("label", _finished_rename(2), 30.0) == "mngr label exited with code 2"


def test_a_handoff_runs_every_phase_and_the_successor_takes_over(tmp_path: Path) -> None:
    workspace, first, successor = _workspace(tmp_path)
    workspace.drain_block = "still queued"
    runner = _runner(workspace)
    chat_id = workspace.chat_id

    # Draining runs on the route's thread and hands the queue back.
    assert runner.drain(chat_id, "h-1") == "still queued"
    assert workspace.drained == [first]
    after_drain = workspace.record().handoff
    assert after_drain is not None and after_drain.phase is HandoffPhase.SUMMARIZING
    # A send that arrives while converging is held behind the trigger.
    workspace.update_record(
        chat_id,
        "h-1",
        lambda record: record.model_copy_update(
            to_update(
                record.field_ref().handoff,
                record.handoff.model_copy_update(
                    to_update(
                        record.handoff.field_ref().held_sends,
                        (
                            *record.handoff.held_sends,
                            HeldSend(
                                message_id="m-2", text="and also this", origin=HeldSendOrigin.SCRIPT, received_at=_NOW
                            ),
                        ),
                    )
                )
                if record.handoff is not None
                else None,
            )
        ),
    )

    runner.run(chat_id, "h-1")

    record = workspace.record()
    assert record.handoff is None
    assert [(entry.seq, entry.agent_id, entry.harness) for entry in record.agents] == [
        (1, first, HarnessType.CLAUDE),
        (2, successor, HarnessType.CODEX),
    ]
    retired = record.agents[0]
    assert retired.ended_at == _NOW
    assert retired.archived_name == archived_agent_name(1, "Chat-1", first)
    assert retired.final_event_count == 3
    assert record.agents[1].account_id == _OPENAI_ACCOUNT.id and record.agents[1].lane == "openai"

    # The retiring agent was asked for its summary, stopped, and archived in one rename carrying every label.
    summary = summary_path(tmp_path / "chats", chat_id, 1)
    assert workspace.delivered[0] == (first, summary_request_message(summary), "handoff-summary-h-1")
    assert workspace.stopped == [first]
    argv = workspace.argv_lines()
    assert argv[0] == (
        f"rename {first} {archived_agent_name(1, 'Chat-1', first)} --label display_name=Chat 1 (archived 1) "
        f"--label chat_id={chat_id} --label chat_seq=1 --label archived_at={_NOW.isoformat()}"
    )
    assert workspace.agents[first].name == archived_agent_name(1, "Chat-1", first)
    assert workspace.agents[first].labels["archived_at"] == _NOW.isoformat()
    # The successor is created under its pre-minted id, with the chat's name, membership, and account, and
    # silent: the prompt follows through the send path, so a model pick can land before the first turn.
    create = argv[1].split(" ")
    assert create[:3] == ["create", "Chat-1", "--id"] and create[3] == successor
    assert "--type codex" in argv[1]
    assert f"--label chat_id={chat_id} --label chat_seq=2 --label autocompact=off" in argv[1]
    assert f"--label account={_OPENAI_ACCOUNT.id}" in argv[1]
    assert "--label project=inbox" in argv[1]
    assert "--message" not in argv[1]
    prompt = workspace.delivered_prompt()
    assert "Now do it in Codex" in prompt
    assert f"also on disk at {summary}" in prompt
    assert "<predecessor-summary>\n# Summary\n\nThe user wants the tests green.\n</predecessor-summary>" in prompt
    assert "${" not in prompt
    assert successor in workspace.agents and workspace.agents[successor].labels == {
        "user_created": "true",
        "display_name": "Chat 1",
        "account": _OPENAI_ACCOUNT.id,
        "project": "inbox",
        "chat_id": str(chat_id),
        "chat_seq": "2",
        "autocompact": "off",
    }
    # The chip went out on the chat's stream, and the held send followed the prompt to the successor.
    assert [(chat, [event["type"] for event in events]) for chat, events in workspace.broadcasts] == [
        (str(chat_id), [AGENT_SWITCH_EVENT_TYPE])
    ]
    switch = workspace.broadcasts[0][1][0]
    assert (switch["from_agent_id"], switch["to_agent_id"], switch["to_harness"]) == (first, successor, "codex")
    # The message the user switched with rides inside the prompt, so the chip carries it for the page,
    # and the record keeps it for every later read.
    assert (switch["message_id"], switch["message"]) == ("m-trigger", "Now do it in Codex")
    adopted = workspace.record().agents[-1]
    assert (adopted.opening_message_id, adopted.opening_message) == ("m-trigger", "Now do it in Codex")
    assert adopted.is_fresh_start is False and switch["is_fresh_start"] is False
    assert workspace.delivered[1:] == [
        (successor, prompt, prompt_message_id("h-1")),
        (successor, "and also this", "m-2"),
    ]
    # No pick was made, so the successor keeps its harness's default model and is handed the chat's launch fast mode.
    assert workspace.applied == []
    assert workspace.launch_fast_applied == [(chat_id, successor)]


def test_a_summary_over_the_inline_limit_is_pointed_at_rather_than_carried(tmp_path: Path) -> None:
    workspace, first, _successor = _workspace(tmp_path, phase=HandoffPhase.SUMMARIZING)
    summary = summary_path(tmp_path / "chats", workspace.chat_id, 1)
    summary.parent.mkdir(parents=True)
    body = "# long summary\n" + ("the user wants every detail kept\n" * 4000)
    assert len(body.encode("utf-8")) > INLINE_SUMMARY_MAX_BYTES
    summary.write_text(body)
    stale = last_user_turn_epoch(workspace.events_by_agent[first])
    assert stale is not None
    os.utime(summary, (stale + 60.0, stale + 60.0))
    runner = _runner(workspace)

    runner.run(workspace.chat_id, "h-1")

    prompt = workspace.delivered_prompt()
    assert f"summary is on disk at {summary}" in prompt
    assert "read that file in full before anything else" in prompt
    assert "<predecessor-summary>" not in prompt
    assert "the user wants every detail kept" not in prompt
    assert "${" not in prompt
    assert len(prompt.encode("utf-8")) < INLINE_SUMMARY_MAX_BYTES


def test_a_fresh_summary_is_reused_and_a_stale_one_is_asked_for_again(tmp_path: Path) -> None:
    workspace, first, _successor = _workspace(tmp_path, phase=HandoffPhase.SUMMARIZING)
    summary = summary_path(tmp_path / "chats", workspace.chat_id, 1)
    summary.parent.mkdir(parents=True)
    summary.write_text("# earlier summary\n")
    stale = last_user_turn_epoch(workspace.events_by_agent[first])
    assert stale is not None
    # Written a minute after the last user turn, whatever the clock says today.
    os.utime(summary, (stale + 60.0, stale + 60.0))
    runner = _runner(workspace)

    runner.run(workspace.chat_id, "h-1")

    # Fresh: nothing was asked, and the prompt carries it.
    assert not any(text.startswith("/handoff-summary") for _agent, text, _id in workspace.delivered)
    assert f"also on disk at {summary}" in workspace.delivered_prompt()
    assert "<predecessor-summary>\n# earlier summary\n</predecessor-summary>" in workspace.delivered_prompt()

    assert is_summary_fresh(stale - 1.0, stale) is False
    assert is_summary_fresh(stale + 1.0, stale) is True
    assert is_summary_fresh(None, stale) is False
    assert is_summary_fresh(1.0, None) is True


def test_a_stale_summary_is_not_taken_for_the_one_just_requested(tmp_path: Path) -> None:
    """A summary older than the last user turn stays at the path while a new one is asked for; the
    wait must not proceed on it, only on the file the agent writes in answer."""
    workspace, first, _successor = _workspace(tmp_path, phase=HandoffPhase.SUMMARIZING)
    workspace.is_summary_written_on_request = False
    workspace.activity_by_agent[first] = ActivityState.IDLE
    summary = summary_path(tmp_path / "chats", workspace.chat_id, 1)
    summary.parent.mkdir(parents=True)
    summary.write_text("# stale summary\n")
    stale = last_user_turn_epoch(workspace.events_by_agent[first])
    assert stale is not None
    os.utime(summary, (stale - 60.0, stale - 60.0))

    _runner(workspace).run(workspace.chat_id, "h-1")

    # The request went out, the turn ended without a new file, and the successor is told so.
    assert workspace.delivered[0][1].startswith("/handoff-summary ")
    assert workspace.clock == pytest.approx(3.0)
    assert "did not produce a summary" in workspace.delivered_prompt()
    assert is_summary_written(stale - 60.0, stale - 60.0) is False
    assert is_summary_written(None, stale - 60.0) is False
    assert is_summary_written(stale + 1.0, stale - 60.0) is True
    assert is_summary_written(stale + 1.0, None) is True


def test_a_prompt_template_that_cannot_be_filled_in_leaves_the_handoff_where_it_is(tmp_path: Path) -> None:
    """The reference document is editable; one with an unknown placeholder is the step that could not
    finish, not a dead thread: the record keeps its phase for a resume once the template is repaired."""
    workspace, first, successor = _workspace(tmp_path, phase=HandoffPhase.SUMMARIZING)
    template = tmp_path / "continue-chat.md"
    template.write_text("Continue ${title}; the summary is ${summary}; ${no_such_placeholder}.\n")

    _runner(workspace, prompt_template_path=template).run(workspace.chat_id, "h-1")

    record = workspace.record()
    assert record.handoff is not None and record.handoff.phase is HandoffPhase.SUMMARIZING
    assert record.handoff.prompt is None
    assert workspace.stopped == [] and workspace.argv_lines() == []
    assert successor not in workspace.agents and workspace.agents[first].name == "Chat-1"


def test_the_prompt_names_an_earlier_predecessor_by_the_archival_name_it_was_given(tmp_path: Path) -> None:
    """A chat rename between two handoffs renames the active agent only, so an earlier member keeps the
    archival name recorded on its entry; the prompt has to say that name, and derive one from the current
    chat name only for the agent retiring now, which is not archived yet when the prompt is rendered."""
    workspace, first, successor = _workspace(tmp_path, phase=HandoffPhase.SUMMARIZING)
    second = f"agent-{uuid4().hex}"
    workspace.agents[second] = workspace.agents[first].model_copy_update(
        to_update(workspace.agents[first].field_ref().id, second)
    )
    workspace.events_by_agent[second] = workspace.events_by_agent[first]
    record = workspace.record()
    assert record.handoff is not None
    retired_first = record.agents[0].model_copy_update(
        to_update(record.agents[0].field_ref().ended_at, _NOW),
        to_update(record.agents[0].field_ref().archived_name, archived_agent_name(1, "Old-Name", first)),
        to_update(record.agents[0].field_ref().final_event_count, 2),
    )
    live_second = ChatAgentEntry(
        seq=2,
        agent_id=second,
        lane="anthropic",
        account_id="acct-anthropic",
        harness=HarnessType.CLAUDE,
        started_at=_NOW,
    )
    workspace.store.write(
        record.model_copy_update(
            to_update(record.field_ref().agents, (retired_first, live_second)),
            to_update(
                record.field_ref().handoff,
                record.handoff.model_copy_update(
                    to_update(record.handoff.field_ref().retiring_seq, 2),
                    to_update(record.handoff.field_ref().next_seq, 3),
                ),
            ),
        )
    )

    _runner(workspace).run(workspace.chat_id, "h-1")

    assert workspace.record().handoff is None
    prompt = workspace.delivered_prompt()
    assert f"- seq 1: {archived_agent_name(1, 'Old-Name', first)}, id {first}" in prompt
    assert f"- seq 2: {archived_agent_name(2, 'Chat-1', second)}, id {second}" in prompt
    assert archived_agent_name(1, "Chat-1", first) not in prompt
    assert successor in workspace.agents


def test_the_prompt_says_which_waited_on_tasks_the_switch_stopped_and_which_still_report(tmp_path: Path) -> None:
    """The switch stops the retiring agent, which ends its background tasks. Claude's own end unreported; a command
    started through the runner still reports to the chat, saying how it ended. The successor is told which is which,
    so it restarts what was lost and waits for what is coming."""
    workspace, _, _ = _workspace(tmp_path, phase=HandoffPhase.SUMMARIZING)
    tasks = (
        BackgroundTask(
            source=TaskSource.HARNESS,
            id="bg-1",
            description="Run the test suite",
            started_at="2026-10-08T12:00:00+00:00",
            pid=1,
            harness="claude",
            kind="shell",
            command="pytest -q",
        ),
        BackgroundTask(
            source=TaskSource.RUN_IN_BACKGROUND,
            id="task-1",
            description="Rebuild the worker image",
            started_at="2026-10-08T12:01:00+00:00",
            pid=2,
            command="docker build -t worker . | tee build.log",
        ),
    )

    _runner(workspace, get_background_tasks=lambda chat_id: tasks).run(workspace.chat_id, "h-1")

    prompt = workspace.delivered_prompt()
    assert (
        "| Task | Started by | Command | Started | What happens now |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| Run the test suite | Claude Code's own background shell | `pytest -q` | 2026-10-08 12:00 UTC "
        "| Ended with no report. Start it again if it is still needed. |\n"
        "| Rebuild the worker image | run_in_background.py | `docker build -t worker . \\| tee build.log` "
        "| 2026-10-08 12:01 UTC | Its report, saying how it ended, arrives in this chat as a message. |\n"
    ) in prompt


def test_the_prompt_leaves_out_a_seeded_chats_seed_segment(tmp_path: Path) -> None:
    """A seeded chat's first member is the seed the Imbue Studio app wrote, not an agent mngr knows: it has no
    state dir and no transcript to read, so the predecessors the successor is pointed at start with the
    chat's first real agent."""
    workspace, first, successor = _workspace(tmp_path, phase=HandoffPhase.SUMMARIZING)
    second = f"agent-{uuid4().hex}"
    workspace.agents[second] = workspace.agents[first].model_copy_update(
        to_update(workspace.agents[first].field_ref().id, second)
    )
    workspace.events_by_agent[second] = workspace.events_by_agent[first]
    record = workspace.record()
    assert record.handoff is not None
    seed = ChatAgentEntry(
        seq=1,
        agent_id=first,
        lane="",
        account_id="",
        harness=HarnessType.SEED,
        started_at=_NOW,
        ended_at=_NOW,
        final_event_count=2,
    )
    live_second = ChatAgentEntry(
        seq=2,
        agent_id=second,
        lane="anthropic",
        account_id="acct-anthropic",
        harness=HarnessType.CLAUDE,
        started_at=_NOW,
    )
    workspace.store.write(
        record.model_copy_update(
            to_update(record.field_ref().agents, (seed, live_second)),
            to_update(record.field_ref().seed_title, "Chat 1"),
            to_update(
                record.field_ref().handoff,
                record.handoff.model_copy_update(
                    to_update(record.handoff.field_ref().retiring_seq, 2),
                    to_update(record.handoff.field_ref().next_seq, 3),
                ),
            ),
        )
    )

    _runner(workspace).run(workspace.chat_id, "h-1")

    assert workspace.record().handoff is None
    prompt = workspace.delivered_prompt()
    assert f"- seq 2: {archived_agent_name(2, 'Chat-1', second)}, id {second}" in prompt
    # The chat id (the seed's pseudo-agent id) is still named as the chat, never as a predecessor.
    assert "- seq 1:" not in prompt and "harness seed" not in prompt and f", id {first}," not in prompt
    assert successor in workspace.agents


def test_a_turn_that_ends_without_a_summary_moves_on_and_the_prompt_says_so(tmp_path: Path) -> None:
    workspace, first, _successor = _workspace(tmp_path, phase=HandoffPhase.SUMMARIZING)
    workspace.is_summary_written_on_request = False
    workspace.activity_by_agent[first] = ActivityState.IDLE
    runner = _runner(workspace)

    runner.run(workspace.chat_id, "h-1")

    record = workspace.record()
    assert record.handoff is None
    # The request landed, the agent went idle with no file, and the wait ended at the grace period.
    assert workspace.delivered[0][1].startswith("/handoff-summary ")
    assert workspace.clock == pytest.approx(3.0)
    assert "did not produce a summary" in workspace.delivered_prompt()


def test_a_busy_agent_is_waited_for_until_it_goes_idle(tmp_path: Path) -> None:
    workspace, first, _successor = _workspace(tmp_path, phase=HandoffPhase.SUMMARIZING)
    workspace.is_summary_written_on_request = False
    # Busy for the first polls, then idle: the idle reading after a busy one ends the wait at once.
    readings = iter([ActivityState.THINKING, ActivityState.TOOL_RUNNING, ActivityState.IDLE])

    def get_agent_state(agent_id: str) -> AgentStateItem | None:
        state = workspace.get_agent_state(agent_id)
        if state is None or agent_id != first:
            return state
        return state.model_copy_update(to_update(state.field_ref().activity_state, next(readings, ActivityState.IDLE)))

    runner = _runner(workspace, get_agent_state=get_agent_state)
    runner.run(workspace.chat_id, "h-1")

    assert workspace.record().handoff is None
    assert workspace.clock == pytest.approx(2.0)


def test_a_compaction_ahead_of_the_summary_turn_is_waited_out_without_ending_the_wait(tmp_path: Path) -> None:
    workspace, first, _successor = _workspace(tmp_path, phase=HandoffPhase.SUMMARIZING)
    workspace.is_summary_written_on_request = False
    # A compaction longer than the idle grace, a moment idle before the summary turn starts, then
    # the turn: the idle reading right after the compaction must not end the wait.
    readings = iter(
        [
            ActivityState.COMPACTING,
            ActivityState.COMPACTING,
            ActivityState.COMPACTING,
            ActivityState.COMPACTING,
            ActivityState.IDLE,
            ActivityState.THINKING,
            ActivityState.IDLE,
        ]
    )

    def get_agent_state(agent_id: str) -> AgentStateItem | None:
        state = workspace.get_agent_state(agent_id)
        if state is None or agent_id != first:
            return state
        return state.model_copy_update(to_update(state.field_ref().activity_state, next(readings, ActivityState.IDLE)))

    runner = _runner(workspace, get_agent_state=get_agent_state)
    runner.run(workspace.chat_id, "h-1")

    assert workspace.record().handoff is None
    assert workspace.clock == pytest.approx(6.0)


def test_a_refused_summary_request_is_a_missing_summary_not_a_stuck_handoff(tmp_path: Path) -> None:
    workspace, _first, _successor = _workspace(tmp_path, phase=HandoffPhase.SUMMARIZING)
    workspace.is_summary_request_refused = True

    _runner(workspace).run(workspace.chat_id, "h-1")

    assert workspace.record().handoff is None
    assert "did not produce a summary" in workspace.delivered_prompt()


def test_a_refused_archive_fails_the_handoff_with_its_reason_and_a_retry_completes_it(tmp_path: Path) -> None:
    """Past the point of no return every verb but destroy answers 409 and cancel is refused, so a step mngr
    refuses there must land in the failed phase, whose retry reruns the switch from the stop."""
    workspace, first, successor = _workspace(tmp_path, phase=HandoffPhase.SUMMARIZING)
    (workspace.fail_dir / "fail-rename").write_text("")
    runner = _runner(workspace)

    runner.run(workspace.chat_id, "h-1")

    record = workspace.record()
    assert record.handoff is not None
    assert record.handoff.phase is HandoffPhase.FAILED
    assert record.handoff.failed_step is HandoffFailedStep.START
    assert record.handoff.error is not None and "host lock held" in record.handoff.error
    # The retiring agent was stopped but neither archived nor measured, and no successor was made.
    assert workspace.stopped == [first]
    assert record.agents[0].archived_name is None and record.agents[0].final_event_count is None
    assert workspace.agents[first].name == "Chat-1" and successor not in workspace.agents
    assert [line.split(" ")[0] for line in workspace.argv_lines()] == ["rename"]

    # The retry (what the route writes) runs the switch again: the archive lands this time, then the create.
    (workspace.fail_dir / "fail-rename").unlink()
    workspace.update_record(
        workspace.chat_id,
        "h-1",
        lambda current: current.model_copy_update(
            to_update(
                current.field_ref().handoff,
                current.handoff.model_copy_update(
                    to_update(current.handoff.field_ref().phase, HandoffPhase.SWITCHING),
                    to_update(current.handoff.field_ref().error, None),
                    to_update(current.handoff.field_ref().failed_step, None),
                )
                if current.handoff is not None
                else None,
            )
        ),
    )
    runner.run(workspace.chat_id, "h-1")

    assert workspace.record().handoff is None
    assert [line.split(" ")[0] for line in workspace.argv_lines()] == ["rename", "rename", "create"]
    assert workspace.agents[first].name == archived_agent_name(1, "Chat-1", first)
    assert workspace.agents[successor].harness is HarnessType.CODEX


def test_a_failed_create_leaves_the_failed_phase_with_the_reason_and_a_retry_reuses_the_prompt(tmp_path: Path) -> None:
    workspace, first, successor = _workspace(tmp_path, phase=HandoffPhase.SUMMARIZING)
    (workspace.fail_dir / "fail-create").write_text("")
    runner = _runner(workspace)

    runner.run(workspace.chat_id, "h-1")

    record = workspace.record()
    assert record.handoff is not None
    assert record.handoff.phase is HandoffPhase.FAILED
    assert record.handoff.failed_step is HandoffFailedStep.START
    assert record.handoff.error is not None
    assert "exited with code 3" in record.handoff.error and "No provider account is signed in" in record.handoff.error
    # The retiring agent is archived and measured; only the successor is missing.
    assert record.agents[0].archived_name == archived_agent_name(1, "Chat-1", first)
    assert successor not in workspace.agents
    prompt_before = record.handoff.prompt
    assert prompt_before is not None and "Now do it in Codex" in prompt_before

    # A retry (what the route writes) runs the create again with the same prompt and nothing else.
    (workspace.fail_dir / "fail-create").unlink()
    workspace.update_record(
        workspace.chat_id,
        "h-1",
        lambda current: current.model_copy_update(
            to_update(
                current.field_ref().handoff,
                current.handoff.model_copy_update(
                    to_update(current.handoff.field_ref().phase, HandoffPhase.SWITCHING),
                    to_update(current.handoff.field_ref().error, None),
                )
                if current.handoff is not None
                else None,
            )
        ),
    )
    argv_before = workspace.argv_lines()
    runner.run(workspace.chat_id, "h-1")

    assert workspace.record().handoff is None
    new_argv = workspace.argv_lines()[len(argv_before) :]
    assert [line.split(" ")[0] for line in new_argv] == ["create"]
    assert workspace.delivered_prompt() == prompt_before
    assert workspace.agents[successor].harness is HarnessType.CODEX


def test_a_model_pick_is_applied_to_the_successor_before_its_first_message(tmp_path: Path) -> None:
    """The pick governs the whole segment: it lands on the created, still silent successor, and only then
    does the prompt go out."""
    workspace, _first, successor = _workspace(tmp_path, phase=HandoffPhase.SUMMARIZING)
    workspace.update_record(
        workspace.chat_id,
        "h-1",
        lambda current: current.model_copy_update(
            to_update(
                current.field_ref().handoff,
                current.handoff.model_copy_update(to_update(current.handoff.field_ref().model_pick, _PICK))
                if current.handoff is not None
                else None,
            )
        ),
    )

    _runner(workspace).run(workspace.chat_id, "h-1")

    assert workspace.record().handoff is None
    assert workspace.applied == [(successor, _PICK)]
    # The pick names its own fast mode, so the chat's launch fast mode is not applied on top of it.
    assert workspace.launch_fast_applied == []
    assert workspace.steps.index("apply") < workspace.steps.index(f"deliver:{prompt_message_id('h-1')}")


def test_a_refused_model_pick_fails_the_switch_at_that_step_and_a_retry_adopts_the_successor(tmp_path: Path) -> None:
    """The successor exists but is not the chat's yet; the failed page names the pick; a retry on the same
    account reruns only the pick and the delivery, with no second create."""
    workspace, first, successor = _workspace(tmp_path, phase=HandoffPhase.SUMMARIZING)
    workspace.is_model_apply_refused = True
    workspace.update_record(
        workspace.chat_id,
        "h-1",
        lambda current: current.model_copy_update(
            to_update(
                current.field_ref().handoff,
                current.handoff.model_copy_update(to_update(current.handoff.field_ref().model_pick, _PICK))
                if current.handoff is not None
                else None,
            )
        ),
    )
    runner = _runner(workspace)

    runner.run(workspace.chat_id, "h-1")

    record = workspace.record()
    assert record.handoff is not None
    assert record.handoff.phase is HandoffPhase.FAILED
    assert record.handoff.failed_step is HandoffFailedStep.MODEL
    assert record.handoff.error == "Unknown model 'gpt-6-astra'"
    # The successor was created and is tracked, but the chat still lists only its retiring agent, and
    # nothing reached the successor.
    assert successor in workspace.agents
    assert [entry.agent_id for entry in record.agents] == [first]
    assert [message_id for _agent, _text, message_id in workspace.delivered] == ["handoff-summary-h-1"]
    assert workspace.broadcasts == []

    workspace.is_model_apply_refused = False
    workspace.update_record(
        workspace.chat_id,
        "h-1",
        lambda current: current.model_copy_update(
            to_update(
                current.field_ref().handoff,
                current.handoff.model_copy_update(
                    to_update(current.handoff.field_ref().phase, HandoffPhase.SWITCHING),
                    to_update(current.handoff.field_ref().error, None),
                    to_update(current.handoff.field_ref().failed_step, None),
                )
                if current.handoff is not None
                else None,
            )
        ),
    )
    argv_before = workspace.argv_lines()
    runner.run(workspace.chat_id, "h-1")

    finished = workspace.record()
    assert finished.handoff is None
    assert [entry.agent_id for entry in finished.agents] == [first, successor]
    assert workspace.argv_lines() == argv_before
    assert workspace.applied == [(successor, _PICK)]
    assert workspace.delivered[-1] == (successor, workspace.delivered_prompt(), prompt_message_id("h-1"))


def test_a_fresh_start_asks_for_no_summary_and_hands_the_successor_the_message_as_is(tmp_path: Path) -> None:
    """A retiring agent that never received a user turn has no context to carry: no summary request, no
    prompt, and the confirming message (when there is one) reaches the successor as an ordinary send."""
    workspace, first, successor = _workspace(tmp_path, phase=HandoffPhase.SUMMARIZING)
    workspace.update_record(
        workspace.chat_id,
        "h-1",
        lambda current: current.model_copy_update(
            to_update(
                current.field_ref().handoff,
                current.handoff.model_copy_update(to_update(current.handoff.field_ref().is_fresh_start, True))
                if current.handoff is not None
                else None,
            )
        ),
    )

    _runner(workspace).run(workspace.chat_id, "h-1")

    finished = workspace.record()
    assert finished.handoff is None
    assert [entry.agent_id for entry in finished.agents] == [first, successor]
    assert workspace.delivered == [(successor, "Now do it in Codex", "m-trigger")]
    assert not (tmp_path / "chats" / workspace.chat_id / "summaries").exists()
    assert [event["type"] for _chat, events in workspace.broadcasts for event in events] == [AGENT_SWITCH_EVENT_TYPE]
    # Delivered as a turn of its own, the message is not the chip's to show; the chip says the switch
    # was a fresh start, and the record keeps that for every later read.
    assert workspace.broadcasts[0][1][0]["message"] is None
    assert workspace.broadcasts[0][1][0]["is_fresh_start"] is True
    assert finished.agents[-1].opening_message is None
    assert finished.agents[-1].is_fresh_start is True


def _as_fresh_start(workspace: _FakeWorkspace) -> None:
    """Make the workspace's handoff a fresh start: one off an agent that never received a user turn."""
    workspace.update_record(
        workspace.chat_id,
        "h-1",
        lambda current: current.model_copy_update(
            to_update(
                current.field_ref().handoff,
                current.handoff.model_copy_update(to_update(current.handoff.field_ref().is_fresh_start, True))
                if current.handoff is not None
                else None,
            )
        ),
    )


def test_the_successor_is_created_while_the_retiring_agent_stops_and_measured_once_it_has(tmp_path: Path) -> None:
    """The stop and the create overlap: a stop that returns only once the create has begun would time out if they
    ran one after the other. The retiring agent is renamed first, since the successor takes the chat's name, and
    its segment is measured only after the stop, once nothing more can be written to it."""
    workspace, first, successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    _as_fresh_start(workspace)
    order: list[str] = []

    def stop_once_the_create_has_begun(agent_info: AgentInfo) -> None:
        wait_for(
            lambda: any(line.startswith("create ") for line in workspace.argv_lines()),
            timeout=5.0,
            poll_interval=0.01,
            error_message="the successor's create never began while the retiring agent was stopping",
        )
        order.append("stopped")
        workspace.stop_agent(agent_info)

    def measure(agent_info: AgentInfo) -> _EventsReader:
        if agent_info.id == first:
            order.append("measured")
        return workspace.ensure_watcher(agent_info)

    _runner(workspace, stop_agent=stop_once_the_create_has_begun, ensure_watcher=measure).run(workspace.chat_id, "h-1")

    record = workspace.record()
    assert record.handoff is None
    assert [entry.agent_id for entry in record.agents] == [first, successor]
    assert workspace.stopped == [first]
    assert [line.split(" ")[0] for line in workspace.argv_lines()] == ["rename", "create"]
    assert order == ["stopped", "measured"]
    assert record.agents[0].final_event_count == 3


def _read_as_stopped(workspace: _FakeWorkspace, agent_id: str) -> None:
    """What the observe stream does after the drain restarts a claude agent: it reports the restart's stop once the
    new process is already up, so the agent reads STOPPED while it runs."""
    state = workspace.agents[agent_id]
    workspace.agents[agent_id] = state.model_copy_update(to_update(state.field_ref().state, "STOPPED"))


def test_the_retiring_agent_is_stopped_even_while_it_reads_as_stopped(tmp_path: Path) -> None:
    workspace, first, successor = _workspace(tmp_path)

    def drain_by_restarting(agent_info: AgentInfo) -> str:
        _read_as_stopped(workspace, agent_info.id)
        return ""

    _runner(workspace, drain_to_composer=drain_by_restarting).run(workspace.chat_id, "h-1")

    record = workspace.record()
    assert record.handoff is None
    assert [entry.agent_id for entry in record.agents] == [first, successor]
    assert workspace.stopped == [first]


def test_a_summary_written_while_the_agent_reads_as_stopped_is_waited_for(tmp_path: Path) -> None:
    workspace, first, _successor = _workspace(tmp_path, phase=HandoffPhase.SUMMARIZING)
    workspace.is_summary_written_on_request = False
    _read_as_stopped(workspace, first)

    def write_the_summary_after_a_poll(seconds: float) -> None:
        workspace.sleep(seconds)
        if workspace.clock >= 2.0:
            for _agent, text, _message_id in workspace.delivered:
                write_summary_for_request(text)

    _runner(workspace, sleep=write_the_summary_after_a_poll).run(workspace.chat_id, "h-1")

    assert workspace.record().handoff is None
    assert workspace.clock == pytest.approx(2.0)
    assert "The user wants the tests green." in workspace.delivered_prompt()


def test_a_refused_stop_fails_the_switch_once_the_create_is_over(tmp_path: Path) -> None:
    """The stop's refusal is not lost on its thread: it fails the switch, after the create it overlapped."""
    workspace, first, _successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    _as_fresh_start(workspace)

    def refuse(agent_info: AgentInfo) -> None:
        raise AgentStopError(f"Failed to stop agent '{agent_info.name}': host gone")

    _runner(workspace, stop_agent=refuse).run(workspace.chat_id, "h-1")

    record = workspace.record()
    assert record.handoff is not None and record.handoff.phase is HandoffPhase.FAILED
    assert record.handoff.error is not None and "host gone" in record.handoff.error
    assert [entry.agent_id for entry in record.agents] == [first]
    assert record.agents[0].final_event_count is None


def test_a_transcript_counts_as_having_a_user_turn_only_for_a_message_the_user_typed() -> None:
    """The fresh-start rule: the hidden ``/welcome`` and a system chip are not the user's turns."""
    welcome_only = [
        {"event_id": "u-0", "type": "user_message", "display": "hidden", "timestamp": "2026-09-13T11:00:00+00:00"},
        {"event_id": "a-0", "type": "assistant_message", "timestamp": "2026-09-13T11:00:05+00:00"},
        {"event_id": "u-chip", "type": "user_message", "display": "chip", "timestamp": "2026-09-13T11:01:00+00:00"},
    ]
    assert has_user_turn(welcome_only) is False
    assert has_user_turn([]) is False
    typed = [*welcome_only, {"event_id": "u-1", "type": "user_message", "timestamp": "2026-09-13T11:02:00+00:00"}]
    assert has_user_turn(typed) is True
    # A successor's handoff prompt is a chip on the wire but carries the user's message, so a chat
    # that has only received it still has context to hand on.
    prompted = [
        *welcome_only,
        {
            "event_id": "u-p",
            "type": "user_message",
            "display": "chip",
            "display_label": "Handoff prompt",
            "timestamp": "2026-09-13T11:03:00+00:00",
        },
    ]
    assert has_user_turn(prompted) is True
    # A seeded chat's first send is the user's words behind the context block its launch wrapped
    # them in, so the chat it started has something to summarize from its very first turn.
    seeded_first_send = [
        {
            "event_id": "u-s",
            "type": "user_message",
            "display": "prompt_with_context",
            "display_body": "1",
            "timestamp": "2026-09-13T11:04:00+00:00",
        }
    ]
    assert has_user_turn(seeded_first_send) is True


def test_a_half_made_successor_is_destroyed_and_created_again(tmp_path: Path) -> None:
    workspace, _first, successor = _workspace(tmp_path, phase=HandoffPhase.SUMMARIZING)
    (workspace.fail_dir / "dup-once").write_text("")

    _runner(workspace).run(workspace.chat_id, "h-1")

    assert workspace.record().handoff is None
    verbs = [line.split(" ")[0] for line in workspace.argv_lines()]
    assert verbs == ["rename", "create", "destroy", "create"]
    assert f"destroy {successor} --force" in workspace.argv_lines()
    assert is_duplicate_id_refusal("An agent with id 'agent-x' already exists on host h", "agent-x")
    assert not is_duplicate_id_refusal("something else went wrong", "agent-x")


def test_a_cancelled_handoff_stops_the_runner_before_switching(tmp_path: Path) -> None:
    workspace, first, successor = _workspace(tmp_path, phase=HandoffPhase.SUMMARIZING)
    workspace.is_summary_written_on_request = False
    record = workspace.record()

    # The cancel route clears the handoff while the runner waits for the summary.
    def sleep_then_cancel(seconds: float) -> None:
        workspace.clock += seconds
        workspace.store.write(record.model_copy_update(to_update(record.field_ref().handoff, None)))

    _runner(workspace, sleep=sleep_then_cancel).run(workspace.chat_id, "h-1")

    assert workspace.record().handoff is None
    assert workspace.stopped == [] and workspace.argv_lines() == []
    assert successor not in workspace.agents and workspace.agents[first].name == "Chat-1"


def test_a_cancel_during_draining_still_returns_the_drained_queue(tmp_path: Path) -> None:
    """The queue is out of the agent once drained, so a cancel that lands meanwhile must not lose it:
    the block still comes back for the composer, and the record stays without a handoff."""
    workspace, first, _successor = _workspace(tmp_path)
    record = workspace.record()

    def drain_then_cancel(agent_info: AgentInfo) -> str:
        workspace.store.write(record.model_copy_update(to_update(record.field_ref().handoff, None)))
        return "typed while it ran"

    block = _runner(workspace, drain_to_composer=drain_then_cancel).drain(workspace.chat_id, "h-1")

    assert block == "typed while it ran"
    assert workspace.record().handoff is None
    assert workspace.agents[first].name == "Chat-1"


def _track_archived_retiring_and_running_successor(workspace: _FakeWorkspace, first: str, successor: str) -> str:
    """What mngr shows after the switch's stop, rename, and create: the first agent stopped under its
    archival name and the successor running. Returns the archival name."""
    archival = archived_agent_name(1, "Chat-1", first)
    workspace.agents[first] = workspace.agents[first].model_copy_update(
        to_update(workspace.agents[first].field_ref().name, archival),
        to_update(workspace.agents[first].field_ref().state, "STOPPED"),
    )
    workspace.agents[successor] = AgentStateItem(
        id=successor,
        name="Chat-1",
        state="RUNNING",
        labels={"chat_seq": "2"},
        work_dir=None,
        harness=HarnessType.CODEX,
    )
    return archival


def test_a_resumed_switch_finds_its_earlier_steps_done_and_adopts_the_successor(tmp_path: Path) -> None:
    """A restart mid-switch: the retiring agent is already archived and the successor's create
    landed without this process seeing it, so the resume renames and creates nothing. It stops the
    retiring agent again, since its tracked state cannot say whether the stop landed."""
    workspace, first, successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    archival = _track_archived_retiring_and_running_successor(workspace, first, successor)
    record = workspace.record()
    assert record.handoff is not None
    workspace.store.write(
        record.model_copy_update(
            to_update(
                record.field_ref().handoff,
                record.handoff.model_copy_update(
                    to_update(record.handoff.field_ref().prompt, "the stored prompt"),
                    to_update(record.handoff.field_ref().summary_outcome, SummaryOutcome.WRITTEN),
                    # Summarizing already folded the trigger into the prompt.
                    to_update(record.handoff.field_ref().held_sends, ()),
                ),
            )
        )
    )

    _runner(workspace).run(workspace.chat_id, "h-1")

    finished = workspace.record()
    assert finished.handoff is None
    assert [entry.agent_id for entry in finished.agents] == [first, successor]
    assert finished.agents[0].archived_name == archival and finished.agents[0].final_event_count == 3
    assert workspace.argv_lines() == [] and workspace.stopped == [first]
    # The adopted agent had not been prompted yet, so the resume hands it the stored prompt.
    assert workspace.delivered == [(successor, "the stored prompt", prompt_message_id("h-1"))]


def _write_record_mid_delivery(workspace: _FakeWorkspace, successor: str) -> ChatRecord:
    """The record as a process dying mid-delivery leaves it: the retiring agent closed, the successor
    appended, and one send still held for it. Returns what was written."""
    record = workspace.record()
    assert record.handoff is not None
    retired = record.agents[0].model_copy_update(
        to_update(record.agents[0].field_ref().ended_at, _NOW),
        to_update(
            record.agents[0].field_ref().archived_name, archived_agent_name(1, "Chat-1", record.agents[0].agent_id)
        ),
        to_update(record.agents[0].field_ref().final_event_count, 3),
    )
    appended = ChatAgentEntry(
        seq=2,
        agent_id=successor,
        lane="openai",
        account_id=_OPENAI_ACCOUNT.id,
        harness=HarnessType.CODEX,
        started_at=_NOW,
    )
    late = HeldSend(message_id="m-late", text="one more", origin=HeldSendOrigin.SCRIPT, received_at=_NOW)
    mid_delivery = record.model_copy_update(
        to_update(record.field_ref().agents, (retired, appended)),
        to_update(
            record.field_ref().handoff,
            record.handoff.model_copy_update(
                to_update(record.handoff.field_ref().prompt, "the stored prompt"),
                to_update(record.handoff.field_ref().is_prompt_delivered, True),
                to_update(record.handoff.field_ref().summary_outcome, SummaryOutcome.WRITTEN),
                to_update(record.handoff.field_ref().held_sends, (late,)),
            ),
        ),
    )
    workspace.store.write(mid_delivery)
    return mid_delivery


def test_a_resume_mid_delivery_delivers_what_is_still_held_and_touches_neither_agent(tmp_path: Path) -> None:
    """A restart after the successor was appended to the record but before every held send reached
    it: the switch is not run again on the successor (the record's last entry); only the delivery is."""
    workspace, first, successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    _track_archived_retiring_and_running_successor(workspace, first, successor)
    mid_delivery = _write_record_mid_delivery(workspace, successor)

    _runner(workspace).run(workspace.chat_id, "h-1")

    finished = workspace.record()
    assert finished.handoff is None
    assert finished.agents == mid_delivery.agents
    assert workspace.stopped == [] and workspace.argv_lines() == [] and workspace.broadcasts == []
    assert (workspace.agents[successor].state, workspace.agents[successor].name) == ("RUNNING", "Chat-1")
    assert workspace.delivered == [(successor, "one more", "m-late")]


def test_a_resume_mid_delivery_keeps_the_held_sends_while_the_successor_is_untracked(tmp_path: Path) -> None:
    """A resume that runs before the observe stream lists the appended successor has nothing to deliver
    to: the sends stay on the record, in the switching phase, for the next resume."""
    workspace, first, successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    _track_archived_retiring_and_running_successor(workspace, first, successor)
    del workspace.agents[successor]
    mid_delivery = _write_record_mid_delivery(workspace, successor)

    _runner(workspace).run(workspace.chat_id, "h-1")

    assert workspace.record() == mid_delivery
    assert workspace.delivered == [] and workspace.argv_lines() == []


def test_a_runner_for_a_handoff_that_is_gone_does_nothing(tmp_path: Path) -> None:
    workspace, _first, _successor = _workspace(tmp_path, phase=HandoffPhase.SUMMARIZING)

    _runner(workspace).run(workspace.chat_id, "another-handoff")

    assert workspace.delivered == [] and workspace.argv_lines() == []
    assert workspace.record().handoff is not None


class _ScriptedDelivery:
    """A deliver that answers each try with the next scripted step: a ``SendOutcome``, or a ``SendFailedError`` raised."""

    def __init__(self, *steps: SendOutcome | SendFailedError) -> None:
        self._steps = list(steps)
        self.tries = 0

    def __call__(self, agent_info: AgentInfo, text: str, message_id: str) -> SendOutcome:
        step = self._steps[min(self.tries, len(self._steps) - 1)]
        self.tries += 1
        if isinstance(step, SendFailedError):
            raise step
        return step


class _HeldSendRun(FrozenModel):
    """What one ``deliver_held_send`` run came to."""

    is_delivered: bool
    waits: list[float]
    undelivered: list[tuple[str, str, str, str]]


def _deliver_held(deliver: _ScriptedDelivery, is_stopping: bool = False) -> _HeldSendRun:
    """Run ``deliver_held_send`` against ``deliver``."""
    waits: list[float] = []
    undelivered: list[tuple[str, str, str, str]] = []
    agent_info = AgentInfo(
        id="agent-new",
        name="chat",
        state="RUNNING",
        agent_state_dir=Path("/nonexistent"),
        claude_config_dir=Path("/nonexistent"),
        labels={},
        harness=HarnessType.CLAUDE,
    )
    held = HeldSend(
        message_id="m-1", text="hello", origin=HeldSendOrigin.CLIENT, received_at=datetime.now(timezone.utc)
    )
    delivery = HeldSendDelivery(
        deliver=deliver,
        sleep=waits.append,
        is_stopping=lambda: is_stopping,
        report_undelivered=lambda chat_id, message_id, detail, kind: undelivered.append(
            (str(chat_id), message_id, detail, kind)
        ),
    )
    is_delivered = deliver_held_send(delivery, agent_info, held, ChatId("chat-1"))
    return _HeldSendRun(is_delivered=is_delivered, waits=waits, undelivered=undelivered)


_INPUT_NOT_DRAWN = SendFailedError("Claude is waiting on something in its terminal", kind="input_blocked")


def test_a_held_send_refused_while_the_input_is_blocked_is_tried_again_until_it_lands() -> None:
    """A new chat's first message refused while Claude is still drawing its input box reaches the agent once the
    box is up."""
    deliver = _ScriptedDelivery(_INPUT_NOT_DRAWN, _INPUT_NOT_DRAWN, SendOutcome.OK)
    run = _deliver_held(deliver)
    assert run.is_delivered
    assert deliver.tries == 3
    assert run.waits == [5.0, 10.0]
    assert run.undelivered == []


def test_a_held_send_that_stays_blocked_gives_up_and_is_reported_with_the_harness_words() -> None:
    """The page that sent it is told why, so it can hand the message back to its composer."""
    deliver = _ScriptedDelivery(_INPUT_NOT_DRAWN)
    run = _deliver_held(deliver)
    assert not run.is_delivered
    assert run.waits == [5.0, 10.0, 20.0, 30.0]
    assert deliver.tries == 5
    assert run.undelivered == [("chat-1", "m-1", "Claude is waiting on something in its terminal", "input_blocked")]


def test_a_held_send_that_did_not_land_is_reported() -> None:
    deliver = _ScriptedDelivery(SendOutcome.FAILED)
    run = _deliver_held(deliver)
    assert not run.is_delivered
    assert run.undelivered == [("chat-1", "m-1", UNDELIVERED_HELD_SEND_DETAIL, "failed")]


@pytest.mark.parametrize(
    "refusal",
    [
        SendFailedError("the pane is gone", kind="agent_unreachable"),
        SendFailedError("not confirmed", kind="submission_unconfirmed"),
    ],
    ids=["unreachable", "unconfirmed"],
)
def test_a_held_send_that_cannot_land_or_may_have_landed_is_reported_without_a_retry(
    refusal: SendFailedError,
) -> None:
    """One with nothing to talk to cannot land, and one the agent may already hold would arrive twice."""
    deliver = _ScriptedDelivery(refusal, SendOutcome.OK)
    run = _deliver_held(deliver)
    assert not run.is_delivered
    assert deliver.tries == 1
    assert run.waits == []
    assert [kind for _chat, _message, _detail, kind in run.undelivered] == [refusal.kind]


def test_a_held_send_the_agent_took_before_a_dialog_blocked_it_is_neither_retried_nor_reported() -> None:
    """It reached the agent, so handing it back would have the user send it twice."""
    deliver = _ScriptedDelivery(
        SendFailedError("a dialog came up after it was taken", kind="input_blocked", is_delivered=True), SendOutcome.OK
    )
    run = _deliver_held(deliver)
    assert not run.is_delivered
    assert deliver.tries == 1
    assert run.undelivered == []


def test_a_held_send_stop_took_back_is_not_reported() -> None:
    """Stop already put it in the composer."""
    run = _deliver_held(_ScriptedDelivery(SendOutcome.WITHDRAWN))
    assert not run.is_delivered
    assert run.undelivered == []


def test_a_held_send_is_not_tried_again_once_the_app_is_stopping() -> None:
    deliver = _ScriptedDelivery(_INPUT_NOT_DRAWN, SendOutcome.OK)
    run = _deliver_held(deliver, is_stopping=True)
    assert not run.is_delivered
    assert deliver.tries == 1
    assert run.waits == []


def _entry_text(entry: ChatAgentEntry) -> str:
    """One agent of a record as a journal says it: still the chat's agent, or ended with what was recorded then."""
    if entry.ended_at is None:
        return f"{entry.seq}:{entry.agent_id} active since {entry.started_at.isoformat()}"
    return (
        f"{entry.seq}:{entry.agent_id} ended {entry.ended_at.isoformat()} "
        f"as {entry.archived_name} with {entry.final_event_count} events"
    )


def _record_text(record: ChatRecord) -> str:
    """A record as a journal says it: its agents, then where its handoff stands."""
    agents = ", ".join(_entry_text(entry) for entry in record.agents)
    handoff = record.handoff
    if handoff is None:
        return f"[{agents}] no handoff"
    held = [held.message_id for held in handoff.held_sends]
    delivered = [held.message_id for held in handoff.delivered_sends]
    stand = f"phase={handoff.phase.value} held={held} delivered={delivered} prompted={handoff.is_prompt_delivered}"
    if handoff.failed_step is None:
        return f"[{agents}] {stand}"
    return f"[{agents}] {stand} failed_step={handoff.failed_step.value} error={handoff.error!r}"


class _SwitchJournal(MutableModel):
    """What a switch did outside the runner, in the order it did it: each mngr command, each call that changes an
    agent or reaches one, and the record as each write left it.

    The two agents are written ``first`` and ``successor``. Each reading of the clock is a second after the last,
    written ``T+0``, ``T+1`` and so on, so an entry also says which reading stamped it; the first reading is the
    time the workspace itself was built with.
    """

    model_config = {"arbitrary_types_allowed": True}

    workspace: _FakeWorkspace
    first: str
    successor: str
    is_account_gone: bool = False
    # The held sends the agent does not take.
    refused_message_ids: tuple[str, ...] = ()
    entries: list[str] = Field(default_factory=list)
    journaled_mngr_line_count: int = 0
    clock_reading_count: int = 0
    built_create_line: str | None = None
    _lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)

    def _named(self, text: str) -> str:
        named = text.replace(self.first, "first").replace(self.successor, "successor")
        for reading in range(self.clock_reading_count + 1):
            named = named.replace((_NOW + timedelta(seconds=reading)).isoformat(), f"T+{reading}")
        return named.replace(str(self.workspace.tmp_path), "<tmp>")

    def _journal_mngr_lines(self) -> None:
        lines = self.workspace.argv_lines()
        for line in lines[self.journaled_mngr_line_count :]:
            self.entries.append(
                "mngr create, as built" if line == self.built_create_line else f"mngr {self._named(line)}"
            )
        self.journaled_mngr_line_count = len(lines)

    def note(self, entry: str) -> None:
        """Add an entry, after the mngr commands that ran since the last one."""
        with self._lock:
            self._journal_mngr_lines()
            self.entries.append(self._named(entry))

    def has_noted(self, fragment: str) -> bool:
        with self._lock:
            self._journal_mngr_lines()
            return any(fragment in entry for entry in self.entries)

    def read(self) -> list[str]:
        with self._lock:
            self._journal_mngr_lines()
            return list(self.entries)

    def now(self) -> datetime:
        with self._lock:
            reading = _NOW + timedelta(seconds=self.clock_reading_count)
            self.clock_reading_count += 1
            return reading

    def update_record(self, chat_id: ChatId, handoff_id: str, apply: Callable[[ChatRecord], ChatRecord]) -> ChatRecord:
        updated = self.workspace.update_record(chat_id, handoff_id, apply)
        self.note(f"record {_record_text(updated)}")
        return updated

    def take_next_held_send(self, chat_id: ChatId, handoff_id: str) -> HeldSend | None:
        held = self.workspace.take_next_held_send(chat_id, handoff_id)
        taken = held.message_id if held is not None else "nothing"
        self.note(f"took {taken}; record {_record_text(self.workspace.record())}")
        return held

    def resolve_account(self, account_id: str) -> Account:
        self.note(f"resolved account {account_id}")
        if self.is_account_gone:
            raise UnknownAccountError(f"no such account: {account_id}")
        return _OPENAI_ACCOUNT

    def build_create_command(self, spec: SuccessorCreateSpec) -> list[str]:
        command = self.workspace.build_create_command(spec)
        self.built_create_line = " ".join(command[1:])
        self.note(f"built the create of {spec.model_dump(mode='json', exclude_none=True)}")
        return command

    def stop_agent(self, agent_info: AgentInfo) -> None:
        self.note(f"stopped {agent_info.id}, named {agent_info.name}")
        self.workspace.stop_agent(agent_info)

    def stopping_once_noted(self, fragment: str) -> Callable[[AgentInfo], None]:
        """A stop that waits for an entry holding ``fragment``: the stop runs beside the create, so only a stop
        that waits has a known place in the journal."""

        def stop(agent_info: AgentInfo) -> None:
            wait_for(
                lambda: self.has_noted(fragment),
                timeout=5.0,
                poll_interval=0.01,
                error_message=f"the journal never held {fragment!r} while the retiring agent was stopping",
            )
            self.stop_agent(agent_info)

        return stop

    def destroy_agent(self, agent_id: str) -> None:
        self.note(f"destroyed {agent_id}")
        self.workspace.destroy_agent(agent_id)

    def note_agent_renamed(self, agent_id: str, name: str, labels: Mapping[str, str]) -> None:
        self.note(f"renamed {agent_id} to {name} with labels {dict(labels)}")
        self.workspace.note_agent_renamed(agent_id, name, labels)

    def note_agent_created(self, agent_state: AgentStateItem) -> None:
        self.note(
            f"tracked {agent_state.id} as {agent_state.name}, {agent_state.state} on {agent_state.harness.value} "
            f"in {agent_state.work_dir}, with labels {agent_state.labels}"
        )
        self.workspace.note_agent_created(agent_state)

    def apply_model(self, agent_info: AgentInfo, pick: ModelPick) -> None:
        self.note(f"asked {agent_info.id} for model {pick.model_id}, effort {pick.effort}, fast {pick.fast}")
        self.workspace.apply_model(agent_info, pick)

    def apply_launch_fast_mode(self, chat_id: ChatId, agent_info: AgentInfo) -> None:
        self.note(f"applied the launch fast mode of chat {chat_id} to {agent_info.id}")
        self.workspace.apply_launch_fast_mode(chat_id, agent_info)

    def ensure_watcher(self, agent_info: AgentInfo) -> _EventsReader:
        self.note(f"opened the transcript of {agent_info.id}")
        return self.workspace.ensure_watcher(agent_info)

    def broadcast(self, chat_id: ChatId, events: list[dict[str, Any]]) -> None:
        self.note(f"broadcast to chat {chat_id}: {[event['type'] for event in events]}")
        self.workspace.broadcast(chat_id, events)

    def deliver(self, agent_info: AgentInfo, text: str, message_id: str) -> SendOutcome:
        self.note(f"delivered {message_id} to {agent_info.id}: {text!r}")
        if message_id in self.refused_message_ids:
            return SendOutcome.FAILED
        return self.workspace.deliver(agent_info, text, message_id)

    def report_undelivered(self, chat_id: ChatId, message_id: str, detail: str, kind: str) -> None:
        self.note(f"reported {message_id} undelivered to chat {chat_id}: {detail} ({kind})")
        self.workspace.report_undelivered(chat_id, message_id, detail, kind)

    def deps(self) -> dict[str, Any]:
        """The runner's dependencies that go through the journal, to hand to ``_runner``."""
        return dict(
            update_record=self.update_record,
            take_next_held_send=self.take_next_held_send,
            resolve_account=self.resolve_account,
            deliver=self.deliver,
            report_undelivered=self.report_undelivered,
            apply_model=self.apply_model,
            apply_launch_fast_mode=self.apply_launch_fast_mode,
            ensure_watcher=self.ensure_watcher,
            stop_agent=self.stop_agent,
            destroy_agent=self.destroy_agent,
            note_agent_renamed=self.note_agent_renamed,
            note_agent_created=self.note_agent_created,
            build_create_command=self.build_create_command,
            broadcast_transcript_events=self.broadcast,
            now=self.now,
        )


def _change_handoff(workspace: _FakeWorkspace, change: Callable[[ChatHandoffRecord], ChatHandoffRecord]) -> None:
    record = workspace.record()
    assert record.handoff is not None
    workspace.store.write(record.model_copy_update(to_update(record.field_ref().handoff, change(record.handoff))))


def _as_left_by_summarizing(workspace: _FakeWorkspace, held_sends: tuple[HeldSend, ...] = ()) -> None:
    """Give the workspace's handoff what summarizing leaves a switch to start from: the prompt, built with the
    confirming message folded in, and whatever was sent since still held."""
    _change_handoff(
        workspace,
        lambda handoff: handoff.model_copy_update(
            to_update(handoff.field_ref().prompt, "the stored prompt"),
            to_update(handoff.field_ref().summary_outcome, SummaryOutcome.WRITTEN),
            to_update(handoff.field_ref().held_sends, held_sends),
        ),
    )


_LATER_SEND = HeldSend(message_id="m-2", text="and also this", origin=HeldSendOrigin.SCRIPT, received_at=_NOW)

# What a journal holds for the steps that read the same in every switch of the chat ``_workspace`` builds.
_ARCHIVE_COMMAND = (
    "mngr rename first archived-1-Chat-1-first --label display_name=Chat 1 (archived 1) --label chat_id=first "
    "--label chat_seq=1 --label archived_at=T+0"
)
_ARCHIVE_NOTED = (
    "renamed first to archived-1-Chat-1-first with labels {'display_name': 'Chat 1 (archived 1)', "
    "'chat_id': 'first', 'chat_seq': '1', 'archived_at': 'T+0'}"
)
_CREATE_BUILT = (
    "built the create of {'name': 'Chat 1', 'chat_id': 'first', 'agent_id': 'successor', 'harness': 'codex', "
    "'project_id': 'inbox', 'account_id': 'acct-openai', 'extra_labels': ['chat_id=first', 'chat_seq=2', "
    "'autocompact=off'], 'create_template': 'chat'}"
)
_STOP_NOTED = "stopped first, named archived-1-Chat-1-first"
_CREATED_SUCCESSOR_TRACKED = (
    "tracked successor as Chat-1, RUNNING on codex in <tmp>/work, with labels {'user_created': 'true', "
    "'display_name': 'Chat 1', 'account': 'acct-openai', 'project': 'inbox', 'chat_id': 'first', 'chat_seq': '2', "
    "'autocompact': 'off'}"
)
_EARLIER_SUCCESSOR_TRACKED = "tracked successor as Chat-1, RUNNING on codex in None, with labels {'chat_seq': '2'}"
_LAUNCH_FAST_MODE_APPLIED = "applied the launch fast mode of chat first to successor"
_FIRST_ACTIVE = "1:first active since T+0"


def _first_closed_at(reading: int) -> str:
    return f"1:first ended T+{reading} as archived-1-Chat-1-first with 3 events"


def _closed_first_entry(first: str, ended_at: datetime) -> ChatAgentEntry:
    return ChatAgentEntry(
        seq=1,
        agent_id=first,
        lane="anthropic",
        account_id="acct-anthropic",
        harness=HarnessType.CLAUDE,
        started_at=_NOW,
        ended_at=ended_at,
        archived_name=archived_agent_name(1, "Chat-1", first),
        final_event_count=3,
    )


def _stop_the_first_agent(workspace: _FakeWorkspace, first: str) -> None:
    state = workspace.agents[first]
    workspace.agents[first] = state.model_copy_update(to_update(state.field_ref().state, "STOPPED"))


def test_a_switch_archives_creates_while_stopping_closes_tracks_adopts_and_delivers_in_that_order(
    tmp_path: Path,
) -> None:
    """The whole switching step of a handoff with a summary, command by command and write by write."""
    workspace, first, successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    _as_left_by_summarizing(workspace, held_sends=(_LATER_SEND,))
    journal = _SwitchJournal(workspace=workspace, first=first, successor=successor)
    chat_id = workspace.chat_id

    _runner(workspace, **{**journal.deps(), "stop_agent": journal.stopping_once_noted("mngr create")}).run(
        chat_id, "h-1"
    )

    adopted = f"{_first_closed_at(1)}, 2:successor active since T+2"
    assert journal.read() == [
        _ARCHIVE_COMMAND,
        _ARCHIVE_NOTED,
        "resolved account acct-openai",
        _CREATE_BUILT,
        "mngr create, as built",
        _STOP_NOTED,
        "opened the transcript of first",
        f"record [{_first_closed_at(1)}] phase=switching held=['m-2'] delivered=[] prompted=False",
        _CREATED_SUCCESSOR_TRACKED,
        _LAUNCH_FAST_MODE_APPLIED,
        f"record [{adopted}] phase=switching held=['m-2'] delivered=[] prompted=False",
        "broadcast to chat first: ['agent_switch']",
        "opened the transcript of successor",
        "delivered handoff-prompt-h-1 to successor: 'the stored prompt'",
        f"record [{adopted}] phase=switching held=['m-2'] delivered=[] prompted=True",
        "opened the transcript of successor",
        f"took m-2; record [{adopted}] phase=switching held=[] delivered=['m-2'] prompted=True",
        "delivered m-2 to successor: 'and also this'",
        f"took nothing; record [{adopted}] no handoff",
    ]
    assert workspace.record() == ChatRecord(
        chat_id=chat_id,
        agents=(
            _closed_first_entry(first, _NOW + timedelta(seconds=1)),
            ChatAgentEntry(
                seq=2,
                agent_id=successor,
                lane="openai",
                account_id=_OPENAI_ACCOUNT.id,
                harness=HarnessType.CODEX,
                started_at=_NOW + timedelta(seconds=2),
                opening_message_id="m-trigger",
                opening_message="Now do it in Codex",
            ),
        ),
    )
    assert workspace.broadcasts == [
        (
            str(chat_id),
            [
                {
                    "type": AGENT_SWITCH_EVENT_TYPE,
                    "event_id": f"{chat_id}:switch:1",
                    "timestamp": (_NOW + timedelta(seconds=1)).isoformat(),
                    "source": "chat",
                    "agent_id": successor,
                    "from_agent_id": first,
                    "to_agent_id": successor,
                    "from_harness": "claude",
                    "to_harness": "codex",
                    "seq": 1,
                    "message_id": "m-trigger",
                    "message": "Now do it in Codex",
                    "is_fresh_start": False,
                }
            ],
        )
    ]


def test_a_fresh_start_switch_off_a_stopped_agent_stops_nothing_and_delivers_the_message_as_a_held_send(
    tmp_path: Path,
) -> None:
    """A fresh start has no prompt: the confirming message stays held and reaches the successor as its first
    turn. A retiring agent with no process is archived and measured, and never stopped."""
    workspace, first, successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    _as_fresh_start(workspace)
    _stop_the_first_agent(workspace, first)
    journal = _SwitchJournal(workspace=workspace, first=first, successor=successor)
    chat_id = workspace.chat_id

    _runner(workspace, **journal.deps()).run(chat_id, "h-1")

    adopted = f"{_first_closed_at(1)}, 2:successor active since T+2"
    assert journal.read() == [
        _ARCHIVE_COMMAND,
        _ARCHIVE_NOTED,
        "resolved account acct-openai",
        _CREATE_BUILT,
        "mngr create, as built",
        "opened the transcript of first",
        f"record [{_first_closed_at(1)}] phase=switching held=['m-trigger'] delivered=[] prompted=False",
        _CREATED_SUCCESSOR_TRACKED,
        _LAUNCH_FAST_MODE_APPLIED,
        f"record [{adopted}] phase=switching held=['m-trigger'] delivered=[] prompted=False",
        "broadcast to chat first: ['agent_switch']",
        "opened the transcript of successor",
        f"took m-trigger; record [{adopted}] phase=switching held=[] delivered=['m-trigger'] prompted=False",
        "delivered m-trigger to successor: 'Now do it in Codex'",
        f"took nothing; record [{adopted}] no handoff",
    ]
    assert workspace.record() == ChatRecord(
        chat_id=chat_id,
        agents=(
            _closed_first_entry(first, _NOW + timedelta(seconds=1)),
            ChatAgentEntry(
                seq=2,
                agent_id=successor,
                lane="openai",
                account_id=_OPENAI_ACCOUNT.id,
                harness=HarnessType.CODEX,
                started_at=_NOW + timedelta(seconds=2),
                is_fresh_start=True,
            ),
        ),
    )
    ((_chat, (switch,)),) = workspace.broadcasts
    assert (switch["message_id"], switch["message"], switch["is_fresh_start"]) == (None, None, True)
    assert (switch["from_agent_id"], switch["to_agent_id"], switch["timestamp"]) == (
        first,
        successor,
        (_NOW + timedelta(seconds=1)).isoformat(),
    )


def test_a_switch_that_finds_its_successor_made_runs_no_command_and_closes_tracks_and_adopts_it(
    tmp_path: Path,
) -> None:
    """A resume after the archive, the stop and the create: mngr is asked for nothing, the agent already under
    the successor's id is tracked as it was found, and the rest of the switch runs."""
    workspace, first, successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    _track_archived_retiring_and_running_successor(workspace, first, successor)
    _as_left_by_summarizing(workspace)
    journal = _SwitchJournal(workspace=workspace, first=first, successor=successor)

    _runner(workspace, **journal.deps()).run(workspace.chat_id, "h-1")

    adopted = f"{_first_closed_at(0)}, 2:successor active since T+1"
    assert journal.read() == [
        "opened the transcript of first",
        f"record [{_first_closed_at(0)}] phase=switching held=[] delivered=[] prompted=False",
        _EARLIER_SUCCESSOR_TRACKED,
        _LAUNCH_FAST_MODE_APPLIED,
        f"record [{adopted}] phase=switching held=[] delivered=[] prompted=False",
        "broadcast to chat first: ['agent_switch']",
        "opened the transcript of successor",
        "delivered handoff-prompt-h-1 to successor: 'the stored prompt'",
        f"record [{adopted}] phase=switching held=[] delivered=[] prompted=True",
        "opened the transcript of successor",
        f"took nothing; record [{adopted}] no handoff",
    ]


def _as_left_by_a_refused_pick(workspace: _FakeWorkspace, first: str, successor: str) -> ChatRecord:
    """The workspace as a switch whose model pick was refused leaves it, with the retry written: the retiring
    agent archived and its entry closed, the successor running, and the pick still to apply. Returns the record."""
    _track_archived_retiring_and_running_successor(workspace, first, successor)
    _as_left_by_summarizing(workspace)
    record = workspace.record()
    assert record.handoff is not None
    retried = record.model_copy_update(
        to_update(record.field_ref().agents, (_closed_first_entry(first, _NOW - timedelta(hours=1)),)),
        to_update(
            record.field_ref().handoff,
            record.handoff.model_copy_update(to_update(record.handoff.field_ref().model_pick, _PICK)),
        ),
    )
    workspace.store.write(retried)
    return retried


def test_a_switch_that_finds_its_retiring_entry_closed_measures_and_writes_it_no_second_time(
    tmp_path: Path,
) -> None:
    """A retry after a refused pick: the entry keeps the end and the count the first attempt recorded, and the
    switch goes on from tracking the successor."""
    workspace, first, successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    _as_left_by_a_refused_pick(workspace, first, successor)
    journal = _SwitchJournal(workspace=workspace, first=first, successor=successor)

    _runner(workspace, **journal.deps()).run(workspace.chat_id, "h-1")

    adopted = (
        "1:first ended 2026-09-13T11:00:00+00:00 as archived-1-Chat-1-first with 3 events, "
        "2:successor active since T+0"
    )
    assert journal.read() == [
        _EARLIER_SUCCESSOR_TRACKED,
        "asked successor for model gpt-6-astra, effort high, fast False",
        f"record [{adopted}] phase=switching held=[] delivered=[] prompted=False",
        "broadcast to chat first: ['agent_switch']",
        "opened the transcript of successor",
        "delivered handoff-prompt-h-1 to successor: 'the stored prompt'",
        f"record [{adopted}] phase=switching held=[] delivered=[] prompted=True",
        "opened the transcript of successor",
        f"took nothing; record [{adopted}] no handoff",
    ]
    assert workspace.record().agents[0] == _closed_first_entry(first, _NOW - timedelta(hours=1))


def test_a_switch_that_finds_its_retiring_entry_closed_goes_no_further_once_the_app_is_stopping(
    tmp_path: Path,
) -> None:
    """With nothing left to write for the retiring agent, the switch reads its record again before it tracks the
    successor, so a stop that came meanwhile leaves the successor untracked and unasked for the next start."""
    workspace, first, successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    retried = _as_left_by_a_refused_pick(workspace, first, successor)
    journal = _SwitchJournal(workspace=workspace, first=first, successor=successor)
    shutdown_event = ShutdownEvent.build_root()

    def stop_the_app_as_the_successor_is_looked_for(agent_id: str) -> AgentStateItem | None:
        if agent_id == successor:
            shutdown_event.set()
        return workspace.get_agent_state(agent_id)

    _runner(
        workspace,
        **{
            **journal.deps(),
            "shutdown_event": shutdown_event,
            "get_agent_state": stop_the_app_as_the_successor_is_looked_for,
        },
    ).run(workspace.chat_id, "h-1")

    assert shutdown_event.is_set()
    assert journal.read() == []
    assert workspace.record() == retried


def test_a_failed_create_writes_the_failed_phase_before_the_stop_is_over_and_the_entry_is_closed_all_the_same(
    tmp_path: Path,
) -> None:
    workspace, first, successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    _as_left_by_summarizing(workspace)
    (workspace.fail_dir / "fail-create").write_text("")
    journal = _SwitchJournal(workspace=workspace, first=first, successor=successor)

    _runner(workspace, **{**journal.deps(), "stop_agent": journal.stopping_once_noted("phase=failed")}).run(
        workspace.chat_id, "h-1"
    )

    failed = (
        "phase=failed held=[] delivered=[] prompted=False failed_step=start "
        "error='mngr create exited with code 3\\nNo provider account is signed in'"
    )
    assert journal.read() == [
        _ARCHIVE_COMMAND,
        _ARCHIVE_NOTED,
        "resolved account acct-openai",
        _CREATE_BUILT,
        "mngr create, as built",
        f"record [{_FIRST_ACTIVE}] {failed}",
        _STOP_NOTED,
        "opened the transcript of first",
        f"record [{_first_closed_at(1)}] {failed}",
    ]
    assert successor not in workspace.agents and workspace.broadcasts == []


def test_a_refused_model_pick_fails_the_switch_once_the_successor_is_tracked_and_before_it_is_adopted(
    tmp_path: Path,
) -> None:
    workspace, first, successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    _as_left_by_summarizing(workspace)
    _change_handoff(
        workspace, lambda handoff: handoff.model_copy_update(to_update(handoff.field_ref().model_pick, _PICK))
    )
    workspace.is_model_apply_refused = True
    journal = _SwitchJournal(workspace=workspace, first=first, successor=successor)

    _runner(workspace, **{**journal.deps(), "stop_agent": journal.stopping_once_noted("mngr create")}).run(
        workspace.chat_id, "h-1"
    )

    assert journal.read() == [
        _ARCHIVE_COMMAND,
        _ARCHIVE_NOTED,
        "resolved account acct-openai",
        _CREATE_BUILT,
        "mngr create, as built",
        _STOP_NOTED,
        "opened the transcript of first",
        f"record [{_first_closed_at(1)}] phase=switching held=[] delivered=[] prompted=False",
        _CREATED_SUCCESSOR_TRACKED,
        "asked successor for model gpt-6-astra, effort high, fast False",
        f"record [{_first_closed_at(1)}] phase=failed held=[] delivered=[] prompted=False failed_step=model "
        "error=\"Unknown model 'gpt-6-astra'\"",
    ]
    assert successor in workspace.agents and workspace.broadcasts == []


def test_an_account_gone_since_the_switch_began_fails_it_before_any_create_and_the_entry_is_closed_all_the_same(
    tmp_path: Path,
) -> None:
    workspace, first, successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    _as_left_by_summarizing(workspace)
    journal = _SwitchJournal(workspace=workspace, first=first, successor=successor, is_account_gone=True)

    _runner(workspace, **{**journal.deps(), "stop_agent": journal.stopping_once_noted("phase=failed")}).run(
        workspace.chat_id, "h-1"
    )

    failed = (
        "phase=failed held=[] delivered=[] prompted=False failed_step=start "
        "error='The account the chat was moving to is gone: no such account: acct-openai'"
    )
    assert journal.read() == [
        _ARCHIVE_COMMAND,
        _ARCHIVE_NOTED,
        "resolved account acct-openai",
        f"record [{_FIRST_ACTIVE}] {failed}",
        _STOP_NOTED,
        "opened the transcript of first",
        f"record [{_first_closed_at(1)}] {failed}",
    ]
    assert successor not in workspace.agents


def test_a_switch_with_no_prompt_to_hand_over_archives_and_stops_but_creates_nothing(tmp_path: Path) -> None:
    """A switch that is no fresh start and has no prompt has nothing to tell a successor: once the account has
    resolved it fails before the create, with the retiring agent archived and stopped and its entry still open."""
    workspace, first, successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    journal = _SwitchJournal(workspace=workspace, first=first, successor=successor)

    _runner(workspace, **{**journal.deps(), "stop_agent": journal.stopping_once_noted("resolved account")}).run(
        workspace.chat_id, "h-1"
    )

    assert journal.read() == [
        _ARCHIVE_COMMAND,
        _ARCHIVE_NOTED,
        "resolved account acct-openai",
        _STOP_NOTED,
        f"record [{_FIRST_ACTIVE}] phase=failed held=['m-trigger'] delivered=[] prompted=False failed_step=start "
        "error='the handoff of chat first reached switching with no prompt for the successor'",
    ]
    assert successor not in workspace.agents


def test_a_switch_with_no_prompt_to_hand_over_still_adopts_a_successor_made_earlier(tmp_path: Path) -> None:
    """The successor an earlier attempt made is found before the prompt is looked for, so the switch lands on it."""
    workspace, first, successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    _track_archived_retiring_and_running_successor(workspace, first, successor)

    _runner(workspace).run(workspace.chat_id, "h-1")

    record = workspace.record()
    assert record.handoff is None
    assert [entry.agent_id for entry in record.agents] == [first, successor]
    assert record.agents[-1].opening_message is None
    assert workspace.delivered == [(successor, "Now do it in Codex", "m-trigger")]
    assert workspace.argv_lines() == []


def test_a_switch_with_no_prompt_to_hand_over_names_a_gone_account_before_the_missing_prompt(
    tmp_path: Path,
) -> None:
    workspace, first, successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    _stop_the_first_agent(workspace, first)
    journal = _SwitchJournal(workspace=workspace, first=first, successor=successor, is_account_gone=True)

    _runner(workspace, **journal.deps()).run(workspace.chat_id, "h-1")

    handoff = workspace.record().handoff
    assert handoff is not None and handoff.phase is HandoffPhase.FAILED
    assert handoff.error == "The account the chat was moving to is gone: no such account: acct-openai"
    assert [line.split(" ")[0] for line in workspace.argv_lines()] == ["rename"]


def test_a_successor_untracked_once_created_leaves_the_switch_where_it_is_for_the_next_resume(
    tmp_path: Path,
) -> None:
    """The model step needs the successor in the tracked list. One that is not there is no failure: the phase
    stays, with the retiring entry closed and the successor created, for a resume to adopt."""
    workspace, first, successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    _as_left_by_summarizing(workspace)
    _stop_the_first_agent(workspace, first)
    journal = _SwitchJournal(workspace=workspace, first=first, successor=successor)

    def info_of_every_agent_but_the_successor(agent_id: str) -> AgentInfo | None:
        return None if agent_id == successor else workspace.get_agent_info(agent_id)

    _runner(workspace, **{**journal.deps(), "get_agent_info": info_of_every_agent_but_the_successor}).run(
        workspace.chat_id, "h-1"
    )

    assert journal.read() == [
        _ARCHIVE_COMMAND,
        _ARCHIVE_NOTED,
        "resolved account acct-openai",
        _CREATE_BUILT,
        "mngr create, as built",
        "opened the transcript of first",
        f"record [{_first_closed_at(1)}] phase=switching held=[] delivered=[] prompted=False",
        _CREATED_SUCCESSOR_TRACKED,
    ]


def test_a_held_send_the_successor_does_not_take_is_reported_and_leaves_the_delivered_list(tmp_path: Path) -> None:
    workspace, first, successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    _track_archived_retiring_and_running_successor(workspace, first, successor)
    last_send = HeldSend(message_id="m-3", text="and that", origin=HeldSendOrigin.CLIENT, received_at=_NOW)
    _write_record_mid_delivery(workspace, successor)
    _change_handoff(
        workspace,
        lambda handoff: handoff.model_copy_update(
            to_update(handoff.field_ref().held_sends, (*handoff.held_sends, last_send))
        ),
    )
    journal = _SwitchJournal(workspace=workspace, first=first, successor=successor, refused_message_ids=("m-late",))

    _runner(workspace, **journal.deps()).run(workspace.chat_id, "h-1")

    landed = "1:first ended T+0 as archived-1-Chat-1-first with 3 events, 2:successor active since T+0"
    assert journal.read() == [
        "opened the transcript of successor",
        f"took m-late; record [{landed}] phase=switching held=['m-3'] delivered=['m-late'] prompted=True",
        "delivered m-late to successor: 'one more'",
        "reported m-late undelivered to chat first: The agent didn't take the message. (failed)",
        f"record [{landed}] phase=switching held=['m-3'] delivered=[] prompted=True",
        f"took m-3; record [{landed}] phase=switching held=[] delivered=['m-3'] prompted=True",
        "delivered m-3 to successor: 'and that'",
        f"took nothing; record [{landed}] no handoff",
    ]


def _replacement_steps(workspace: _FakeWorkspace, **overrides: Any) -> ReplacementSteps:
    """The replacement steps as a caller that is no handoff builds them: over the workspace, with nothing of what
    only a handoff needs."""
    bound: dict[str, Any] = dict(
        mngr_binary=str(workspace.tmp_path / "fake-mngr"),
        work_dir=workspace.tmp_path / "work",
        shutdown_event=ShutdownEvent.build_root(),
        update_record=workspace.update_record,
        take_next_held_send=workspace.take_next_held_send,
        get_agent_state=workspace.get_agent_state,
        get_agent_info=workspace.get_agent_info,
        resolve_account=lambda account_id: _OPENAI_ACCOUNT,
        deliver=workspace.deliver,
        report_undelivered=workspace.report_undelivered,
        apply_model=workspace.apply_model,
        apply_launch_fast_mode=workspace.apply_launch_fast_mode,
        ensure_watcher=workspace.ensure_watcher,
        stop_agent=workspace.stop_agent,
        destroy_agent=workspace.destroy_agent,
        note_agent_renamed=workspace.note_agent_renamed,
        note_agent_created=workspace.note_agent_created,
        build_create_command=workspace.build_create_command,
        get_autocompact_state=lambda chat_id: ChatAutocompactState(is_enabled=False),
        broadcast_transcript_events=workspace.broadcast,
        now=lambda: _NOW,
        sleep=workspace.sleep,
    )
    return ReplacementSteps.build(ReplacementDeps(**{**bound, **overrides}), "Recurrence")


def test_the_stop_step_stops_a_retiring_agent_under_the_name_it_has_and_leaves_one_with_no_process_alone(
    tmp_path: Path,
) -> None:
    """Run by itself and before any rename, as a recurrence runs it, the step stops the agent under the chat's own
    name; a handoff, which archives first, has it stopped under its archival name."""
    workspace, first, _successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    before = workspace.record()
    stopped_as: list[str] = []

    def stop(agent_info: AgentInfo) -> None:
        stopped_as.append(agent_info.name)
        workspace.stop_agent(agent_info)

    steps = _replacement_steps(workspace, stop_agent=stop)

    steps.stop_retiring_agent(workspace.chat_id, first)

    assert stopped_as == ["Chat-1"]
    assert workspace.agents[first].state == "STOPPED"

    # An agent that reads as stopped is stopped again, since its tracked state cannot say a process is gone; one
    # that mngr no longer lists has no process to stop.
    steps.stop_retiring_agent(workspace.chat_id, first)
    steps.stop_retiring_agent(workspace.chat_id, f"agent-{uuid4().hex}")

    assert stopped_as == ["Chat-1", "Chat-1"]
    assert workspace.argv_lines() == [] and workspace.record() == before


def test_the_stop_step_raises_a_refused_stop_and_writes_nothing(tmp_path: Path) -> None:
    """What to do about a stop mngr refuses is the caller's to decide: the step raises it and leaves the record,
    and with it the phase of whatever switch the record carries, as they were."""
    workspace, first, _successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    before = workspace.record()

    def refuse(agent_info: AgentInfo) -> None:
        raise AgentStopError(f"Failed to stop agent '{agent_info.name}': host gone")

    with pytest.raises(AgentStopError, match="Failed to stop agent 'Chat-1': host gone"):
        _replacement_steps(workspace, stop_agent=refuse).stop_retiring_agent(workspace.chat_id, first)

    assert workspace.record() == before
    assert workspace.agents[first].state == "RUNNING"


def _rename_the_first_agent(workspace: _FakeWorkspace, first: str, name: str) -> None:
    state = workspace.agents[first]
    workspace.agents[first] = state.model_copy_update(to_update(state.field_ref().name, name))


def test_the_archive_step_renames_a_retiring_agent_from_whatever_name_it_has_with_every_archival_label(
    tmp_path: Path,
) -> None:
    """Run by itself on an agent that no longer holds the chat's name, as a recurrence's commit runs it: one rename
    to the archival name carrying the four labels, which the tracked agent takes at once, and no word to the
    record."""
    workspace, first, _successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    _rename_the_first_agent(workspace, first, "Chat-1-set-aside")
    before = workspace.record()
    retiring = before.agents[0]
    steps = _replacement_steps(workspace)

    steps.archive_retiring_agent(workspace.chat_id, retiring, "Chat-1", "Chat 1")

    archival_name = archived_agent_name(1, "Chat-1", first)
    assert workspace.argv_lines() == [
        f"rename {first} {archival_name} --label display_name=Chat 1 (archived 1) "
        f"--label chat_id={workspace.chat_id} --label chat_seq=1 --label archived_at={_NOW.isoformat()}"
    ]
    assert workspace.agents[first].name == archival_name
    assert workspace.agents[first].labels == {
        "display_name": "Chat 1 (archived 1)",
        "account": "acct-anthropic",
        "project": "inbox",
        "chat_id": str(workspace.chat_id),
        "chat_seq": "1",
        "archived_at": _NOW.isoformat(),
    }
    assert workspace.record() == before and workspace.stopped == []

    # An agent that carries its archival name already is archived, and one mngr no longer lists cannot be.
    steps.archive_retiring_agent(workspace.chat_id, retiring, "Chat-1", "Chat 1")
    gone = retiring.model_copy_update(to_update(retiring.field_ref().agent_id, f"agent-{uuid4().hex}"))
    steps.archive_retiring_agent(workspace.chat_id, gone, "Chat-1", "Chat 1")

    assert len(workspace.argv_lines()) == 1


def test_the_archive_step_raises_mngrs_refusal_and_stops_nothing_and_writes_nothing(tmp_path: Path) -> None:
    """A handoff answers a refused archive by stopping the agent and failing; that answer is the handoff's, so the
    step only raises the reason."""
    workspace, first, _successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    (workspace.fail_dir / "fail-rename").write_text("")
    before = workspace.record()

    with pytest.raises(ReplacementStepError, match=f"could not archive agent {first} of chat .*: host lock held"):
        _replacement_steps(workspace).archive_retiring_agent(workspace.chat_id, before.agents[0], "Chat-1", "Chat 1")

    assert workspace.agents[first].name == "Chat-1" and "archived_at" not in workspace.agents[first].labels
    assert workspace.stopped == [] and workspace.record() == before


def _successor_from_a_recipe(successor: str) -> SuccessorCreation:
    """What a caller with a recipe of its own asks the create step for: another template than a chat's, and a
    label beside the ones every agent of the chat carries."""
    return SuccessorCreation(
        agent_id=successor,
        seq=2,
        chat_name="Chat-1",
        chat_title="Chat 1",
        harness=HarnessType.CODEX,
        account_id=_OPENAI_ACCOUNT.id,
        project_label="inbox",
        create_template=CreateTemplate.AUTOMATION,
        labels=("routine=morning-digest",),
    )


def _nothing_to_check() -> None:
    """The check before a create of a caller that has none."""


def _no_account_to_resolve(account_id: str) -> Account:
    raise UnknownAccountError(f"no such account: {account_id}")


def test_the_create_step_creates_a_successor_from_the_template_and_with_the_labels_its_caller_names(
    tmp_path: Path,
) -> None:
    """Run by itself: the create names the chat's membership and settings as every successor's does, and beside
    them the template and the label of the caller. Creating is all it does; the state it returns is the
    caller's to track."""
    workspace, _first, successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    before = workspace.record()
    chat_id = workspace.chat_id
    specs: list[SuccessorCreateSpec] = []

    def build(spec: SuccessorCreateSpec) -> list[str]:
        specs.append(spec)
        return workspace.build_create_command(spec)

    created = _replacement_steps(workspace, build_create_command=build).create_successor(
        chat_id, _successor_from_a_recipe(successor), _nothing_to_check
    )

    assert specs == [
        SuccessorCreateSpec(
            name="Chat 1",
            chat_id=chat_id,
            agent_id=successor,
            harness=HarnessType.CODEX,
            project_id="inbox",
            account_id=_OPENAI_ACCOUNT.id,
            extra_labels=(f"chat_id={chat_id}", "chat_seq=2", "autocompact=off", "routine=morning-digest"),
            create_template=CreateTemplate.AUTOMATION,
        )
    ]
    (create_line,) = workspace.argv_lines()
    assert create_line == " ".join(workspace.build_create_command(specs[0])[1:])
    assert create_line.endswith(
        f"--label chat_id={chat_id} --label chat_seq=2 --label autocompact=off --label routine=morning-digest"
    )
    assert created == AgentStateItem(
        id=successor,
        name="Chat-1",
        state="RUNNING",
        labels={
            "user_created": "true",
            "display_name": "Chat 1",
            "account": _OPENAI_ACCOUNT.id,
            "project": "inbox",
            "chat_id": str(chat_id),
            "chat_seq": "2",
            "autocompact": "off",
            "routine": "morning-digest",
        },
        work_dir=str(tmp_path / "work"),
        harness=HarnessType.CODEX,
    )
    assert successor not in workspace.agents and workspace.stopped == [] and workspace.record() == before


def test_the_create_step_adopts_an_agent_already_under_the_successors_id_and_asks_nothing_of_mngr_or_the_account(
    tmp_path: Path,
) -> None:
    workspace, first, successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    _track_archived_retiring_and_running_successor(workspace, first, successor)
    checks: list[str] = []

    adopted = _replacement_steps(workspace, resolve_account=_no_account_to_resolve).create_successor(
        workspace.chat_id, _successor_from_a_recipe(successor), lambda: checks.append("checked")
    )

    assert adopted == workspace.get_agent_state(successor)
    assert workspace.argv_lines() == [] and checks == []


def test_the_create_step_creates_a_room_on_no_account(tmp_path: Path) -> None:
    workspace, _first, successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    specs: list[SuccessorCreateSpec] = []

    def build(spec: SuccessorCreateSpec) -> list[str]:
        specs.append(spec)
        return workspace.build_create_command(spec)

    room = SuccessorCreation(
        agent_id=successor,
        seq=2,
        chat_name="Chat-1",
        chat_title="Chat 1",
        harness=HarnessType.ROOM,
        account_id="",
        project_label="",
    )
    created = _replacement_steps(
        workspace, resolve_account=_no_account_to_resolve, build_create_command=build
    ).create_successor(workspace.chat_id, room, _nothing_to_check)

    (spec,) = specs
    assert (spec.account_id, spec.create_template, spec.harness) == ("", CreateTemplate.CHAT, HarnessType.ROOM)
    assert "account" not in created.labels and created.harness is HarnessType.ROOM
    assert [line.split(" ")[0] for line in workspace.argv_lines()] == ["create"]


def test_the_create_step_raises_a_gone_account_before_any_create_and_writes_nothing(tmp_path: Path) -> None:
    """A handoff answers a gone account with its failed phase. The step only raises, in the account store's words,
    and the record keeps the phase it had."""
    workspace, _first, successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    before = workspace.record()

    with pytest.raises(SuccessorAccountError, match="^no such account: acct-openai$"):
        _replacement_steps(workspace, resolve_account=_no_account_to_resolve).create_successor(
            workspace.chat_id, _successor_from_a_recipe(successor), _nothing_to_check
        )

    assert workspace.argv_lines() == [] and workspace.record() == before


def test_the_create_step_raises_a_failed_create_with_mngrs_last_words_and_writes_nothing(tmp_path: Path) -> None:
    workspace, _first, successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    (workspace.fail_dir / "fail-create").write_text("")
    before = workspace.record()

    with pytest.raises(SuccessorCreateError) as raised:
        _replacement_steps(workspace).create_successor(
            workspace.chat_id, _successor_from_a_recipe(successor), _nothing_to_check
        )

    assert str(raised.value) == "mngr create exited with code 3\nNo provider account is signed in"
    assert [line.split(" ")[0] for line in workspace.argv_lines()] == ["create"]
    assert workspace.record() == before and successor not in workspace.agents


def test_the_create_step_destroys_a_half_made_agent_that_holds_the_id_and_creates_once_more(tmp_path: Path) -> None:
    workspace, _first, successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    (workspace.fail_dir / "dup-once").write_text("")

    created = _replacement_steps(workspace).create_successor(
        workspace.chat_id, _successor_from_a_recipe(successor), _nothing_to_check
    )

    assert created.id == successor
    create_line, destroy_line, second_create_line = workspace.argv_lines()
    assert destroy_line == f"destroy {successor} --force"
    assert create_line == second_create_line and create_line.startswith(f"create Chat-1 --id {successor} ")


def test_the_create_step_lets_its_caller_call_the_create_off_once_the_account_has_resolved(tmp_path: Path) -> None:
    """The caller's check runs after the account is known to be there and before mngr is asked for anything, and
    what it raises reaches the caller as it is: where a handoff refuses to create a successor it has no prompt
    for."""
    workspace, _first, successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    order: list[str] = []

    def resolve(account_id: str) -> Account:
        order.append("account resolved")
        return _OPENAI_ACCOUNT

    def refuse() -> None:
        order.append("create called off")
        raise HandoffStepError("nothing to tell the successor")

    with pytest.raises(HandoffStepError, match="nothing to tell the successor"):
        _replacement_steps(workspace, resolve_account=resolve).create_successor(
            workspace.chat_id, _successor_from_a_recipe(successor), refuse
        )

    assert order == ["account resolved", "create called off"]
    assert workspace.argv_lines() == []


def test_the_close_step_records_when_the_retiring_agent_ended_its_archival_name_and_its_segments_length(
    tmp_path: Path,
) -> None:
    """Run by itself: the entry gets its end, the archival name the archive step gives the agent, and the count
    read off the agent's transcript, and comes back closed. Nothing else on the record changes, and an entry that
    is closed already is neither measured nor written a second time."""
    workspace, first, _successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    before = workspace.record()
    chat_id = workspace.chat_id

    closed = _replacement_steps(workspace).close_retiring_entry(chat_id, "h-1", before.agents[0], "Chat-1")

    assert closed == _closed_first_entry(first, _NOW)
    after = workspace.record()
    assert after == before.model_copy_update(to_update(before.field_ref().agents, (closed,)))
    assert workspace.argv_lines() == [] and workspace.stopped == []

    measured: list[str] = []

    def measure(agent_info: AgentInfo) -> _EventsReader:
        measured.append(agent_info.id)
        return workspace.ensure_watcher(agent_info)

    later = _replacement_steps(workspace, ensure_watcher=measure, now=lambda: _NOW + timedelta(hours=1))
    assert later.close_retiring_entry(chat_id, "h-1", closed, "Chat-1") == closed
    assert measured == [] and workspace.record() == after


def test_the_close_step_counts_no_events_for_an_agent_mngr_no_longer_lists(tmp_path: Path) -> None:
    workspace, first, _successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    retiring = workspace.record().agents[0]
    del workspace.agents[first]

    closed = _replacement_steps(workspace).close_retiring_entry(workspace.chat_id, "h-1", retiring, "Chat-1")

    assert (closed.final_event_count, closed.ended_at) == (0, _NOW)
    assert workspace.record().agents == (closed,)


def test_the_close_step_raises_what_the_record_raises_for_a_switch_it_no_longer_carries(tmp_path: Path) -> None:
    """The record's writer is the caller's, bound to raise the caller's own cancelled error; the step lets it
    through and has written nothing."""
    workspace, _first, _successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    before = workspace.record()

    with pytest.raises(HandoffCancelledError):
        _replacement_steps(workspace).close_retiring_entry(
            workspace.chat_id, "a-switch-called-off", before.agents[0], "Chat-1"
        )

    assert workspace.record() == before


def _created_successor_state(successor: str) -> AgentStateItem:
    """The state the create step hands back for a successor, for a step that takes it from there."""
    return AgentStateItem(
        id=successor,
        name="Chat-1",
        state="RUNNING",
        labels={"display_name": "Chat 1", "chat_seq": "2"},
        work_dir=None,
        harness=HarnessType.CODEX,
    )


def test_the_model_step_tracks_the_successor_and_puts_it_on_the_model_picked_for_it(tmp_path: Path) -> None:
    """Run by itself: the successor joins the tracked agents and takes the pick, which says its own fast mode, so
    the chat's launch fast mode is not applied on top. The record does not list the successor yet: adopting it is
    another step."""
    workspace, _first, successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    before = workspace.record()
    state = _created_successor_state(successor)

    _replacement_steps(workspace).track_successor_and_apply_model(workspace.chat_id, state, _PICK)

    assert workspace.agents[successor] == state
    assert workspace.applied == [(successor, _PICK)] and workspace.launch_fast_applied == []
    assert workspace.record() == before


def test_the_model_step_applies_the_chats_launch_fast_mode_to_a_successor_with_no_pick(tmp_path: Path) -> None:
    workspace, _first, successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)

    _replacement_steps(workspace).track_successor_and_apply_model(
        workspace.chat_id, _created_successor_state(successor), None
    )

    assert successor in workspace.agents
    assert workspace.applied == [] and workspace.launch_fast_applied == [(workspace.chat_id, successor)]


def test_the_model_step_raises_a_refused_pick_with_the_successor_tracked_and_the_record_as_it_was(
    tmp_path: Path,
) -> None:
    """A handoff answers a refused pick with its failed phase at the model step. The step only raises the reason
    the harness gave: the successor stays tracked, for whoever ran the step to adopt later or destroy."""
    workspace, _first, successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    workspace.is_model_apply_refused = True
    before = workspace.record()

    with pytest.raises(SuccessorModelError, match="^Unknown model 'gpt-6-astra'$"):
        _replacement_steps(workspace).track_successor_and_apply_model(
            workspace.chat_id, _created_successor_state(successor), _PICK
        )

    assert successor in workspace.agents and workspace.record() == before


def test_the_model_step_raises_for_a_successor_the_tracked_list_does_not_hold(tmp_path: Path) -> None:
    """A model is applied to a tracked agent. The error is one of the steps' own, so a caller that answers every
    step's failure the same way catches it with the rest, and one that can wait tells it apart."""
    workspace, _first, successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)

    with pytest.raises(ReplacementStepError, match=f"agent {successor} of chat .* is untracked") as raised:
        _replacement_steps(workspace, get_agent_info=lambda agent_id: None).track_successor_and_apply_model(
            workspace.chat_id, _created_successor_state(successor), _PICK
        )

    assert type(raised.value) is SuccessorUntrackedError
    assert workspace.applied == [] and workspace.launch_fast_applied == []


def _close_the_first_entry(workspace: _FakeWorkspace, first: str) -> ChatAgentEntry:
    """Write the workspace's record as the close step leaves it, and return the closed entry."""
    record = workspace.record()
    closed = _closed_first_entry(first, _NOW)
    workspace.store.write(record.model_copy_update(to_update(record.field_ref().agents, (closed,))))
    return closed


def _successor_entry_starting(successor: str, **fields: Any) -> ChatAgentEntry:
    return ChatAgentEntry(
        seq=2,
        agent_id=successor,
        lane="openai",
        account_id=_OPENAI_ACCOUNT.id,
        harness=HarnessType.CODEX,
        started_at=_NOW + timedelta(minutes=5),
        **fields,
    )


def test_the_adopt_step_appends_the_entry_its_caller_built_and_broadcasts_the_boundary_between_the_segments(
    tmp_path: Path,
) -> None:
    """Run by itself with the entry of an agent that started fresh, as a recurrence's commit runs it: the record
    gains the entry exactly as given, the switch it carries is untouched, and the chat's stream gets the event
    that ends one segment and opens the next."""
    workspace, first, successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    closed = _close_the_first_entry(workspace, first)
    before = workspace.record()
    chat_id = workspace.chat_id
    entry = _successor_entry_starting(successor, is_fresh_start=True)

    _replacement_steps(workspace).adopt_successor(chat_id, "h-1", closed, entry)

    assert workspace.record() == before.model_copy_update(to_update(before.field_ref().agents, (closed, entry)))
    assert workspace.broadcasts == [
        (
            str(chat_id),
            [
                {
                    "type": AGENT_SWITCH_EVENT_TYPE,
                    "event_id": f"{chat_id}:switch:1",
                    "timestamp": _NOW.isoformat(),
                    "source": "chat",
                    "agent_id": successor,
                    "from_agent_id": first,
                    "to_agent_id": successor,
                    "from_harness": "claude",
                    "to_harness": "codex",
                    "seq": 1,
                    "message_id": None,
                    "message": None,
                    "is_fresh_start": True,
                }
            ],
        )
    ]
    assert workspace.argv_lines() == [] and workspace.delivered == []


def test_the_adopt_step_broadcasts_the_opening_message_an_entry_carries(tmp_path: Path) -> None:
    """Whether a message was folded into the successor's first prompt is the caller's to know: it says so on the
    entry it hands over, and the event repeats it."""
    workspace, first, successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    closed = _close_the_first_entry(workspace, first)
    entry = _successor_entry_starting(successor, opening_message_id="m-trigger", opening_message="Now do it in Codex")

    _replacement_steps(workspace).adopt_successor(workspace.chat_id, "h-1", closed, entry)

    ((_chat, (switch,)),) = workspace.broadcasts
    assert (switch["message_id"], switch["message"], switch["is_fresh_start"]) == (
        "m-trigger",
        "Now do it in Codex",
        False,
    )
    assert workspace.record().agents[-1] == entry


def test_the_adopt_step_broadcasts_nothing_for_a_switch_the_record_no_longer_carries(tmp_path: Path) -> None:
    workspace, first, successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    closed = _close_the_first_entry(workspace, first)
    before = workspace.record()

    with pytest.raises(HandoffCancelledError):
        _replacement_steps(workspace).adopt_successor(
            workspace.chat_id, "a-switch-called-off", closed, _successor_entry_starting(successor)
        )

    assert workspace.broadcasts == [] and workspace.record() == before


def test_the_delivery_step_hands_the_successor_the_held_sends_in_order_and_then_clears_the_switch(
    tmp_path: Path,
) -> None:
    """Run by itself once the successor is the record's last entry: each held send is taken and delivered in
    turn, one the agent does not take is reported and leaves the delivered list, and the record lets go of the
    switch only when none is left."""
    workspace, first, successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    _track_archived_retiring_and_running_successor(workspace, first, successor)
    mid_delivery = _write_record_mid_delivery(workspace, successor)
    last_send = HeldSend(message_id="m-3", text="and that", origin=HeldSendOrigin.CLIENT, received_at=_NOW)
    _change_handoff(
        workspace,
        lambda handoff: handoff.model_copy_update(
            to_update(handoff.field_ref().held_sends, (*handoff.held_sends, last_send))
        ),
    )
    chat_id = workspace.chat_id
    tries: list[tuple[str, str, str, list[str]]] = []
    watched: list[str] = []

    def deliver(agent_info: AgentInfo, text: str, message_id: str) -> SendOutcome:
        handoff = workspace.record().handoff
        assert handoff is not None
        tries.append((agent_info.id, text, message_id, [held.message_id for held in handoff.delivered_sends]))
        return SendOutcome.FAILED if message_id == "m-late" else SendOutcome.OK

    def watch(agent_info: AgentInfo) -> _EventsReader:
        watched.append(agent_info.id)
        return workspace.ensure_watcher(agent_info)

    _replacement_steps(workspace, deliver=deliver, ensure_watcher=watch).deliver_held_sends(chat_id, "h-1", successor)

    # Each send is on the delivered list while it is tried, so the page shows it until its turn appears.
    assert tries == [
        (successor, "one more", "m-late", ["m-late"]),
        (successor, "and that", "m-3", ["m-3"]),
    ]
    assert workspace.undelivered == [(str(chat_id), "m-late", UNDELIVERED_HELD_SEND_DETAIL, "failed")]
    assert watched == [successor]
    assert workspace.record() == mid_delivery.model_copy_update(to_update(mid_delivery.field_ref().handoff, None))
    assert workspace.argv_lines() == [] and workspace.broadcasts == []


def test_the_delivery_step_takes_no_held_send_while_the_successor_is_untracked(tmp_path: Path) -> None:
    workspace, first, successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    _track_archived_retiring_and_running_successor(workspace, first, successor)
    del workspace.agents[successor]
    mid_delivery = _write_record_mid_delivery(workspace, successor)

    with pytest.raises(SuccessorUntrackedError, match="its held sends stay on the record"):
        _replacement_steps(workspace).deliver_held_sends(workspace.chat_id, "h-1", successor)

    assert workspace.record() == mid_delivery and workspace.delivered == []


def test_the_steps_serve_the_order_a_recurrence_runs_them_in(tmp_path: Path) -> None:
    """A handoff archives first and stops beside the create. The other order stops, creates and sets the model
    before anything is archived, then archives, closes and adopts together, and delivers what was held last. The
    same steps run it; setting the previous agent aside under another name, which frees the chat's name for the
    create, is that caller's own work and is only stood in for here."""
    workspace, first, successor = _workspace(tmp_path, phase=HandoffPhase.SWITCHING)
    _as_fresh_start(workspace)
    journal = _SwitchJournal(workspace=workspace, first=first, successor=successor)
    steps = _replacement_steps(workspace, **journal.deps())
    chat_id = workspace.chat_id
    retiring = workspace.record().agents[0]

    steps.stop_retiring_agent(chat_id, first)
    _rename_the_first_agent(workspace, first, "Chat-1-set-aside")
    created = steps.create_successor(chat_id, _successor_from_a_recipe(successor), _nothing_to_check)
    steps.track_successor_and_apply_model(chat_id, created, _PICK)
    steps.archive_retiring_agent(chat_id, retiring, "Chat-1", "Chat 1")
    closed = steps.close_retiring_entry(chat_id, "h-1", retiring, "Chat-1")
    entry = ChatAgentEntry(
        seq=2,
        agent_id=successor,
        lane="openai",
        account_id=_OPENAI_ACCOUNT.id,
        harness=HarnessType.CODEX,
        started_at=journal.now(),
        is_fresh_start=True,
    )
    steps.adopt_successor(chat_id, "h-1", closed, entry)
    steps.deliver_held_sends(chat_id, "h-1", successor)

    adopted = f"{_first_closed_at(1)}, 2:successor active since T+2"
    assert journal.read() == [
        "stopped first, named Chat-1",
        "resolved account acct-openai",
        "built the create of {'name': 'Chat 1', 'chat_id': 'first', 'agent_id': 'successor', 'harness': 'codex', "
        "'project_id': 'inbox', 'account_id': 'acct-openai', 'extra_labels': ['chat_id=first', 'chat_seq=2', "
        "'autocompact=off', 'routine=morning-digest'], 'create_template': 'automation'}",
        "mngr create, as built",
        "tracked successor as Chat-1, RUNNING on codex in <tmp>/work, with labels {'user_created': 'true', "
        "'display_name': 'Chat 1', 'account': 'acct-openai', 'project': 'inbox', 'chat_id': 'first', "
        "'chat_seq': '2', 'autocompact': 'off', 'routine': 'morning-digest'}",
        "asked successor for model gpt-6-astra, effort high, fast False",
        _ARCHIVE_COMMAND,
        _ARCHIVE_NOTED,
        "opened the transcript of first",
        f"record [{_first_closed_at(1)}] phase=switching held=['m-trigger'] delivered=[] prompted=False",
        f"record [{adopted}] phase=switching held=['m-trigger'] delivered=[] prompted=False",
        "broadcast to chat first: ['agent_switch']",
        "opened the transcript of successor",
        f"took m-trigger; record [{adopted}] phase=switching held=[] delivered=['m-trigger'] prompted=False",
        "delivered m-trigger to successor: 'Now do it in Codex'",
        f"took nothing; record [{adopted}] no handoff",
    ]
    assert workspace.record().agents == (_closed_first_entry(first, _NOW + timedelta(seconds=1)), entry)
    assert workspace.agents[first].name == archived_agent_name(1, "Chat-1", first)
