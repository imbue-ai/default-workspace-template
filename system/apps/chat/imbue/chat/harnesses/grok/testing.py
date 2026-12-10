"""Test helpers for the grok harness: its recorded transcripts and model list, records built in the shape mngr writes,
the model bar's commands, and a scripted agent for its session to send to."""

import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any
from typing import Final
from typing import NoReturn

from imbue.chat.activity_state import ACTIVE_MARKER_FILENAME
from imbue.chat.agent_discovery import AgentInfo
from imbue.chat.agent_discovery import SendFailedError
from imbue.chat.agent_discovery import SendFailure
from imbue.chat.harnesses.grok.account_models import MODELS_CACHE_RELATIVE_PATH
from imbue.chat.harnesses.grok.activity import GrokActivityTracker
from imbue.chat.harnesses.grok.model import GROK_CATALOG
from imbue.chat.harnesses.grok.outbox import GrokControlCommand
from imbue.chat.harnesses.grok.outbox import GrokControlCommandKind
from imbue.chat.harnesses.grok.outbox import GrokOutbox
from imbue.chat.harnesses.grok.outbox import drop_outbox
from imbue.chat.harnesses.grok.outbox import get_outbox
from imbue.chat.harnesses.grok.session import GrokHarnessSession
from imbue.chat.harnesses.grok.transcript import GrokTranscriptParser
from imbue.chat.harnesses.grok.transcript import guard_refusals_path
from imbue.chat.harnesses.grok.transcript import parse_guard_refusals
from imbue.chat.harnesses.grok.transcript import transcript_path
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.session import SendOutcome
from imbue.chat.harnesses.session import SessionDeps
from imbue.mngr_grok.resources.grok_statusline import MODEL_STATE_FILENAME
from imbue.mngr_grok.resources.grok_statusline import build_model_state
from imbue.mngr_grok.resources.grok_statusline import write_model_state

_FIXTURES_DIR: Final[Path] = Path(__file__).parent / "fixtures"
SESSION_ID: Final[str] = "11111111-1111-4111-8111-111111111111"
_EVENT_ID_PREFIX: Final[str] = f"grok-agent-test-{SESSION_ID}"


def read_fixture_lines(name: str) -> list[str]:
    """The lines of a transcript recorded from grok on mngr's stub model (see ``fixtures/README.md``)."""
    return (_FIXTURES_DIR / f"{name}.jsonl").read_text().splitlines()


def read_fixture_records(name: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in read_fixture_lines(name)]


def read_fixture_guard_refusals(name: str) -> dict[tuple[str, str], str]:
    """The refusals the workspace's guards recorded beside the transcript ``name``."""
    return parse_guard_refusals((_FIXTURES_DIR / f"{name}_refusals.jsonl").read_text())


def parse_records(
    records: list[dict[str, Any]], guard_refusal_reasons: dict[tuple[str, str], str] | None = None
) -> list[dict[str, Any]]:
    """Every event one parser makes of ``records``, in order."""
    parser = GrokTranscriptParser(guard_refusal_reasons=guard_refusal_reasons or {})
    return [event for record in records for event in parser.parse_record(record)]


def latest_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``events`` as the chat holds them: each id once, where it first came, as it last came."""
    latest_by_id: dict[str, dict[str, Any]] = {}
    for event in events:
        latest_by_id[event["event_id"]] = event
    return list(latest_by_id.values())


def build_agent_info(state_dir: Path) -> AgentInfo:
    return AgentInfo(
        id=f"agent-{state_dir.name}",
        name="grok-test",
        state="RUNNING",
        agent_state_dir=state_dir,
        claude_config_dir=state_dir / "unused",
        harness=HarnessType.GROK,
    )


def append_transcript_lines(agent_state_dir: Path, lines: list[str]) -> None:
    path = transcript_path(agent_state_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as transcript:
        transcript.write("".join(line + "\n" for line in lines))


def append_guard_refusal_lines(agent_state_dir: Path, lines: list[str]) -> None:
    agent_state_dir.mkdir(parents=True, exist_ok=True)
    with guard_refusals_path(agent_state_dir).open("a") as refusals:
        refusals.write("".join(line + "\n" for line in lines))


def step_record(
    name: str,
    source: str,
    message: str = "",
    *,
    tool_calls: list[dict[str, Any]] | None = None,
    extra: dict[str, Any] | None = None,
    timestamp: str = "2026-01-01T00:00:00.000000000Z",
) -> dict[str, Any]:
    """A step of the top-level session ``SESSION_ID``, as mngr's grok converter writes one."""
    record: dict[str, Any] = {
        "type": "step",
        "event_id": f"{_EVENT_ID_PREFIX}-{name}",
        "emitter": "grok/common_transcript",
        "timestamp": timestamp,
        "source": source,
        "message": message,
        "extra": {"session_id": SESSION_ID, **(extra or {})},
    }
    if tool_calls is not None:
        record["tool_calls"] = tool_calls
    return record


