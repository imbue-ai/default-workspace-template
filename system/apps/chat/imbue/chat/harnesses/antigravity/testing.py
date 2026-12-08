"""Test utilities for the antigravity harness: a tiny protobuf encoder for building
``steps`` payload fixtures, and a synthetic conversation-``.db`` builder. Used by the
decoder, parser, and watcher tests so no live agy ``.db`` is needed.

The field numbers mirror ``agy_transcript``'s recovered map; if that map changes, these
builders change with it.
"""

from __future__ import annotations

import base64
import json
import sqlite3
import threading
from datetime import datetime
from datetime import timezone
from pathlib import Path

from imbue.chat.agent_discovery import AgentInfo
from imbue.chat.harnesses.antigravity.account_binding import get_agent_agy_home
from imbue.chat.harnesses.antigravity.model_list import AGY_MODEL_LIST_FILENAME
from imbue.chat.harnesses.antigravity.model_list import AgyModelListError
from imbue.chat.harnesses.antigravity.model_list import AgyModelListSnapshot

_CAPTURE_TIME = datetime(2026, 12, 8, tzinfo=timezone.utc)


def encode_varint(value: int) -> bytes:
    out = bytearray()
    remaining = value
    has_more = True
    while has_more:
        byte = remaining & 0x7F
        remaining >>= 7
        has_more = remaining != 0
        out.append(byte | (0x80 if has_more else 0))
    return bytes(out)


def _tag(field: int, wire: int) -> bytes:
    return encode_varint((field << 3) | wire)


def uint_field(field: int, value: int) -> bytes:
    return _tag(field, 0) + encode_varint(value)


def len_field(field: int, value: bytes) -> bytes:
    return _tag(field, 2) + encode_varint(len(value)) + value


def str_field(field: int, text: str) -> bytes:
    return len_field(field, text.encode("utf-8"))


def build_metadata(seconds: int = 1_700_000_000, *, source: int = 4, extra: bytes = b"") -> bytes:
    """A CortexStepMetadata: created_at (f1 = Timestamp{f1 seconds}), source (f3), + extra."""
    created_at = uint_field(1, seconds)
    return len_field(1, created_at) + uint_field(3, source) + extra


def build_tool_metadata(name: str, args: str, *, call_id: str = "abc123") -> bytes:
    """Metadata carrying a ChatToolCall (f4).

    agy declares caption fields at f30/f31 but never populates them (0 of 41 rows on two live
    stores); the captions live in the step BODY. Use ``build_tool_body`` for those.
    """
    call = str_field(1, call_id) + str_field(2, name) + str_field(3, args)
    return build_metadata(source=2, extra=len_field(4, call))


def build_tool_body(
    *, result: str = "", tool_summary: str = "", tool_action: str = "", args: dict[str, str] | None = None
) -> bytes:
    """A tool step's BODY (f140), in agy's real shape.

    Repeated ``{key, value}`` argument pairs on f1 -- which is where the tool's own arguments
    AND agy's ``toolSummary``/``toolAction`` captions live -- plus a result container on f2
    whose f1 is the command's output. Mirrors what the live stores contain; see
    ``docs/design/antigravity-transcript-schema.md``.
    """
    pairs = dict(args or {})
    if tool_summary:
        pairs["toolSummary"] = tool_summary
    if tool_action:
        pairs["toolAction"] = tool_action
    body = b"".join(len_field(1, str_field(1, k) + str_field(2, v)) for k, v in pairs.items())
    if result:
        body += len_field(2, str_field(1, result))
    return len_field(140, body)


def build_step_payload(metadata: bytes, body: bytes = b"") -> bytes:
    """A Step payload: metadata (f5) + a body field. step_type/status come from columns, so
    they are not encoded here."""
    return len_field(5, metadata) + body


def build_steps_db(path: Path, rows: list[tuple[int, int, int, bytes]]) -> None:
    """Create a minimal agy-shaped conversation ``.db`` at ``path`` with the given
    ``(idx, step_type, status, step_payload)`` rows."""
    connection = sqlite3.connect(path)
    try:
        connection.execute(
            "CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, status INTEGER, step_payload BLOB)"
        )
        connection.executemany("INSERT INTO steps (idx, step_type, status, step_payload) VALUES (?, ?, ?, ?)", rows)
        connection.commit()
    finally:
        connection.close()


