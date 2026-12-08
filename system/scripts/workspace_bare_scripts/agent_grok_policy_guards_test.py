"""Tests for agent_grok_policy_guards.py, grok 2.x's PreToolUse and UserPromptSubmit hook.

The hook runs as grok runs it: its entry script in a subprocess handed a grok payload on stdin,
against the real guard scripts in ``system/scripts``. ``testdata/grok_pre_tool_use.jsonl`` holds
PreToolUse payloads grok sent a hook: a stub model's call of every tool grok 2.0.9 and 2.0.13 offer
(paths rewritten to the workspace's), and those in mngr_grok's own 2.0.9 hook fixtures. The other
tests set the tool fields of one of them. Routing and fail-open tests run the hook against a
scripts dir of stand-in guards, so they see which guard ran and with what.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, NamedTuple

import pytest
from oom_priority import bands

from workspace_bare_scripts import agent_grok_policy_guards as hook

_SUBPROCESS_TIMEOUT_SECONDS = 30

_HOOK = Path(__file__).resolve().parents[1] / "agent_grok_policy_guards.py"
_CAPTURED = [
    json.loads(line)
    for line in (Path(__file__).parent / "testdata" / "grok_pre_tool_use.jsonl")
    .read_text()
    .splitlines()
]
# grok 2.0.13's PreToolUse for a foreground `run_terminal_command`.
_ENVELOPE: dict[str, Any] = next(
    record["payload"]
    for record in _CAPTURED
    if record["grok"] == "2.0.13"
    and record["payload"]["tool_name"] == hook.SHELL_TOOL_NAME
)
_ROOT_SESSION = _ENVELOPE["session_id"]
_CHILD_SESSION = "0e0bd6a6-9a37-4b52-9f2c-8a7b9b1d3c11"

_HOST = "http://latchkey-self.invalid/permission-requests"
_REQUEST = f"latchkey curl -XPOST {_HOST} -H 'Content-Type: application/json' -d '{{\"agent_id\": \"a1\"}}'"
_OOM_PREFIX = bands.oom_tag_shell_prefix(bands.AGENT_SUBPROCESS)

# Tool inputs a signed-in grok 2.0.13 session sent its hooks, and whether the guards let each through.
_SIGNED_IN_TOOL_INPUTS: tuple[tuple[str, dict[str, Any], bool], ...] = (
    (
        "run_terminal_command",
        {
            "command": "sleep 40",
            "description": "Sleep 40 seconds in background",
            "block_until_ms": 0,
        },
        True,
    ),
    (
        "run_terminal_command",
        {
            "command": "sleep 45",
            "description": "Sleep 45 seconds in foreground",
            "block_until_ms": 55000,
        },
        False,
    ),
    (
        "run_terminal_command",
        {
            "command": "rm r7_marker.txt",
            "description": "Remove r7_marker.txt marker file",
        },
        True,
    ),
    ("AwaitShell", {"shell_id": "678932", "block_until_ms": 50000}, True),
    ("GetDynamicTools", {"namespace": "cursor", "toolName": "Task"}, True),
    (
        "spawn_subagent",
        {
            "description": "Sleep then finish",
            "prompt": "Reply FINISHED.",
            "background": False,
        },
        True,
    ),
)

# A `ticket` whose `steps` output the environment drives: it lists $STUB_STEPS (or, with
# --status=in_progress, $STUB_INPROGRESS) and exits 2 when that is empty.
_STUB_TICKET = """#!/usr/bin/env bash
if [[ "$1" == "steps" && "${2:-}" == "--status=in_progress" ]]; then
  printf '%s' "${STUB_INPROGRESS:-}"
  [[ -n "${STUB_INPROGRESS:-}" ]] && exit 0 || exit 2
fi
if [[ "$1" == "steps" ]]; then
  printf '%s' "${STUB_STEPS:-}"
  [[ -n "${STUB_STEPS:-}" ]] && exit 0 || exit 2
