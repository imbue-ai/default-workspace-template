"""End-to-end conformance: the claude statusline writer plus the shared reader.

This is the one test that exercises the real ``system/scripts/claude_status_line.sh`` --
the writer that lives in the dwt tree (there is no test project for ``system/scripts/``) --
against a REAL captured 2.1.207 statusline payload. It runs the script via subprocess with
the payload on stdin, then feeds the file it produced through the shared reader and matcher,
proving the writer's output and the reader agree on the uniform ``model_state.json``
contract. The fixture beside this file is a byte copy of
``docs/system/blueprint/live-model-state/statusline-payload-v2.1.207.json``.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from imbue.chat.harnesses.claude.model import CLAUDE_CATALOG
from imbue.chat.harnesses.model import ModelIdentity
from imbue.chat.harnesses.model import match_option
from imbue.chat.harnesses.model import read_model_identity

_PAYLOAD_FIXTURE = Path(__file__).parent / "statusline_payload_v2_1_207.json"


def _find_statusline_script() -> Path:
    """The repo's ``system/scripts/claude_status_line.sh``, found by walking up from here."""
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "system" / "scripts" / "claude_status_line.sh"
        if candidate.is_file():
            return candidate
    raise AssertionError("could not locate system/scripts/claude_status_line.sh from the test file")


def _run_statusline(
    state_dir: Path, payload: str, path: str, main_session_id: str | None = None
) -> subprocess.CompletedProcess[str]:
    """Run the script as Claude Code does, with ``payload`` on stdin and only ``path`` on PATH.

    ``main_session_id`` is the ``MAIN_CLAUDE_SESSION_ID`` mngr's launch command exports to claude.
    """
    bash_path = shutil.which("bash")
    assert bash_path is not None
    env = {"PATH": path, "MNGR_AGENT_STATE_DIR": str(state_dir)}
    if main_session_id is not None:
        env["MAIN_CLAUDE_SESSION_ID"] = main_session_id
    return subprocess.run(
        [bash_path, str(_find_statusline_script())],
        input=payload,
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )


def test_statusline_writes_state_the_shared_reader_matches(tmp_path: Path) -> None:
    if shutil.which("jq") is None:
        pytest.skip("jq is required by the statusline script")
    payload = _PAYLOAD_FIXTURE.read_text()
    session_id = json.loads(payload)["session_id"]

    # The script writes only for the agent's MAIN session: its recorded session id must match
    # the payload's, so seed claude_session_id (mngr's SessionStart hook writes it live).
    state_dir = tmp_path
    (state_dir / "claude_session_id").write_text(session_id)

    result = _run_statusline(state_dir, payload, "/usr/bin:/bin")
    # The status line row is deliberately blank.
    assert result.stdout == ""

    written = state_dir / "model_state.json"
    assert written.is_file(), "the statusline script did not write the model-state file"

    identity = read_model_identity(written)
    assert identity is not None
    # The captured payload: model claude-fable-5, effort high, fast off.
    assert identity == ModelIdentity(model_id="claude-fable-5", effort="high", fast=False)

    # The conformance this test proves is that the writer and reader agree on the file.
    # It also lands on a real catalog option: the capture predates the Fable 5.1 pin, so
    # its Fable 5 now resolves to the hidden option kept for chats created on the older
    # pin, and this captured payload is the evidence the statusline reports the
    # SUFFIX-FREE id (claude-fable-5, not claude-fable-5[1m]) even though the entry
    # switches with fable[1m] -- which is exactly why harness_reported_model_id is the
    # suffix-free key.
    matched = match_option(identity, CLAUDE_CATALOG.options)
    assert matched is not None
    assert matched.label == "Fable 5"


def _bin_dir_holding_only_jq_and_mv(bin_dir: Path) -> str:
    """A PATH holding nothing but jq and mv, so any other command the script spawns fails the run."""
    bin_dir.mkdir()
    for tool in ("jq", "mv"):
        tool_path = shutil.which(tool)
        assert tool_path is not None
        (bin_dir / tool).symlink_to(tool_path)
    return str(bin_dir)


