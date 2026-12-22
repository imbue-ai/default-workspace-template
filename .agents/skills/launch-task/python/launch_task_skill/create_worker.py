"""Worker-creation driver for the launch-task family of skills.

The dispatch contract this script carries is *level-agnostic*: "lead" and
"worker" are roles in a single dispatch, not fixed positions in a hierarchy.
Any agent that runs ``launch`` and polls for a report is a lead -- a chat agent
at the top, or a worker that dispatches work of its own. Nothing here depends
on which level the launching agent sits at, so a worker launches a sub-worker
with exactly the commands a chat agent uses.

Four stamps in the task file's frontmatter make that work without any path or
address being re-derived downstream:

``lead_agent``
    The launching agent's chat id (``MINDS_CHAT_ID``, else its own
    ``MNGR_AGENT_ID``, which is the chat's id for a chat's first agent and for
    every worker). The same id is attached to the worker's agent as a
    ``--label lead_agent=<id>``, so a lead can find its own workers -- and its
    workers' workers -- in ``mngr list`` without consulting any task file. A
    chat id, not an agent id or a name: a switch to another account can hand a
    chat to a new agent, and a rename changes its mngr name, and neither may
    orphan the workers beneath it mid-dispatch.

``lead_agent_id``
    The launching agent's own id (``MNGR_AGENT_ID``), stamped and labelled
    beside ``lead_agent``: the agent whose transcript holds the dispatch, and,
    since every recurrence of a recurring chat is the same chat, the
    recurrence a worker belongs to.

``lead_work_dir``
    The launching agent's own checkout (``MNGR_AGENT_WORK_DIR``), where the
    worker writes its report. A worker's worktree hangs off the same repo, so
    its lead's checkout is a plain local path for it whether that lead is a
    chat agent or a worker one level up.

``task_file``
    The task file's own path, relative to the repo root. The worker receives
    the task file as its message and reads that exact path back out of it, so
    it never has to guess where its task file landed. Exact paths are what
    keep nesting unambiguous: two levels of dispatch can use the same
    directory names without colliding.

A further label, ``runtime_dir=<repo-relative runtime dir>``, records where the
worker's task file and reports live, so ``destroy`` can carry a descendant's
runtime dir upward without opening any task file.

Seven subcommands cover the lead-side lifecycle, and one (``report``) the
worker side:

``launch``
    Runs the worker-creation lifecycle synchronously (``mngr create``, which
    also copies the runtime dir in, then the task message) and returns. Callers
    run this in the *foreground* so a failed launch surfaces immediately rather
    than as a delayed background notification.

``await``
    Reads the ``finish_report_path`` field from the task file's frontmatter and
    blocks until that file appears, prints its contents to stdout, moves the
    report into ``<dir>/consumed/`` under a timestamped name, and returns 0. It
    also watches the ``milestones/`` directory beside that file, where a worker
    drops non-blocking milestone reports: one with no same-named entry in
    ``consumed/`` ends the poll the same way (contents on stdout, exit 0), is
    archived under its own name, and its path is named on stderr.
    ``report.md`` wins when both are present. A final report (``type: status``)
    is followed by a note on stderr naming where the lead reads how to handle
    it. On timeout it returns non-zero so
    the caller drops into the liveness diagnosis described in
    ``.agents/shared/references/lead-proxy.md``. Callers run this through
    ``system/scripts/workspace_bare_scripts/run_in_background.py --waiter`` and then **end the turn**: when it
    exits, what it printed arrives in the caller's chat as a message that wakes
    the agent, on every harness, so sleeping against it only adds the gap
    between the report landing and the sleep expiring (see the "Never sleep on
    a worker" section of ``lead-proxy.md``). Re-invoke it once per gate cycle. The archive step is what
    makes re-invocation safe: ``launch`` refuses to start while anything sits at
    ``finish_report_path`` (or an unconsumed milestone beside it), so a relaunch
    after a gate would otherwise trip that guard until the lead moved the file
    aside by hand. Deciding answer-vs-escalate and merging remain lead judgment
    and stay in ``lead-proxy.md``.

``report``
    The worker side of the same contract: writes ``report.md`` beside the task
    file's ``finish_report_path`` in the *worker's own* tree and copies it to
    the same relative path under the lead's ``lead_work_dir``. A worker never
    re-derives the destination or the fallback in prose; it calls this and gets
    either a delivery or a loud failure.

``launch-sync``
    The blocking one-call path for non-interactive callers (services): launch,
    wait for the report in the *foreground*, emit a structured-result JSON
    object (``timed_out`` plus the report ``type``/``name``/``body`` and the
    worker ``branch``), and destroy the worker. ``--result-json`` also writes
    that JSON to a caller-named file as the machine-readable contract.
    ``--keep-agent`` skips the destroy; a timeout never destroys (the report may
    still be coming).

``reply``
    Sends the lead's answer to a worker's gate (or any nudge) to the worker's
    chat, through the chat app (``workspace_bare_scripts.message_chat``), addressed
    by the ``worker_chat_id`` that ``launch`` stamped into the task file. The
    send revives a worker that is not running: one ``stop`` stopped, one that
    crashed, and one the OOM daemon shed. Once the message is delivered, an
    ``archived_at`` label ``stop`` set is blanked, so a later crash of a worker
    ``stop`` had stopped is restarted like any other.

``destroy``
    Destroys the worker agent and, by default, every worker underneath it (the
    agents whose ``lead_agent`` chain reaches it), deepest first. Before each
    agent goes, the runtime dirs of the workers *it* dispatched are pulled out
    of its worktree into the caller's tree at the same repo-relative paths, so
    the task files and consumed reports of the whole subtree survive.
    Unmerged commits and a dirty worktree are printed as a warning. Worker
    branches (``mngr/<name>`` by default, or whatever ``--branch`` resolved
    to) survive unless ``--delete-branches`` is passed, which deletes only a
    branch mngr created, and refuses (exit 2) before destroying anything
    while any destroyed agent's branch holds commits that neither HEAD nor
    any other local branch has -- a pre-existing branch mngr would keep
    included, since the listing cannot tell the two apart
    (``--discard-unmerged`` overrides it); mngr
    preserves each destroyed agent's transcript under
    ``$MNGR_HOST_DIR/preserved/``. One outcome line per agent goes to stderr;
    otherwise the exit code is non-zero if any agent failed.
    ``--no-recursive`` destroys the one agent and names each descendant it
    leaves behind.

``switch-account``
    Moves a worker to another signed-in account, the lead's own by default,
    through the chat app's switch route: in place when the account is on the
    worker's own lane, else onto a new agent of the same chat, built from the
    worker template in the same worktree. Its chat id, which the task file
    names, stays the same either way. Waits until the switch has landed or
    failed.

``stop``
    Stops the worker agent and, by default, its whole subtree (children first)
    with ``mngr stop --archive``: processes go, worktrees and branches stay,
    and the ``archived_at`` label marks each one as stopped on purpose rather
    than crashed. This is what a lead does with a worker that failed. Each
    worker's ``run_in_background.py`` commands end first, their markers kept,
    so no report starts the archived worker again.
    ``--no-recursive`` stops the one agent. ``reply`` brings a stopped worker
    back.

The ``launch`` / ``await`` / ``launch-sync`` subcommands take the same
``--task-file``: ``launch`` sends it to the worker, and ``await`` /
``launch-sync`` read its ``finish_report_path`` to learn what to wait for.
Putting the wait target in frontmatter (rather than deriving a fixed path) keeps
the contract data-driven, so future flows can point the wait at a different
report without a code change.

The caller is responsible for writing the task file (with whatever YAML
frontmatter the worker template requires) and for placing it -- and any
gitignored auxiliary state -- under ``data/.tasks/<feature>/<slug>/`` before
calling ``launch``. This script orchestrates the lifecycle commands; it does
not compose task content.

Ticket bookkeeping (``tk create`` / ``tk start`` / ``tk close``) is the
caller's responsibility -- it lives in the calling skill's prose so each
flow can shape the ticket title, type, and acceptance criteria itself.

When the worker needs gitignored auxiliary state (scripts, sample data)
that lives outside the runtime dir, the caller declares it in the task
frontmatter with a ``source_artifacts_dir`` key; launch reads that key
and syncs the directory alongside the runtime dir -- no extra CLI flag.

Launch lifecycle commands:

    mngr create <NAME> -t <TEMPLATE> --label agent_created=true
                                     --label lead_agent=<LEAD_ID>
                                     --label lead_agent_id=<LAUNCHING_AGENT_ID>   (run inside an agent)
                                     --label runtime_dir=<RUNTIME_DIR>
                                     --format jsonl   (its ``created`` event names the worker's id)
                                     --extra-provision-command
                                       "mkdir -p <RUNTIME_DIR> && cp -a <LEAD_CHECKOUT>/<RUNTIME_DIR>/. <RUNTIME_DIR>/"
                                     (and one more for <ARTIFACTS_DIR>, when frontmatter declares it)
    message_chat.send(<WORKER_ID>, <the TASK_FILE's text>)

The runtime dir travels as a provisioning command of the create itself, which
mngr runs in the worker's new worktree before it starts the agent: every
worktree in a dispatch hangs off one repo on one host, so the lead's checkout
is a local path there.

The task message goes through the chat app by the worker's id rather than
through ``mngr message`` by its name: a chat is addressed by id (a rename
changes the name; see ``docs/system/blueprint/chat-agent-split/``), and the
script falls back to ``mngr message`` itself when the chat app cannot take the
message. The id is read back from the create's ``created`` event and stamped
into the task frontmatter as ``worker_chat_id`` (a new worker's agent id is its
chat's id) so ``reply`` can address the worker later without a lookup, and
still reaches it once a switch has moved the chat to another agent.

Report delivery (the worker's side, run by ``report``) needs no agent command
at all -- every worktree in a dispatch hangs off one repo on one host, so the
lead's checkout is a local path:

    cp <REPORT_DIR>/report.md <LEAD_WORK_DIR>/<FINISH_REPORT_PATH>
    mngr list --format jsonl --on-error continue    (fallback resolution only)

Teardown commands (``destroy`` and ``stop``; the subtree comes from one
``mngr list``):

    mngr rsync   <NAME>:data/.tasks/ ./data/.tasks/ --uncommitted-changes=clobber
                 -- --update --exclude=/<NAME's own runtime dir under data/.tasks>
                 (once per destroyed agent, pulling its workers' runtime dirs out)
    mngr destroy <NAME> --force [-b]     (``-b`` only with ``--delete-branches``)
    mngr stop    <NAME> --archive

``mngr rsync`` takes ``SOURCE DESTINATION``: for the teardown pull, the
``<NAME>:<PATH>`` agent endpoint first, repo-relative so mngr resolves it
against the worker's workdir, then the local destination. The trailing slash on
both ends makes rsync copy directory *contents* into the destination.

Every path a dispatch copies, in either direction, sits under ``data/``, and
``launch`` refuses a source that does not (``_sync_path_refusal``): ``data/``
is gitignored, so there is nothing tracked at either destination for a copy to
overwrite. That boundary is also what makes the pull's
``--uncommitted-changes=clobber`` right rather than merely convenient; see
``rsync_dir_from``.

Why the task still goes as a message *after* the create (instead of using
``mngr create --message-file``): it is addressed through the chat app by the
worker's id, which only the create's ``created`` event names, and that id is
stamped into the task text the worker receives.

Common-transcript flush: right before sending the task message we invoke the
lead's own ``common_transcript.sh --single-pass`` converter (when present).
This guarantees the worker's first ``mngr transcript <lead>`` read includes
every turn up through the handoff -- the converter normally polls on a 5s
interval, which races with worker startup. It only freshens through the
handoff moment; later lead turns won't appear until the poller catches up,
which is fine for the anchored-lookup pattern (workers locate quotes the
lead already pasted into the task body).
"""

from __future__ import annotations

import argparse
import datetime
import functools
import http.client
import io
import json
import os
import re
import shlex
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path
from typing import Callable, Mapping, NamedTuple, Sequence, TextIO

import yaml
from chat_background_tasks import listing, markers
from workspace_bare_scripts import message_chat

_COMMON_TRANSCRIPT_REL = Path("commands/common_transcript.sh")

_LEAD_AGENT_FIELD = "lead_agent"
# The launching agent itself, beside its chat in ``lead_agent``: the agent whose transcript holds the dispatch.
_LEAD_AGENT_ID_FIELD = "lead_agent_id"
_LEAD_WORK_DIR_FIELD = "lead_work_dir"
_WORKER_CHAT_ID_FIELD = "worker_chat_id"
# CLEANUP: the field launches wrote before ``worker_chat_id``, read when a task file has no
# ``worker_chat_id``; drop it once no workspace has a dispatch from before that rename in flight.
_LEGACY_WORKER_AGENT_ID_FIELD = "worker_agent_id"
# Stamped by ``launch`` once the task message reached the worker, naming the chat it
# reached; until it names the worker's own chat, ``await`` never reads it as idle.
_TASK_SENT_TO_FIELD = "task_sent_to"

_DEFAULT_TIMEOUT = "30m"
_DEFAULT_POLL_INTERVAL = "5s"

# Distinct exit code for an await that timed out without the report appearing,
# matching coreutils ``timeout``'s convention so the prose's mental model
# carries over.
AWAIT_TIMEOUT_RC = 124
# Distinct exit code for an await its own caller ended, through ``should_stop``:
# nothing waits on the worker any more, so there is no report and nothing to
# diagnose.
AWAIT_STOPPED_RC = 77
# Distinct exit code for an await that stopped early because the worker's own
# agent was shed by the OOM daemon (so it will never report until revived).
# Separate from the timeout code so the lead can tell "paused for memory" apart
# from "still running, just slow".
_AWAIT_SHED_RC = 75
# Distinct exit code for an await that stopped early because the worker's agent
# went idle (ended its turn, and is no longer busy) without the report ever
# appearing -- a finished or stalled worker whose delivery failed will never
# report, so waiting out the full timeout only hides the problem. The message
# points at the worker's own worktree, where an undelivered report usually sits.
_AWAIT_IDLE_RC = 76
# Consecutive idle observations required before concluding the worker ended its
# turn without reporting. Multiple observations (spaced by the poll interval)
# absorb the race where the worker is mid-delivery: the report file is checked
# first on every loop, so a delivered report always wins.
_IDLE_POLLS_BEFORE_GIVING_UP = 3


class WorkerBranchUnknownError(ValueError):
    """Raised when mngr cannot tell us which branch the worker ended up on."""


# What mngr accepts as an agent name (``SafeName``): alphanumeric, with dashes and
# underscores allowed in the middle. Re-stated here because the name is
# interpolated into a CEL filter string below, where a quote would silently
# reshape the expression rather than fail -- and the failure it produces ("mngr
# reports no agent named ...") reads as "the worker is gone" and destroys it.
_MNGR_SAFE_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]*[a-zA-Z0-9]$|^[a-zA-Z0-9]$")


def _describe_list_errors(payload: object) -> str:
    """Render an ``mngr ls`` payload's ``errors`` channel as a trailing clause.

    Empty when the listing reported none, so the caller's message reads as a
    plain sentence in the ordinary case.
    """
    if not isinstance(payload, dict):
        return ""
    errors = payload.get("errors")
    if not isinstance(errors, list) or not errors:
        return ""
    return f" (the listing also reported provider errors: {errors!r})"


