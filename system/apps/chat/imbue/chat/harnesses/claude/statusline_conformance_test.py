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
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from imbue.chat.harnesses.claude.model import CLAUDE_CATALOG
from imbue.chat.harnesses.model import ModelIdentity
from imbue.chat.harnesses.model import match_option
from imbue.chat.harnesses.model import read_model_identity
from imbue.chat.usage_state import read_usage_state

_PAYLOAD_FIXTURE = Path(__file__).parent / "statusline_payload_v2_1_207.json"
_PAYLOAD_SESSION_ID = json.loads(_PAYLOAD_FIXTURE.read_text())["session_id"]

pytestmark = pytest.mark.skipif(shutil.which("jq") is None, reason="jq is required by the statusline script")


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


def _usage_without_stamp(path: Path) -> dict[str, object]:
    """The usage file's figures, without its ``observed_at`` stamp (a wall-clock time)."""
    usage = json.loads(path.read_text())
    assert isinstance(usage.pop("observed_at"), int)
    return usage


def test_statusline_writes_state_the_shared_reader_matches(tmp_path: Path) -> None:
    payload = _PAYLOAD_FIXTURE.read_text()

    # The script writes only for the agent's MAIN session: its recorded session id must match
    # the payload's, so seed claude_session_id (mngr's SessionStart hook writes it live).
    state_dir = tmp_path
    (state_dir / "claude_session_id").write_text(_PAYLOAD_SESSION_ID)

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


def test_statusline_writes_before_the_session_id_is_recorded(tmp_path: Path) -> None:
    # Claude Code's session-start run can come before mngr's SessionStart hook has written
    # claude_session_id; the script then matches the session id mngr launched claude with.
    _run_statusline(tmp_path, _PAYLOAD_FIXTURE.read_text(), "/usr/bin:/bin", main_session_id=_PAYLOAD_SESSION_ID)
    assert read_model_identity(tmp_path / "model_state.json") == ModelIdentity(
        model_id="claude-fable-5", effort="high", fast=False
    )
    usage = read_usage_state(tmp_path / "usage_state.json")
    assert usage is not None and usage.context_used_pct == 17


@pytest.mark.parametrize(
    ("recorded_session_id", "main_session_id"),
    [
        # A nested interactive claude in the same pane: writing for it would oscillate the file.
        pytest.param("some-other-session-id", None, id="nested_session"),
        pytest.param(None, "some-other-session-id", id="nested_session_before_the_session_id_is_recorded"),
        # After /clear the main session has a new id: the SessionStart hook records it, while the
        # launch-time MAIN_CLAUDE_SESSION_ID still names the old one. The recorded id wins.
        pytest.param("cleared-session-id", _PAYLOAD_SESSION_ID, id="recorded_session_id_wins"),
    ],
)
def test_statusline_skips_a_payload_from_another_session(
    tmp_path: Path, recorded_session_id: str | None, main_session_id: str | None
) -> None:
    if recorded_session_id is not None:
        (tmp_path / "claude_session_id").write_text(recorded_session_id + "\n")

    _run_statusline(tmp_path, _PAYLOAD_FIXTURE.read_text(), "/usr/bin:/bin", main_session_id=main_session_id)
    assert not (tmp_path / "model_state.json").exists()
    assert not (tmp_path / "usage_state.json").exists()


def test_statusline_writes_usage_state_once_per_change(tmp_path: Path) -> None:
    # The same single jq also writes usage_state.json (context fill, session cost, plan
    # limits), again only when its content changed.
    payload = json.loads(_PAYLOAD_FIXTURE.read_text())
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    (state_dir / "claude_session_id").write_text(payload["session_id"])
    path = _bin_dir_holding_only_jq_and_mv(tmp_path / "bin")
    usage_file = state_dir / "usage_state.json"

    _run_statusline(state_dir, json.dumps(payload), path)
    assert _usage_without_stamp(usage_file) == {
        "context_used_pct": 17,
        "session_cost_usd": payload["cost"]["total_cost_usd"],
        "limits": [
            {
                "key": "five_hour",
                "used_pct": payload["rate_limits"]["five_hour"]["used_percentage"],
                "resets_at": 1786261200,
            },
            {"key": "seven_day", "used_pct": 62, "resets_at": 1786269600},
        ],
    }
    first_stamp = (usage_file.stat().st_ino, usage_file.stat().st_mtime_ns)

    _run_statusline(state_dir, json.dumps(payload), path)
    assert (usage_file.stat().st_ino, usage_file.stat().st_mtime_ns) == first_stamp
    assert not (state_dir / "usage_state.json.tmp").exists()

    # A payload without rate limits (an API-key sign-in) still records the rest, and an
    # unrelated usage change leaves model_state.json alone.
    model_file = state_dir / "model_state.json"
    model_stamp = (model_file.stat().st_ino, model_file.stat().st_mtime_ns)
    without_limits = {key: value for key, value in payload.items() if key != "rate_limits"}
    _run_statusline(state_dir, json.dumps(without_limits), path)
    assert _usage_without_stamp(usage_file) == {
        "context_used_pct": 17,
        "session_cost_usd": payload["cost"]["total_cost_usd"],
        "limits": [],
    }
    assert (model_file.stat().st_ino, model_file.stat().st_mtime_ns) == model_stamp