fi
exit 0
"""
# A guard stand-in that appends its stdin (null when empty) to $GUARD_RECORD as one JSON line
# naming itself, then exits with $GUARD_EXIT (default 0), writing $GUARD_STDERR to stderr.
_RECORDING_GUARD = """#!/usr/bin/env bash
payload=$(cat)
printf '{"script": "%s", "payload": %s}\\n' "$(basename "$0")" "${payload:-null}" >> "$GUARD_RECORD"
printf '%s' "${GUARD_STDERR:-}" >&2
exit "${GUARD_EXIT:-0}"
"""


class HookRun(NamedTuple):
    exit_code: int
    stdout: str
    stderr: str

    @property
    def hook_output(self) -> dict[str, Any] | None:
        return json.loads(self.stdout)["hookSpecificOutput"] if self.stdout else None

    @property
    def deny_reason(self) -> str | None:
        output = self.hook_output
        if output is None or output.get("permissionDecision") != "deny":
            return None
        return output["permissionDecisionReason"]

    @property
    def updated_input(self) -> dict[str, Any] | None:
        output = self.hook_output
        return None if output is None else output.get("updatedInput")

    @property
    def additional_context(self) -> str | None:
        output = self.hook_output
        return None if output is None else output.get("additionalContext")


def _pre_tool_use(
    tool_name: str,
    tool_input: dict[str, Any],
    *,
    session_id: str = _ROOT_SESSION,
    tool_use_id: str = _ENVELOPE["tool_use_id"],
    is_truncated: bool = False,
) -> dict[str, Any]:
    return {
        **_ENVELOPE,
        "sessionId": session_id,
        "session_id": session_id,
        "toolName": tool_name,
        "tool_name": tool_name,
        "toolUseId": tool_use_id,
        "tool_use_id": tool_use_id,
        "toolInput": tool_input,
        "tool_input": tool_input,
        "toolInputTruncated": is_truncated,
    }


def _shell(command: str, **extra: Any) -> dict[str, Any]:
    return _pre_tool_use(
        hook.SHELL_TOOL_NAME, {"command": command, "description": "a probe", **extra}
    )


def _prompt(session_id: str = _ROOT_SESSION, **extra: Any) -> dict[str, Any]:
    """grok's UserPromptSubmit for a prompt typed into ``session_id``."""
    return {
        "hookEventName": "user_prompt_submit",
        "hook_event_name": "UserPromptSubmit",
        "sessionId": session_id,
        "session_id": session_id,
        "cwd": "/home/user/workspace",
        "promptId": "019b0a3e-4f1c-7a52-9d4e-2c6b8f1e7a10",
        "prompt": "tidy the report",
        "permissionMode": "bypassPermissions",
        "permission_mode": "bypassPermissions",
        **extra,
    }


def _environment(tmp_path: Path, extra: dict[str, str] | None) -> dict[str, str]:
    state_dir = tmp_path / "state"
    state_dir.mkdir(exist_ok=True)
    return {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(tmp_path),
        "MNGR_AGENT_STATE_DIR": str(state_dir),
        "TICKETS_DIR": str(tmp_path / "no-tickets"),
        **(extra or {}),
    }


def _run_hook(
    tmp_path: Path,
    command: str,
    payload: dict[str, Any] | str,
    *,
    env: dict[str, str] | None = None,
) -> HookRun:
    result = subprocess.run(
        [sys.executable, str(_HOOK), command],
        input=payload if isinstance(payload, str) else json.dumps(payload),
        capture_output=True,
        text=True,
        env=_environment(tmp_path, env),
        cwd=tmp_path,
        timeout=_SUBPROCESS_TIMEOUT_SECONDS,
    )
    return HookRun(
        exit_code=result.returncode, stdout=result.stdout, stderr=result.stderr
    )


def _pre(
    tmp_path: Path, payload: dict[str, Any], env: dict[str, str] | None = None
) -> HookRun:
    return _run_hook(tmp_path, hook.PRE_TOOL_USE_COMMAND, payload, env=env)


def _log(tmp_path: Path) -> str:
    return (tmp_path / "state" / hook.LOG_FILE_NAME).read_text()


def _read_refusals(tmp_path: Path) -> list[dict[str, Any]]:
    path = tmp_path / "state" / hook.REFUSALS_FILE_NAME
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def _assert_denied(run: HookRun, expected_in_reason: str) -> None:
    assert run.exit_code == 2
    assert run.deny_reason is not None and expected_in_reason in run.deny_reason
    assert run.stderr == run.deny_reason + "\n"
    assert run.updated_input is None


def _assert_allowed_as_written(run: HookRun) -> None:
    assert (run.exit_code, run.stdout, run.stderr) == (0, "", "")