def test_statusline_spawns_nothing_but_jq_and_rewrites_only_on_change(tmp_path: Path) -> None:
    # Every claude session re-runs the script after each assistant message, so it must not
    # spawn anything beyond the one jq (and the mv of a changed state), and must leave an
    # unchanged state file alone: the chat app reacts to every rewrite of it.
    if shutil.which("jq") is None:
        pytest.skip("jq is required by the statusline script")
    payload = json.loads(_PAYLOAD_FIXTURE.read_text())
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    (state_dir / "claude_session_id").write_text(payload["session_id"] + "\n")
    path = _bin_dir_holding_only_jq_and_mv(tmp_path / "bin")
    written = state_dir / "model_state.json"

    _run_statusline(state_dir, json.dumps(payload), path)
    assert read_model_identity(written) == ModelIdentity(model_id="claude-fable-5", effort="high", fast=False)
    first_stamp = (written.stat().st_ino, written.stat().st_mtime_ns)

    _run_statusline(state_dir, json.dumps(payload), path)
    assert (written.stat().st_ino, written.stat().st_mtime_ns) == first_stamp

    switched = {**payload, "effort": {**payload["effort"], "level": "low"}}
    _run_statusline(state_dir, json.dumps(switched), path)
    assert read_model_identity(written) == ModelIdentity(model_id="claude-fable-5", effort="low", fast=False)


def test_statusline_skips_a_nested_session(tmp_path: Path) -> None:
    # A payload whose session id does NOT match the agent's recorded main-session id (a nested
    # interactive claude in the same pane) must not write the file -- it would oscillate it.
    if shutil.which("jq") is None:
        pytest.skip("jq is required by the statusline script")
    payload = _PAYLOAD_FIXTURE.read_text()
    state_dir = tmp_path
    (state_dir / "claude_session_id").write_text("some-other-session-id")

    _run_statusline(state_dir, payload, "/usr/bin:/bin")
    assert not (state_dir / "model_state.json").exists()


def test_statusline_writes_before_the_session_id_is_recorded(tmp_path: Path) -> None:
    # Claude Code's session-start run can come before mngr's SessionStart hook has written
    # claude_session_id, and nothing re-runs the script until the first turn. The script
    # then matches the session id mngr launched claude with, so a new chat's bar is filled.
    if shutil.which("jq") is None:
        pytest.skip("jq is required by the statusline script")
    payload = _PAYLOAD_FIXTURE.read_text()
    session_id = json.loads(payload)["session_id"]

    _run_statusline(tmp_path, payload, "/usr/bin:/bin", main_session_id=session_id)
    assert read_model_identity(tmp_path / "model_state.json") == ModelIdentity(
        model_id="claude-fable-5", effort="high", fast=False
    )


def test_statusline_skips_a_nested_session_before_the_session_id_is_recorded(tmp_path: Path) -> None:
    if shutil.which("jq") is None:
        pytest.skip("jq is required by the statusline script")
    payload = _PAYLOAD_FIXTURE.read_text()

    _run_statusline(tmp_path, payload, "/usr/bin:/bin", main_session_id="some-other-session-id")
    assert not (tmp_path / "model_state.json").exists()


def test_statusline_prefers_the_recorded_session_id(tmp_path: Path) -> None:
    # After /clear the main session has a new id: the SessionStart hook records it, while the
    # launch-time MAIN_CLAUDE_SESSION_ID still names the old one. The recorded id wins.
    if shutil.which("jq") is None:
        pytest.skip("jq is required by the statusline script")
    payload = _PAYLOAD_FIXTURE.read_text()
    session_id = json.loads(payload)["session_id"]
    (tmp_path / "claude_session_id").write_text("cleared-session-id\n")

    _run_statusline(tmp_path, payload, "/usr/bin:/bin", main_session_id=session_id)
    assert not (tmp_path / "model_state.json").exists()