def test_statusline_omits_a_limit_without_data(tmp_path: Path) -> None:
    payload = json.loads(_PAYLOAD_FIXTURE.read_text())
    payload["rate_limits"] = {"five_hour": {"used_percentage": 12, "resets_at": 1786261200}, "seven_day": None}
    del payload["context_window"]
    state_dir = tmp_path
    (state_dir / "claude_session_id").write_text(payload["session_id"])

    _run_statusline(state_dir, json.dumps(payload), "/usr/bin:/bin")
    assert _usage_without_stamp(state_dir / "usage_state.json") == {
        "context_used_pct": None,
        "session_cost_usd": payload["cost"]["total_cost_usd"],
        "limits": [{"key": "five_hour", "used_pct": 12, "resets_at": 1786261200}],
    }


def test_statusline_keeps_the_usage_it_can_read_from_a_malformed_payload(tmp_path: Path) -> None:
    # A field of an unexpected shape drops only itself, never the rest of the usage or the model state.
    payload = json.loads(_PAYLOAD_FIXTURE.read_text())
    payload["context_window"] = "not an object"
    payload["cost"] = 5
    payload["rate_limits"] = {"five_hour": 3, "seven_day": {"used_percentage": 40, "resets_at": 1786269600}}
    state_dir = tmp_path
    (state_dir / "claude_session_id").write_text(payload["session_id"])

    _run_statusline(state_dir, json.dumps(payload), "/usr/bin:/bin")
    assert json.loads((state_dir / "model_state.json").read_text())["model"] == payload["model"]["id"]
    assert _usage_without_stamp(state_dir / "usage_state.json") == {
        "context_used_pct": None,
        "session_cost_usd": None,
        "limits": [{"key": "seven_day", "used_pct": 40, "resets_at": 1786269600}],
    }


def test_statusline_writes_only_the_two_state_files(tmp_path: Path) -> None:
    # The script runs after each assistant message in every session, so it must not leave any other
    # file behind (an earlier debugging capture appended the raw rate limits on every change, unbounded).
    payload = json.loads(_PAYLOAD_FIXTURE.read_text())
    state_dir = tmp_path
    (state_dir / "claude_session_id").write_text(payload["session_id"])

    _run_statusline(state_dir, json.dumps(payload), "/usr/bin:/bin")
    payload["rate_limits"]["five_hour"]["used_percentage"] = 99
    _run_statusline(state_dir, json.dumps(payload), "/usr/bin:/bin")
    assert sorted(path.name for path in state_dir.iterdir()) == [
        "claude_session_id",
        "model_state.json",
        "usage_state.json",
    ]


def test_statusline_keeps_the_stamp_while_the_limits_are_unchanged(tmp_path: Path) -> None:
    # observed_at says when the plan limits were learned. The context fill and cost move on
    # their own, so a change to only those keeps the stamp; a change to the limits renews it.
    payload = json.loads(_PAYLOAD_FIXTURE.read_text())
    state_dir = tmp_path
    (state_dir / "claude_session_id").write_text(payload["session_id"])
    usage_file = state_dir / "usage_state.json"

    before = time.time()
    _run_statusline(state_dir, json.dumps(payload), "/usr/bin:/bin")
    first = read_usage_state(usage_file)
    assert first is not None and first.observed_at is not None
    assert before - 1 <= first.observed_at <= time.time() + 1
    usage_file.write_text(
        usage_file.read_text().replace(f'"observed_at":{int(first.observed_at)}', '"observed_at":1000')
    )

    payload["context_window"]["used_percentage"] = 55
    _run_statusline(state_dir, json.dumps(payload), "/usr/bin:/bin")
    refilled = read_usage_state(usage_file)
    assert refilled is not None
    assert (refilled.context_used_pct, refilled.observed_at) == (55, 1000)

    payload["rate_limits"]["five_hour"]["used_percentage"] = 99
    _run_statusline(state_dir, json.dumps(payload), "/usr/bin:/bin")
    relimited = read_usage_state(usage_file)
    assert relimited is not None and relimited.observed_at is not None
    assert relimited.observed_at >= before - 1
    assert [limit.used_pct for limit in relimited.limits if limit.key == "five_hour"] == [99]