def _step_env(tmp_path: Path, *, steps: str, in_progress: str) -> dict[str, str]:
    """The environment of an agent whose tk lists ``steps``, ``in_progress`` among them."""
    work_dir = tmp_path / "work"
    tk_dir = work_dir / "system" / "vendor" / "tk"
    tk_dir.mkdir(parents=True)
    ticket = tk_dir / "ticket"
    ticket.write_text(_STUB_TICKET)
    ticket.chmod(0o755)
    (work_dir / ".tickets").mkdir()
    return {
        "MNGR_AGENT_WORK_DIR": str(work_dir),
        "TICKETS_DIR": str(work_dir / ".tickets"),
        "STUB_STEPS": steps,
        "STUB_INPROGRESS": in_progress,
    }


def _one_open_step_env(tmp_path: Path) -> dict[str, str]:
    return _step_env(
        tmp_path,
        steps="s-1  [open] - Tidy the report",
        in_progress="s-1  [in_progress] - Tidy",
    )


def _run_beside_stand_in_guards(
    tmp_path: Path,
    payload: dict[str, Any],
    *,
    guards: tuple[str, ...] = (*hook.GUARD_SCRIPTS, hook.STEP_NUDGE_SCRIPT),
    env: dict[str, str] | None = None,
) -> tuple[HookRun, list[dict[str, Any]]]:
    """Run a PreToolUse against a scripts dir holding only ``guards``, each a recording stand-in."""
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    for name in guards:
        (scripts_dir / name).write_text(_RECORDING_GUARD)
    record = tmp_path / "record.jsonl"
    context = hook.DispatchContext(
        scripts_dir=scripts_dir,
        state_dir=tmp_path / "state",
        environ=_environment(tmp_path, {"GUARD_RECORD": str(record), **(env or {})}),
    )
    reply = hook.run_hook(
        [hook.PRE_TOOL_USE_COMMAND], io.StringIO(json.dumps(payload)), context
    )
    recorded = (
        [json.loads(line) for line in record.read_text().splitlines()]
        if record.exists()
        else []
    )
    return HookRun(
        exit_code=reply.exit_code, stdout=reply.stdout, stderr=reply.stderr
    ), recorded


@pytest.mark.parametrize(
    "record",
    _CAPTURED,
    ids=[
        f"{index}-{record['grok']}-{record['payload']['tool_name']}"
        for index, record in enumerate(_CAPTURED)
    ],
)
def test_every_captured_call_gets_the_answer_its_guards_give(
    tmp_path: Path, record: dict[str, Any]
) -> None:
    payload = record["payload"]
    run = _pre(tmp_path, payload)
    if record["expected"] == "refused":
        _assert_denied(run, "Do not wait with a foreground `sleep`")
    elif payload["tool_name"] == hook.SHELL_TOOL_NAME:
        tool_input = payload["tool_input"]
        assert run.exit_code == 0
        assert run.updated_input == {
            **tool_input,
            "command": _OOM_PREFIX + tool_input["command"],
        }
    else:
        _assert_allowed_as_written(run)


@pytest.mark.parametrize(
    ("tool_name", "tool_input", "is_allowed"),
    _SIGNED_IN_TOOL_INPUTS,
    ids=[
        f"{name}-{index}" for index, (name, _, _) in enumerate(_SIGNED_IN_TOOL_INPUTS)
    ],
)
def test_a_signed_in_sessions_tool_inputs_get_the_answer_their_guards_give(
    tmp_path: Path, tool_name: str, tool_input: dict[str, Any], is_allowed: bool
) -> None:
    run = _pre(tmp_path, _pre_tool_use(tool_name, tool_input))
    assert run.exit_code == (0 if is_allowed else 2)
    if is_allowed and tool_name != hook.SHELL_TOOL_NAME:
        assert run.stdout == ""