def tool_call(tool_call_id: str, function_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    return {"tool_call_id": tool_call_id, "function_name": function_name, "arguments": arguments}


def observation_record(
    name: str, tool_call_id: str, tool_name: str, content: str | None, *, extra: dict[str, Any] | None = None
) -> dict[str, Any]:
    """The result of a call of the top-level session ``SESSION_ID``, as mngr's grok converter writes one."""
    return {
        "type": "observation",
        "event_id": f"{_EVENT_ID_PREFIX}-{name}",
        "emitter": "grok/common_transcript",
        "timestamp": "2026-01-01T00:00:01.000000000Z",
        "results": [
            {
                "source_call_id": tool_call_id,
                "content": content,
                "extra": {"session_id": SESSION_ID, "tool_name": tool_name, "is_error": False, **(extra or {})},
            }
        ],
    }


def model_command(model_id: str) -> GrokControlCommand:
    """The model bar's `/model <model_id>`."""
    return GrokControlCommand(kind=GrokControlCommandKind.MODEL, value=model_id)


def effort_command(level: str) -> GrokControlCommand:
    """The model bar's `/effort <level>`."""
    return GrokControlCommand(kind=GrokControlCommandKind.EFFORT, value=level)


def record_model_state(state_dir: Path, model_id: str, effort: str | None) -> None:
    """Record grok's model and effort as mngr's status line does from grok's status-line payload."""
    payload: dict[str, Any] = {"model": {"id": model_id}, "effort": None if effort is None else {"level": effort}}
    model_state = build_model_state(payload)
    assert model_state is not None
    write_model_state(state_dir, model_state)


def read_models_cache_fixture() -> dict[str, Any]:
    """A model list grok cached for a Cursor sign-in, cut to a few models (see ``fixtures/README.md``)."""
    return json.loads((_FIXTURES_DIR / "models_cache.json").read_text())


def write_models_cache(grok_home: Path, models_cache: dict[str, Any]) -> None:
    """Leave ``models_cache`` in ``grok_home`` where grok caches its model list."""
    path = grok_home / MODELS_CACHE_RELATIVE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(models_cache))


def _unused(*args: object, **kwargs: object) -> NoReturn:
    raise AssertionError("unused")