def read_worker_branch(name: str, runner: Runner) -> str:
    """Ask mngr which branch the worker's work_dir is actually on.

    Observed, not predicted: the answer is the agent's ``initial_branch`` field,
    which mngr reads back from the work_dir and populates whether it created the
    branch or checked out one that already existed -- including the
    ``--branch <existing>`` case this script's callers use. Parsing the
    ``--branch`` spec here instead would restate mngr's own resolution rules.

    ``launch-sync`` publishes this as the ref its callers merge from, so a wrong
    answer sends them at a branch the worker never committed to. Raising is
    therefore better than guessing.
    """
    if not _MNGR_SAFE_NAME_RE.match(name):
        # The filter below embeds the name in a quoted CEL string, where a quote
        # or a backslash reshapes the expression instead of failing it -- and the
        # empty listing that follows is indistinguishable from "the worker is
        # gone", which is the branch that destroys the worker.
        raise WorkerBranchUnknownError(
            f"{name!r} is not a name mngr can have given an agent (alphanumeric, with dashes "
            "and underscores allowed in the middle), so it cannot be looked up"
        )
    result = runner.run(
        [
            "mngr",
            "ls",
            "--include",
            f'name == "{name}"',
            "--format",
            "json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    # Deliberately not gated on the exit code. `mngr ls` writes the whole
    # ``{"agents": [...], "errors": [...]}`` payload to stdout and only then exits
    # non-zero if *any* configured provider was unreachable or unauthenticated
    # (see ``_exit_code_for_list_errors`` in mngr's cli/list.py; listing runs under
    # ErrorBehavior.CONTINUE). A modal provider with no credentials, or an SSH host
    # that is down, has nothing to do with the local worker -- but it would make a
    # return-code check destroy a worker that is sitting in the payload it just
    # printed. The answer is in the payload; the errors channel is what says
    # whether an empty one means "gone" or "could not look".
    payload_text = getattr(result, "stdout", "") or ""
    try:
        payload = json.loads(payload_text)
        agents = payload["agents"]
    except (ValueError, KeyError, TypeError) as e:
        # A genuinely failed `mngr ls` lands here rather than above: it leaves
        # stdout empty, so this is where its exit code and stderr are the evidence.
        raise WorkerBranchUnknownError(
            f"could not parse `mngr ls` output for {name!r} "
            f"(exit {getattr(result, 'returncode', 0)}): {e}; "
            f"stderr: {getattr(result, 'stderr', '')!r}"
        ) from e
    if not agents:
        raise WorkerBranchUnknownError(
            f"mngr reports no agent named {name!r}{_describe_list_errors(payload)}"
        )
    branch = agents[0].get("initial_branch")
    if not branch:
        raise WorkerBranchUnknownError(
            f"mngr reports no branch for agent {name!r}; it may not have a git work_dir"
        )
    return str(branch)


def _normalize_dir(value: str) -> str:
    """Return ``value`` with exactly one trailing slash."""
    return value.rstrip("/") + "/"


def _parse_duration(value: str) -> float:
    """Parse a duration like ``30m``, ``90s``, ``1h``, or a bare integer (seconds).

    Mirrors the ``timeout 30m`` idiom the lead-proxy prose used before this was
    a script, so the same values keep working.
    """
    text = value.strip().lower()
    if not text:
        raise argparse.ArgumentTypeError("duration must not be empty")
    units = {"s": 1, "m": 60, "h": 3600}
    unit = units.get(text[-1])
    number = text[:-1] if unit is not None else text
    multiplier = unit if unit is not None else 1
    try:
        magnitude = float(number)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"invalid duration {value!r}; use e.g. '30m', '90s', '1h', or seconds"
        )
    if magnitude <= 0:
        raise argparse.ArgumentTypeError(f"duration must be positive: {value!r}")
    return magnitude * multiplier


def _split_frontmatter(text: str) -> tuple[dict[str, object] | None, str]:
    """Split leading YAML frontmatter from the body.

    Returns ``(frontmatter, body)``. ``frontmatter`` is ``None`` when there is no
    leading ``---`` fence, the closing fence is missing, or the parsed YAML is not
    a mapping; otherwise it is the parsed mapping. ``body`` is the text below the
    closing fence (``""`` when there is no fence). Raises ``yaml.YAMLError`` when a
    fenced block contains invalid YAML -- callers decide whether to surface that
    (an authoring bug in a deterministic input) or swallow it (tolerant parsing of
    agent-authored runtime output). The shared scan/parse for both callers.
    """
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None, ""
    try:
        end_idx = lines.index("---", 1)
    except ValueError:
        return None, ""
    frontmatter = yaml.safe_load("\n".join(lines[1:end_idx]))
    body = "\n".join(lines[end_idx + 1 :]).strip("\n")
    if not isinstance(frontmatter, dict):
        return None, body
    return frontmatter, body


def _read_frontmatter_field(task_file: Path, key: str) -> str | None:
    """Return the string value of frontmatter ``key``, or ``None`` if absent.

    Returns ``None`` when the file has no frontmatter block (no leading ``---``)
    or the key is missing -- full schema validation is the worker's job
    (``parse_task_frontmatter.py``); here we pull out one key at a time.

    Raises ``ValueError`` when the frontmatter is genuinely malformed -- a
    present block whose body is invalid YAML, or a key present but not a
    non-empty string. A broken frontmatter block is an authoring bug in the
    task file, so we surface it (with the original parse error chained) rather
    than silently degrading it to "field absent" and launching the worker with
    the wrong inputs.
    """
    try:
        frontmatter, _body = _split_frontmatter(task_file.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ValueError(
            f"{task_file}: frontmatter block is present but contains invalid YAML"
        ) from exc
    if frontmatter is None:
        return None
    value = frontmatter.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not value:
        raise ValueError(f"frontmatter.{key} must be a non-empty string")
    return value


def _read_source_artifacts_dir(task_file: Path) -> Path | None:
    """Return the optional ``source_artifacts_dir`` declared in the task
    frontmatter, or ``None`` when absent.

    The caller sets this key when the worker needs gitignored auxiliary state
    that lives outside the runtime dir; launch syncs that directory alongside
    the runtime dir.
    """
    value = _read_frontmatter_field(task_file, "source_artifacts_dir")
    return Path(value) if value is not None else None


def _read_finish_report_path(task_file: Path) -> Path:
    """Return the ``finish_report_path`` the worker writes its report to.

    This is the file ``await`` polls for. Required: raises ``ValueError`` if
    the key is absent (or present but not a non-empty string).
    """
    value = _read_frontmatter_field(task_file, "finish_report_path")
    if value is None:
        raise ValueError("frontmatter is missing required field `finish_report_path`")
    return Path(value)


def _set_frontmatter_field(text: str, key: str, value: str) -> str:
    """Return ``text`` with frontmatter ``key`` set to ``value``.

    Replaces the existing ``key:`` line in place (preserving the rest of the
    file verbatim) or, if absent, inserts it just after the opening ``---``.
    Returns ``text`` unchanged when there is no frontmatter block.
    """
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        return text
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end is None:
        return text
    for i in range(1, end):
        if lines[i].split(":", 1)[0].strip() == key:
            lines[i] = f"{key}: {value}"
            return "\n".join(lines)
    lines.insert(1, f"{key}: {value}")
    return "\n".join(lines)


class _LeadResolution(NamedTuple):
    """The outcome of resolving (and stamping) the lead in a task file.

    Exactly one of ``lead_id`` and ``exit_code`` carries the answer:
    ``exit_code`` is set when the lead could not be resolved at all (launch must
    abort with it), and ``lead_id`` is set when it could, with ``lead_agent_id``
    beside it. Both are ``None`` in the one benign case
    where there is nothing to stamp and nothing to fail on -- a task file with
    no frontmatter block at all, which launch tolerates (schema validation is
    the worker's job) and which simply yields no lead label.
    """

    lead_id: str | None
    exit_code: int | None
    # The launching agent's own id (``MNGR_AGENT_ID``), stamped beside the chat; None outside an agent.
    lead_agent_id: str | None = None


def _ensure_lead_agent(task_file: Path) -> _LeadResolution:
    """Stamp the launching agent's chat, and its work dir, as the report recipient in the task file.

    The agent running ``launch`` *is* the lead that polls for the worker's
    report, so its own chat id (``_own_chat_id``) is the authoritative
    ``lead_agent`` -- we fill it in (overwriting whatever the file holds) from
    the environment rather than trusting the task file. That frees task-file
    authors from setting the field at all and eliminates a silent-failure class:
    a literal, unexpanded ``$MNGR_AGENT_ID`` (or a stale/omitted value) used to
    leave the worker with no valid address, so its report never reached the
    lead and the lead's poll waited forever.

    The chat id, not the agent's id or name: a user can rename the lead's chat
    mid-task, which changes its mngr name, and a switch to another account can
    hand the chat to a new agent, which changes the agent's id; the chat id
    survives both. The field keeps its ``lead_agent`` key so older workers and
    task files still parse.

    ``lead_work_dir`` (``MNGR_AGENT_WORK_DIR``, the lead's own checkout) is what
    the worker writes its report into: the worker's worktree hangs off the same
    repo, so the lead's work dir is a plain local path for it. Stamped only when
    the environment names it; a worker without it falls back to the repo's main
    worktree, which is the lead's work dir for every chat agent.

    ``lead_agent_id`` (``MNGR_AGENT_ID``, the launching agent itself) is stamped
    beside the chat whenever the environment names it: the agent whose
    transcript holds the dispatch, and which of the chat's agents the worker
    belongs to.

    When neither ``MINDS_CHAT_ID`` nor ``MNGR_AGENT_ID`` is set -- i.e. ``launch``
    is running outside an mngr agent, as in a manual invocation or a test -- the file's existing value
    is used as a fallback; an unresolved value (missing, blank, or an unexpanded
    ``$...``) in that case is fatal (exit 2) rather than launching an
    unaddressable worker.

    Returns the resolved lead's id, which launch also attaches to the worker as
    a ``lead_agent`` label -- the launcher resolves it once, and the task file,
    the label and the dispatch tree all key on the same durable value -- and the
    ``lead_agent_id`` it stamped, which launch labels beside it. On
    unrecoverable misconfiguration the returned ``exit_code`` is ``2`` instead.
    """
    text = task_file.read_text(encoding="utf-8")
    # Invalid frontmatter YAML has already raised in launch's preflight
    # (``_read_source_artifacts_dir``), so any error here is a genuine bug and
    # is allowed to propagate.
    frontmatter, _body = _split_frontmatter(text)
    if frontmatter is None:
        return _LeadResolution(lead_id=None, exit_code=None)
    current = frontmatter.get(_LEAD_AGENT_FIELD)
    stamped = text
    lead_work_dir = os.environ.get("MNGR_AGENT_WORK_DIR")
    if lead_work_dir and frontmatter.get(_LEAD_WORK_DIR_FIELD) != lead_work_dir:
        stamped = _set_frontmatter_field(stamped, _LEAD_WORK_DIR_FIELD, lead_work_dir)
        print(
            f"create_worker: set {_LEAD_WORK_DIR_FIELD} to {lead_work_dir!r}",
            file=sys.stderr,
        )
    lead_id = _own_chat_id()
    if lead_id and current != lead_id:
        stamped = _set_frontmatter_field(stamped, _LEAD_AGENT_FIELD, lead_id)
        print(
            f"create_worker: set {_LEAD_AGENT_FIELD} to {lead_id!r} (was {current!r})",
            file=sys.stderr,
        )
    lead_agent_id = os.environ.get("MNGR_AGENT_ID") or None
    if lead_agent_id and frontmatter.get(_LEAD_AGENT_ID_FIELD) != lead_agent_id:
        stamped = _set_frontmatter_field(stamped, _LEAD_AGENT_ID_FIELD, lead_agent_id)
    if stamped != text:
        _write_task_file(task_file, stamped)
    if lead_id:
        return _LeadResolution(
            lead_id=lead_id, exit_code=None, lead_agent_id=lead_agent_id
        )
    # No launcher identity in the environment: fall back to the file's own value.
    if isinstance(current, str) and current.strip() and "$" not in current:
        return _LeadResolution(lead_id=current, exit_code=None)
    print(
        f"create_worker: {_LEAD_AGENT_FIELD} is unresolved "
        f"({current!r}) and neither MINDS_CHAT_ID nor MNGR_AGENT_ID is set -- the worker would have no "
        "address to send its report to.",
        file=sys.stderr,
    )
    return _LeadResolution(lead_id=None, exit_code=2)


def _create_events(create_stdout: str) -> list[dict[str, object]]:
    """The events ``mngr create --format jsonl`` printed, one JSON object a line."""
    events: list[dict[str, object]] = []
    for line in create_stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            events.append(event)
    return events


def _created_agent_id(create_stdout: str) -> str | None:
    """The worker's agent id from ``mngr create --format jsonl``'s ``created`` event, or None."""
    for event in _create_events(create_stdout):
        if event.get("event") == "created":
            agent_id = event.get("agent_id")
            if isinstance(agent_id, str) and agent_id:
                return agent_id
    return None


# The ``error_class`` of the ``error`` event a failed ``mngr create --format
# jsonl`` prints when the name is taken: mngr's exception class of that name.
_DUPLICATE_NAME_ERROR_CLASS = "DuplicateAgentNameError"


def _create_error_classes(create_stdout: str) -> set[str]:
    """The ``error_class`` of every ``error`` event a failed create printed."""
    return {
        error_class
        for event in _create_events(create_stdout)
        if event.get("event") == "error"
        and isinstance(error_class := event.get("error_class"), str)
    }


def _write_task_file(task_file: Path, text: str) -> None:
    """Replace the task file in one step: an ``await`` reads it on every poll, possibly
    while ``launch`` is stamping it, and must never see it half written."""
    staged = task_file.with_name(f".{task_file.name}.{os.getpid()}.tmp")
    try:
        staged.write_text(text, encoding="utf-8")
        os.replace(staged, task_file)
    except BaseException:
        # The runtime dir is copied into the worker, so a stray staged copy would travel with it.
        staged.unlink(missing_ok=True)
        raise


def _stamp_frontmatter_field(task_file: Path, key: str, value: str) -> None:
    text = task_file.read_text(encoding="utf-8")
    _write_task_file(task_file, _set_frontmatter_field(text, key, value))


class Runner:
    """Indirection over the commands this script runs and the messages it sends.

    The default implementation calls ``subprocess.run`` and the chat messenger
    directly. Tests inject a recording stub instead.
    """

    def run(self, argv: Sequence[str], **kwargs):
        return subprocess.run(list(argv), **kwargs)

    def send_message(self, chat_id: str, text: str) -> int:
        """Send ``text`` to the chat; returns the messenger's exit code (``mngr message``'s codes)."""
        return message_chat.send(chat_id, text)

    def tracked_agents(self) -> tuple[Mapping[str, object], ...] | None:
        """Every agent as the chat app already lists it, with no discovery of its own; None when it cannot say.

        The app follows that list from mngr's own stream, so it answers in milliseconds where an ``mngr list``
        takes seconds.
        """
        try:
            answer = message_chat.get_json(
                message_chat.chat_app_url(os.environ, Path.cwd()), listing.AGENTS_PATH
            )
        except message_chat.ChatAppUnreachableError:
            return None
        agents = answer.body.get("agents") if isinstance(answer.body, dict) else None
        if answer.status != 200 or not isinstance(agents, list):
            return None
        return tuple(agent for agent in agents if isinstance(agent, dict))

    def switch_chat_account(
        self, chat_id: str, account_id: str
    ) -> message_chat.ChatAppAnswer:
        """Ask the chat app to move the chat to ``account_id`` with no message: the note of a move in place, or the
        prompt of a new agent on another lane, tells the worker to carry on.

        Raises ``ChatAppUnreachableError`` when the chat app cannot be reached, and ``OSError`` or
        ``http.client.HTTPException`` when the request was dropped after the connect.
        """
        return message_chat.post_json(
            message_chat.chat_app_url(os.environ, Path.cwd()),
            f"/api/chats/{urllib.parse.quote(chat_id, safe='')}/handoff",
            {
                "account_id": account_id,
                "message": "",
            },
        )

    def chat_snapshots(self) -> tuple[Mapping[str, object], ...] | None:
        """Every chat as the chat app lists it, or None when it cannot say."""
        try:
            answer = message_chat.get_json(
                message_chat.chat_app_url(os.environ, Path.cwd()), _CHATS_PATH
            )
        except message_chat.ChatAppUnreachableError:
            return None
        chats = answer.body.get("chats") if isinstance(answer.body, dict) else None
        if answer.status != 200 or not isinstance(chats, list):
            return None
        return tuple(chat for chat in chats if isinstance(chat, dict))


def _flush_common_transcript(state_dir: Path | None, runner: Runner) -> None:
    """Run the lead's common-transcript converter once, synchronously.

    No-op when ``state_dir`` is unset (tests, non-mngr environments) or the
    converter script isn't installed at the standard path (non-claude agents
    don't have it). See module docstring for why this runs before the message
    send.

    Best-effort by design: this is a freshness optimization that merely
    races the converter's 5s poller, so a converter failure must not
    abort launch (which would orphan a half-launched worker between
    the runtime sync and the message send). On non-zero exit we log a
    warning to stderr and let launch continue; the worker will see
    whatever the periodic poller has already produced.
    """
    if state_dir is None:
        return
    script = state_dir / _COMMON_TRANSCRIPT_REL
    if not script.is_file():
        return
    result = runner.run([str(script), "--single-pass"], check=False)
    returncode = getattr(result, "returncode", 0)
    if returncode != 0:
        print(
            f"create_worker: warning: common_transcript.sh --single-pass exited "
            f"{returncode}; worker will read whatever the periodic poller "
            f"has already produced",
            file=sys.stderr,
        )


# Hard ceilings on the teardown's external commands, so an unattended
# ``launch-sync`` cannot hang on one of them: a pull over SSH, a git probe, one
# ``mngr destroy``/``mngr stop``.
_RSYNC_PULL_TIMEOUT_SECONDS = 300.0
_GIT_PROBE_TIMEOUT_SECONDS = 15.0
_MNGR_LIFECYCLE_TIMEOUT_SECONDS = 300.0


def _git_output(argv: Sequence[str], runner: Runner) -> str | None:
    """``argv``'s stdout, stripped -- or ``None`` when the command failed.

    The failure mode folds into the return value and each caller decides what
    it means: most probes are advisory (no evidence, never a refusal), while
    ``_branch_deletion_refusal`` fails closed on it.
    """
    try:
        result = runner.run(
            argv,
            capture_output=True,
            text=True,
            check=False,
            timeout=_GIT_PROBE_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if getattr(result, "returncode", 0) != 0:
        return None
    return (getattr(result, "stdout", "") or "").strip()


def _repo_toplevel(runner: Runner) -> Path | None:
    """The repo root per ``git rev-parse --show-toplevel``, or ``None``.

    Asked of git rather than derived from this script's location, since launch
    may run from any subdirectory. ``None`` when git cannot answer.
    """
    toplevel = _git_output(["git", "rev-parse", "--show-toplevel"], runner)
    return Path(toplevel) if toplevel else None


def _repo_relative_path(path: Path, toplevel: Path | None) -> str:
    """``path`` relative to the repo root ``toplevel``, as a POSIX string.

    Every path that crosses from one agent's worktree to another's is resolved
    against *that* agent's worktree root, so anything cwd-relative would break
    the moment a lead launches from somewhere other than the root. Falls back
    to the path exactly as given (POSIX-normalized) when there is no repo root
    or the path lives outside it.
    """
    if toplevel is None:
        return path.as_posix()
    try:
        relative = path.resolve().relative_to(toplevel.resolve())
    except ValueError:
        return path.as_posix()
    return relative.as_posix()


# The workspace's data root. Everything a dispatch copies between checkouts has
# to sit under it: the tree is gitignored (``.gitignore``'s ``data/*``) apart
# from the README stubs the directory skeleton ships, so overwriting at the
# destination cannot lose tracked work.
_SYNC_ROOT = "data"


def _sync_path_refusal(
    flag: str, source_dir: Path, toplevel: Path | None
) -> str | None:
    """Why ``source_dir`` may not be copied into a worker, or ``None`` if it may.

    The judgement is on the *destination*: the copy lands at the same
    repo-relative path inside the worker's worktree. It has to be under
    ``data/`` -- both because a dispatch's runtime state belongs there
    (AGENTS.md) and because nothing tracked lives there to overwrite. A
    ``--runtime-dir`` of ``system/apps/foo`` would otherwise overwrite the
    worker's checkout of tracked source with the lead's copy, silently, before
    the worker had read a word of its task.

    A path outside the repo has no repo-relative form, so ``_repo_relative_path``
    hands back the absolute path and it is refused here too: it names no place
    inside the worker's worktree. The one case this cannot judge is an absolute
    path with no repo root resolved (``git rev-parse`` failed, i.e. a launch
    from outside a git checkout), where there is nothing to be relative *to*; it
    passes rather than guessing, and ``mngr create`` refuses that situation on
    its own anyway.
    """
    rel = _repo_relative_path(source_dir, toplevel)
    if Path(rel).is_absolute():
        if toplevel is None:
            return None
        return (
            f"create_worker: {flag} is outside the repo ({source_dir}); it has no "
            f"path relative to {toplevel} for the worker to receive it at."
        )
    if Path(rel).parts[:1] == (_SYNC_ROOT,):
        return None
    return (
        f"create_worker: {flag} must be under {_SYNC_ROOT}/, got {rel}. Everything "
        "a dispatch copies is runtime state and belongs in the workspace's data "
        f"tree; copying from anywhere else would overwrite the worker's own "
        "tracked files at that path."
    )


def _local_rsync_path(rel: str) -> str:
    """``rel`` spelled so ``mngr rsync`` reads it as a local path.

    ``mngr rsync`` only treats a path starting with ``/``, ``./``, ``../`` or
    ``~/`` as local; a bare ``data/foo/`` would be misparsed as an *agent name*.
    """
    return rel if rel.startswith(("/", "./", "../", "~/")) else f"./{rel}"


def _copy_in_command(source_dir: Path, toplevel: Path | None) -> str:
    """The provisioning command that copies ``source_dir`` into a new worker's
    worktree, at the same repo-relative path.

    ``launch`` hands it to ``mngr create``, which runs it from the worker's
    worktree before it starts the agent, so the runtime dir (the task file, and
    the reports directory the lead will poll) and any ``source_artifacts_dir``
    the task declares are in place before the worker reads its task. The
    source is absolute: the launching agent's checkout, chat or worker, is a
    local path from any worktree of the repo, and a relative one would name the
    worker's own copy.
    """
    destination = _normalize_dir(_repo_relative_path(source_dir, toplevel))
    source = _normalize_dir(str(source_dir.resolve()))
    return (
        f"mkdir -p {shlex.quote(destination)} && "
        f"cp -a {shlex.quote(source + '.')} {shlex.quote(destination)}"
    )


def rsync_dir_from(
    name: str,
    source_dir: Path,
    runner: Runner,
    toplevel: Path | None,
    excludes: Sequence[str] = (),
) -> bool:
    """Rsync repo-relative ``source_dir`` out of agent ``name``'s worktree into
    the same path under the caller's repo root; returns whether it landed.

    The **pull**: the agent endpoint is the SOURCE and the local path the
    DESTINATION, both with a trailing slash so rsync copies directory contents.
    One caller, ``_relocate_task_dirs``, which lifts a worker's
    ``data/.tasks/`` tree out before a ``destroy`` removes its worktree, so the
    runtime dirs of the workers *it* dispatched survive. The destination may
    already exist, so rsync merges into it, ``--update`` keeps the newer copy of
    any file present on both sides, and each of ``excludes`` (an rsync pattern,
    relative to ``source_dir``) is left out. ``mngr rsync`` needs only the *host*
    to be reachable, so the source agent may be STOPPED. A failure (non-zero, or
    the hard timeout) is returned, not raised.

    The mode is ``--uncommitted-changes=clobber``. The
    destination is the **lead's own checkout** -- an agent mid-turn, with real
    uncommitted work in its tree -- so the default ``fail`` would refuse every
    pull, and ``merge`` would stash that work and pop it back around a
    teardown, on the stack every worktree of the repo shares; a concurrent
    dispatch anywhere in the tree could then pop it into the wrong place.
    ``clobber`` skips the git handling entirely, and nothing tracked is at
    stake: the source is always
    ``data/.tasks/`` (``_TASKS_DIR``, not caller-supplied), whose only tracked
    file is the ``README.md`` stub both sides hold identically from the same
    commit -- and ``--update`` leaves even that alone unless the worker's copy
    is newer.
    """
    rel = _normalize_dir(source_dir.as_posix())
    local = _normalize_dir(str(toplevel / rel)) if toplevel else _local_rsync_path(rel)
    try:
        result = runner.run(
            [
                "mngr",
                "rsync",
                f"{name}:{rel}",
                local,
                "--uncommitted-changes=clobber",
                "--",
                "--update",
                *(f"--exclude={pattern}" for pattern in excludes),
            ],
            check=False,
            timeout=_RSYNC_PULL_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return False
    return getattr(result, "returncode", 0) == 0


def _ensure_task_file_path(task_file: Path, toplevel: Path | None) -> None:
    """Stamp the task file's own repo-relative path into its frontmatter.

    The worker receives the task file as the body of its first message, so
    without this it would have to guess where the copy on disk landed. With it,
    the worker reads its exact path straight out of the message it was handed
    -- which is what lets two levels of dispatch (or two siblings) use the same
    directory names without either one resolving the other's task file.

    A file with no frontmatter block is left untouched, matching
    ``_set_frontmatter_field``: launch tolerates a body-only task file and
    leaves schema validation to the worker's parser.
    """
    text = task_file.read_text(encoding="utf-8")
    stamped = _set_frontmatter_field(
        text, "task_file", _repo_relative_path(task_file, toplevel)
    )
    if stamped == text:
        return
    _write_task_file(task_file, stamped)


def _worktree_is_clean(runner: Runner) -> bool:
    """Whether the current git working tree has no uncommitted changes.

    The worker is created from the lead's committed HEAD (``mngr create``
    branches from the current commit, and ``launch`` passes it
    ``--exclude-unclean``), so any uncommitted change in the lead's tree is
    invisible to the worker. We check up front, so a lead that meant the worker
    to build on that change learns it has to commit it first.

    Untracked files are judged by the repository's own ``.gitignore`` files
    only. ``git status`` also honours ``core.excludesFile`` (which
    ``GIT_CONFIG_*`` or ``-c`` can set for a single command),
    ``.git/info/exclude`` and ``status.showUntrackedFiles``, so any of them
    could make a file the user left unsaved disappear from the check;
    ``ls-files --exclude-per-directory`` reads none of them. The ``:/``
    pathspec covers the whole repository from any working directory.

    Returns ``True`` (clean -- proceed) when git reports no changes, and also
    when a command fails (not a git repo, or git unavailable): there is
    nothing for us to gate on, and if ``mngr create`` later needs a repo it
    surfaces its own error. Any tracked change or untracked path means dirty.
    """
    for argv in (
        ["git", "status", "--porcelain", "--untracked-files=no"],
        [
            "git",
            "ls-files",
            "--others",
            "--exclude-per-directory=.gitignore",
            "--directory",
            "--no-empty-directory",
            "--",
            ":/",
        ],
    ):
        result = runner.run(argv, capture_output=True, text=True, check=False)
        if getattr(result, "returncode", 0) != 0:
            return True
        if (getattr(result, "stdout", "") or "").strip():
            return False
    return True


def launch(
    name: str,
    template: str,
    runtime_dir: Path,
    task_file: Path,
    state_dir: Path | None = None,
    runner: Runner | None = None,
    branch: str | None = None,
) -> int:
    """Run the worker-creation lifecycle. Returns the process exit code.

    Pre-flight checks run first so a typo doesn't half-create a worker:
    ``runtime_dir`` and ``task_file`` existence (and any declared
    ``source_artifacts_dir``'s existence) return exit code 2 with a clean
    message, since those are caller-supplied paths. So does a leftover file at
    the task's ``finish_report_path`` -- a stale report from a previous run
    would satisfy ``await`` instantly, so launch refuses until the caller has
    confirmed it was handled and moved it aside (likewise an unconsumed
    milestone beside it). So does either sync source resolving outside ``data/``
    (see ``_sync_path_refusal``). So does a dirty working tree: the worker is
    created from a committed branch tip -- this checkout's HEAD by default, or
    whatever ``branch`` names -- so uncommitted changes never reach
    it, and launch stops with an actionable "commit first" message rather than
    start a worker without them. A failed ``mngr create`` returns 2 as well,
    and so does one that reports no agent id: the task cannot be addressed to
    that worker, so it is not sent, and the worker is left behind with no task
    for the caller to destroy before launching again. Malformed task-file
    frontmatter instead raises ``ValueError`` (full traceback) -- that's a bug
    in how the task file was composed, not a bad CLI argument.

    ``state_dir`` is the lead's ``MNGR_AGENT_STATE_DIR``; when set, the
    converter at ``<state_dir>/commands/common_transcript.sh`` is flushed
    before the task message lands so the worker's first transcript read
    sees fresh events.

    ``branch`` is an optional mngr ``--branch`` spec, passed through verbatim in
    the full ``[BASE][:NEW]`` form. The default (``None``) keeps mngr's own
    default (branch ``mngr/<name>`` from the current HEAD). Pass an existing
    branch name (e.g. ``mngr/update-<slug>``) to have the worker *check out that
    branch directly* instead of branching anew -- so its commits extend the
    branch the lead already built up, rather than starting from the lead's
    current HEAD. In that ``[BASE]``-only form the caller is responsible for the
    branch not being checked out in another worktree at create time (git forbids
    the same branch in two worktrees); the ``BASE:NEW`` form has no such
    constraint, since mngr cuts ``NEW`` from ``BASE`` without checking ``BASE``
    out. The spec is handed to ``mngr create`` verbatim, so a malformed one
    surfaces as mngr's own error.
    """
    runner = runner or Runner()

    if not runtime_dir.is_dir():
        print(
            f"create_worker: --runtime-dir is not a directory: {runtime_dir}",
            file=sys.stderr,
        )
        return 2
    if not task_file.is_file():
        print(f"create_worker: --task-file not found: {task_file}", file=sys.stderr)
        return 2
    # A malformed ``source_artifacts_dir`` (or invalid frontmatter YAML) is an
    # authoring bug in the task file -- let it raise so the caller gets the full
    # traceback rather than a terse one-line message. The CLI path checks above
    # stay as clean exit-2 validations (those are caller-supplied arguments, not
    # file content).
    artifacts_dir = _read_source_artifacts_dir(task_file)
    if artifacts_dir is not None and not artifacts_dir.is_dir():
        print(
            f"create_worker: source_artifacts_dir is not a directory: {artifacts_dir}",
            file=sys.stderr,
        )
        return 2
    # A leftover report at ``finish_report_path`` would satisfy the next
    # ``await`` instantly (it only polls for file existence), so the new
    # worker's real result would never be read -- and the create below would
    # even copy the stale report into the new worker's worktree.
    # Refuse to launch; the caller must confirm the old report was fully
    # handled and move it aside before relaunching.
    report_path_value = _read_frontmatter_field(task_file, "finish_report_path")
    if report_path_value is not None:
        report_path = Path(report_path_value)
        consumed_dir = _consumed_dir(report_path)
        if report_path.exists():
            print(
                f"create_worker: refusing to launch {name}: something already "
                f"exists at the report path {report_path_value} (left over from a "
                f"previous run; `await` would return it instantly instead of this "
                f"worker's real report). Confirm it has been dealt with, move it "
                f"aside (e.g. mkdir -p {consumed_dir} && mv {report_path_value} "
                f"{consumed_dir}/), then relaunch.",
                file=sys.stderr,
            )
            return 2
        # An unconsumed milestone is stale for the same reason: ``await`` would
        # return it as the new worker's news.
        stale_milestones = _unconsumed_milestones(report_path)
        if stale_milestones:
            listed = ", ".join(str(path) for path in stale_milestones)
            print(
                f"create_worker: refusing to launch {name}: unconsumed "
                f"milestone report(s) are still waiting beside the report path "
                f"({listed}); `await` would return one instantly instead of "
                f"this worker's real report. Confirm each has been dealt with, "
                f"move it aside (e.g. mkdir -p {consumed_dir} && mv "
                f"{_milestones_dir(report_path)}/*.md {consumed_dir}/), then "
                f"relaunch.",
                file=sys.stderr,
            )
            return 2

    # The repo root, resolved once: it decides where each copy lands inside the
    # worker, relativizes the ``runtime_dir`` label, and stamps the task file's
    # own path. Read here rather than just before the create so a copy source
    # pointing outside ``data/`` stops the launch before anything is stamped.
    toplevel = _repo_toplevel(runner)
    # Both copied dirs have to land under ``data/`` inside the worker; see
    # ``_sync_path_refusal`` for why that boundary is what keeps the copy safe.
    for flag, source_dir in (
        ("--runtime-dir", runtime_dir),
        *((("source_artifacts_dir", artifacts_dir),) if artifacts_dir else ()),
    ):
        refusal = _sync_path_refusal(flag, source_dir, toplevel)
        if refusal is not None:
            print(refusal, file=sys.stderr)
            return 2

    # A dirty working tree is fatal: the worker is created from a committed
    # branch tip (this checkout's HEAD, or the one ``--branch`` names), so
    # uncommitted changes never reach it. Catch it here with an actionable
    # message. Commit -- never stash: stashed work silently drops out of
    # multi-agent coordination and gets lost.
    if not _worktree_is_clean(runner):
        print(
            f"create_worker: refusing to launch {name}: the working tree has "
            "uncommitted changes. The worker is created from a committed branch "
            "tip (this checkout's HEAD, or the branch `--branch` names), so "
            "uncommitted changes never reach it. Commit your changes -- do NOT "
            "stash (stashed work gets lost during multi-agent coordination) -- "
            "then relaunch. "
            "Files the user left unsaved are committed too, unchanged and in a "
            "commit of their own, which keeps them exactly as they are. Never "
            "hide a change from git to get past this check.",
            file=sys.stderr,
        )
        return 2

    # Stamp the lead agent (this launcher) into the task file before creating
    # the worker, so the report has a valid return address and an unaddressable
    # case fails fast rather than after provisioning.
    lead = _ensure_lead_agent(task_file)
    if lead.exit_code is not None:
        return lead.exit_code
    # Stamp the task file's own path too, so the worker reads where its task
    # file is instead of searching for it.
    _ensure_task_file_path(task_file, toplevel)

    create_argv = [
        "mngr",
        "create",
        name,
        "-t",
        template,
        # Marks this as an agent-created (worker) agent so the OOM
        # agent-tagging hook puts it in the worker-agent band -- shed
        # before user-created agents (but after every agent's
        # subprocesses) under memory pressure.
        "--label",
        "agent_created=true",
        # The ``created`` event on stdout names the worker's agent id,
        # which is how the task message and every later ``reply``
        # address it. mngr's progress output stays on stderr.
        "--format",
        "jsonl",
        # The workspace's create default copies the source checkout's
        # uncommitted files into a new worktree. The clean check above ran
        # seconds ago, and a file this lead or another chat writes since then
        # is not the worker's to receive: it starts from the committed tip.
        "--exclude-unclean",
    ]
    if lead.lead_id is not None:
        # The same lead id the task file now names, as a label on the agent
        # itself: it makes the lead/worker edge visible in ``mngr list``, so a
        # lead can see its own workers (and, at any depth, whether one of them
        # is waiting on children of its own) without opening a task file. An id
        # rather than a name so a rename mid-dispatch cannot orphan a subtree.
        create_argv += ["--label", f"{_LEAD_AGENT_LABEL}={lead.lead_id}"]
    if lead.lead_agent_id is not None:
        # Which of the lead chat's agents launched the worker: a recurring chat stops the workers of its ended
        # recurrences by it, since every recurrence's workers name the same chat.
        create_argv += ["--label", f"{_LEAD_AGENT_ID_LABEL}={lead.lead_agent_id}"]
    # Where the worker's task file and reports live, relative to the repo root,
    # so ``destroy`` can carry this worker's runtime dir up into the destroying
    # lead's tree without opening the task file.
    create_argv += [
        "--label",
        f"{_RUNTIME_DIR_LABEL}={_repo_relative_path(runtime_dir, toplevel)}",
    ]
    if branch is not None:
        create_argv += ["--branch", branch]
    # The runtime dir, and any artifacts dir the task declares, are copied in by
    # the create itself, before the agent starts (see ``_copy_in_command``).
    for source_dir in (runtime_dir, *((artifacts_dir,) if artifacts_dir else ())):
        create_argv += [
            "--extra-provision-command",
            _copy_in_command(source_dir, toplevel),
        ]
    try:
        created = runner.run(create_argv, check=True, stdout=subprocess.PIPE, text=True)
    except subprocess.CalledProcessError as exc:
        if _DUPLICATE_NAME_ERROR_CLASS in _create_error_classes(exc.stdout or ""):
            # mngr refuses a taken name in any state, before it creates anything,
            # and a worker stopped after a failure keeps its name on purpose (see
            # ``stop``): an expected event with a known remedy.
            records = _agent_records(runner)
            existing = _record_named(records, name)
            described = (
                f"an agent named {name!r}"
                if existing is None
                else _agent_phrase(name, existing, records)
            )
            print(
                f"create_worker: refusing to launch {name}: {described} already "
                f"exists. Destroy it with `create_worker.py destroy --name {name}` "
                "or pick another name.",
                file=sys.stderr,
            )
            return 2
        # mngr's other refusals (a failed provisioning command, say) are printed
        # by mngr itself; the launch reports the failure in its own terms
        # rather than as a traceback.
        print(
            f"create_worker: `mngr create {name}` failed with exit code "
            f"{exc.returncode}; no worker was created. See mngr's output above."
            f"{_leftover_record_hint(name, runner)}",
            file=sys.stderr,
        )
        return 2

    # A new worker is its chat's first agent, so its agent id is its chat id.
    worker_chat_id = _created_agent_id(getattr(created, "stdout", "") or "")
    if worker_chat_id is None:
        print(
            f"create_worker: `mngr create {name}` reported no agent id, so the task "
            "cannot be addressed to the worker and was not sent. The worker exists "
            f"with no task: destroy it (create_worker.py destroy --name {name}) "
            "before launching again.",
            file=sys.stderr,
        )
        return 2
    # Recorded where ``reply`` reads it back.
    _stamp_frontmatter_field(task_file, _WORKER_CHAT_ID_FIELD, worker_chat_id)

    _flush_common_transcript(state_dir, runner)

    send_rc = runner.send_message(worker_chat_id, task_file.read_text())
    if send_rc != 0:
        print(
            f"create_worker: the task message to {name} failed (messenger exit code "
            f"{send_rc}), so the worker exists with no task: destroy it "
            f"(create_worker.py destroy --name {name}) before launching again.",
            file=sys.stderr,
        )
        return 2
    _stamp_frontmatter_field(task_file, _TASK_SENT_TO_FIELD, worker_chat_id)

    print(
        f"create_worker: worker {name} launched with its runtime dir copied in "
        f"(chat id {worker_chat_id})"
    )
    return 0


# The messenger's exit codes for a message that reached the worker: delivered (or
# queued), and delivered but blocked on a dialog.
_MESSENGER_DELIVERED_RCS = (
    message_chat.EXIT_DELIVERED,
    message_chat.EXIT_DELIVERED_BUT_BLOCKED,
)


def reply(
    task_file: Path,
    message: str | None,
    message_file: Path | None,
    runner: Runner | None = None,
) -> int:
    """Send the lead's reply to the worker's chat. Returns the process exit code.

    Addressed by the ``worker_chat_id`` ``launch`` stamped into the task file,
    through the chat app, whose send revives a worker that is not running. Once
    the message is delivered an ``archived_at`` label ``stop`` set is blanked on
    the chat's current agent, so a worker ``stop`` stopped is no longer marked
    as stopped on purpose; a failed blank is a warning, not a failure, since the
    message already landed. The messenger's exit status (``mngr message``'s
    codes) is passed through.
    """
    runner = runner or Runner()
    if (message is None) == (message_file is None):
        print(
            "create_worker: reply takes exactly one of -m/--message or --message-file",
            file=sys.stderr,
        )
        return 2
    if not task_file.is_file():
        print(f"create_worker: --task-file not found: {task_file}", file=sys.stderr)
        return 2
    if message_file is not None and not message_file.is_file():
        print(
            f"create_worker: --message-file not found: {message_file}", file=sys.stderr
        )
        return 2
    text = message_file.read_text() if message_file is not None else message
    assert text is not None
    worker_chat_id = _read_worker_chat_id(task_file)
    if worker_chat_id is None:
        print(
            f"create_worker: {task_file} has no {_WORKER_CHAT_ID_FIELD}, so it names "
            "no worker to reply to.",
            file=sys.stderr,
        )
        return 2
    # Read before the send, which revives a worker that is not running.
    was_running_unarchived = _is_running_unarchived(worker_chat_id, runner)
    returncode = runner.send_message(worker_chat_id, text)
    if returncode in _MESSENGER_DELIVERED_RCS and not was_running_unarchived:
        records = _agent_records(runner)
        active = _active_member(records, worker_chat_id)
        if not _may_be_archived(active):
            return returncode
        unarchived = _mngr_lifecycle_call(
            "label",
            worker_chat_id if active is None else _record_id(active),
            ["-l", "archived_at="],
            "unarchived",
            runner,
        )
        if not unarchived.succeeded:
            print(
                f"create_worker: warning: the reply was delivered, but {unarchived.detail}, "
                "so the worker may still be marked as stopped on purpose; blank its "
                "archived_at label by hand.",
                file=sys.stderr,
            )
    return returncode


def _may_be_archived(record: Mapping[str, object] | None) -> bool:
    """Whether the agent may carry a non-empty ``archived_at`` label.

    mngr cannot remove a label, and its ``--archived`` / ``--active`` filters
    test only for the label's presence, so blanking it on an agent that never
    had one would mark that agent archived. A listing that does not show the
    agent (``record`` is None) is no evidence either way, and reads as "may be".
    """
    return record is None or _record_label(record, _ARCHIVED_AT_LABEL) is not None


def _is_running_unarchived(chat_id: str, runner: Runner) -> bool:
    """Whether the chat app's own agent list shows the chat's current agent in a turn or waiting for one,
    with no ``archived_at`` label.

    The label is set only on an agent that was stopped, so one still running has none to blank and needs no
    ``mngr list`` to say so. The app learns of a stop at once and of the label later, so its word is taken
    for a running agent only.
    """
    return any(
        tracked.get("is_archived") is False
        and tracked.get("state") in _LIVE_CHILD_STATES
        for tracked in _chat_members(runner.tracked_agents() or (), chat_id)
    )


def _worker_has_pending_shed(worker_name: str) -> bool:
    """Whether the OOM daemon shed this worker's own agent and it is not yet
    revived, per the shed ledger.

    Resolved through the ``oom_priority`` package (the same code the kill hook
    and revival hook use). An import failure is a real misconfiguration and is
    allowed to propagate rather than being swallowed into a misleading "not
    shed" answer.
    """
    from oom_priority.ledger import has_pending_shed

    return has_pending_shed(worker_name)


def _chat_is_busy(chat_id: str) -> bool:
    """Whether a live background task will wake the chat's agent: a command it
    started through ``run_in_background.py``, or one of Claude's own.

    Read from the marker files through the ``chat_background_tasks`` library.
    The files are enough here: the chat app's busy verdict adds only a turn in
    flight, which an agent in an idle state has not got.
    """
    return markers.is_busy(markers.marker_root(os.environ), chat_id)


# The lifecycle state mngr reports after ``mngr stop``.
_STOPPED_STATE = "STOPPED"
# The states in which an agent has ended its turn and is doing no further work
# on its own -- what "idle" means for a worker the lead is waiting on.
_IDLE_STATES = ("WAITING", _STOPPED_STATE)
# The states in which an agent is still a live piece of work: RUNNING is
# mid-turn, WAITING has ended a turn but is still a resumable agent its own
# lead may be about to answer (a ``gate`` report round trip looks exactly like
# this). Either one, in a *child*, means its parent is not finished.
_LIVE_CHILD_STATES = ("RUNNING", "RUNNING_BACKGROUND", "WAITING")


# Labels ``launch`` stamps on every worker it creates.
_LEAD_AGENT_LABEL = "lead_agent"
_LEAD_AGENT_ID_LABEL = "lead_agent_id"
_RUNTIME_DIR_LABEL = "runtime_dir"
# Labels the chat app gives the agents of a chat a switch handed to a new agent: the chat's id and each agent's
# place in it (the first agent's own id is the chat's id, and it is seq 1).
_CHAT_ID_LABEL = "chat_id"
_CHAT_SEQ_LABEL = "chat_seq"
# The account an agent runs on, and the mark of an agent stopped on purpose or retired by a switch.
_ACCOUNT_LABEL = "account"
_ARCHIVED_AT_LABEL = "archived_at"


def _agent_records(runner: Runner) -> tuple[Mapping[str, object], ...]:
    """Every agent record from one ``mngr list --format jsonl`` call.

    One call answers both questions a poll asks -- the worker's own state and
    whether it has live children -- so the poll interval costs exactly one
    ``mngr list`` no matter how deep the dispatch tree is.

    Deliberately failure-tolerant: a query error (mngr missing, a hung listing,
    a non-zero exit) yields an empty tuple, which every caller reads as "no
    evidence", so a transient hiccup can never end a healthy await early. The
    timeout remains the backstop.
    """
    try:
        result = runner.run(
            ["mngr", "list", "--format", "jsonl", "--on-error", "continue"],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ()
    if getattr(result, "returncode", 0) != 0:
        return ()
    records: list[Mapping[str, object]] = []
    for line in (getattr(result, "stdout", "") or "").splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(record, dict) and record.get("resource_type") == "agent":
            records.append(record)
    return tuple(records)


def _own_chat_id() -> str | None:
    """The chat of the agent running this script: ``MINDS_CHAT_ID``, which the chat app sets on every agent it
    creates, else ``MNGR_AGENT_ID``, the chat's id for an agent the chat app did not create (a worker ``launch``
    created is its own chat's first agent); None outside any agent."""
    return os.environ.get("MINDS_CHAT_ID") or os.environ.get("MNGR_AGENT_ID") or None


def _record_chat_id(record: Mapping[str, object]) -> str | None:
    """The chat an agent record belongs to: the chat app's ``chat_id`` field, else mngr's ``chat_id`` label,
    else the agent's own id."""
    return (
        _record_field(record, "chat_id")
        or _record_label(record, _CHAT_ID_LABEL)
        or _record_field(record, "id")
    )


def _chat_members(
    records: Sequence[Mapping[str, object]], chat_id: str
) -> tuple[Mapping[str, object], ...]:
    """Every agent record of the chat ``chat_id``."""
    return tuple(r for r in records if _record_chat_id(r) == chat_id)


def _chat_seq(record: Mapping[str, object]) -> int:
    """The agent's place in its chat: its ``chat_seq`` label, 1 for a chat's first agent, which carries none
    until a switch retires it."""
    seq = _record_label(record, _CHAT_SEQ_LABEL)
    return int(seq) if seq is not None and seq.isdigit() else 1


def _active_member(
    records: Sequence[Mapping[str, object]], chat_id: str
) -> Mapping[str, object] | None:
    """The chat's current agent in an ``mngr list`` listing: its latest, or None when the listing has none."""
    return max(_chat_members(records, chat_id), key=_chat_seq, default=None)


def _lead_record(
    records: Sequence[Mapping[str, object]], lead: str
) -> Mapping[str, object] | None:
    """The current agent of the chat a ``lead_agent`` label names; None when the listing has no agent of it."""
    # CLEANUP: a label from before launches stamped the chat names one of the chat's agents, which the lookup by
    # id resolves to its chat; drop it once no workspace keeps a worker from before those stamps.
    named = _record_with_id(records, lead)
    return _active_member(
        records, lead if named is None else (_record_chat_id(named) or lead)
    )


def _lead_chat_ids(
    records: Sequence[Mapping[str, object]], record: Mapping[str, object]
) -> frozenset[str]:
    """Every value a worker's ``lead_agent`` label can hold to name the chat ``record`` belongs to."""
    # CLEANUP: the ids of the chat's agents match labels from before launches stamped the chat, which name the
    # launching agent; drop them once no workspace keeps a worker from before those stamps.
    chat_id = _record_chat_id(record)
    if chat_id is None:
        return frozenset()
    return frozenset(
        {
            chat_id,
            *(
                agent_id
                for r in _chat_members(records, chat_id)
                if (agent_id := _record_field(r, "id"))
            ),
        }
    )


def _read_worker_chat_id(task_file: Path) -> str | None:
    """The worker's chat id ``launch`` stamped into the task file."""
    return _read_frontmatter_field(
        task_file, _WORKER_CHAT_ID_FIELD
    ) or _read_frontmatter_field(task_file, _LEGACY_WORKER_AGENT_ID_FIELD)


def _record_named(
    records: Sequence[Mapping[str, object]], name: str
) -> Mapping[str, object] | None:
    """The agent record whose ``name`` is ``name``, or ``None`` if absent."""
    return next((r for r in records if r.get("name") == name), None)


def _record_with_id(
    records: Sequence[Mapping[str, object]], agent_id: str
) -> Mapping[str, object] | None:
    """The agent record whose ``id`` is ``agent_id``, or ``None`` if absent."""
    return next((r for r in records if r.get("id") == agent_id), None)


def _record_field(record: Mapping[str, object], key: str) -> str | None:
    """A record's ``key`` as a non-empty string, or ``None``."""
    value = record.get(key)
    return value if isinstance(value, str) and value else None


def _record_name(record: Mapping[str, object]) -> str:
    """The record's agent name. Only for records ``_dispatch_subtree`` yielded
    or ``_record_named`` found -- both guarantee one, so a missing name here is
    a bug, not input."""
    name = _record_field(record, "name")
    assert name is not None
    return name


def _record_id(record: Mapping[str, object]) -> str:
    """The record's agent id. Only for records ``_dispatch_subtree`` yielded or
    ``_record_with_id`` found -- both guarantee one, so a missing id here is a
    bug, not input."""
    agent_id = _record_field(record, "id")
    assert agent_id is not None
    return agent_id


def _record_label(record: Mapping[str, object], key: str) -> str | None:
    """A record's ``labels.<key>`` as a non-empty string, or ``None``."""
    labels = record.get("labels")
    if not isinstance(labels, dict):
        return None
    value = labels.get(key)
    return value if isinstance(value, str) and value else None


def _agent_phrase(
    name: str, record: Mapping[str, object], records: Sequence[Mapping[str, object]]
) -> str:
    """One human sentence about an agent: its name, its state, and its lead.

    The lead is labelled by its chat's id, so it is resolved back to the name
    of the chat's current agent through the same listing the record came from
    -- an id in a refusal message tells the reader nothing they can act on. An
    id with no record left falls back to itself.
    """
    state = _record_field(record, "state") or "unknown"
    lead = _record_label(record, _LEAD_AGENT_LABEL)
    if lead is None:
        return f"an agent named {name!r} in state {state}"
    lead_record = _lead_record(records, lead)
    lead_text = lead if lead_record is None else _record_name(lead_record)
    return f"an agent named {name!r} in state {state} (a worker of {lead_text})"


def _leftover_record_hint(name: str, runner: Runner) -> str:
    """The sentence to append to a failed-create message when the failed
    ``mngr create`` left an agent record named ``name`` behind.

    mngr registers the agent before it provisions it, so a create that fails
    in a provisioning command (a ``uv sync`` that cannot resolve, say) leaves a
    STOPPED record that makes the *next* launch of the same name fail on the
    name alone.
    """
    records = _agent_records(runner)
    record = _record_named(records, name)
    if record is None:
        return ""
    return (
        f" The failed create left {_agent_phrase(name, record, records)} behind; run "
        f"`create_worker.py destroy --name {name}` before relaunching."
    )


def _task_sent_to(task_file: Path) -> str | None:
    """The agent ``launch`` recorded sending the task to, or None when the task file
    names none or cannot be read: a poll that cannot read it is no evidence of idleness."""
    try:
        return _read_frontmatter_field(task_file, _TASK_SENT_TO_FIELD)
    except (OSError, ValueError):
        return None


def _worker_is_idle(
    worker_name: str,
    task_file: Path,
    runner: Runner,
    pending_shed_check: Callable[[str], bool] = _worker_has_pending_shed,
    chat_busy_check: Callable[[str], bool] = _chat_is_busy,
) -> bool:
    """Whether the worker has its task, has ended its turn, is not busy, *and* has
    no sub-worker still alive.

    ``mngr create`` lists the worker's agent before it has provisioned and started
    it, and ``launch`` sends the task only after that, so until then the agent
    reads STOPPED or WAITING without having done anything. An ``await`` armed
    while ``launch`` still runs would take that for a worker that went idle
    without reporting. So the worker is idle only once the task file's
    ``task_sent_to``, which ``launch`` stamps after the send, names the worker's
    chat: a relaunch under the same name is a new chat, which an earlier
    launch's stamp does not name, while a switch to another account keeps the
    chat whatever agent it hands it to.

    A worker that ends its turn to wait on a background command of its own
    reads WAITING, but the command's completion starts its next turn, so its
    chat is busy and it is not idle. ``chat_busy_check`` is injected
    (defaulting to the marker reader) so tests can drive it without writing
    marker files.

    A worker may itself be a lead. While it waits on a sub-worker it has ended
    its own turn, so its state alone reads as idle -- and a lead that trusted
    that would abandon a perfectly healthy nested dispatch with
    ``_AWAIT_IDLE_RC``. So a worker with a live child is never idle: any agent
    whose ``lead_agent`` names this worker's chat (``_lead_chat_ids``) whose
    state is RUNNING or WAITING and which has no pending OOM shed keeps its
    parent counted as busy.

    The shed check is what keeps that from becoming a hang in the other
    direction: a child shed by the OOM daemon stays in a live-looking state
    forever without doing any work, so it must not hold its parent open. It is
    injected (defaulting to the real ledger reader) so tests can drive the
    distinction without writing ledger files.

    Both questions are answered from a single ``mngr list`` (see
    ``_agent_records``), and any failure to read it answers "not idle" -- the
    timeout remains the backstop.
    """
    records = _agent_records(runner)
    own = _record_named(records, worker_name)
    if own is None or _record_field(own, "state") not in _IDLE_STATES:
        return False
    own_chat_id = _record_chat_id(own)
    if own_chat_id is None or _task_sent_to(task_file) != own_chat_id:
        return False
    if chat_busy_check(own_chat_id):
        return False
    own_keys = _lead_chat_ids(records, own)
    for record in records:
        if _record_label(record, _LEAD_AGENT_LABEL) not in own_keys:
            continue
        if _record_field(record, "state") not in _LIVE_CHILD_STATES:
            continue
        child_name = _record_field(record, "name")
        if child_name is None or not pending_shed_check(child_name):
            # A child with no name is still a child: treat it as live rather
            # than declaring its parent finished on an unreadable record.
            return False
    return True


class ReportResult(NamedTuple):
    """Structured view of a worker's terminal/gate report.

    ``report_type`` and ``name`` are the frontmatter ``type``/``name`` fields, or
    ``None`` when the report has no parseable frontmatter (caller treats that as a
    failure). ``body`` is the prose below the frontmatter; ``raw`` is the verbatim
    report text.
    """

    report_type: str | None
    name: str | None
    body: str
    raw: str


def parse_report(text: str) -> ReportResult:
    """Parse a worker report's YAML frontmatter (``type``/``name``) and body.

    Deliberately tolerant -- unlike ``_read_frontmatter_field``, which strictly
    raises on a malformed *task file* (a lead-authored, deterministic input
    where bad YAML is an authoring bug). A report is *agent-authored runtime
    output*: an unparseable one yields ``report_type=None``/``name=None`` with
    the whole text preserved as the body, so the caller (``launch_sync``) surfaces
    the raw report as structured data for the calling process to handle, rather
    than crashing the collection path and losing the worker's output. No data is
    discarded -- ``raw`` always holds the verbatim text.
    """
    try:
        frontmatter, body = _split_frontmatter(text)
    except yaml.YAMLError:
        return ReportResult(None, None, text, text)
    if frontmatter is None:
        # No parseable frontmatter: preserve the whole text as the body so no
        # data is discarded (and the caller can still surface the raw report).
        return ReportResult(None, None, text, text)
    report_type = frontmatter.get("type")
    name = frontmatter.get("name")
    return ReportResult(
        report_type=report_type if isinstance(report_type, str) else None,
        name=name if isinstance(name, str) else None,
        body=body,
        raw=text,
    )


# Sortable, filename-safe UTC stamp: the archive of a gate cycle reads in the
# order the reports arrived.
_ARCHIVE_TIMESTAMP_FORMAT = "%Y%m%dT%H%M%SZ"
# Stand-in for a ``type``/``name`` the report did not carry, so an unparseable
# report still archives under a name that says what happened.
_UNPARSED_FIELD = "unparsed"


def _utc_timestamp() -> str:
    """The current UTC time as ``YYYYmmddTHHMMSSZ``."""
    return datetime.datetime.now(datetime.timezone.utc).strftime(
        _ARCHIVE_TIMESTAMP_FORMAT
    )


def _consumed_report_name(report: ReportResult, timestamp: str, suffix: str) -> str:
    """The archive filename for a collected report: ``<stamp>-<type>-<name><ext>``.

    The kind is in the name because a gate cycle archives several reports into
    one directory: a lead reading ``consumed/`` should see *what* each report
    was without opening it.
    """
    report_type = report.report_type or _UNPARSED_FIELD
    name = report.name or _UNPARSED_FIELD
    return f"{timestamp}-{report_type}-{name}{suffix}"


def _consumed_dir(report_path: Path) -> Path:
    """Where handled reports and milestones are archived, beside the report.

    The one place the prose's "move it aside" remedy and the code's
    already-handled checks both resolve to.
    """
    return report_path.parent / "consumed"


def _milestones_dir(report_path: Path) -> Path:
    """Where a worker drops milestone reports, one file per milestone.

    They cannot share ``report.md``'s single slot: a milestone does not stop the
    worker, so it may reach a gate before the lead has consumed the milestone,
    and the gate would overwrite it.
    """
    return report_path.parent / "milestones"


def _unconsumed_milestones(report_path: Path) -> list[Path]:
    """Milestone files with no same-named entry in ``consumed/``, oldest first.

    The worker keeps its copies, so every later push re-delivers them; matching
    on the basename (which carries the commit's short sha) makes a re-delivered
    file inert while the same name at a new commit is a new event. Sorted by
    mtime, then name, so declaration order is stable.
    """
    milestones_dir = _milestones_dir(report_path)
    if not milestones_dir.is_dir():
        return []
    consumed_dir = _consumed_dir(report_path)
    unconsumed = [
        path
        for path in milestones_dir.glob("*.md")
        if path.is_file() and not (consumed_dir / path.name).exists()
    ]
    return sorted(unconsumed, key=lambda path: (path.stat().st_mtime, path.name))


def _archive_milestones(report_path: Path) -> None:
    """Move every unconsumed milestone into ``consumed/`` under its own name.

    ``launch_sync`` ignores milestones while it waits, but ``launch``'s guard
    refuses to start over one, so a milestone declared mid-run would trap the
    next ``launch_sync`` on the same task file just as the report would. Once
    the terminal report is in hand they are moot. Basenames are unique (short
    sha), so no disambiguation is needed.
    """
    for milestone_path in _unconsumed_milestones(report_path):
        _archive_report(milestone_path, archive_dir=_consumed_dir(report_path))


def _archive_report(
    report_path: Path, target_name: str | None = None, archive_dir: Path | None = None
) -> None:
    """Move a collected report out of ``finish_report_path`` into ``consumed/``.

    ``launch``'s stale-report guard refuses to start while anything sits at
    ``finish_report_path``, and neither ``destroy`` nor the worker touches this
    file once delivered (it lives in the lead's runtime dir), so without this a
    lead's next dispatch on the same task file -- a relaunch after a gate, or a
    service's repeated ``launch_sync`` -- would be blocked by the report it just
    read. We move it aside rather than delete it: the raw report is worth
    keeping, and ``consumed/`` is the same archive the prose has always named.

    ``target_name`` is the name to file it under (default: the report's own
    filename). ``archive_dir`` is the ``consumed/`` directory to file it in
    (default: the one beside the report; a milestone passes the report's, since
    it lives one directory down). Collisions -- two reports in the same second
    -- are disambiguated with a numeric suffix, so successive reports each keep
    their own copy and nothing is overwritten. A no-op if the file is already
    gone (e.g. a race with an external cleanup).
    """
    if not report_path.exists():
        return
    consumed_dir = _consumed_dir(report_path) if archive_dir is None else archive_dir
    consumed_dir.mkdir(parents=True, exist_ok=True)
    filename = target_name if target_name is not None else report_path.name
    target = consumed_dir / filename
    stem, suffix = Path(filename).stem, Path(filename).suffix
    index = 1
    while target.exists():
        target = consumed_dir / f"{stem}.{index}{suffix}"
        index += 1
    report_path.replace(target)


def await_report(
    report_path: Path,
    timeout_seconds: float,
    poll_interval_seconds: float,
    sleeper: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    out: TextIO | None = None,
    worker_name: str | None = None,
    pending_shed_check: Callable[[str], bool] | None = None,
    idle_check: Callable[[str], bool] | None = None,
    archive_timestamp: Callable[[], str] = _utc_timestamp,
    watch_milestones: bool = True,
    report_check_interval_seconds: float | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> int:
    """Block until ``report_path`` exists, print its contents, and consume it.

    ``poll_interval_seconds`` is how often everything is checked: the report, and
    with it the worker's own state, which costs an ``mngr list``. With
    ``report_check_interval_seconds`` the wait between two such polls is spent
    looking for the report alone (a file's existence) that often, so a report is
    handed over that soon after it lands and the listing runs no more often.

    ``should_stop`` is asked first at each poll: when it says so, the wait ends
    with ``AWAIT_STOPPED_RC`` and says nothing, leaving any report unread, for
    a caller that knows when nothing waits on this worker any more (it was
    replaced, or its work dropped).

    Returns 0 after writing the report contents to ``out`` (default stdout);
    returns ``AWAIT_TIMEOUT_RC`` if the deadline passes first, leaving a note
    on stderr so the caller diagnoses worker liveness per lead-proxy/liveness.md rather
    than treating the timeout as a terminal failure.

    A collected report is *consumed*, not just printed: it is moved into
    ``<dir>/consumed/<stamp>-<type>-<name>.md`` (see ``_archive_report``). Every
    await hands its caller the full report on stdout, so the file itself has
    done its job -- and leaving it at ``finish_report_path`` would block the
    lead's next ``launch`` on the same task file, which is the ordinary shape of
    a gate cycle. ``archive_timestamp`` is injected so tests can pin the name
    without real time.

    With ``watch_milestones`` (the default), an unconsumed milestone under
    ``<dir>/milestones/`` ends the poll the same way -- contents to ``out``,
    path to stderr, return 0 -- so the caller's parse-and-branch-on-``type``
    loop absorbs it with no new exit code. ``report.md`` is checked first and
    wins; the milestone is still there for the next poll. A returned milestone
    is archived like a report, but under its *own* filename: the worker keeps
    its copy and every later push re-delivers it, and ``_unconsumed_milestones``
    recognises a handled one by that basename in ``consumed/``. Merging it, or
    deferring it, is lead judgment (lead-proxy.md); the sha in the archived
    name is what a deferred merge later needs.

    If ``worker_name`` and ``pending_shed_check`` are supplied, each poll also
    checks whether the worker's own agent was shed by the OOM daemon. A shed
    worker will never report until it is revived, so rather than wait out the
    full timeout we surface an actionable message and return ``_AWAIT_SHED_RC``.
    The report file is still checked first each loop, so a report that landed
    before the shed (or a worker revived and reporting) still wins.

    If ``worker_name`` and ``idle_check`` are supplied, each poll also checks
    whether the worker's agent has ended its turn. A worker observed idle for
    ``_IDLE_POLLS_BEFORE_GIVING_UP`` consecutive polls with no report is either
    finished-but-undelivered (its report likely sits in its own worktree) or
    stalled -- both deserve an immediate, actionable ``_AWAIT_IDLE_RC`` rather
    than the remainder of the timeout in silence. The shed check runs first:
    a shed agent also reads as not-running, and the shed diagnosis is the more
    specific (and differently-recovered) one. ``_worker_is_idle`` -- the check
    the CLI wires in -- counts a worker that is waiting on a live sub-worker of
    its own, or on a background command of its own, as busy, and one its
    ``launch`` has not yet sent the task to as well, so neither a nested
    dispatch, a parked worker nor one still being launched is mistaken for a
    stalled one.

    ``sleeper``/``clock`` are injected so tests can drive the poll loop without
    real time. The file is checked before the first sleep, so a report already
    present returns immediately.
    """
    stream: TextIO = sys.stdout if out is None else out
    deadline = clock() + timeout_seconds
    consecutive_idle_count = 0
    while True:
        if should_stop is not None and should_stop():
            return AWAIT_STOPPED_RC
        if report_path.is_file():
            text = report_path.read_text(encoding="utf-8")
            stream.write(text)
            _archive_report(
                report_path,
                _consumed_report_name(
                    parse_report(text), archive_timestamp(), report_path.suffix
                ),
            )
            return 0
        if watch_milestones:
            unconsumed = _unconsumed_milestones(report_path)
            if unconsumed:
                milestone_path = unconsumed[0]
                stream.write(milestone_path.read_text(encoding="utf-8"))
                consumed_dir = _consumed_dir(report_path)
                _archive_report(milestone_path, archive_dir=consumed_dir)
                print(
                    f"create_worker: milestone report from {milestone_path}, "
                    f"archived as {consumed_dir / milestone_path.name}",
                    file=sys.stderr,
                )
                return 0
        if (
            worker_name is not None
            and pending_shed_check is not None
            and pending_shed_check(worker_name)
        ):
            print(
                f"create_worker: worker '{worker_name}' was stopped by the OOM "
                "daemon to relieve memory pressure -- its agent process was shed "
                "and its background tasks (including its own report poll) were "
                "cancelled, so it will NOT report until it is revived. Revive it "
                "by messaging it to continue (create_worker.py reply --task-file "
                "<task file> -m continue): the send relaunches a shed agent. "
                "You do not need to resend the task -- it survives in the worker's "
                "conversation history, and a SessionStart hook already tells the "
                "revived worker it was paused, so it re-checks state before "
                "continuing.",
                file=sys.stderr,
            )
            return _AWAIT_SHED_RC
        if worker_name is not None and idle_check is not None:
            consecutive_idle_count = (
                consecutive_idle_count + 1 if idle_check(worker_name) else 0
            )
            if consecutive_idle_count >= _IDLE_POLLS_BEFORE_GIVING_UP:
                print(
                    f"create_worker: worker '{worker_name}' has ended its turn and "
                    "is no longer busy (idle for "
                    f"{consecutive_idle_count} consecutive polls) but no report has "
                    f"appeared at {report_path}. A worker still waiting on a live "
                    "sub-worker of its own, or on a background command of its own, "
                    "or not yet sent its task by `launch`, does NOT count as idle, "
                    "so this is neither a nested dispatch, a command in flight nor "
                    "a launch still in progress. Either it finished "
                    "and the report delivery failed (look for the report inside the "
                    "worker's own worktree -- its `work_dir` in `mngr list "
                    f"--format jsonl` for {worker_name} -- under the report's "
                    "relative path, and copy it to the path above), or it stopped "
                    "without reporting (read its transcript: "
                    f"mngr transcript {worker_name}; nudge it with create_worker.py "
                    "reply --task-file <task file> -m 'deliver your report per "
                    "worker-reporting.md'). Not waiting out the remaining timeout.",
                    file=sys.stderr,
                )
                return _AWAIT_IDLE_RC
        if clock() >= deadline:
            print(
                f"create_worker: timed out after {timeout_seconds:g}s waiting for "
                f"{report_path}; the worker may still be alive -- diagnose liveness "
                f"per lead-proxy/liveness.md before invoking the failure flow",
                file=sys.stderr,
            )
            return AWAIT_TIMEOUT_RC
        if report_check_interval_seconds is None:
            sleeper(poll_interval_seconds)
            continue
        waited = 0.0
        while waited < poll_interval_seconds:
            sleeper(report_check_interval_seconds)
            waited += report_check_interval_seconds
            if report_path.is_file() or (
                watch_milestones and _unconsumed_milestones(report_path)
            ):
                break


def _dispatch_subtree(
    root_id: str, records: Sequence[Mapping[str, object]]
) -> tuple[Mapping[str, object], ...]:
    """Every agent whose ``lead_agent`` chain reaches the chat of the agent
    ``root_id``, in post-order (each agent after all of its own workers),
    excluding that chat's own agents.

    The chain is walked by chat id because that is what ``launch`` labels each
    worker with: a rename anywhere in the tree would otherwise sever it, and a
    severed subtree is one a teardown silently leaves running. A worker a
    switch handed to a new agent is reached through each of its chat's agents,
    the retired one included. The order is what lets a teardown work
    deepest-first: a descendant is handled while its lead -- whose worktree
    holds the descendant's runtime dir -- still exists. Records without both an
    ``id`` and a ``name`` are skipped, and a mislabelled cycle cannot loop it.
    """
    workers = [
        record
        for record in records
        if _record_label(record, _LEAD_AGENT_LABEL) is not None
        and _record_field(record, "name") is not None
        and _record_field(record, "id") is not None
    ]
    root = _record_with_id(records, root_id)
    root_chat = root_id if root is None else (_record_chat_id(root) or root_id)
    ordered: list[Mapping[str, object]] = []
    visited = {
        root_id,
        *(
            i
            for r in _chat_members(records, root_chat)
            if (i := _record_field(r, "id"))
        ),
    }

    def _visit(lead_keys: frozenset[str]) -> None:
        for child in workers:
            if (
                _record_label(child, _LEAD_AGENT_LABEL) not in lead_keys
                or _record_id(child) in visited
            ):
                continue
            # Every agent of the child's chat goes together, its current one first and the one that owns the
            # worktree last, after the workers any of them launched.
            child_chat = _record_chat_id(child)
            members = [
                w
                for w in workers
                if _record_chat_id(w) == child_chat and _record_id(w) not in visited
            ]
            visited.update(_record_id(member) for member in members)
            _visit(_lead_chat_ids(records, child))
            ordered.extend(sorted(members, key=_chat_seq, reverse=True))

    _visit(frozenset({root_id}) if root is None else _lead_chat_ids(records, root))
    return tuple(ordered)


def _subtree_of(
    name: str, records: Sequence[Mapping[str, object]]
) -> tuple[Mapping[str, object], ...]:
    """``_dispatch_subtree`` for the agent called ``name``.

    The CLI addresses a teardown by name (that is what a lead has to hand), so
    the name is resolved to the chat the dispatch tree is keyed on. An agent the
    listing does not know has no discoverable subtree: the teardown still runs
    on the named agent itself, and mngr reports its own verdict on it.
    """
    root = _record_named(records, name)
    root_id = None if root is None else _record_field(root, "id")
    return () if root_id is None else _dispatch_subtree(root_id, records)


# Where every flow keeps its runtime dirs (``data/.tasks/<flow>/<slug>/``, per
# AGENTS.md).
_TASKS_DIR = Path("data/.tasks")


def _relocate_task_dirs(
    record: Mapping[str, object], runner: Runner, toplevel: Path | None
) -> bool:
    """Pull the runtime dirs of the workers ``record``'s agent dispatched out
    of its worktree into the caller's tree; returns whether it landed.

    A lead creates each of its workers' runtime dirs (task file, ``consumed/``
    reports, milestones) in its *own* worktree, which a destroy is about to
    remove -- and a lead that has already destroyed a merged sub-worker holds
    the only copy of that sub-worker's runtime dir, with no record left to
    find it by. So the pull is by convention rather than by label: the whole
    ``data/.tasks/`` tree, minus the agent's own runtime dir (the ``runtime_dir``
    label ``launch`` stamped), which the caller already has -- and whose
    worker-side copy carries the worker's own ``report.md``, which back in the
    caller's tree would trip the next launch's stale-report guard. Without the
    label (an older launcher) the agent's own dir cannot be excluded, so the
    pull is skipped.
    """
    name = _record_name(record)
    runtime_dir = _record_label(record, _RUNTIME_DIR_LABEL)
    if runtime_dir is None:
        reason = "it carries no `runtime_dir` label (launched by an older launcher)"
    else:
        excludes: list[str] = []
        own = Path(runtime_dir)
        if own.is_relative_to(_TASKS_DIR):
            excludes.append(f"/{own.relative_to(_TASKS_DIR).as_posix()}")
        if rsync_dir_from(name, _TASKS_DIR, runner, toplevel, excludes):
            return True
        reason = f"`mngr rsync` from {name} failed"
    print(
        f"create_worker: warning: could not relocate the runtime dirs of {name}'s "
        f"workers ({reason}); destroying it anyway.",
        file=sys.stderr,
    )
    return False


def _unmerged_work_warning(record: Mapping[str, object], runner: Runner) -> None:
    """Print one line on what destroying ``record``'s agent leaves unmerged.

    Uncommitted changes are lost with the worktree (dead-worker-recovery.md's
    salvage flow is for that); commits on the worker's branch not in HEAD stay
    on it unless ``--delete-branches`` deletes it. Never blocks:
    ``_branch_deletion_refusal`` guards the commits a branch deletion would lose.
    """
    name = _record_name(record)
    work_dir = _record_field(record, "work_dir")
    if work_dir is None:
        print(
            f"create_worker: {name}: no work_dir in its record; skipping the "
            "unmerged-work check",
            file=sys.stderr,
        )
        return
    status = _git_output(["git", "-C", work_dir, "status", "--porcelain"], runner)
    if status is None:
        dirty_text = "worktree state unknown"
    elif status:
        dirty_text = "worktree has UNCOMMITTED changes (lost with the worktree)"
    else:
        dirty_text = "worktree clean"
    branch = _record_branch(record)
    count = _git_output(["git", "rev-list", "--count", f"HEAD..{branch}"], runner)
    if count is None:
        commits_text = f"branch {branch} not found"
    else:
        commits_text = f"{count or '0'} commit(s) on {branch} not in HEAD"
    print(f"create_worker: {name}: {dirty_text}; {commits_text}", file=sys.stderr)


def _record_branch(record: Mapping[str, object]) -> str:
    # A worker launched with ``--branch`` is on that branch, not the default one.
    return _record_field(record, "initial_branch") or f"mngr/{_record_name(record)}"


def _branch_deletion_refusal(branches: Sequence[str], runner: Runner) -> str | None:
    """Why deleting ``branches`` would lose work, or ``None`` when it would not.

    A commit is lost when, with every one of ``branches`` gone, neither HEAD
    nor any other local branch reaches it. A branch copied under another name
    first therefore passes, and so does one whose pass has been merged. Unlike
    the other git probes this one fails closed: a branch whose history git
    cannot read is not deleted on a guess.

    ``branches`` are checked in order, and a branch the message says to keep
    counts as kept for the ones after it. Passed lead-first, a worker whose
    commits are merged into its lead's branch therefore needs no keep of its
    own.
    """
    listing = _git_output(
        ["git", "for-each-ref", "--format=%(refname)", "refs/heads/"], runner
    )
    if listing is None:
        return "git could not list the local branches, so nothing proves they are safe to delete."
    existing = set(listing.splitlines())
    doomed = [b for b in dict.fromkeys(branches) if f"refs/heads/{b}" in existing]
    kept = sorted(existing - {f"refs/heads/{b}" for b in doomed})
    taken = set(existing)
    lines: list[str] = []
    for branch in doomed:
        count = _git_output(
            [
                "git",
                "rev-list",
                "--count",
                f"refs/heads/{branch}",
                "--not",
                "HEAD",
                *kept,
            ],
            runner,
        )
        if count is None:
            return f"git could not count the commits on {branch}."
        if int(count or "0") > 0:
            stem = f"superseded/{branch.removeprefix('mngr/')}"
            keep_as = stem
            suffix = 2
            while f"refs/heads/{keep_as}" in taken:
                keep_as = f"{stem}-{suffix}"
                suffix += 1
            taken.add(f"refs/heads/{keep_as}")
            kept.append(f"refs/heads/{branch}")
            lines.append(
                f"  {branch}: {count} commit(s) on no other branch; keep them with:\n"
                f"    git branch {keep_as} {branch}"
            )
    if not lines:
        return None
    return (
        "these branches hold commits that neither HEAD nor any other local "
        "branch has:\n" + "\n".join(lines) + "\nKeep each one (the "
        "commands above) and run the destroy again; or pass --discard-unmerged "
        "if the user has said the work is not wanted."
    )


class _LifecycleOutcome(NamedTuple):
    """What happened to one agent during a ``destroy`` or ``stop``."""

    name: str
    action: str
    succeeded: bool
    detail: str


def _print_outcomes(outcomes: Sequence[_LifecycleOutcome]) -> int:
    """Write one line per agent to stderr; ``0`` if all succeeded, else ``1``.

    A partial failure is reported, not hidden: the caller sees which agent is
    still there and why, and the non-zero exit keeps a scripted caller from
    believing the subtree is gone.
    """
    for outcome in outcomes:
        verdict = outcome.action if outcome.succeeded else f"NOT {outcome.action}"
        print(
            f"create_worker: {outcome.name}: {verdict} ({outcome.detail})",
            file=sys.stderr,
        )
    return 0 if all(o.succeeded for o in outcomes) else 1


def _mngr_lifecycle_call(
    subcommand: str, name: str, flags: Sequence[str], action: str, runner: Runner
) -> _LifecycleOutcome:
    argv = ["mngr", subcommand, name, *flags]
    command = " ".join(argv)
    try:
        result = runner.run(argv, check=False, timeout=_MNGR_LIFECYCLE_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        return _LifecycleOutcome(name, action, False, f"`{command}` timed out")
    returncode = getattr(result, "returncode", 0)
    if returncode == 0:
        return _LifecycleOutcome(name, action, True, command)
    return _LifecycleOutcome(name, action, False, f"`{command}` exited {returncode}")


def _orphan_warning(
    name: str, subtree: Sequence[Mapping[str, object]], action: str
) -> None:
    """Name each descendant a ``--no-recursive`` teardown leaves behind."""
    if not subtree:
        return
    listed = ", ".join(
        f"{_record_name(r)} ({_record_field(r, 'state') or 'unknown'})" for r in subtree
    )
    print(
        f"create_worker: warning: {name} {action} without its {len(subtree)} "
        f"descendant worker(s): {listed}. Nothing will clean them up; destroy "
        "each with `create_worker.py destroy --name <name>`.",
        file=sys.stderr,
    )


def destroy(
    name: str,
    runner: Runner | None = None,
    recursive: bool = True,
    delete_branches: bool = False,
    discard_unmerged: bool = False,
) -> int:
    """Destroy the worker agent and (by default) every worker under it.

    Deepest first, the root last, so each agent's worktree is still there when
    the runtime dirs of the workers it dispatched are pulled out of it.
    RUNNING descendants are destroyed too -- a superseded pass's in-flight
    siblings are exactly what needs to go. Branches survive unless
    ``delete_branches`` adds ``-b``, and then nothing is destroyed while a
    destroyed agent's branch holds commits no other branch has, unless
    ``discard_unmerged`` says to. A worker's branch is ``mngr/<name>`` unless
    ``launch`` was given a ``--branch`` spec; ``read_worker_branch`` reports
    whichever it is, but only while the agent still exists -- so read it before
    destroying. A worker a switch handed to a new agent goes with the agents it
    retired, after the current one: the first of them owns the worktree. Every
    step is best-effort; one outcome line per agent, and ``0`` only if every
    agent was destroyed.
    """
    runner = runner or Runner()
    records = _agent_records(runner)
    subtree = _subtree_of(name, records)
    toplevel = _repo_toplevel(runner)
    flags = ["--force", "-b"] if delete_branches else ["--force"]
    outcomes: list[_LifecycleOutcome] = []
    doomed_subtree = subtree if recursive else ()
    own = _record_named(records, name)
    if delete_branches and not discard_unmerged:
        branches = [f"mngr/{name}" if own is None else _record_branch(own)]
        branches.extend(_record_branch(r) for r in reversed(doomed_subtree))
        refusal = _branch_deletion_refusal(branches, runner)
        if refusal is not None:
            print(f"create_worker: not destroying {name}: {refusal}", file=sys.stderr)
            return 2
    if not recursive:
        _orphan_warning(name, subtree, "destroyed")
    for record in doomed_subtree:
        if _is_current_member(record, records):
            _relocate_task_dirs(record, runner, toplevel)
            _unmerged_work_warning(record, runner)
        child = _record_name(record)
        outcomes.append(
            _mngr_lifecycle_call("destroy", child, flags, "destroyed", runner)
        )
    if own is not None:
        _relocate_task_dirs(own, runner, toplevel)
        _unmerged_work_warning(own, runner)
    outcomes.append(_mngr_lifecycle_call("destroy", name, flags, "destroyed", runner))
    for retired in _retired_members(own, records):
        outcomes.append(
            _mngr_lifecycle_call(
                "destroy", _record_name(retired), flags, "destroyed", runner
            )
        )
    return _print_outcomes(outcomes)


def _is_current_member(
    record: Mapping[str, object], records: Sequence[Mapping[str, object]]
) -> bool:
    """Whether ``record`` is its chat's current agent, rather than one a switch retired, which shares its worktree."""
    current = _active_member(records, _record_chat_id(record) or "")
    return current is None or _record_field(current, "id") == _record_field(
        record, "id"
    )


def _retired_members(
    own: Mapping[str, object] | None, records: Sequence[Mapping[str, object]]
) -> tuple[Mapping[str, object], ...]:
    """The other agents of ``own``'s chat, latest first: the ones a switch retired. None for an agent the
    listing does not show."""
    if own is None:
        return ()
    own_id = _record_field(own, "id")
    return tuple(
        sorted(
            (
                r
                for r in _chat_members(records, _record_chat_id(own) or "")
                if _record_field(r, "id") != own_id
                and _record_field(r, "name") is not None
            ),
            key=_chat_seq,
            reverse=True,
        )
    )


def stop(name: str, runner: Runner | None = None, recursive: bool = True) -> int:
    """Stop the worker agent and (by default) every worker under it.

    ``mngr stop <agent> --archive`` per agent, children first and the root
    last: processes go, worktrees and branches stay, and the ``archived_at``
    label marks each one as stopped by its lead on purpose -- which is how
    dead-worker-recovery.md tells a deliberately stopped worker from a crashed
    one whose restart is worth trying. Nothing is relocated: a stopped
    subtree's worktrees are still there to read. Each agent's
    ``run_in_background.py`` commands end just before its stop, their markers
    kept (``_stop_background_commands``).
    """
    runner = runner or Runner()
    records = _agent_records(runner)
    subtree = _subtree_of(name, records)
    outcomes: list[_LifecycleOutcome] = []
    if not recursive:
        _orphan_warning(name, subtree, "stopped")
        subtree = ()
    for record in subtree:
        child = _record_name(record)
        _stop_background_commands(child, _record_chat_id(record))
        outcomes.append(
            _mngr_lifecycle_call("stop", child, ["--archive"], "stopped", runner)
        )
    root = _record_named(records, name)
    _stop_background_commands(name, None if root is None else _record_chat_id(root))
    outcomes.append(
        _mngr_lifecycle_call("stop", name, ["--archive"], "stopped", runner)
    )
    return _print_outcomes(outcomes)


def _stop_background_commands(name: str, chat_id: str | None) -> None:
    """End the worker's ``run_in_background.py`` commands before it is stopped, keeping their markers. The stop
    ends each command, and its runner, left running, would report that through the chat app, which starts the
    archived worker again to take it; a reply that brings the worker back tells it which will never report. A
    worker whose markers cannot be read is stopped all the same, with a warning."""
    if chat_id is None:
        return
    try:
        markers.stop_runners(markers.marker_root(os.environ), chat_id)
    except OSError as e:
        print(
            f"create_worker: warning: could not end the background commands of {name} before stopping it: {e}",
            file=sys.stderr,
        )


# The chat app's chat listing, which carries each chat's switch while one is under way.
_CHATS_PATH = "/api/chats"
# How long ``switch-account`` waits for a switch to land: a move to another lane first asks the worker for a
# summary, which the chat app waits up to five minutes for.
_SWITCH_TIMEOUT_SECONDS = 600.0
_SWITCH_POLL_INTERVAL_SECONDS = 2.0


def _own_account(records: Sequence[Mapping[str, object]]) -> str | None:
    """The account the agent running this script is bound to, from its ``account`` label; None outside an agent
    or for one that carries no label."""
    own_id = os.environ.get("MNGR_AGENT_ID")
    own = None if not own_id else _record_with_id(records, own_id)
    return None if own is None else _record_label(own, _ACCOUNT_LABEL)


def switch_account(
    name: str,
    account_id: str | None,
    runner: Runner | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Move the worker called ``name`` to ``account_id`` (the lead's own account when None) and wait for it.

    The chat app decides how: in place when the account is on the worker's own lane, else onto a new agent of the
    worker's chat that keeps its worktree, branch and labels. Either way the chat id the task file names still
    reaches the worker. A worker already on the account is left alone. Returns 0 once the move has landed, 1 when
    the chat app refused it, could not be reached, or the move failed or did not land in time, or when it landed
    but the messages it drained off the worker's queue could not be sent to it again, and 2 for a name or an
    account that cannot be resolved.
    """
    runner = runner or Runner()
    records = _agent_records(runner)
    worker = _record_named(records, name)
    chat_id = None if worker is None else _record_chat_id(worker)
    if worker is None or chat_id is None:
        print(f"create_worker: no agent named {name!r} to move", file=sys.stderr)
        return 2
    target = account_id or _own_account(records)
    if target is None:
        print(
            "create_worker: this agent carries no account label to move the worker to; "
            "pass --account <account id>",
            file=sys.stderr,
        )
        return 2
    if _record_label(worker, _ACCOUNT_LABEL) == target:
        print(
            f"create_worker: {name} already runs on account {target}", file=sys.stderr
        )
        return 0
    try:
        answer = runner.switch_chat_account(chat_id, target)
    except message_chat.ChatAppUnreachableError as e:
        print(f"create_worker: could not move {name}: {e}", file=sys.stderr)
        return 1
    except (OSError, http.client.HTTPException) as e:
        print(
            f"create_worker: the chat app dropped the request to move {name} ({e}); "
            "it may have started the move, so check the worker's chat before trying again",
            file=sys.stderr,
        )
        return 1
    if answer.status != 202:
        print(
            f"create_worker: the chat app refused to move {name} to account {target} "
            f"(HTTP {answer.status}): {answer.detail}",
            file=sys.stderr,
        )
        return 1
    print(f"create_worker: moving {name} to account {target}", file=sys.stderr)
    landed_rc = _await_switch(name, chat_id, target, runner, clock, sleep)
    returned = (
        answer.body.get("returned_block") if isinstance(answer.body, dict) else None
    )
    if landed_rc != 0 or not isinstance(returned, str) or not returned.strip():
        return landed_rc
    # The switch took back what was queued for the worker; it goes to the worker again once it runs on the account.
    if runner.send_message(chat_id, returned) in _MESSENGER_DELIVERED_RCS:
        return 0
    print(
        f"create_worker: {name} moved, but the messages queued for it before the move could not be sent again; "
        f"send them with `reply`:\n{returned}",
        file=sys.stderr,
    )
    return 1


def _await_switch(
    name: str,
    chat_id: str,
    target: str,
    runner: Runner,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> int:
    """Wait for the chat's switch to land (its listing carries none) or fail (its phase is ``failed``)."""
    deadline = clock() + _SWITCH_TIMEOUT_SECONDS
    while True:
        chat = next(
            (c for c in runner.chat_snapshots() or () if c.get("chat_id") == chat_id),
            None,
        )
        switch = None if chat is None else chat.get("handoff")
        if chat is not None and switch is None:
            print(
                f"create_worker: {name} now runs on account {target}", file=sys.stderr
            )
            return 0
        if isinstance(switch, dict) and switch.get("phase") == "failed":
            print(
                f"create_worker: moving {name} to account {target} failed: {switch.get('error')}",
                file=sys.stderr,
            )
            return 1
        if clock() >= deadline:
            print(
                f"create_worker: moving {name} to account {target} had not landed after "
                f"{int(_SWITCH_TIMEOUT_SECONDS)}s; its chat shows how far it got",
                file=sys.stderr,
            )
            return 1
        sleep(_SWITCH_POLL_INTERVAL_SECONDS)


# Exit code for a report that could not be delivered at all: the task file named
# no lead work dir and ``mngr list`` could not supply one. Shares ``launch``'s
# "unusable inputs" code -- from the caller's side both mean the command did
# nothing useful and needs a human.
_REPORT_UNDELIVERABLE_RC = 2


def _report_undeliverable(report_path: Path, reason: str) -> int:
    """Report a delivery failure on stderr and return the failure exit code."""
    print(
        f"create_worker: the report was written to {report_path} in this "
        f"worker's own tree but could NOT be delivered to the lead: {reason}. "
        "From the lead's side an undelivered report is indistinguishable from a "
        "hung worker, so this is a hard failure: deliver it by hand (copy it to "
        "the same relative path inside the lead's work dir) or fix the missing "
        "piece and re-run.",
        file=sys.stderr,
    )
    return _REPORT_UNDELIVERABLE_RC


def _deliver_report_through_listing(
    report_text: str,
    report_path: Path,
    worker_name: str | None,
    runner: Runner,
) -> int:
    """Copy the report into the lead's work dir, resolved through ``mngr list``.

    The fallback for a task file that names no ``lead_work_dir`` -- one written
    by a launcher that predates the stamp, or launched from outside an agent.
    Two lookups in one listing give a real destination on disk without either
    agent's cooperation: the worker's own agent record carries the
    ``lead_agent`` label ``launch`` attached at create time (the lead's chat
    id), and that chat's current agent carries its ``work_dir``. Because
    ``finish_report_path`` is repo-relative, joining it onto the lead's work dir
    is the same file the lead's ``await`` is polling for.

    Every way this can fail names the piece that was missing and returns
    ``_REPORT_UNDELIVERABLE_RC``.
    """
    if not worker_name:
        return _report_undeliverable(
            report_path,
            "this worker's own name is unknown (MNGR_AGENT_NAME is unset and "
            "--worker-name was not passed), so there is nothing to look its "
            "lead up by",
        )
    records = _agent_records(runner)
    own_record = _record_named(records, worker_name)
    if own_record is None:
        return _report_undeliverable(
            report_path, f"`mngr list` has no agent record named {worker_name!r}"
        )
    lead_id = _record_label(own_record, _LEAD_AGENT_LABEL)
    if lead_id is None:
        return _report_undeliverable(
            report_path,
            f"the agent record for {worker_name!r} carries no `lead_agent` "
            "label, so its lead is unknown",
        )
    lead_record = _lead_record(records, lead_id)
    if lead_record is None:
        return _report_undeliverable(
            report_path,
            f"`mngr list` has no agent record with id {lead_id!r}, the lead "
            f"{worker_name!r} is labelled with",
        )
    work_dir = _record_field(lead_record, "work_dir")
    if work_dir is None:
        return _report_undeliverable(
            report_path, f"the agent record with id {lead_id!r} carries no `work_dir`"
        )
    if report_path.is_absolute():
        # Joining an absolute path onto the work dir yields the path itself, so
        # this would "deliver" the report to the copy already in the worker's own
        # tree and report success -- exactly the silent non-delivery this whole
        # path exists to prevent.
        return _report_undeliverable(
            report_path,
            "`finish_report_path` is absolute, so it cannot be resolved against "
            f"the lead's work dir ({work_dir}); this delivery needs the "
            "repo-relative path both sides share",
        )
    destination = Path(work_dir) / report_path
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(report_text, encoding="utf-8")
    print(str(destination))
    return 0


def report_to_lead(
    task_file: Path,
    report_type: str,
    name: str,
    body_file: Path,
    runner: Runner | None = None,
    worker_name: str | None = None,
) -> int:
    """Write this worker's report and deliver it to its lead. Returns an exit code.

    The worker side of the dispatch contract, and the exact mirror of what
    ``await`` waits for. The report is written at the task file's
    ``finish_report_path`` *within the worker's own tree* -- that path is
    repo-relative, so the same string names the file on both sides -- carrying
    the ``type``/``name`` frontmatter ``parse_report`` reads. Delivery then
    copies it to the same relative path under the lead's ``lead_work_dir``,
    which is where the lead's poll is looking.

    A plain copy rather than a push to a named agent: every worktree in a
    dispatch hangs off one repo on one host, so the lead's checkout is a local
    path for the worker at any depth, and nothing has to be addressed or stay
    named. When the task file carries no ``lead_work_dir`` (a launcher that
    predates the stamp), delivery falls back to resolving the lead's work dir
    from ``mngr list`` by the ``lead_agent`` id. When neither works the command
    fails loudly with ``_REPORT_UNDELIVERABLE_RC``: from the lead's side, a
    worker that finished but could not say so is indistinguishable from a hung
    one, so a silent non-delivery is the one outcome this must never produce.

    ``worker_name`` (the worker's own ``MNGR_AGENT_NAME``) is only needed by the
    fallback, which looks the worker up to read its ``lead_agent`` label.
    """
    runner = runner or Runner()
    if not body_file.is_file():
        print(f"create_worker: --body-file not found: {body_file}", file=sys.stderr)
        return _REPORT_UNDELIVERABLE_RC
    # A missing/malformed ``finish_report_path`` is an authoring bug in the task
    # file, so let it raise with a full traceback (as ``await`` does) rather than
    # degrading into a terse message about a file the worker cannot fix.
    report_path = _read_finish_report_path(task_file)
    lead_work_dir = _read_frontmatter_field(task_file, _LEAD_WORK_DIR_FIELD)

    body = body_file.read_text(encoding="utf-8").strip("\n")
    report_text = f"---\ntype: {report_type}\nname: {name}\n---\n\n{body}\n"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(report_text, encoding="utf-8")

    if lead_work_dir is None:
        print(
            f"create_worker: the task file names no `{_LEAD_WORK_DIR_FIELD}`, so "
            "there is no path to deliver the report to; resolving the lead "
            "through `mngr list` instead.",
            file=sys.stderr,
        )
    elif report_path.is_absolute():
        # An absolute path joined onto the work dir is the path itself, so the
        # copy would "deliver" the report to the one already in this worker's
        # tree and return success -- the silent non-delivery this must never
        # produce. The listing fallback refuses it for the same reason.
        print(
            "create_worker: `finish_report_path` is absolute, so it cannot be "
            f"resolved against the lead's work dir ({lead_work_dir}); resolving "
            "the lead through `mngr list` instead.",
            file=sys.stderr,
        )
    else:
        destination = Path(lead_work_dir) / report_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(report_text, encoding="utf-8")
        print(str(destination))
        return 0
    return _deliver_report_through_listing(
        report_text, report_path, worker_name, runner
    )


def _emit_run_result(
    payload: Mapping[str, object], stream: TextIO, result_path: Path | None
) -> None:
    """Write the run-result JSON to stdout and, if given, to a dedicated file.

    The file is the machine contract for programmatic callers: they read the exact
    payload from a path they chose, rather than guessing which stdout line is the
    result. Stdout still carries the JSON for humans and shell callers.
    """
    line = json.dumps(payload)
    stream.write(line + "\n")
    if result_path is not None:
        result_path.parent.mkdir(parents=True, exist_ok=True)
        result_path.write_text(line, encoding="utf-8")


def launch_sync(
    name: str,
    template: str,
    runtime_dir: Path,
    task_file: Path,
    timeout_seconds: float,
    poll_interval_seconds: float,
    destroy_on_finish: bool = True,
    state_dir: Path | None = None,
    runner: Runner | None = None,
    sleeper: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    out: TextIO | None = None,
    result_path: Path | None = None,
    archive_timestamp: Callable[[], str] = _utc_timestamp,
    branch: str | None = None,
) -> int:
    """Launch a worker, wait for its report in the *foreground*, emit JSON, destroy.

    The blocking path for non-interactive callers (services). Returns the
    launch exit code if launch fails, the await timeout code if the report never
    appears (without destroying -- the report may still be coming), or 0 once a
    report is collected. Writes a single JSON object to ``out`` (default stdout)
    describing the outcome: ``timed_out`` plus the report ``type``/``name``/``body``
    and the worker ``branch``. When ``result_path`` is set, the same JSON is also
    written there as the machine-readable contract for programmatic callers.
    Milestones are not watched: callers want one terminal result.
    """
    runner = runner or Runner()
    stream: TextIO = sys.stdout if out is None else out

    # Resolve the wait target *before* creating the worker: a missing/malformed
    # ``finish_report_path`` is an authoring bug, and reading it up front keeps it
    # from half-creating a worker (matching ``launch``'s preflight contract). The
    # field comes from the task file's frontmatter, which already exists, so this
    # is safe to read this early.
    report_path = _read_finish_report_path(task_file)

    launch_rc = launch(
        name=name,
        template=template,
        runtime_dir=runtime_dir,
        task_file=task_file,
        state_dir=state_dir,
        runner=runner,
        branch=branch,
    )
    if launch_rc != 0:
        return launch_rc

    # Read the branch now, not after the await. The worker exists from here on, so
    # mngr can answer; and if it cannot, this is the moment to say so. Left until
    # after the wait, a failure here would surface only once the worker had run to
    # completion, and would discard the report we had just collected.
    try:
        worker_branch = read_worker_branch(name, runner)
    except WorkerBranchUnknownError as branch_error:
        # The worker exists but we cannot name the branch our caller is supposed to
        # merge from, so proceeding is not an option. Destroy it rather than leaking
        # it: this file's own rule (see ``_flush_common_transcript``) is that a
        # failure here must not orphan a half-launched worker, and an orphan also
        # wedges the next call -- ``launch`` refuses a stale report and ``mngr
        # create`` refuses the duplicate name, so the task could not be retried
        # without manual cleanup.
        if destroy(name, runner) != 0:
            # Both facts matter and neither may replace the other: the branch error
            # is why we are here, and the destroy failing means the cleanup this
            # path promises did not happen, so a worker really is orphaned.
            raise WorkerBranchUnknownError(
                f"{branch_error}; and the worker could not be destroyed afterwards "
                f"(see the outcome line above), so agent {name!r} is orphaned -- "
                f"clean it up with `create_worker.py destroy --name {name}` before "
                "retrying"
            ) from branch_error
        raise

    buffer = io.StringIO()
    await_rc = await_report(
        report_path=report_path,
        timeout_seconds=timeout_seconds,
        poll_interval_seconds=poll_interval_seconds,
        sleeper=sleeper,
        clock=clock,
        out=buffer,
        worker_name=name,
        pending_shed_check=_worker_has_pending_shed,
        idle_check=functools.partial(
            _worker_is_idle, task_file=task_file, runner=runner
        ),
        archive_timestamp=archive_timestamp,
        # A milestone returned here would be emitted as *the* run result and the
        # still-hardening worker destroyed.
        watch_milestones=False,
    )
    if await_rc != 0:
        # Timed out: leave the worker alive for liveness diagnosis.
        _emit_run_result(
            {
                "timed_out": True,
                "type": None,
                "name": None,
                "body": "",
                "branch": worker_branch,
                "raw_report": "",
            },
            stream,
            result_path,
        )
        return await_rc

    report = parse_report(buffer.getvalue())
    # The report has already been consumed into ``consumed/`` by ``await_report``
    # -- ``launch`` refuses to start if anything sits at ``finish_report_path``,
    # and ``destroy`` only removes the worker's agent/worktree, not this report,
    # which lives in the caller's runtime dir. Without that archive the next
    # ``launch_sync`` on the same task file (the fixed-path pattern services use)
    # would be trapped by its own previous report. Milestones are archived for
    # the same reason.
    _archive_milestones(report_path)
    # A failed destroy is reported alongside the result, not instead of it:
    # the caller has the report either way.
    destroy_failed = destroy_on_finish and destroy(name, runner) != 0
    _emit_run_result(
        {
            "timed_out": False,
            "type": report.report_type,
            "name": report.name,
            "body": report.body,
            "branch": worker_branch,
            "raw_report": report.raw,
            "destroy_failed": destroy_failed,
        },
        stream,
        result_path,
    )
    return 1 if destroy_failed else 0


def _run_launch(args: argparse.Namespace, runner: Runner | None) -> int:
    state_dir_env = os.environ.get("MNGR_AGENT_STATE_DIR")
    state_dir = Path(state_dir_env) if state_dir_env else None
    return launch(
        name=args.name,
        template=args.template,
        runtime_dir=args.runtime_dir,
        task_file=args.task_file,
        state_dir=state_dir,
        runner=runner,
        branch=args.branch,
    )


def await_worker(
    name: str,
    task_file: Path,
    *,
    timeout_seconds: float = _parse_duration(_DEFAULT_TIMEOUT),
    poll_interval_seconds: float = _parse_duration(_DEFAULT_POLL_INTERVAL),
    report_check_interval_seconds: float | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> int:
    """What the ``await`` subcommand does: block on the next report of the worker ``name``, print it, and
    archive it. ``await_report`` has what each exit code means and what the intervals and ``should_stop`` do."""
    # A missing/malformed ``finish_report_path`` is an authoring bug in the task
    # file; let the ValueError raise for a full traceback rather than swallowing
    # it into a terse exit-2 message (matches ``launch``'s handling above).
    report_path = _read_finish_report_path(task_file)
    buffer = io.StringIO()
    # Watch the shed ledger so a worker paused for memory pressure surfaces
    # promptly (and actionably) instead of as a silent 30-minute timeout. The
    # worker name is the same ``--name`` the caller passed to ``launch``, so it
    # is a required argument here rather than something re-derived from the task
    # file or the directory layout.
    try:
        await_rc = await_report(
            report_path=report_path,
            timeout_seconds=timeout_seconds,
            poll_interval_seconds=poll_interval_seconds,
            report_check_interval_seconds=report_check_interval_seconds,
            should_stop=should_stop,
            out=buffer,
            worker_name=name,
            pending_shed_check=_worker_has_pending_shed,
            idle_check=functools.partial(
                _worker_is_idle, task_file=task_file, runner=Runner()
            ),
        )
    finally:
        # A report is written before it is archived, and stdout is the only
        # place the lead is shown it, so it is printed even if archiving raised.
        text = buffer.getvalue()
        sys.stdout.write(text)
    if await_rc == 0 and parse_report(text).report_type == "status":
        # A lead that merged a milestone earlier tends to handle the terminal
        # report as one more such merge, and so skips what only it carries.
        # Flushed first so the note follows the report in a shared log.
        sys.stdout.flush()
        print(
            "create_worker: this is the worker's final report, not a milestone "
            "or a gate. Before you act on it or tell the user anything, read the "
            "step of your skill that handles a final report, and "
            '.agents/shared/references/lead-proxy.md ("Terminal status: act and '
            'stop polling") where that step sends you to it.',
            file=sys.stderr,
        )
    return await_rc


def consumed_report_exists(
    task_file: Path, report_type: str, name: str, lead_work_dir: Path = Path(".")
) -> bool:
    """Whether an await has handed over a report of this type and name from the worker ``task_file`` was
    given to, whichever await it was. ``lead_work_dir`` is the checkout the task's report path is relative to."""
    report_path = lead_work_dir / _read_finish_report_path(task_file)
    archived_as = f"*-{report_type}-{name}{report_path.suffix}"
    return any(_consumed_dir(report_path).glob(archived_as))


def _run_await(args: argparse.Namespace) -> int:
    return await_worker(
        args.name,
        args.task_file,
        timeout_seconds=args.timeout,
        poll_interval_seconds=args.poll_interval,
        report_check_interval_seconds=args.report_check_interval,
    )


def _run_launch_sync(args: argparse.Namespace, runner: Runner | None) -> int:
    # Validate the wait target up front so a missing/malformed field fails like
    # await -- a ValueError here is an authoring bug, so let it raise with a full
    # traceback rather than swallowing it.
    _read_finish_report_path(args.task_file)
    state_dir_env = os.environ.get("MNGR_AGENT_STATE_DIR")
    state_dir = Path(state_dir_env) if state_dir_env else None
    try:
        return launch_sync(
            name=args.name,
            template=args.template,
            runtime_dir=args.runtime_dir,
            task_file=args.task_file,
            timeout_seconds=args.timeout,
            poll_interval_seconds=args.poll_interval,
            destroy_on_finish=not args.keep_agent,
            state_dir=state_dir,
            runner=runner,
            result_path=args.result_json,
            branch=args.branch,
        )
    except WorkerBranchUnknownError as e:
        # Not an authoring bug like the ValueError above: mngr answered, and its
        # answer was that it cannot name the branch. That is an ordinary run-time
        # failure of this command, so it reports like every other one instead of
        # reaching the caller as a traceback.
        sys.stderr.write(f"create_worker: {e}\n")
        return 2


def _run_report(args: argparse.Namespace, runner: Runner | None) -> int:
    # The worker's own name comes from the environment mngr already gives it, so
    # the prose never has to interpolate it; ``--worker-name`` exists for the
    # cases where there is no such environment (a manual run, or a test).
    return report_to_lead(
        task_file=args.task_file,
        report_type=args.type,
        name=args.name,
        body_file=args.body_file,
        runner=runner,
        worker_name=args.worker_name or os.environ.get("MNGR_AGENT_NAME"),
    )


def _run_destroy(args: argparse.Namespace, runner: Runner | None) -> int:
    return destroy(
        args.name,
        runner,
        recursive=not args.no_recursive,
        delete_branches=args.delete_branches,
        discard_unmerged=args.discard_unmerged,
    )


def _run_stop(args: argparse.Namespace, runner: Runner | None) -> int:
    return stop(args.name, runner, recursive=not args.no_recursive)


def _run_reply(args: argparse.Namespace, runner: Runner | None) -> int:
    return reply(
        task_file=args.task_file,
        message=args.message,
        message_file=args.message_file,
        runner=runner,
    )


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI parser.

    Separate from ``main`` so the skill prose that invokes this script can be
    checked against the real argument surface (subcommands and flags) without
    running a command.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    launch_parser = subparsers.add_parser(
        "launch", help="Create the worker and hand it the task (synchronous)."
    )
    launch_parser.add_argument(
        "--name",
        required=True,
        help="Worker name; also names the default branch (mngr/<name>) unless "
        "--branch says otherwise.",
    )
    launch_parser.add_argument(
        "--template",
        required=True,
        help="mngr create role template (e.g. 'worker').",
    )
    launch_parser.add_argument(
        "--runtime-dir",
        required=True,
        type=Path,
        help="Existing runtime directory synced verbatim into the worker's worktree.",
    )
    launch_parser.add_argument(
        "--task-file",
        required=True,
        type=Path,
        help="Markdown task file (must already exist; typically inside --runtime-dir).",
    )
    launch_parser.add_argument(
        "--branch",
        default=None,
        help="Optional mngr --branch spec. Omit to branch mngr/<name> from the "
        "current HEAD (the default). Pass an existing branch (e.g. "
        "mngr/update-<slug>) to have the worker check it out directly and extend "
        "it, instead of branching anew. The branch must not be checked out in "
        "another worktree at create time.",
    )

    await_parser = subparsers.add_parser(
        "await",
        help="Block until the worker's report file appears (or an unconsumed "
        "milestone lands beside it), then print it. "
        "Run it through system/scripts/workspace_bare_scripts/run_in_background.py --waiter, then end the turn -- "
        "its result arrives in your chat and wakes you. Re-invoke once per gate cycle.",
    )
    await_parser.add_argument(
        "--task-file",
        required=True,
        type=Path,
        help="Same task file as launch; its frontmatter `finish_report_path` "
        "names the file to wait for.",
    )
    await_parser.add_argument(
        "--name",
        required=True,
        help="Worker name (the same one passed to launch). Used to watch the "
        "shed ledger so a worker paused for memory pressure is surfaced promptly "
        "(and actionably) instead of as a silent timeout.",
    )
    await_parser.add_argument(
        "--timeout",
        default=_DEFAULT_TIMEOUT,
        type=_parse_duration,
        help=f"Max wait before giving up (default {_DEFAULT_TIMEOUT}). "
        "Accepts e.g. '30m', '90s', '1h', or bare seconds.",
    )
    await_parser.add_argument(
        "--poll-interval",
        default=_DEFAULT_POLL_INTERVAL,
        type=_parse_duration,
        help=f"How often to check for the report (default {_DEFAULT_POLL_INTERVAL}).",
    )
    await_parser.add_argument(
        "--report-check-interval",
        default=None,
        type=_parse_duration,
        help="Between polls, look for the report alone this often, so it is handed over "
        "sooner without the worker's state being listed more often (default: only at each poll).",
    )

    launch_sync_parser = subparsers.add_parser(
        "launch-sync",
        help="Blocking launch + foreground await + structured-result JSON + "
        "destroy, in one call. For non-interactive callers (services).",
    )
    launch_sync_parser.add_argument(
        "--name",
        required=True,
        help="Worker name; also names the default branch (mngr/<name>) unless "
        "--branch says otherwise.",
    )
    launch_sync_parser.add_argument(
        "--template",
        required=True,
        help="mngr create role template (e.g. 'worker').",
    )
    launch_sync_parser.add_argument(
        "--runtime-dir",
        required=True,
        type=Path,
        help="Existing runtime directory synced verbatim into the worker's worktree.",
    )
    launch_sync_parser.add_argument(
        "--task-file",
        required=True,
        type=Path,
        help="Markdown task file; its frontmatter `finish_report_path` names the "
        "report to wait for.",
    )
    launch_sync_parser.add_argument(
        "--timeout",
        default=_DEFAULT_TIMEOUT,
        type=_parse_duration,
        help=f"Max wait for the report (default {_DEFAULT_TIMEOUT}).",
    )
    launch_sync_parser.add_argument(
        "--poll-interval",
        default=_DEFAULT_POLL_INTERVAL,
        type=_parse_duration,
        help=f"How often to check for the report (default {_DEFAULT_POLL_INTERVAL}).",
    )
    launch_sync_parser.add_argument(
        "--keep-agent",
        action="store_true",
        help="Do not destroy the worker after a report is collected "
        "(default: destroy). A timeout never destroys regardless.",
    )
    launch_sync_parser.add_argument(
        "--result-json",
        type=Path,
        default=None,
        help="Also write the result JSON to this path (the machine-readable "
        "contract for programmatic callers; stdout still carries it too).",
    )
    launch_sync_parser.add_argument(
        "--branch",
        default=None,
        help="Optional mngr --branch spec (see `launch --branch`). Omit for the "
        "default (branch mngr/<name> from the current HEAD).",
    )

    report_parser = subparsers.add_parser(
        "report",
        help="Worker side: write this run's report and copy it into the lead's "
        "work dir (with a `mngr list` fallback). Fails loudly if neither lands.",
    )
    report_parser.add_argument(
        "--task-file",
        required=True,
        type=Path,
        help="This worker's own task file (the `task_file` path stamped in the "
        "frontmatter it was sent); its `finish_report_path` says where the "
        "report goes and its `lead_work_dir` which checkout to put it in.",
    )
    report_parser.add_argument(
        "--type",
        required=True,
        help="Report kind: `gate` (mid-flight, the lead answers and you resume) "
        "or `status` (terminal).",
    )
    report_parser.add_argument(
        "--name",
        required=True,
        help="Report name -- the flow-specific marker the lead dispatches on "
        "(e.g. `done`, `stuck`, `question`). See the worker's SKILL.md for the "
        "names its operation defines.",
    )
    report_parser.add_argument(
        "--body-file",
        required=True,
        type=Path,
        help="File holding the report body: the prose below the frontmatter, "
        "addressed to the user.",
    )
    report_parser.add_argument(
        "--worker-name",
        default=None,
        help="This worker's own agent name (default: $MNGR_AGENT_NAME). Used "
        "only by the fallback delivery, which reads this worker's `lead_agent` "
        "label out of `mngr list`.",
    )

    destroy_parser = subparsers.add_parser(
        "destroy",
        help="Destroy a worker agent and, by default, every worker under it; "
        "its branch (mngr/<name> by default, or whatever --branch resolved to) "
        "survives unless --delete-branches.",
    )
    destroy_parser.add_argument("--name", required=True, help="Worker name to destroy.")
    destroy_parser.add_argument(
        "--no-recursive",
        action="store_true",
        help="Destroy only this agent; warn about each descendant left behind.",
    )
    destroy_parser.add_argument(
        "--delete-branches",
        action="store_true",
        help="Also delete each destroyed agent's branch if mngr created it (a "
        "pre-existing branch a worker was launched on is kept). Refuses, before "
        "destroying anything, while a branch holds commits that neither HEAD nor "
        "any other local branch has, and prints the command that keeps each one.",
    )
    destroy_parser.add_argument(
        "--discard-unmerged",
        action="store_true",
        help="With --delete-branches, delete branches even when that loses their "
        "commits; only when the user has said that work is not wanted.",
    )

    stop_parser = subparsers.add_parser(
        "stop",
        help="Stop a worker agent and, by default, every worker under it "
        "(mngr stop --archive); worktrees and branches stay.",
    )
    stop_parser.add_argument("--name", required=True, help="Worker name to stop.")
    stop_parser.add_argument(
        "--no-recursive",
        action="store_true",
        help="Stop only this agent; warn about each descendant left running.",
    )

    reply_parser = subparsers.add_parser(
        "reply",
        help="Send the lead's reply (a gate answer, a nudge) to the worker's chat, "
        "through the chat app, addressed by the id launch stamped into the task file. "
        "Revives a worker that is not running and blanks an archived_at label "
        "stop set.",
    )
    reply_parser.add_argument(
        "--task-file",
        required=True,
        type=Path,
        help="Same task file as launch; its frontmatter `worker_chat_id` names the worker.",
    )
    reply_source = reply_parser.add_mutually_exclusive_group(required=True)
    reply_source.add_argument("-m", "--message", help="The reply text.")
    reply_source.add_argument(
        "--message-file", type=Path, help="A file whose contents are the reply."
    )

    switch_parser = subparsers.add_parser(
        "switch-account",
        help="Move a worker to another signed-in account, the lead's own by default, "
        "through the chat app, and wait until the move has landed or failed.",
    )
    switch_parser.add_argument("--name", required=True, help="Worker name to move.")
    switch_parser.add_argument(
        "--account",
        help="The account id to move it to; omitted, the account this agent runs on.",
    )
    return parser


def main(argv: Sequence[str] | None = None, runner: Runner | None = None) -> int:
    """CLI entry point. Tests inject ``runner`` to capture the launch argv lifecycle."""
    args = build_parser().parse_args(argv)

    if args.command == "launch":
        return _run_launch(args, runner)
    if args.command == "launch-sync":
        return _run_launch_sync(args, runner)
    if args.command == "report":
        return _run_report(args, runner)
    if args.command == "destroy":
        return _run_destroy(args, runner)
    if args.command == "stop":
        return _run_stop(args, runner)
    if args.command == "reply":
        return _run_reply(args, runner)
    if args.command == "switch-account":
        return switch_account(args.name, args.account, runner)
    return _run_await(args)