@pytest.mark.parametrize(
    ("command", "extra", "expected_in_reason"),
    [
        pytest.param(
            "git rebase -i HEAD~2",
            {},
            "git rebase commands are not allowed",
            id="history-rewrite",
        ),
        pytest.param(
            "git commit --amend -m x",
            {},
            "--amend or --fixup is not allowed",
            id="commit-amend",
        ),
        pytest.param(
            "pytest | " + "head -5",
            {},
            "Do not pipe commands through tail or head",
            id="pipe-into-head",
        ),
        pytest.param(
            "cd /tmp && tk start wor-1", {}, "runs before it", id="chained-tk-start"
        ),
        pytest.param(
            "cd /tmp && t''k start wor-1",
            {},
            "runs before it",
            id="chained-tk-start-spelled-with-quotes",
        ),
        pytest.param(
            "cat data/.secrets/svc.env",
            {},
            "read only by with_secrets.py",
            id="secret-file-read",
        ),
        pytest.param(
            "sleep 30",
            {},
            "Do not wait with a foreground `sleep`",
            id="sleep-at-groks-default-wait",
        ),
        pytest.param(
            "sleep 30",
            {"block_until_ms": hook.MIN_FOREGROUND_BLOCK_UNTIL_MS},
            "Do not wait with a foreground `sleep`",
            id="sleep-at-the-foreground-floor",
        ),
        pytest.param(
            _REQUEST,
            {"block_until_ms": 0},
            "runs in the background",
            id="backgrounded-permission-request",
        ),
    ],
)
def test_a_shell_call_a_guard_refuses_is_denied_with_the_guards_reason(
    tmp_path: Path, command: str, extra: dict[str, Any], expected_in_reason: str
) -> None:
    _assert_denied(_pre(tmp_path, _shell(command, **extra)), expected_in_reason)


@pytest.mark.parametrize(
    ("command", "extra"),
    [
        pytest.param(
            "sleep 30", {"block_until_ms": 0}, id="sleep-backgrounded-at-once"
        ),
        pytest.param(
            "sleep 30",
            {"block_until_ms": hook.MIN_FOREGROUND_BLOCK_UNTIL_MS - 1},
            id="sleep-under-the-floor",
        ),
        pytest.param(_REQUEST, {}, id="permission-request-in-the-foreground"),
        pytest.param(
            _REQUEST,
            {"run_in_background": True},
            id="claudes-background-flag-is-not-groks",
        ),
    ],
)
def test_a_shell_call_its_guards_allow_is_rewritten_keeping_its_other_fields(
    tmp_path: Path, command: str, extra: dict[str, Any]
) -> None:
    run = _pre(tmp_path, _shell(command, **extra))
    assert run.exit_code == 0
    assert run.updated_input == {
        "command": _OOM_PREFIX + command,
        "description": "a probe",
        **extra,
    }


def test_the_prefix_carries_the_agents_git_identity(tmp_path: Path) -> None:
    host_dir = tmp_path / "host"
    host_dir.mkdir()
    (host_dir / "data.json").write_text(json.dumps({"host_id": "host-9"}))
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "data.json").write_text(json.dumps({"name": "grok-agent"}))
    run = _pre(
        tmp_path,
        _shell("tk start wor-1"),
        env={"MNGR_AGENT_ID": "agent-x", "MNGR_HOST_DIR": str(host_dir)},
    )
    assert run.updated_input is not None
    prefix = run.updated_input["command"].removesuffix("tk start wor-1")
    assert "GIT_AUTHOR_NAME=grok-agent" in prefix
    assert "GIT_AUTHOR_EMAIL=agent-x@host-9" in prefix
    assert prefix.endswith(_OOM_PREFIX)


@pytest.mark.parametrize(
    ("tool_name", "tool_input"),
    [
        pytest.param(
            "write",
            {
                "file_path": "notes.md",
                "content": "run pytest | head -5, then git rebase -i",
            },
            id="write",
        ),
        pytest.param(
            "search_replace",
            {
                "file_path": "README.md",
                "old_string": "x",
                "new_string": "cd /tmp && tk start a; sleep 60",
            },
            id="search_replace",
        ),
    ],
)
def test_a_file_tool_the_guards_allow_runs_as_written(
    tmp_path: Path, tool_name: str, tool_input: dict[str, Any]
) -> None:
    _assert_allowed_as_written(_pre(tmp_path, _pre_tool_use(tool_name, tool_input)))


def test_every_guard_and_the_step_nudge_see_a_file_tool_under_its_grok_name(
    tmp_path: Path,
) -> None:
    tool_input = {"target_file": "notes.md"}
    run, recorded = _run_beside_stand_in_guards(
        tmp_path, _pre_tool_use("read_file", tool_input)
    )
    _assert_allowed_as_written(run)
    expected_payload = {"tool_name": "read_file", "tool_input": tool_input}
    assert recorded == [
        {"script": name, "payload": expected_payload}
        for name in (*hook.GUARD_SCRIPTS, hook.STEP_NUDGE_SCRIPT)
    ]


