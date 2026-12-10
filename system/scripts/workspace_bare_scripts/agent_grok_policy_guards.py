"""grok's PreToolUse and UserPromptSubmit hook: the workspace's tool-call policies, for grok 2.x.

    python3 system/scripts/agent_grok_policy_guards.py pre-tool-use
    python3 system/scripts/agent_grok_policy_guards.py user-prompt-submit

``.grok/hooks/policy.json`` wires both. grok's payload names each tool by grok's own name
(``run_terminal_command``, ``read_file``, ...), so ``pre-tool-use`` hands every call to the scripts
``.claude/settings.json`` runs, in its order (``PRETOOLUSE_SCRIPTS``): a shell call as claude's
``Bash``, any other tool under its grok name. A refusal exits 2 with the guard's reason as the JSON
``permissionDecisionReason`` too: grok shows the model that reason's first ~258 characters, and
only the first line of a reason on stderr alone. An allowed shell call gets ``updatedInput`` with
the OOM-band and git-identity prefix in front of its command.
The step nudge and the open-steps reminder ride ``additionalContext``.

grok discards an allowing UserPromptSubmit hook's output, so ``user-prompt-submit`` records the turn
and the first allowed PreToolUse of that session delivers the open-steps reminder.

A guard's exit 2 or a truncated shell call refuses, and the refusal is appended to
``$MNGR_AGENT_STATE_DIR/grok_policy_refusals.jsonl``, the reason the chat shows for the call;
anything else that goes wrong is logged to ``$MNGR_AGENT_STATE_DIR/grok_policy_guards.log`` and
the call goes ahead.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import IO, NamedTuple

from workspace_bare_scripts import agent_rewrite_bash_command

SCRIPTS_DIR = Path(__file__).resolve().parents[1]

PRE_TOOL_USE_COMMAND = "pre-tool-use"
USER_PROMPT_SUBMIT_COMMAND = "user-prompt-submit"

LOG_FILE_NAME = "grok_policy_guards.log"
# One line per refused call: ``{"session_id": ..., "tool_use_id": ..., "reason": ...}``.
REFUSALS_FILE_NAME = "grok_policy_refusals.jsonl"
# The turn the open-steps reminder is owed to, as ``{"sessionId", "promptId"}``.
TURN_STAMP_FILE_NAME = "grok_policy_turn.json"
DELIVERED_TURN_STAMP_FILE_NAME = "grok_policy_turn.delivered.json"

SHELL_TOOL_NAME = "run_terminal_command"
CLAUDE_SHELL_TOOL_NAME = "Bash"
# grok backgrounds a command still running after ``block_until_ms``; ``0`` backgrounds it at once.
MIN_FOREGROUND_BLOCK_UNTIL_MS = 1000
# Set by grok for every command its tools run, so it marks a nested grok's hooks.
NESTED_GROK_ENVIRONMENT_VARIABLE = "CURSOR_AGENT"

# claude's PreToolUse order.
GUARD_SCRIPTS: tuple[str, ...] = (
    "agent_prevent_commit_rewrite.sh",
    "agent_block_pipe_tail_head.sh",
    "agent_block_foreground_sleep.sh",
    "agent_latchkey_request_standalone.sh",
    "agent_secrets_guard.sh",
    "agent_tk_standalone.sh",
)
STEP_NUDGE_SCRIPT = "agent_require_steps_pretool.sh"
REWRITE_SCRIPT = "agent_rewrite_bash_command.py"
PRETOOLUSE_SCRIPTS: tuple[str, ...] = (
    *GUARD_SCRIPTS,
    STEP_NUDGE_SCRIPT,
    REWRITE_SCRIPT,
)
OPEN_STEPS_REMINDER_SCRIPT = "agent_open_tickets_reminder.sh"

# A startup file's output would read as the guard's own.
_SHELL_STARTUP_VARIABLES = frozenset({"BASH_ENV", "ENV"})

DEFAULT_REFUSAL = "Blocked by a workspace policy check."
TRUNCATED_COMMAND_REFUSAL = (
    "Blocked: this command is too long for the workspace's policy checks to read (grok cuts a "
    "tool call past 128 KiB before they see it), so it was not run. Write the long part to a file "
    "with the Write tool, then run a short command that uses the file."
)


class DispatchContext(NamedTuple):
    """Where a hook run finds the scripts, keeps its state, and what it runs them with."""

    scripts_dir: Path
    # The agent's state dir, or None outside an agent.
    state_dir: Path | None
    environ: Mapping[str, str]


class HookReply(NamedTuple):
    """What the hook writes and the code it exits with."""

    exit_code: int
    stdout: str
    stderr: str


ALLOW = HookReply(exit_code=0, stdout="", stderr="")


def note(state_dir: Path | None, message: str) -> None:
    """Record a fail-open path, so a guard that stopped running is visible. Never raises."""
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    log_dir = state_dir if state_dir is not None else Path(tempfile.gettempdir())
    try:
        with (log_dir / LOG_FILE_NAME).open("a") as handle:
            handle.write(f"{stamp} {message}\n")
    except OSError:
        pass


def _first_line(text: str) -> str:
    return text.strip().splitlines()[0] if text.strip() else ""


def run_script(
    script: str, stdin_text: str, context: DispatchContext
) -> subprocess.CompletedProcess[str] | None:
    """Run one script from ``context.scripts_dir`` under bash, or return None (logged) when it
    could not start."""
    environ = {
        key: value
        for key, value in context.environ.items()
        if key not in _SHELL_STARTUP_VARIABLES
    }
    try:
        return subprocess.run(
            ["/bin/bash", str(context.scripts_dir / script)],
            input=stdin_text,
            capture_output=True,
            text=True,
            env=environ,
        )
    except OSError as error:
        note(context.state_dir, f"{script} could not start: {error!r}; failing open")
        return None


def _note_failed_exit(
    script: str, result: subprocess.CompletedProcess[str], context: DispatchContext
) -> None:
    note(
        context.state_dir,
        f"{script} exited {result.returncode}: {_first_line(result.stderr)}; failing open",
    )


def guard_payload(
    tool_name: str, tool_input: Mapping[str, object]
) -> dict[str, object]:
    """The payload the scripts parse: a shell call as claude's ``Bash``, any other tool as grok named it."""
    if tool_name != SHELL_TOOL_NAME:
        return {"tool_name": tool_name, "tool_input": dict(tool_input)}
    block_until_ms = tool_input.get("block_until_ms")
    is_background = (
        isinstance(block_until_ms, (int, float))
        and not isinstance(block_until_ms, bool)
        and block_until_ms < MIN_FOREGROUND_BLOCK_UNTIL_MS
    )
    return {
        "tool_name": CLAUDE_SHELL_TOOL_NAME,
        "tool_input": {
            "command": tool_input.get("command"),
            "run_in_background": is_background,
        },
    }