def append_step(path: Path, row: tuple[int, int, int, bytes]) -> None:
    """Append one row to an existing steps ``.db`` (simulating agy writing a new step)."""
    connection = sqlite3.connect(path)
    try:
        connection.execute("INSERT INTO steps (idx, step_type, status, step_payload) VALUES (?, ?, ?, ?)", row)
        connection.commit()
    finally:
        connection.close()


def set_step_status(path: Path, idx: int, status: int, step_payload: bytes) -> None:
    """Update a row's status + payload in place (simulating a RUNNING step settling)."""
    connection = sqlite3.connect(path)
    try:
        connection.execute("UPDATE steps SET status = ?, step_payload = ? WHERE idx = ?", (status, step_payload, idx))
        connection.commit()
    finally:
        connection.close()


def load_captured_step(name: str) -> tuple[int, int, bytes]:
    """A REAL agy step row captured from a live conversation store.

    Returns ``(step_type, status, payload)``. See ``fixtures/README.md`` -- synthetic payloads
    built by the helpers above cannot reproduce the shapes that broke the decoder, so anything
    asserting on decoding behaviour should use one of these instead.
    """
    captured = json.loads((Path(__file__).parent / "fixtures" / "agy_steps.json").read_text())
    row = captured[name]
    return row["step_type"], row["status"], base64.b64decode(row["payload_b64"])


def build_agent_info(state_dir: Path) -> AgentInfo:
    """An agy agent whose state dir is ``state_dir``.

    The id is unique per test directory: the tracker and turn-state registries are keyed by agent
    id and live for the agent's life, so a shared id leaks one test's queue into the next.
    """
    return AgentInfo(
        id=f"agent-{state_dir.name}",
        name="agy-test",
        state="RUNNING",
        agent_state_dir=state_dir,
        claude_config_dir=state_dir,
    )


def refuse_to_type(text: str) -> bool:
    """A send callback for a model switch, which must leave the typing to the flush worker."""
    raise AssertionError(f"the switch typed {text!r} itself instead of leaving it to the worker")


def load_captured_model_list(name: str) -> AgyModelListSnapshot:
    """REAL ``agy models`` and ``/effort`` output, captured from the account named by ``name``.

    See ``fixtures/README.md``: the model set in it is one plan's on one day, so assert on how
    the output is read, not on which models it names.
    """
    captured = json.loads((Path(__file__).parent / "fixtures" / "agy_model_lists.json").read_text())[name]
    return AgyModelListSnapshot(
        models_output=captured["models_output"],
        effort_output_by_slug=captured["effort_output_by_slug"],
        fetched_at=_CAPTURE_TIME,
    )


def write_agy_model_list(home_dir: Path, snapshot: AgyModelListSnapshot) -> None:
    """Leave ``snapshot`` as the last fetch kept for ``home_dir``, as a finished fetch would."""
    home_dir.mkdir(parents=True, exist_ok=True)
    (home_dir / AGY_MODEL_LIST_FILENAME).write_text(snapshot.model_dump_json())


def write_agent_model_list(agent_info: AgentInfo, snapshot: AgyModelListSnapshot) -> None:
    """Leave ``snapshot`` as the last fetch kept for the agent's agy home."""
    write_agy_model_list(get_agent_agy_home(agent_info.agent_state_dir), snapshot)


class ScriptedAgyFetch:
    """A fetch for ``AgyModelList.build`` that answers ``answers`` in turn, repeating the last one.

    An answer that is an ``AgyModelListError`` is raised. ``homes`` records each home asked for and
    ``called`` is set on each call. Built ``is_held``, each call waits for ``release`` before it
    answers, so a test can act while a fetch is running.
    """

    def __init__(self, *answers: AgyModelListSnapshot | AgyModelListError, is_held: bool = False) -> None:
        self.homes: list[Path] = []
        self.called = threading.Event()
        self.release = threading.Event()
        if not is_held:
            self.release.set()
        self._answers = list(answers)

    def __call__(self, home_dir: Path) -> AgyModelListSnapshot:
        self.homes.append(home_dir)
        self.called.set()
        assert self.release.wait(timeout=10)
        answer = self._answers.pop(0) if len(self._answers) > 1 else self._answers[0]
        if isinstance(answer, AgyModelListError):
            raise answer
        return answer