@pytest.mark.parametrize(
    ("extra", "is_background"),
    [
        pytest.param({}, False, id="groks-default-wait"),
        pytest.param({"block_until_ms": 0}, True, id="backgrounded-at-once"),
        pytest.param({"block_until_ms": 30000}, False, id="foreground-wait"),
    ],
)
def test_every_guard_and_the_step_nudge_see_a_shell_call_as_claudes_bash(
    tmp_path: Path, extra: dict[str, Any], is_background: bool
) -> None:
    run, recorded = _run_beside_stand_in_guards(tmp_path, _shell("echo hi", **extra))
    assert run.exit_code == 0
    expected_payload = {
        "tool_name": "Bash",
        "tool_input": {"command": "echo hi", "run_in_background": is_background},
    }
    assert recorded == [
        {"script": name, "payload": expected_payload}
        for name in (*hook.GUARD_SCRIPTS, hook.STEP_NUDGE_SCRIPT)
    ]


def test_the_first_refusing_guard_in_claudes_order_is_the_one_grok_gets(
    tmp_path: Path,
) -> None:
    run, recorded = _run_beside_stand_in_guards(
        tmp_path,
        _shell("echo hi"),
        guards=(hook.GUARD_SCRIPTS[1], hook.GUARD_SCRIPTS[4]),
        env={"GUARD_EXIT": "2", "GUARD_STDERR": "NO\nNOT ON THE FIRST LINE"},
    )
    _assert_denied(run, "NO\nNOT ON THE FIRST LINE")
    assert [entry["script"] for entry in recorded] == [hook.GUARD_SCRIPTS[1]]


def test_a_truncated_shell_call_is_refused_without_running_any_guard(
    tmp_path: Path,
) -> None:
    cut_command = "echo " + "x" * 4096 + " #f1862b7fed82f129 [truncated]"
    run, recorded = _run_beside_stand_in_guards(
        tmp_path,
        _pre_tool_use(
            hook.SHELL_TOOL_NAME,
            {"command": cut_command, "description": "x"},
            is_truncated=True,
        ),
    )
    _assert_denied(run, "too long for the workspace's policy checks")
    assert recorded == []


def test_a_truncated_file_write_is_judged_on_its_path_which_grok_never_cuts(
    tmp_path: Path,
) -> None:
    content = "y" * 4096 + " #0123456789abcdef [truncated]"
    allowed = _pre(
        tmp_path,
        _pre_tool_use(
            "write", {"file_path": "big.json", "content": content}, is_truncated=True
        ),
    )
    _assert_allowed_as_written(allowed)
    refused = _pre(
        tmp_path,
        _pre_tool_use(
            "write",
            {"file_path": "data/.secrets/svc.env", "content": content},
            is_truncated=True,
        ),
    )
    _assert_denied(refused, "read only by with_secrets.py")


def test_each_refusal_is_recorded_with_its_call_and_its_whole_reason(
    tmp_path: Path,
) -> None:
    sleep_call = _pre_tool_use(
        hook.SHELL_TOOL_NAME,
        {"command": "sleep 30", "description": "wait"},
        tool_use_id="call-sleep",
    )
    cut_call = _pre_tool_use(
        hook.SHELL_TOOL_NAME,
        {"command": "echo " + "x" * 4096 + " [truncated]", "description": "x"},
        tool_use_id="call-cut",
        is_truncated=True,
    )
    allowed_call = _pre_tool_use(
        "read_file", {"target_file": "a.txt"}, tool_use_id="call-read"
    )

    sleep_run = _pre(tmp_path, sleep_call)
    _pre(tmp_path, cut_call)
    _assert_allowed_as_written(_pre(tmp_path, allowed_call))

    assert _read_refusals(tmp_path) == [
        {
            "session_id": _ROOT_SESSION,
            "tool_use_id": "call-sleep",
            "reason": sleep_run.deny_reason,
        },
        {
            "session_id": _ROOT_SESSION,
            "tool_use_id": "call-cut",
            "reason": hook.TRUNCATED_COMMAND_REFUSAL,
        },
    ]


def test_a_refusal_it_cannot_record_still_refuses_and_is_logged(
    tmp_path: Path,
) -> None:
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / hook.REFUSALS_FILE_NAME).mkdir()

    _assert_denied(
        _pre(tmp_path, _shell("sleep 30")), "Do not wait with a foreground `sleep`"
    )
    assert f"could not record the refusal of {_ENVELOPE['tool_use_id']}" in _log(
        tmp_path
    )