def first_refusal(payload_json: str, context: DispatchContext) -> str | None:
    """The reason the first refusing guard gives, or None when every guard lets the call through."""
    for script in GUARD_SCRIPTS:
        result = run_script(script, payload_json, context)
        if result is None:
            continue
        if result.returncode == 2:
            return result.stderr.strip() or DEFAULT_REFUSAL
        if result.returncode != 0:
            _note_failed_exit(script, result, context)
    return None


def step_nudge(payload_json: str, context: DispatchContext) -> str | None:
    """The require-a-step reminder for this call, or None."""
    result = run_script(STEP_NUDGE_SCRIPT, payload_json, context)
    if result is None:
        return None
    if result.returncode != 0:
        _note_failed_exit(STEP_NUDGE_SCRIPT, result, context)
        return None
    if not result.stdout.strip():
        return None
    try:
        text = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
    except (ValueError, KeyError, TypeError) as error:
        note(context.state_dir, f"{STEP_NUDGE_SCRIPT} printed no reminder: {error!r}")
        return None
    return text.strip() if isinstance(text, str) and text.strip() else None


def claim_open_steps_reminder(
    session_id: object, context: DispatchContext
) -> str | None:
    """The open-steps reminder when ``user-prompt-submit`` recorded a turn of ``session_id`` that has
    had no allowed call yet. Claiming moves the record aside, so racing calls deliver it once."""
    if context.state_dir is None or not isinstance(session_id, str):
        return None
    pending = context.state_dir / TURN_STAMP_FILE_NAME
    try:
        stamp = json.loads(pending.read_text())
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        note(context.state_dir, f"could not read {TURN_STAMP_FILE_NAME}: {error!r}")
        return None
    if not isinstance(stamp, dict) or stamp.get("sessionId") != session_id:
        return None
    try:
        os.replace(pending, context.state_dir / DELIVERED_TURN_STAMP_FILE_NAME)
    except FileNotFoundError:
        return None
    result = run_script(OPEN_STEPS_REMINDER_SCRIPT, "", context)
    if result is None:
        return None
    if result.returncode != 0:
        _note_failed_exit(OPEN_STEPS_REMINDER_SCRIPT, result, context)
        return None
    return result.stdout.strip() or None


def record_refusal(
    payload: Mapping[str, object], reason: str, context: DispatchContext
) -> None:
    """Append the refused call, by the session and call ids grok gave, to ``REFUSALS_FILE_NAME``."""
    if context.state_dir is None:
        return
    session_id = payload.get("session_id")
    tool_use_id = payload.get("tool_use_id")
    if not isinstance(session_id, str) or not isinstance(tool_use_id, str):
        note(
            context.state_dir,
            "a refused call with no session or call id; its refusal is not recorded",
        )
        return
    line = json.dumps(
        {"session_id": session_id, "tool_use_id": tool_use_id, "reason": reason}
    )
    try:
        with (context.state_dir / REFUSALS_FILE_NAME).open("a") as handle:
            handle.write(line + "\n")
    except OSError as error:
        note(
            context.state_dir,
            f"could not record the refusal of {tool_use_id}: {error!r}",
        )