class ScriptedGrokAgent:
    """A grok agent as its session reaches it: the state mngr reports, and what mngr was asked to type and press."""

    state_dir: Path
    lifecycle_state: str | None
    is_tracked: bool
    typed: list[str]
    pressed: list[str]
    # What the next typed messages fail with, in order; a message typed with none left is delivered.
    send_failures: list[SendFailedError]
    send_outcome: SendOutcome
    # What the next pressed keys fail with, in order; a key pressed with none left lands.
    press_failures: list[SendFailure]
    published: list[list[dict[str, Any]]]
    change_notices: list[None]
    # Run inside the send and the press, before either answers.
    on_typed: Callable[[str], object] | None
    on_pressed: Callable[[str], object] | None
    # Run once, as the next read of the state mngr reports begins.
    before_next_lifecycle_read: Callable[[], object] | None

    @classmethod
    def build(cls, state_dir: Path, lifecycle_state: str | None = "WAITING") -> "ScriptedGrokAgent":
        self = cls.__new__(cls)
        state_dir.mkdir(parents=True, exist_ok=True)
        (state_dir / GrokActivityTracker.marker_filename).touch()
        drop_outbox(state_dir)
        self.state_dir = state_dir
        self.lifecycle_state = lifecycle_state
        self.is_tracked = True
        self.typed = []
        self.pressed = []
        self.send_failures = []
        self.send_outcome = SendOutcome.OK
        self.press_failures = []
        self.published = []
        self.change_notices = []
        self.on_typed = None
        self.on_pressed = None
        self.before_next_lifecycle_read = None
        return self

    def start_turn(self) -> None:
        """A top-level turn starts, as mngr reports one: its ``active`` marker and RUNNING."""
        (self.state_dir / ACTIVE_MARKER_FILENAME).touch()
        self.lifecycle_state = "RUNNING"

    def end_turn(self, lifecycle_state: str = "WAITING") -> None:
        (self.state_dir / ACTIVE_MARKER_FILENAME).unlink(missing_ok=True)
        self.lifecycle_state = lifecycle_state

    def restart_process(self) -> None:
        """mngr starts grok again, which moves its process-start marker."""
        self.launch()
        self.end_turn()

    def launch(self) -> None:
        """grok's launch script runs: it removes the ``active`` marker a killed grok left and moves the process-start
        marker, without changing the state mngr reports."""
        (self.state_dir / ACTIVE_MARKER_FILENAME).unlink(missing_ok=True)
        marker = self.state_dir / GrokActivityTracker.marker_filename
        started = marker.stat()
        # Set explicitly: a touch within the same clock tick would leave the mtime as it was.
        os.utime(marker, ns=(started.st_atime_ns, started.st_mtime_ns + 1_000_000_000))

    def _read_lifecycle_state(self) -> str | None:
        before_read, self.before_next_lifecycle_read = self.before_next_lifecycle_read, None
        if before_read is not None:
            before_read()
        return self.lifecycle_state

    def _send(self, text: str, is_resent_when_unsure: bool) -> SendOutcome:
        self.typed.append(text)
        if self.on_typed is not None:
            self.on_typed(text)
        if self.send_failures:
            raise self.send_failures.pop(0)
        return self.send_outcome

    def _press(self, key: str) -> SendFailure | None:
        self.pressed.append(key)
        if self.on_pressed is not None:
            self.on_pressed(key)
        return self.press_failures.pop(0) if self.press_failures else None

    def deps(self) -> SessionDeps:
        return SessionDeps(
            harness=HarnessType.GROK,
            state_dir=self.state_dir,
            model_state_path=self.state_dir / MODEL_STATE_FILENAME,
            send_to_harness=self._send,
            notify_agents_changed=lambda: self.change_notices.append(None),
            is_harness_starting_up=lambda: False,
            is_tracked=lambda: self.is_tracked,
            on_queue_snapshot=self.published.append,
            on_user_turn=lambda event: None,
            recompute_activity=lambda: None,
            clear_queue_state=lambda: None,
            catalog_options=lambda: GROK_CATALOG.options,
            build_interrupter=_unused,
            build_shoulder_tap=lambda agent_info: None,
            read_lifecycle_state=self._read_lifecycle_state,
            press_key_reporting_failure=self._press,
        )

    def session(self) -> GrokHarnessSession:
        return GrokHarnessSession.build(self.deps())

    def outbox(self) -> GrokOutbox:
        """The agent's outbox, the instance its session and watcher share, bound to this agent as a session binds it."""
        outbox = get_outbox(self.state_dir)
        outbox.bind(
            deliver=self._send,
            read_lifecycle_state=self._read_lifecycle_state,
            is_tracked=lambda: self.is_tracked,
            publish=self.published.append,
            notify_changed=lambda: self.change_notices.append(None),
        )
        return outbox

    def queued(self) -> list[str]:
        """The held messages that wait for grok."""
        return [str(entry["content"]) for entry in self.outbox().queue.snapshot() if not entry["is_returned"]]

    def returned(self) -> list[str]:
        """The held messages returned for the composer: grok's process ended before it took them."""
        return [str(entry["content"]) for entry in self.outbox().queue.snapshot() if entry["is_returned"]]
