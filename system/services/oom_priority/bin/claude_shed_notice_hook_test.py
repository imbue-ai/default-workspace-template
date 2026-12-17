"""The shed-notice SessionStart hook starts Python only when the ledger names the agent.

Starting Python is the slowest part of the hook, and a session's first message waits
for it, so the shell front must skip it whenever there is nothing to say -- and must
still deliver the notice when there is. A ``python3`` shim on PATH records whether
Python was started at all, then hands over to the real interpreter.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from oom_priority.ledger import (
    append_memory_stop,
    append_shed_record,
    pending_shed_timestamps,
    read_records,
)
from oom_priority.paths import shed_ledger_path

_HOOK = Path(__file__).with_name("claude_shed_notice_hook.sh")
_AGENT = "Chat-3"


def _python_shim(tmp_path: Path) -> Path:
    real_python = shutil.which("python3")
    assert real_python is not None
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    shim = bin_dir / "python3"
    shim.write_text(
        f'#!/usr/bin/env bash\necho started >> "{tmp_path}/python.log"\nexec "{real_python}" "$@"\n'
    )
    shim.chmod(0o755)
    return bin_dir


def _write_ledger(
    monkeypatch: pytest.MonkeyPatch, runtime_dir: Path, agent_names: list[str | None]
) -> None:
    """Record a shed of each named agent (None: a subprocess) through the kill hook's own writer."""
    monkeypatch.setenv("OOM_PRIORITY_RUNTIME_DIR", str(runtime_dir))
    for idx, name in enumerate(agent_names):
        append_shed_record(
            pid=100 + idx,
            comm="claude",
            agent_name=name,
            is_worker=None if name is None else False,
        )


_LOCATION_VARS = (
    "OOM_PRIORITY_RUNTIME_DIR",
    "MNGR_AGENT_WORK_DIR",
    "CLAUDE_PROJECT_DIR",
)


def _run_hook(
    tmp_path: Path, location: dict[str, str], cwd: Path | None = None
) -> tuple[str, bool]:
    """Run the hook with only ``location``'s variables saying where the ledger is."""
    env = {k: v for k, v in os.environ.items() if k not in _LOCATION_VARS}
    result = subprocess.run(
        ["bash", str(_HOOK)],
        cwd=cwd,
        env={
            **env,
            "PATH": f"{_python_shim(tmp_path)}{os.pathsep}{os.environ['PATH']}",
            "MNGR_AGENT_NAME": _AGENT,
            **location,
        },
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    return result.stdout, (tmp_path / "python.log").exists()


def test_no_ledger_means_no_python(tmp_path: Path) -> None:
    stdout, is_python_started = _run_hook(
        tmp_path, {"OOM_PRIORITY_RUNTIME_DIR": str(tmp_path / "runtime")}
    )

    assert stdout == ""
    assert not is_python_started


def test_a_ledger_naming_only_other_agents_means_no_python(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime_dir = tmp_path / "runtime"
    _write_ledger(monkeypatch, runtime_dir, ["Chat-30", None])

    stdout, is_python_started = _run_hook(
        tmp_path, {"OOM_PRIORITY_RUNTIME_DIR": str(runtime_dir)}
    )

    assert stdout == ""
    assert not is_python_started


def test_a_pending_shed_of_this_agent_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime_dir = tmp_path / "runtime"
    _write_ledger(monkeypatch, runtime_dir, [_AGENT])

    stdout, is_python_started = _run_hook(
        tmp_path, {"OOM_PRIORITY_RUNTIME_DIR": str(runtime_dir)}
    )

    assert is_python_started
    assert "memory-pressure" in stdout


def test_a_resumed_session_with_the_shell_in_a_subfolder_reads_the_project_ledger(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SessionStart runs wherever the agent last `cd`ed to; the project dir names the ledger."""
    project = tmp_path / "project"
    subfolder = project / "apps" / "web"
    subfolder.mkdir(parents=True)
    runtime_dir = project / "runtime" / "oom_priority"
    _write_ledger(monkeypatch, runtime_dir, [_AGENT])

    stdout, is_python_started = _run_hook(
        tmp_path, {"CLAUDE_PROJECT_DIR": str(project)}, cwd=subfolder
    )

    assert is_python_started
    assert "memory-pressure" in stdout
    assert not pending_shed_timestamps(read_records(), _AGENT)


def test_a_stop_to_free_memory_is_told_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime_dir = tmp_path / "runtime"
    monkeypatch.setenv("OOM_PRIORITY_RUNTIME_DIR", str(runtime_dir))
    append_memory_stop("chat", "agent-1", _AGENT, "chat-1", [41, 42])
    location = {"OOM_PRIORITY_RUNTIME_DIR": str(runtime_dir)}
    runs = [tmp_path / "first", tmp_path / "again"]
    for run in runs:
        run.mkdir()

    first, _ = _run_hook(runs[0], location)
    again, _ = _run_hook(runs[1], location)

    assert "stopped on purpose to free memory" in first
    assert "memory-pressure" not in first
    assert again == ""


def test_a_stop_and_a_shed_since_the_last_start_are_both_told(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime_dir = tmp_path / "runtime"
    _write_ledger(monkeypatch, runtime_dir, [_AGENT])
    append_memory_stop("chat", "agent-1", _AGENT, "chat-1", [41])

    stdout, _ = _run_hook(tmp_path, {"OOM_PRIORITY_RUNTIME_DIR": str(runtime_dir)})

    assert "stopped on purpose to free memory" in stdout
    assert "memory-pressure" in stdout
    assert not pending_shed_timestamps(read_records(), _AGENT)


def test_a_memory_stop_recorded_before_the_notice_was_owed_is_not_told(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A line an older ``stopping`` wrote: its agent may have started many times since, untold."""
    runtime_dir = tmp_path / "runtime"
    monkeypatch.setenv("OOM_PRIORITY_RUNTIME_DIR", str(runtime_dir))
    ledger = shed_ledger_path()
    ledger.parent.mkdir(parents=True)
    old_stop = {
        "timestamp": "2026-12-16T19:40:03.411974Z",
        "type": "memory_stop",
        "kind": "chat",
        "agent_id": "agent-1",
        "agent_name": _AGENT,
        "chat_id": "chat-1",
        "pids": [41],
    }
    ledger.write_text(json.dumps(old_stop) + "\n")

    stdout, _ = _run_hook(tmp_path, {"OOM_PRIORITY_RUNTIME_DIR": str(runtime_dir)})

    assert stdout == ""