def refuse(
    payload: Mapping[str, object], reason: str, context: DispatchContext
) -> HookReply:
    record_refusal(payload, reason, context)
    return deny_reply(reason)


def deny_reply(reason: str) -> HookReply:
    decision = {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": reason,
    }
    return HookReply(
        exit_code=2,
        stdout=json.dumps({"hookSpecificOutput": decision}),
        stderr=reason + "\n",
    )


def allow_reply(
    updated_input: dict[str, object] | None, notes_for_the_model: Sequence[str]
) -> HookReply:
    hook_output: dict[str, object] = {"hookEventName": "PreToolUse"}
    if updated_input is not None:
        hook_output["updatedInput"] = updated_input
    if notes_for_the_model:
        hook_output["additionalContext"] = "\n\n".join(notes_for_the_model)
    if len(hook_output) == 1:
        return ALLOW
    return HookReply(
        exit_code=0, stdout=json.dumps({"hookSpecificOutput": hook_output}), stderr=""
    )


def handle_pre_tool_use(
    payload: Mapping[str, object], context: DispatchContext
) -> HookReply:
    tool_name = payload.get("tool_name")
    tool_input = payload.get("tool_input")
    if not isinstance(tool_name, str) or not isinstance(tool_input, dict):
        note(
            context.state_dir,
            f"no tool in the payload (keys: {', '.join(sorted(payload))}); allowing the call",
        )
        return ALLOW
    command = tool_input.get("command")
    is_shell_call = tool_name == SHELL_TOOL_NAME
    if is_shell_call and (not isinstance(command, str) or not command):
        note(
            context.state_dir, f"a {SHELL_TOOL_NAME} call with no command; allowing it"
        )
        return ALLOW
    if is_shell_call and payload.get("toolInputTruncated") is True:
        return refuse(payload, TRUNCATED_COMMAND_REFUSAL, context)
    payload_json = json.dumps(guard_payload(tool_name, tool_input))
    refusal = first_refusal(payload_json, context)
    if refusal is not None:
        return refuse(payload, refusal, context)
    reminders = [
        claim_open_steps_reminder(payload.get("session_id"), context),
        step_nudge(payload_json, context),
    ]
    updated_input = (
        {
            **tool_input,
            "command": agent_rewrite_bash_command.build_rewritten_command(command),
        }
        if is_shell_call and isinstance(command, str)
        else None
    )
    return allow_reply(updated_input, [text for text in reminders if text is not None])


def handle_user_prompt_submit(
    payload: Mapping[str, object], context: DispatchContext
) -> HookReply:
    """Record the turn a root session's prompt opens; a subagent's or a nested grok's is not its turn."""
    session_id = payload.get("session_id")
    if (
        payload.get("subagentType")
        or context.environ.get(NESTED_GROK_ENVIRONMENT_VARIABLE)
        or not isinstance(session_id, str)
        or context.state_dir is None
    ):
        return ALLOW
    stamp = json.dumps({"sessionId": session_id, "promptId": payload.get("promptId")})
    pending = context.state_dir / TURN_STAMP_FILE_NAME
    staging = pending.with_name(f"{pending.name}.{os.getpid()}.tmp")
    try:
        staging.write_text(stamp)
        os.replace(staging, pending)
    except OSError as error:
        note(context.state_dir, f"could not record the turn: {error!r}")
    return ALLOW


def run_hook(
    argv: Sequence[str], stdin: IO[str], context: DispatchContext
) -> HookReply:
    command = argv[0] if argv else ""
    if command not in (PRE_TOOL_USE_COMMAND, USER_PROMPT_SUBMIT_COMMAND):
        note(context.state_dir, f"unknown hook command {command!r}; allowing the call")
        return ALLOW
    raw = stdin.read()
    try:
        payload = json.loads(raw)
    except ValueError:
        payload = None
    if not isinstance(payload, dict):
        note(
            context.state_dir,
            f"the hook input is not a JSON object ({len(raw)} bytes); allowing the call",
        )
        return ALLOW
    if command == PRE_TOOL_USE_COMMAND:
        return handle_pre_tool_use(payload, context)
    return handle_user_prompt_submit(payload, context)


def main(
    argv: Sequence[str],
    stdin: IO[str],
    stdout: IO[str],
    stderr: IO[str],
    environ: Mapping[str, str],
) -> int:
    state_dir = environ.get("MNGR_AGENT_STATE_DIR")
    context = DispatchContext(
        scripts_dir=SCRIPTS_DIR,
        state_dir=Path(state_dir) if state_dir else None,
        environ=environ,
    )
    # The hook sits in front of every tool call: whatever goes wrong, the call goes ahead.
    try:
        reply = run_hook(argv, stdin, context)
    except Exception as error:
        note(
            context.state_dir, f"{' '.join(argv)} failed: {error!r}; allowing the call"
        )
        return 0
    stdout.write(reply.stdout)
    stderr.write(reply.stderr)
    return reply.exit_code