def test_a_refusal_with_no_call_id_still_refuses_and_is_logged(tmp_path: Path) -> None:
    payload = _shell("sleep 30")
    del payload["tool_use_id"]

    _assert_denied(_pre(tmp_path, payload), "Do not wait with a foreground `sleep`")
    assert _read_refusals(tmp_path) == []
    assert "a refused call with no session or call id" in _log(tmp_path)


def test_a_broken_or_missing_guard_fails_open_and_is_logged(tmp_path: Path) -> None:
    run, _ = _run_beside_stand_in_guards(
        tmp_path,
        _shell("git rebase -i HEAD~2"),
        guards=(hook.GUARD_SCRIPTS[0],),
        env={"GUARD_EXIT": "1", "GUARD_STDERR": "guard crashed"},
    )
    assert run.exit_code == 0
    assert run.updated_input is not None
    log = _log(tmp_path)
    assert f"{hook.GUARD_SCRIPTS[0]} exited 1: guard crashed; failing open" in log
    assert f"{hook.GUARD_SCRIPTS[1]} exited 127" in log


def test_a_broken_step_nudge_or_open_steps_reminder_is_logged_and_the_call_goes_ahead(
    tmp_path: Path,
) -> None:
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / hook.TURN_STAMP_FILE_NAME).write_text(
        json.dumps({"sessionId": _ROOT_SESSION})
    )
    run, _ = _run_beside_stand_in_guards(
        tmp_path,
        _shell("echo hi"),
        guards=(hook.STEP_NUDGE_SCRIPT, hook.OPEN_STEPS_REMINDER_SCRIPT),
        env={"GUARD_EXIT": "1", "GUARD_STDERR": "tk crashed"},
    )
    assert run.exit_code == 0
    assert run.updated_input is not None and run.additional_context is None
    log = _log(tmp_path)
    for script in (hook.STEP_NUDGE_SCRIPT, hook.OPEN_STEPS_REMINDER_SCRIPT):
        assert f"{script} exited 1: tk crashed; failing open" in log


class _UnreadableStdin(io.StringIO):
    def read(self, size: int | None = -1) -> str:
        raise RuntimeError("stdin broke")


def test_anything_unexpected_lets_the_call_through_and_is_logged(
    tmp_path: Path,
) -> None:
    (tmp_path / "state").mkdir()
    stdout = io.StringIO()
    stderr = io.StringIO()
    exit_code = hook.main(
        [hook.PRE_TOOL_USE_COMMAND],
        _UnreadableStdin(),
        stdout,
        stderr,
        {"MNGR_AGENT_STATE_DIR": str(tmp_path / "state")},
    )
    assert exit_code == 0
    assert stdout.getvalue() == "" and stderr.getvalue() == ""
    assert (
        "pre-tool-use failed: RuntimeError('stdin broke'); allowing the call"
        in _log(tmp_path)
    )


@pytest.mark.parametrize(
    ("command", "stdin_text", "expected_in_log"),
    [
        pytest.param(
            hook.PRE_TOOL_USE_COMMAND,
            "not json",
            "the hook input is not a JSON object (8 bytes)",
            id="malformed-input",
        ),
        pytest.param(
            "post-tool-use",
            "{}",
            "unknown hook command 'post-tool-use'",
            id="unknown-command",
        ),
        pytest.param(
            hook.PRE_TOOL_USE_COMMAND,
            '["a"]',
            "the hook input is not a JSON object (5 bytes)",
            id="not-an-object",
        ),
        pytest.param(
            hook.PRE_TOOL_USE_COMMAND,
            '{"session_id": "s", "toolName": "read_file"}',
            "no tool in the payload (keys: session_id, toolName)",
            id="no-snake-case-tool",
        ),
        pytest.param(
            hook.PRE_TOOL_USE_COMMAND,
            '{"tool_name": "run_terminal_command", "tool_input": {"description": "x"}}',
            "a run_terminal_command call with no command",
            id="shell-call-without-a-command",
        ),
    ],
)
def test_input_the_hook_cannot_use_lets_the_call_through_and_is_logged(
    tmp_path: Path, command: str, stdin_text: str, expected_in_log: str
) -> None:
    _assert_allowed_as_written(_run_hook(tmp_path, command, stdin_text))
    assert expected_in_log in _log(tmp_path)