def _bin_dir_with_mv_wrapper(bin_dir: Path, mv_body: str) -> str:
    """A PATH holding jq, rm and an ``mv`` that runs ``mv_body`` (a sh snippet) instead of moving."""
    sh_path = shutil.which("sh")
    assert sh_path is not None
    bin_dir.mkdir()
    for tool in ("jq", "rm"):
        tool_path = shutil.which(tool)
        assert tool_path is not None
        (bin_dir / tool).symlink_to(tool_path)
    wrapper = bin_dir / "mv"
    wrapper.write_text(f"#!{sh_path}\n{mv_body}\n")
    wrapper.chmod(0o755)
    return str(bin_dir)


def test_statusline_moves_a_tmp_file_of_its_own(tmp_path: Path) -> None:
    # Overlapping runs must not share a tmp name, or one moves the other's half-written file.
    if shutil.which("jq") is None:
        pytest.skip("jq is required by the statusline script")
    payload = json.loads(_PAYLOAD_FIXTURE.read_text())
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    (state_dir / "claude_session_id").write_text(payload["session_id"])
    log = tmp_path / "mv_args.log"
    mv_path = shutil.which("mv")
    path = _bin_dir_with_mv_wrapper(tmp_path / "bin", f'echo "$2" >> "{log}"\nexec "{mv_path}" "$@"')

    _run_statusline(state_dir, json.dumps(payload), path)
    sources = [Path(line).name for line in log.read_text().splitlines()]
    assert [name.rsplit(".", 1)[0] for name in sources] == ["model_state.json.tmp", "usage_state.json.tmp"]
    assert all(name.rsplit(".", 1)[1].isdigit() for name in sources)
    assert _usage_without_stamp(state_dir / "usage_state.json")["context_used_pct"] == 17


def test_statusline_removes_tmp_files_a_killed_run_left(tmp_path: Path) -> None:
    if shutil.which("jq") is None:
        pytest.skip("jq is required by the statusline script")
    payload = json.loads(_PAYLOAD_FIXTURE.read_text())
    state_dir = tmp_path
    (state_dir / "claude_session_id").write_text(payload["session_id"])
    _run_statusline(state_dir, json.dumps(payload), "/usr/bin:/bin")
    usage_file = state_dir / "usage_state.json"
    left_behind = [state_dir / "usage_state.json.tmp", state_dir / "usage_state.json.tmp.12345"]
    for stale in left_behind:
        stale.write_text("half written")
        os.utime(stale, (1000.0, 1000.0))
    in_flight = state_dir / "usage_state.json.tmp.67890"
    in_flight.write_text("another run is writing this")
    future = usage_file.stat().st_mtime + 3600
    os.utime(in_flight, (future, future))

    payload["context_window"]["used_percentage"] = 55
    _run_statusline(state_dir, json.dumps(payload), "/usr/bin:/bin")
    assert [stale.exists() for stale in left_behind] == [False, False]
    assert in_flight.read_text() == "another run is writing this"
    assert _usage_without_stamp(usage_file)["context_used_pct"] == 55


def test_statusline_cleans_up_when_cancelled_mid_write(tmp_path: Path) -> None:
    # Claude Code cancels an in-flight statusline run; one stopped between its write and its move
    # must not leave its tmp file behind.
    if shutil.which("jq") is None:
        pytest.skip("jq is required by the statusline script")
    payload = json.loads(_PAYLOAD_FIXTURE.read_text())
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    (state_dir / "claude_session_id").write_text(payload["session_id"])
    path = _bin_dir_with_mv_wrapper(tmp_path / "bin", 'kill -TERM "$PPID"\nexit 1')
    bash_path = shutil.which("bash")
    assert bash_path is not None
    subprocess.run(
        [bash_path, str(_find_statusline_script())],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env={"PATH": path, "MNGR_AGENT_STATE_DIR": str(state_dir)},
        check=False,
    )
    assert sorted(path.name for path in state_dir.iterdir()) == ["claude_session_id"]