def test_the_open_steps_reminder_rides_the_first_allowed_call_of_the_turn_once(
    tmp_path: Path,
) -> None:
    env = _one_open_step_env(tmp_path)
    prompt = _run_hook(tmp_path, hook.USER_PROMPT_SUBMIT_COMMAND, _prompt(), env=env)
    _assert_allowed_as_written(prompt)
    stamp = json.loads((tmp_path / "state" / hook.TURN_STAMP_FILE_NAME).read_text())
    assert stamp == {"sessionId": _ROOT_SESSION, "promptId": _prompt()["promptId"]}

    first = _pre(tmp_path, _shell("echo one"), env=env)
    assert first.additional_context is not None
    assert (
        "[Open task reminder from default-workspace-template]"
        in first.additional_context
    )
    assert "s-1  [open] - Tidy the report" in first.additional_context
    assert first.updated_input is not None

    second = _pre(tmp_path, _shell("echo two"), env=env)
    assert second.additional_context is None


def test_a_refused_first_call_leaves_the_reminder_for_the_next_allowed_one(
    tmp_path: Path,
) -> None:
    env = _one_open_step_env(tmp_path)
    _run_hook(tmp_path, hook.USER_PROMPT_SUBMIT_COMMAND, _prompt(), env=env)
    refused = _pre(tmp_path, _shell("git rebase -i HEAD~2"), env=env)
    assert (
        refused.deny_reason is not None
        and "Open task reminder" not in refused.deny_reason
    )
    allowed = _pre(
        tmp_path, _pre_tool_use("read_file", {"target_file": "a.txt"}), env=env
    )
    assert (
        allowed.additional_context is not None
        and "Open task reminder" in allowed.additional_context
    )


@pytest.mark.parametrize(
    ("prompt", "extra_env"),
    [
        pytest.param(
            _prompt(_CHILD_SESSION, subagentType="general-purpose"), {}, id="subagent"
        ),
        pytest.param(
            _prompt(), {hook.NESTED_GROK_ENVIRONMENT_VARIABLE: "1"}, id="nested-grok"
        ),
    ],
)
def test_a_prompt_that_is_not_the_root_sessions_turn_records_nothing(
    tmp_path: Path, prompt: dict[str, Any], extra_env: dict[str, str]
) -> None:
    env = {**_one_open_step_env(tmp_path), **extra_env}
    _assert_allowed_as_written(
        _run_hook(tmp_path, hook.USER_PROMPT_SUBMIT_COMMAND, prompt, env=env)
    )
    assert not (tmp_path / "state" / hook.TURN_STAMP_FILE_NAME).exists()


def test_a_subagents_tool_call_leaves_the_root_turns_reminder_for_the_root(
    tmp_path: Path,
) -> None:
    env = _one_open_step_env(tmp_path)
    _run_hook(tmp_path, hook.USER_PROMPT_SUBMIT_COMMAND, _prompt(), env=env)
    child_call = _pre(
        tmp_path,
        _pre_tool_use("read_file", {"target_file": "a.txt"}, session_id=_CHILD_SESSION),
        env=env,
    )
    assert child_call.additional_context is None
    root_call = _pre(
        tmp_path, _pre_tool_use("read_file", {"target_file": "a.txt"}), env=env
    )
    assert (
        root_call.additional_context is not None
        and "Open task reminder" in root_call.additional_context
    )


@pytest.mark.parametrize(
    ("steps", "expected_in_nudge"),
    [
        pytest.param("", "without declaring any step records", id="no-steps"),
        pytest.param(
            "s-1  [open] - Tidy the report",
            "none is currently in_progress",
            id="declared-not-started",
        ),
    ],
)
def test_the_step_nudge_rides_additional_context_when_no_step_is_in_progress(
    tmp_path: Path, steps: str, expected_in_nudge: str
) -> None:
    env = _step_env(tmp_path, steps=steps, in_progress="")
    run = _pre(tmp_path, _shell("echo working"), env=env)
    assert run.exit_code == 0
    assert (
        run.additional_context is not None
        and expected_in_nudge in run.additional_context
    )
    assert run.updated_input is not None


def test_managing_steps_is_not_nudged(tmp_path: Path) -> None:
    env = _step_env(tmp_path, steps="", in_progress="")
    run = _pre(tmp_path, _shell('tk create --step "Tidy the report"'), env=env)
    assert run.exit_code == 0
    assert run.additional_context is None
