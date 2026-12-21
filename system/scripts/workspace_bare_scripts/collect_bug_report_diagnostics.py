"""Resident in-workspace collector for bug-report diagnostics.

Invoked by the Imbue Studio desktop app via a small ``mngr exec`` as
``python3 system/scripts/collect_bug_report_diagnostics.py [--logs]
[--transcript] [--scan-timeout=<seconds>] [--budget-seconds=<seconds>]``.
Under --budget-seconds the collection works to that deadline and ships what it
gathered in time rather than nothing. No venv and no third-party imports: beyond
the standard library it imports only the stdlib-only ``supervisord_client``,
which its entry file puts on sys.path, targeting the container's system python3
(3.11+).

Prints exactly one line -- the base64 of a zip -- and nothing at all when no
content type was requested. Under --logs the zip holds ``metadata.json`` plus
one ``logs/<program>.log`` member per collected service log, and one
``agent-logs/<agent-name>/<file>`` per harness log -- services run under
supervisord and agents run under tmux, so the two halves come from different
places and neither sees the other's failures. A harness that keeps a structured
log database rather than a text log (codex's app-server) contributes it too,
rendered to text as ``agent-logs/<agent-name>/<db>.log``. The update flow's own
records ride under --logs as well, as ``update-apply/<file>``: its small state
records and the tail of the dispatcher's log. So do the recent ``.log`` files
the workspace's flows keep under ``data/.tasks/`` -- a backgrounded command's
whole output, a worker's test-gate runs -- in the workspace and in every
agent's own worktree, as ``task-logs/<owner>/<path under data/.tasks>``, where
the owner is ``workspace`` or the name of the agent whose worktree it is.
Under --transcript it holds one ``chats/<agent-name>-<harness>.jsonl`` per
selected chat, newest first -- one member per conversation the user held,
which is one member per agent only until a chat is handed to another harness.
With BOTH flags each running agent also contributes an
``agent-logs/<agent-name>/pane.txt``: a TUI harness renders the conversation
into its pane, so its scrollback needs the chats consent as well as the logs
one. An image inlined as a ``data:`` URL in anything collected rides as a short
stub naming its type and size, not its bytes. The workspace logs, the update
records, the task logs, the harness logs, the log databases and the chats are
each scanned, and every file in them is released or withheld on its own; a
chat the scan flags on specific lines can instead ship without just those
records. Anything requested that is not in the archive -- a
file or chat record withheld by the secret scan, one the size budget could not
fit, or a part the deadline did not reach -- is a plain-words line in the
archive's own ``collection-notes.txt`` member, so the archive explains itself; a
content type that was not requested appears in neither the members nor the
notes.

Nothing leaves the container unscanned: every chat, the logs text, and each
future zip member's own filename are staged as PLAINTEXT and run through the
template's own secret-scan gate before anything is packed. A scanner pointed
at compressed bytes matches nothing and reports clean, which would turn the
archive into a way around the scan, so the scan always happens first.
"""

import base64
import glob
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
import zipfile
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, NamedTuple

from supervisord_client.errors import SupervisorError
from supervisord_client.rpc import all_process_info, supervisor_socket_path

WORKSPACE_DIR = "/home/user/workspace"
SHED_LEDGER = WORKSPACE_DIR + "/data/.state/oom_priority/events/shed.jsonl"
SUPERVISOR_LOG_DIR = "/var/log/supervisor"

# The template's own secret-scan gate (scan_secrets.sh + its sibling
# betterleaks.toml), shared with the publish-template flow. The scanner
# binaries it drives are baked into the image by install_secret_scanners.sh.
SCAN_GATE_DIR = WORKSPACE_DIR + "/.agents/skills/publish-template/scripts"

# The workspace's own mngr, asked for what agents exist and what was said in
# them. Named here rather than inline so a test can point it at a stub.
MNGR_BINARY = "mngr"

# The lifecycle state of an agent whose tmux session is gone, so it has no pane
# to capture.
STOPPED_AGENT_STATE = "STOPPED"

# The kernel's own readings, named here rather than inline so the host-health
# section can be exercised against fixtures.
MEMINFO_PATH = "/proc/meminfo"
UPTIME_PATH = "/proc/uptime"
LOADAVG_PATH = "/proc/loadavg"
# A cloud machine's disk quota over the workspace, as the machine publishes it
# (statfs, and so df, never sees it): its limit, usage and publish time.
HOST_DISKINFO_PATH = "/mngr-vol/.host-diskinfo"

# How far back a chat counts as recent: every chat transcript written to inside
# this window is attached, on the view that a bug is rarely about exactly one
# conversation.
TRANSCRIPT_RECENCY_WINDOW_SECONDS = 2 * 60 * 60

# The floor on how many conversations ride along: the newest
# MIN_TRANSCRIPT_COUNT chats attach even when the recency window holds fewer,
# because a bug filed from a quiet workspace still needs its recent history --
# and a stale workspace is exactly where the conversation is hardest to
# reconstruct from anything else. A workspace with fewer chats sends them all.
MIN_TRANSCRIPT_COUNT = 5

# An image inlined as a ``data:`` URL into anything the report collects (codex
# keeps the screenshots and generated images its tools return that way, in its
# transcript and its logs). These are most of a busy codex chat's bytes, and long
# random base64 runs, which the secret scanners' shorter random-token rules match
# by chance. A reader of a report needs to know an image was there, not its
# pixels, so each one is replaced by INLINE_IMAGE_STUB before anything is staged.
# Plain base64 characters only, with no ``\/`` escape: ``mngr transcript``
# writes json.dumps output, which never escapes ``/``. An image a log wrote with
# that escape is left in place, and the scan reads it like any other content.
INLINE_IMAGE = re.compile(r"data:(image/[A-Za-z0-9.+-]+);base64,([A-Za-z0-9+/]*={0,2})")
INLINE_IMAGE_STUB = "[{media_type} image, {size} bytes, left out of the bug report]"

# How far back a service log still describes the workspace the bug was filed
# from: a log nothing has written to in over a day is history, not diagnostics,
# and only pads the archive.
LOG_RECENCY_WINDOW_SECONDS = 24 * 60 * 60

WORKSPACE_LOGS_KEY = "workspace_logs"
UPDATE_APPLY_KEY = "update_apply"
TASK_LOGS_KEY = "task_logs"
TRANSCRIPT_KEY = "transcript"
AGENT_LOGS_KEY = "agent_logs"
AGENT_LOG_DB_KEY = "agent_log_db"

MAX_LOG_FILES = 100
# Generous because MAX_READ_BYTES, not this, is what bounds a member: the tail
# is already read and then thrown away above this line. A chatty service can
# write 200 lines in under a second, which used to make a report filed minutes
# after the bug carry none of it.
MAX_LINES_PER_LOG = 2000
MAX_SHED_LINES = 50
# /proc/meminfo is ~50 lines; this keeps every headline figure and drops the
# hugepage tail.
MAX_MEMINFO_LINES = 40
# Ceiling on how much of any one file is read. supervisord rotates each log at
# 10MB, so reading MAX_LOG_FILES of them whole would cost a gigabyte to end up
# with MAX_LINES_PER_LOG lines of each.
MAX_READ_BYTES = 256 * 1024
# Ceiling on the text one log class contributes, filled newest-first. The
# per-file cap alone does not bound a class: a hundred files at MAX_READ_BYTES
# each is 25MB of plaintext, all of which the secret scanner would have to read
# inside the host's scan budget before anything could be released.
MAX_LOG_CLASS_BYTES = 4 * 1024 * 1024
# Well under the host's collection budget, so a slow scan degrades to
# scanner_unavailable instead of consuming the whole budget. The host overrides
# it via --scan-timeout to keep it the same fraction of whatever budget it runs
# under.
DEFAULT_SCAN_TIMEOUT_SECONDS = 12
# Under --budget-seconds (the time the host gives the whole collection, less its
# own exec overhead) the collection works to a deadline instead of to each call's
# own timeout, so a slow workspace ships what it gathered rather than nothing:
# gathering stops at the cutoff below and the rest of the budget is kept for the
# secret scan and for packing what passed it. Without the flag (an older host)
# there is no deadline.
SCAN_AND_PACK_RESERVE_FRACTION = 0.25
PACK_RESERVE_FRACTION = 0.05
# A call that would get less than this before the cutoff is not started at all.
MIN_MNGR_CALL_SECONDS = 1.0
SUPERVISOR_STATUS_TIMEOUT_SECONDS = 2
DF_TIMEOUT_SECONDS = 2
GIT_TIMEOUT_SECONDS = 2
# How long a log-db read waits on SQLite's own lock. Short because a live
# harness holds the write lock in short bursts, and a report that cannot get a
# read in seconds is better off saying so than spending the collection budget.
LOG_DB_TIMEOUT_SECONDS = 2

# Where each kind of member lives inside the archive.
METADATA_MEMBER_NAME = "metadata.json"
LOG_MEMBER_DIR = "logs"
UPDATE_APPLY_MEMBER_DIR = "update-apply"
CHAT_MEMBER_DIR = "chats"
AGENT_LOG_MEMBER_DIR = "agent-logs"

# The update flow's state directory under the workspace (``update_apply_contract.py`` in the
# update-self skill, and the Imbue Studio app's in-workspace dispatcher), and the small records in
# it a report reads whole: why an update did or did not run is in these. Named rather than
# globbed, so the directory's ``snapshots/`` (pre-apply copies of the workspace's own files) and
# ``dispatcher.pyz`` (the app's program, which says nothing about this workspace) never ride.
UPDATE_APPLY_STATE_REL = "data/.state/update-apply"
UPDATE_APPLY_RECORD_FILES = (
    "schedule.json",
    "skipped-target.json",
    "dismissals.json",
    "run.json",
    "last-dispatch.json",
    "dispatch-attempt.json",
    "watchdog.json",
    "marker.json",
    "emergency.json",
    "provision-incomplete.json",
    "last-good.json",
)
# The dispatcher writes a line only when it acts, so its tail is the recent history.
UPDATE_APPLY_LOG_FILE = "dispatcher.log"
MAX_UPDATE_APPLY_LOG_LINES = 500
# Its own class budget, so a long dispatcher log cannot crowd the records out. The log rides last,
# so it is the member dropped when the records alone come near the budget.
MAX_UPDATE_APPLY_CLASS_BYTES = MAX_READ_BYTES + 64 * 1024

# Where a workspace flow keeps its scratch, relative to the checkout it runs in. ``run_in_background.py``
# leaves each backgrounded command's whole output there, and a worker keeps its own scratch under the
# same path in its own worktree, which only mngr knows the location of.
TASKS_DIR_REL = "data/.tasks"
# The logs under it, at most ``<flow>/<run>/<step>/<file>.log`` deep. Fixed depths rather than a recursive
# walk, so a flow's staged copy of a tree is never walked, and ``*`` skips dot-directories besides.
TASK_LOG_GLOBS = ("*/*.log", "*/*/*.log", "*/*/*/*.log")
TASK_LOG_MEMBER_DIR = "task-logs"
# The owner name a task log of the workspace's own checkout rides under; a worker's ride under its
# agent name.
WORKSPACE_TASK_LOG_OWNER = "workspace"
# Its own budget: a test suite's output is long, and sharing the service logs' budget would let one
# run push every service out of the report.
MAX_TASK_LOG_CLASS_BYTES = 2 * 1024 * 1024

# What the agent half of a report is read out of: the per-agent state
# directories mngr keeps as siblings of this collector's own. Taken from the env
# mngr sources into the ``mngr exec`` that runs this script rather than rebuilt
# from the host dir, so the collector holds no copy of mngr's layout -- and
# empty, collecting nothing, when this is not running under an agent's env at
# all, rather than guessing a path under ``$HOME`` that may belong to somebody
# else's mngr.
AGENTS_DIR = os.path.dirname(os.environ.get("MNGR_AGENT_STATE_DIR", ""))

# The harness diagnostics under one agent's state dir, as globs rather than a
# list of harnesses: codex writes ``app_server.log`` and a
# ``plugin/codex/home/tui_log/`` tail, antigravity and the TUI harnesses write
# under ``logs/`` or a bare ``<name>.log``. ``events/`` is deliberately not
# reachable from any of these -- it holds the conversation, which the chats
# half already collects, and the converter's own stdout, which says nothing.
#
# FIXME: these globs are this script's one piece of mngr-layout knowledge, and
# a harness that logs somewhere else is silently uncollected. Replace them with
# a per-agent list mngr itself reports (a `get_diagnostic_log_paths` on the
# agent plugin interface, surfaced through a `mngr` subcommand), the way
# `fetch_transcripts` already leaves the set of harnesses to mngr.
AGENT_LOG_GLOBS = ("*.log", "logs/*.log", "plugin/*/home/tui_log/*.log")

# Harness log databases, read alongside the text logs above. Codex writes one:
# its app-server keeps a structured SQLite log whose rows carry the request and
# connection each line belongs to, which the text log it writes to stderr does
# not. The db is also the only place that attribution is affordable -- codex
# builds its stderr layer with ``FmtSpan::FULL``, so asking for the same spans
# there costs an ``enter``/``exit`` record per poll of every future, measured at
# 99% of that file's bytes.
#
# Matched by glob for the same reason AGENT_LOG_GLOBS is: the numeric suffix is
# a schema version codex bumps on migration, and the next one should be picked
# up without a template release.
AGENT_LOG_DB_GLOBS = ("plugin/*/home/logs_*.sqlite",)

# The table every harness log db is read through, and the columns a rendered row
# is built from. A db without this shape contributes nothing rather than a
# partial render, so a schema change reads as "no rows" and not as silence.
LOG_DB_TABLE = "logs"
# Rows per db, newest first before rendering. Deliberately larger than the
# MAX_READ_BYTES trim that follows, so the byte ceiling is what bounds the
# member and a run of short rows still fills it.
MAX_LOG_DB_ROWS = 4000

# The only rows read out of a harness log db: those its own request/response
# layer wrote. This is an allowlist rather than a denylist of the targets known
# to log credentials, because the db holds the harness's whole TRACE stream --
# including its HTTP client, which logs the Authorization header it just sent.
# Measured on a live codex workspace: bearer JWTs under two targets, and a
# separate API key under a third (``codex_core::session::turn``) that a denylist
# built from the first two did not anticipate. An allowlist can only ever miss
# something useful; a denylist misses something secret.
#
# It costs nothing the db was collected for: the request and connection each
# line belongs to is exactly what this layer records.
#
# Each entry names a module, matched exactly or at the ``::`` separator below it
# -- never as a bare character prefix, which would also admit every crate whose
# name merely starts the same way (``codex_app_server_protocol`` carries the
# serialized protocol messages, including the login exchange). Admitting a
# target nobody listed is the denylist failure this allowlist exists to avoid.
#
# The transport crate is listed separately for that reason: it is a sibling of
# ``codex_app_server``, not a child, so an exact-module match does not reach it.
# It is worth naming because it is where the socket and websocket come up, which
# is the whole record of a daemon that never started -- and those lines land at
# startup, which is exactly what a busy day pushes out of app_server.log's tail.
LOG_DB_TARGET_MODULES = ("codex_app_server", "codex_app_server_transport")

# Ceiling on the text the log-db class contributes, filled newest-first. Its own
# rather than shared with the harness log files, because the two are separate
# classes -- see the note on AGENT_LOG_DB_KEY in main().
MAX_LOG_DB_CLASS_BYTES = 1024 * 1024

# The scrollback of an agent's primary tmux window, captured for harnesses whose
# crash output only ever reaches the screen.
#
# It needs BOTH consents, which is why it is not simply part of the logs class:
# a TUI harness renders the conversation into its pane, so the scrollback is
# chat content as much as it is diagnostics. A user who asks for logs and
# declines to send their chats has declined this too.
PANE_MEMBER_NAME = "pane.txt"
MAX_PANE_LINES = 1000

# Panes are budgeted apart from the harness log files rather than competing with
# them. They are captured now, so they would sort newest under any shared
# newest-first budget and displace the log files of the agent that actually
# broke; and being the only record for a harness that writes no file, they must
# not be squeezed out by a busy one either.
MAX_PANE_CLASS_BYTES = 512 * 1024

# The window of modification times the zip format can record, as a DOS date
# packing the year into 7 bits from 1980: 1980-01-01 to 2107-12-31, both UTC.
# Member timestamps are clamped into it rather than passed through, because
# either end raises mid-archive and would cost the report every attachment.
ZIP_MIN_TIMESTAMP = 315532800
ZIP_MAX_TIMESTAMP = 4354819199

# Plain-words notes for the ``collection-notes.txt`` member. The archive is
# the only channel back to the report, so anything withheld says so here.
NOTES_MEMBER_NAME = "collection-notes.txt"
NOTE_LISTING_OUT_OF_TIME = "agents: the agent list could not be read before the collection's time ran out, so no {} were collected"
NOTE_CHATS_OUT_OF_TIME = "recent chats: {} chat(s) could not be read in full before the collection's time ran out"
NOTE_PANES_OUT_OF_TIME = "agent logs: {} agent pane(s) could not be captured before the collection's time ran out"
NOTE_RECORDS_WITHHELD = (
    "{} record(s) left out: the secret scan reported findings in them"
)
NOTE_SCANNER_UNAVAILABLE = "withheld: the secret scanner could not run, so nothing it was to check was released"
NOTE_SECRETS_FOUND = "withheld: the secret scan reported findings"
NOTE_NO_CHAT_TRANSCRIPT = "no chat transcripts exist in this workspace"
NOTE_NO_AGENT_LOGS = "no agent wrote a harness log to collect"
# What a note calls a withheld member whose own name the scan flagged.
NOTE_FLAGGED_MEMBER_NAME = "an item whose name the scan flagged"
# A class the byte budget could not fit whole. Said out loud because otherwise a
# trimmed class reads exactly like a complete one, and "the harness that broke
# wrote nothing" is the wrong conclusion to leave a reader holding.
NOTE_TRIMMED_TO_BUDGET = "{} file(s) were left out to fit the collection's size budget"

# URL query parameters whose value is a credential by its name alone: a
# newsletter's sign-in link, a presigned download, an OAuth redirect. Matched
# after ``?``, ``&`` or ``;`` (the last for ``&amp;`` in HTML), and the value
# runs to the next delimiter, whitespace, quote, or backslash (a JSON escape).
URL_CREDENTIAL_PARAMETER = re.compile(
    r"([?&;](?:x-amz-|x-goog-)?(?:access_?token|id_?token|refresh_?token|auth_?token"
    r"|security-?token|token|api_?key|key|credential|code|sig|signature|secret|password)=)"
    r"[^&#;\s\"'<>\\]+",
    re.IGNORECASE,
)
REDACTED_URL_CREDENTIAL = "REDACTED"

# What a chat record the scan flagged is replaced with when the rest of the chat
# can still ship. One JSON object per line, like every other record, so the
# member stays JSONL.
WITHHELD_RECORD = json.dumps(
    {
        "type": "withheld",
        "note": "a record the secret scan flagged was left out of the bug report",
    }
)

FINDING_MARKER = "SECRET SCAN FINDING"
# Every marker scan_secrets.sh prints for "one of my two mandatory scanners did
# not run to completion": a target/scanner/config precondition it refused to
# scan without, and a scanner that exited outside its clean/findings codes. Any
# of them means nothing was scanned by both scanners, so no target is clean --
# even when the other scanner printed findings for some *other* file.
SCANNER_MALFUNCTION_MARKERS = (
    "TARGET MISSING:",
    "SCANNER MISSING:",
    "CONFIG MISSING:",
    "SCANNER ERROR:",
)
# A scanner exited with its findings code but its report could not be parsed, so
# there are leaks that name no file: every target has to wear them.
UNPARSEABLE_REPORT_MARKER = "SECRET SCAN FAILED"


def read_bounded(path: str, from_end: bool) -> str:
    """At most MAX_READ_BYTES of a file, taken from either its start or its end, its images stubbed.

    Stubbed here, as it is read, so a class's byte budget costs each file at the
    size it will ship. Read from partway into a file, the line the read begins
    inside is dropped: it is a fragment, and a fragment of an inlined image has
    lost the ``data:`` prefix stub_inline_images recognizes, so its bare base64
    would reach the scan.
    """
    is_mid_file = False
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as fh:
            if from_end and size > MAX_READ_BYTES:
                # One byte before the window too, so a window that starts on a
                # line boundary keeps its first line: that byte is the newline
                # ending the line before, and only it is dropped.
                fh.seek(size - MAX_READ_BYTES - 1)
                is_mid_file = True
                data = fh.read(MAX_READ_BYTES + 1)
            else:
                data = fh.read(MAX_READ_BYTES)
    except OSError as e:
        return "(unreadable: {!r})".format(e)
    if is_mid_file:
        newline = data.find(b"\n")
        data = data[newline + 1 :] if newline >= 0 else b""
    return stub_inline_images(data.decode("utf-8", errors="replace"))


def read_tail(path: str, max_lines: int) -> str:
    """Last max_lines lines of a file. For append-ordered files, where the end is the news."""
    return "\n".join(read_bounded(path, True).splitlines()[-max_lines:])


def read_head(path: str, max_lines: int) -> str:
    """First max_lines lines of a file. For files whose headline values come first."""
    return "\n".join(read_bounded(path, False).splitlines()[:max_lines])


def format_log_db_row(
    ts: int, ts_nanos: int, level: str, target: str, body: str
) -> str:
    """One log-db row in the shape the harness's own text logs already use.

    Timestamp, level, target, message, in that order, so a reader moving between
    the rendered db and ``app_server.log`` does not have to learn a second
    layout. ``ts_nanos`` is the sub-second part, kept in full because the rows
    that matter for a stuck turn are the ones microseconds apart.
    """
    moment = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    return "{}.{:09d}Z {:>5} {}: {}".format(
        moment, ts_nanos, level, target, body.strip()
    )


def read_log_db(path: str, max_bytes: int = MAX_READ_BYTES) -> str:
    """The newest allowlisted rows of a harness log db, rendered oldest-first, or a note.

    Opened read-only through a URI so a live harness keeps writing undisturbed;
    a bug report observes the workspace, it does not pause it. Read-only also
    reads the write-ahead log, which is where a busy harness's most recent --
    and most relevant -- rows still are: an ``immutable=1`` open, the other way
    to read a db without writing, silently skips them.

    Only LOG_DB_TARGET_MODULES rows are selected, in SQL rather than after, so
    the rest are never read into the collector at all.

    Rendered oldest-first after being selected newest-first, so the member reads
    forward like every other log in the archive while the trim still drops the
    oldest rows rather than the newest.
    """
    try:
        connection = sqlite3.connect(
            "file:{}?mode=ro".format(path), uri=True, timeout=LOG_DB_TIMEOUT_SECONDS
        )
    except sqlite3.Error as e:
        return "(unreadable: {!r})".format(e)
    # GLOB rather than LIKE: LIKE reads ``_`` as a single-character wildcard, which
    # would quietly widen an allowlist whose every module name contains one. The
    # module itself is matched by equality and its children at the ``::`` below it,
    # so a crate that merely starts with the same characters is not a child.
    target_clause = " OR ".join(
        "target = ? OR target GLOB ?" for _ in LOG_DB_TARGET_MODULES
    )
    target_parameters: list[str] = []
    for module in LOG_DB_TARGET_MODULES:
        target_parameters.extend((module, "{}::*".format(module)))
    try:
        rows = connection.execute(
            "SELECT ts, ts_nanos, level, target, feedback_log_body FROM {}"
            " WHERE {} ORDER BY id DESC LIMIT ?".format(LOG_DB_TABLE, target_clause),
            (*target_parameters, MAX_LOG_DB_ROWS),
        ).fetchall()
    except sqlite3.Error as e:
        return "(unreadable: {!r})".format(e)
    finally:
        connection.close()

    # Filled newest-first up to the byte ceiling and then reversed, so the trim
    # drops the oldest rows -- the same end-is-the-news rule read_tail applies to
    # the text logs. Whole rows only: a byte-offset trim would leave the first
    # line a fragment starting mid-timestamp, and unlike a text log this one is
    # being rendered here, so it can be cut where a reader would cut it. Each row
    # is costed with its images already stubbed, as they will ship.
    newest_first: list[str] = []
    budget = max_bytes
    for ts, ts_nanos, level, target, body in rows:
        # SQLite stores what it was given, not what the column was declared as, so a
        # bumped schema can hand back a NULL level or a ts that is not a number --
        # neither of which is a sqlite3.Error. Unguarded, that ends the whole
        # collection and the report arrives with nothing in it at all.
        #
        # OSError belongs in this list because a ts outside the platform's time_t
        # is what ``datetime.fromtimestamp`` raises it for, and a ts moved to
        # nanoseconds is exactly that -- the plainest form the anticipated schema
        # bump could take. Nothing here touches the filesystem (the rows are
        # already fetched), so there is no file-level OSError for it to swallow.
        try:
            line = stub_inline_images(
                format_log_db_row(ts, ts_nanos, level, target, body or "")
            )
        except (TypeError, ValueError, OverflowError, OSError) as e:
            return "(unreadable: {!r})".format(e)
        cost = len(line.encode("utf-8")) + 1
        if cost > budget:
            break
        budget -= cost
        newest_first.append(line)
    return "\n".join(reversed(newest_first))


def run_command(argv: Sequence[str], timeout: float) -> str:
    """Combined stdout+stderr of a command, or a note when it could not run."""
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    except Exception as e:
        return "(failed: {!r})".format(e)
    return (proc.stdout + proc.stderr).strip()


def format_supervisor_status(infos: Sequence[Mapping[str, Any]]) -> str:
    """supervisord's programs as ``supervisorctl status`` prints them: name (``group:name``
    when the two differ), state, and supervisord's description of it."""
    names = [
        "{}".format(info.get("name"))
        if info.get("group") == info.get("name")
        else "{}:{}".format(info.get("group"), info.get("name"))
        for info in infos
    ]
    width = max([30, *(len(name) for name in names)]) + 3
    return "\n".join(
        "{}{:<10}{}".format(
            name.ljust(width), info.get("statename", ""), info.get("description", "")
        ).rstrip()
        for name, info in zip(names, infos)
    )


def safe_mtime(path: str) -> float:
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0.0


def recent_files_matching(base_dir: str, patterns: Iterable[str]) -> list[str]:
    """The files under ``base_dir`` matching any of ``patterns`` and written to inside
    LOG_RECENCY_WINDOW_SECONDS, newest first."""
    paths: set[str] = set()
    for pattern in patterns:
        paths.update(glob.glob(os.path.join(base_dir, pattern)))
    cutoff = time.time() - LOG_RECENCY_WINDOW_SECONDS
    recent = [path for path in paths if safe_mtime(path) >= cutoff]
    recent.sort(key=safe_mtime, reverse=True)
    return recent


def program_name_for_log(path: str) -> str:
    """The program a log file belongs to, from its filename.

    The bare ``.log`` case covers files without a stream suffix (supervisord's
    own log); a program whose stderr file and plain log share a stem is kept
    apart by the member-name numbering, not here.
    """
    name = os.path.basename(path)
    for suffix in ("-stderr.log", "-stdout.log", ".log"):
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def take_within_byte_budget(
    members: Sequence[tuple[str, str, float]], budget_bytes: int
) -> tuple[list[tuple[str, str, float]], int]:
    """The longest prefix of ``members`` fitting ``budget_bytes``, and how many were dropped.

    A prefix rather than a best-fit selection: callers order newest-first, so
    stopping at the budget drops the least recent members, and a reader can
    tell what is missing (older) from what is there. The first member always
    rides even when it alone overruns, so a single outsized log cannot empty
    the class.

    The dropped count is returned because the archive is the only channel back
    to the report: a trimmed class has to be able to say so, or a reader cannot
    tell it from a complete one.
    """
    kept: list[tuple[str, str, float]] = []
    spent = 0
    for index, member in enumerate(members):
        cost = len(member[1].encode("utf-8"))
        if kept and spent + cost > budget_bytes:
            return kept, len(members) - index
        kept.append(member)
        spent += cost
    return kept, 0


def safe_member_component(text: str) -> str:
    """One path component reduced to characters that are safe to extract from a zip.

    Member names are built from directory names inside the workspace, so they
    reach a reader's filesystem on extraction. Anything outside a conservative
    set becomes an underscore and leading dots are dropped, so no member can
    name a traversal (``..``) or a hidden file.
    """
    cleaned = re.sub(r"[^A-Za-z0-9_.-]", "_", text).lstrip(".")
    # A dotted run cannot traverse without a separator, which the substitution
    # above already removed -- collapsed anyway so no member name can read as
    # a relative path at a glance.
    return cleaned.replace("..", "_") or "unknown"


def unique_member_name(member: str, used_names: set[str]) -> str:
    """``member``, or the next numbered variant of it that no member holds yet.

    Two agents whose names sanitize alike, or one agent whose harness writes the
    same basename under two directories, would otherwise pack a member twice and
    the second would clobber the first on extraction.
    """
    stem, extension = os.path.splitext(member)
    candidate = member
    index = 2
    while candidate in used_names:
        candidate = "{}-{}{}".format(stem, index, extension)
        index += 1
    used_names.add(candidate)
    return candidate


def transcript_member_name(name: str, harness: str, used_names: set[str]) -> str:
    """The zip member name for one chat, unique within the archive.

    Carries the agent's name and the harness that wrote it, under the fixed ``chats/``
    directory, so the conversations stay tellable apart with nothing injected
    into the transcript itself. The member keeps the harness's own .jsonl, so it
    opens in whatever reads a transcript normally.
    """
    stem = "{}-{}".format(safe_member_component(name), safe_member_component(harness))
    return unique_member_name("{}/{}.jsonl".format(CHAT_MEMBER_DIR, stem), used_names)


class ListedAgent(NamedTuple):
    """One agent as mngr lists it, with the chat it is a segment of.

    A user's chat outlives the agent running it: handing it to another harness
    archives the current agent and creates a successor, and each agent of the
    chat carries ``chat_id`` (the id of the chat's first agent) and ``chat_seq``
    (its position in the chat, counting from 1). An agent that is a chat unto
    itself carries neither, which is every agent in a workspace whose chat app
    predates handoffs.
    """

    name: str
    agent_id: str
    target: str
    chat_id: str
    chat_seq: int
    # mngr's lifecycle state for the agent (``RUNNING``, ``STOPPED``, ...).
    state: str
    # mngr's ``agent_activity_time`` for the agent, as an epoch; None when mngr
    # reports none (a harness that does not keep that clock).
    active_at: float | None
    # The checkout the agent works in: the workspace's own for a chat, a worktree
    # of its own for a worker. Empty when mngr reports none.
    work_dir: str


def parse_listed_time(raw: str) -> float | None:
    """An epoch from a datetime ``mngr list`` printed; None when it printed nothing or something unreadable."""
    try:
        return datetime.fromisoformat(raw).timestamp()
    except ValueError:
        return None


def parse_chat_seq(raw: str) -> int:
    """One agent's position in its chat; 1 when the label is absent or unreadable.

    An agent with no position is the whole of its own chat, which is the first
    segment either way.
    """
    try:
        return int(raw)
    except ValueError:
        return 1


def group_into_chats(agents: Sequence[ListedAgent]) -> list[list[ListedAgent]]:
    """The agents grouped into the chats they are segments of, each oldest segment first.

    An agent carrying no ``chat_id`` is a chat of its own, so a workspace whose
    chat app predates handoffs groups into exactly the agents it lists. Chats
    keep the order mngr listed their first segment in; what ranks them is the
    conversation, which is not known until the segments have been read.
    """
    segments_by_chat: dict[str, list[ListedAgent]] = {}
    for agent in agents:
        segments_by_chat.setdefault(agent.chat_id or agent.agent_id, []).append(agent)
    return [
        sorted(segments, key=lambda segment: segment.chat_seq)
        for segments in segments_by_chat.values()
    ]


def transcript_source(events: str) -> str:
    """The harness that wrote these events (``claude``, ``codex``, ...).

    Taken from the records' own ``emitter`` (``claude/common_transcript``),
    which every ATIF record carries, rather than the agent's type, which does
    not name it: a ``chat`` agent's events live under ``claude/``.
    """
    for line in events.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            emitter = json.loads(line).get("emitter")
        except ValueError:
            continue
        if isinstance(emitter, str) and "/" in emitter:
            return emitter.split("/", 1)[0]
    return "chat"


def newest_event_time(events: str) -> float:
    """When this conversation was last written to, as an epoch; 0.0 when unknown.

    Read from the events themselves rather than mngr's ``user_activity_time``,
    which is unpopulated on the agents this runs against. mngr's
    ``agent_activity_time`` only decides which chats are fetched
    (``Collector.select_chats_to_read``); this is what ranks the ones that were.
    """
    newest = 0.0
    for line in events.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            stamp = json.loads(line).get("timestamp")
        except ValueError:
            continue
        if not isinstance(stamp, str):
            continue
        try:
            parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        except ValueError:
            continue
        newest = max(newest, parsed.timestamp())
    return newest


def kept_chat_count(stamps: Iterable[float]) -> int:
    """How many of the newest chats a report keeps, given when each was last written.

    Every chat inside the recency window, and never fewer than
    MIN_TRANSCRIPT_COUNT (all of them, when there are fewer).
    """
    cutoff = time.time() - TRANSCRIPT_RECENCY_WINDOW_SECONDS
    return max(sum(1 for stamp in stamps if stamp >= cutoff), MIN_TRANSCRIPT_COUNT)


def build_zip(members: Sequence[tuple[str, str, float]]) -> bytes:
    """Deflate the members into one archive, returned as raw zip bytes.

    Only ever called with members the secret scan already cleared. The scan has
    to read the plaintext, never this archive: a scanner pointed at a zip reads
    compressed bytes, matches none of its patterns, and reports the file clean,
    which would turn the archive into a way to smuggle out exactly what the
    scan exists to catch.

    Each member keeps its own source's last-modified time -- in UTC, and
    clamped into the window the format can record -- so a reader sees when each
    conversation was last written without a separate manifest file.
    """
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content, mtime in members:
            clamped = min(max(mtime, ZIP_MIN_TIMESTAMP), ZIP_MAX_TIMESTAMP)
            info = zipfile.ZipInfo(name, date_time=time.gmtime(clamped)[:6])
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, content)
    return buffer.getvalue()


def encode_zip(members: Sequence[tuple[str, str, float]]) -> str | None:
    """Everything collected, packed and base64-encoded; None when there is nothing.

    Deliberately unbounded. The payload returns on the collector's stdout, which
    carries it whole -- 32MB was measured arriving intact -- so there is no
    transport cliff to stay under, and S3 does not care either. What a large
    payload costs is time (roughly 0.45s per MB on top of a ~4s floor) against
    the host's collection budget, and a collection that outgrows that budget
    fails loudly as ``exec_timeout`` rather than quietly shipping a trimmed set
    a reader could not tell from a complete one.
    """
    if not members:
        return None
    return base64.b64encode(build_zip(list(members))).decode("ascii")


def stage_for_scan(staging_dir: str, key: str, content: str) -> str | None:
    """Write one payload to a temp path for scanning; None when it cannot be written."""
    path = os.path.join(staging_dir, "bug-report-{}.staged".format(key))
    try:
        with open(path, "w", encoding="utf-8", errors="replace") as fh:
            fh.write(content)
    except OSError:
        return None
    return path


def parse_scan_timeout(flags: Sequence[str]) -> float:
    """The host's --scan-timeout=<seconds> override, or the default when absent or unusable."""
    for flag in flags:
        if flag.startswith("--scan-timeout="):
            try:
                return float(flag.split("=", 1)[1])
            except ValueError:
                return DEFAULT_SCAN_TIMEOUT_SECONDS
    return DEFAULT_SCAN_TIMEOUT_SECONDS


def parse_budget_seconds(flags: Sequence[str]) -> float | None:
    """The host's --budget-seconds=<seconds>, or None (no deadline) when absent or unusable."""
    for flag in flags:
        if flag.startswith("--budget-seconds="):
            try:
                budget = float(flag.split("=", 1)[1])
            except ValueError:
                return None
            return budget if budget > 0 else None
    return None


def strip_records(content: str, line_numbers: Collection[int]) -> str | None:
    """``content`` with each numbered line (1-based) replaced by WITHHELD_RECORD; None when one is out of range.

    Lines are counted at ``\\n``, as both scanners count them.
    """
    lines = content.split("\n")
    for number in line_numbers:
        if not 1 <= number <= len(lines):
            return None
        lines[number - 1] = WITHHELD_RECORD
    return "\n".join(lines)


def payloads_from_records(
    output: str,
    targets: Sequence[str],
    render_record: Callable[[dict[str, object]], str | None],
) -> dict[str, str | None]:
    """Each target's payload in a multi-target mngr call's JSONL records; None for a target mngr reported failed.

    Only whole lines count: a call cut short can end mid-record, and half a
    record is no answer. A target with no record is absent.
    """
    payload_by_target: dict[str, str | None] = {}
    for line in output.splitlines(keepends=True):
        if not line.endswith("\n"):
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict) or record.get("target") not in targets:
            continue
        payload_by_target[record["target"]] = (
            None if record.get("error") is not None else render_record(record)
        )
    return payload_by_target


def render_pane_record(record: dict[str, object]) -> str | None:
    """The pane text one ``mngr capture`` record carries."""
    content = record.get("content")
    return content if isinstance(content, str) else None


def render_transcript_record(record: dict[str, object]) -> str | None:
    """One ``mngr transcript`` record's events, as the JSONL a single-target call prints."""
    events = record.get("events")
    if not isinstance(events, list):
        return None
    return "".join(json.dumps(event, separators=(",", ":")) + "\n" for event in events)


class ScanOutcome(NamedTuple):
    """What one run of the scan gate said about its targets.

    ``verdicts`` maps every target to the reason it is withheld, or None when it
    scanned clean. ``flagged_lines`` maps a target the findings named to the
    1-based lines they flagged in it, or to None when any of them named no line
    (a path-only rule); a target withheld for any other reason is absent.
    """

    verdicts: dict[str, str | None]
    flagged_lines: dict[str, frozenset[int] | None]


def flagged_line_numbers(
    path: str, finding_lines: Sequence[str]
) -> frozenset[int] | None:
    """The line numbers these finding lines give for ``path``; None when one of them gives none."""
    located = re.compile(re.escape(path) + r":(\d+) ")
    numbers: set[int] = set()
    for line in finding_lines:
        match = located.search(line)
        if match is None:
            return None
        numbers.add(int(match.group(1)))
    return frozenset(numbers)


class StagedMember(NamedTuple):
    """Where one member's name and content were staged for the scan."""

    name_path: str
    content_path: str


def stage_members(
    staging_dir: str, key: str, members: Sequence[tuple[str, str, float]]
) -> list[StagedMember] | None:
    """One class's members staged as plaintext, or None when one could not be written.

    The zip member name each one will be packed under is staged too, as a file
    of its own: the name is written into the archive's directory in plaintext,
    it is built from a directory name inside the workspace, and the sanitizer
    that shapes it keeps every character a credential is written with. Apart
    from the content, a finding says which of the two it is in, and a note may
    name a withheld member only when its name scanned clean.
    """
    staged: list[StagedMember] = []
    for index, (name, content, _) in enumerate(members):
        name_path = stage_for_scan(staging_dir, "{}-{}-name".format(key, index), name)
        content_path = stage_for_scan(staging_dir, "{}-{}".format(key, index), content)
        if name_path is None or content_path is None:
            return None
        staged.append(StagedMember(name_path=name_path, content_path=content_path))
    return staged


def release_scanned_members(
    label: str,
    class_members: Sequence[tuple[str, str, float]],
    staged: Sequence[StagedMember],
    verdicts: dict[str, str | None],
    dropped_count: int,
) -> tuple[list[tuple[str, str, float]], list[str]]:
    """The members of one class the scan cleared, and the notes on what it did not.

    Each member is released or withheld on its own, so one chat carrying a secret
    costs the report that chat and not its others. Every member withheld from a
    class that still ships is named in the notes, so the part that arrived never
    reads as the whole -- except one whose name the scan flagged, which is
    counted without it. A class withheld whole, every member for the same
    reason, says so in one line.
    """
    released: list[tuple[str, str, float]] = []
    withheld: list[tuple[str, str]] = []
    for member, staged_member in zip(class_members, staged, strict=True):
        name_reason = verdicts.get(staged_member.name_path, NOTE_SCANNER_UNAVAILABLE)
        content_reason = verdicts.get(
            staged_member.content_path, NOTE_SCANNER_UNAVAILABLE
        )
        if name_reason is not None:
            withheld.append((NOTE_FLAGGED_MEMBER_NAME, name_reason))
        elif content_reason is not None:
            withheld.append((member[0], content_reason))
        else:
            released.append(member)
    reasons = {reason for _, reason in withheld}
    if withheld and not released and len(reasons) == 1:
        return [], ["{}: {}".format(label, withheld[0][1])]
    notes = ["{}: {}: {}".format(label, name, reason) for name, reason in withheld]
    if dropped_count and released:
        notes.append(
            "{}: {}".format(label, NOTE_TRIMMED_TO_BUDGET.format(dropped_count))
        )
    return released, notes


def stub_inline_images(text: str) -> str:
    """``text`` with every inline ``data:image`` URL replaced by a stub naming its type and decoded size."""

    def stub(match: re.Match[str]) -> str:
        payload = match.group(2)
        size = len(payload) * 3 // 4 - payload.count("=")
        return INLINE_IMAGE_STUB.format(media_type=match.group(1), size=size)

    return INLINE_IMAGE.sub(stub, text)


def redact_url_credentials(text: str) -> str:
    """``text`` with the value of every credential-named URL query parameter replaced."""
    return URL_CREDENTIAL_PARAMETER.sub(r"\1" + REDACTED_URL_CREDENTIAL, text)


class Collector:
    """One collection run, and the container paths and class budgets it reads with.

    Every argument defaults to the workspace's own. One instance is one run: mngr's
    agent listing is asked for once and shared by every half of the report.
    """

    def __init__(
        self,
        *,
        workspace_dir: str = WORKSPACE_DIR,
        supervisor_socket: str | None = None,
        supervisor_log_dir: str = SUPERVISOR_LOG_DIR,
        scan_gate_dir: str = SCAN_GATE_DIR,
        mngr_binary: str = MNGR_BINARY,
        agents_dir: str = AGENTS_DIR,
        max_log_class_bytes: int = MAX_LOG_CLASS_BYTES,
        max_pane_class_bytes: int = MAX_PANE_CLASS_BYTES,
    ) -> None:
        self.workspace_dir = workspace_dir
        self.supervisor_socket = (
            supervisor_socket
            if supervisor_socket is not None
            else str(supervisor_socket_path())
        )
        self.supervisor_log_dir = supervisor_log_dir
        self.scan_gate_dir = scan_gate_dir
        self.mngr_binary = mngr_binary
        self.agents_dir = agents_dir
        self.max_log_class_bytes = max_log_class_bytes
        self.max_pane_class_bytes = max_pane_class_bytes
        self._listed_agents: tuple[ListedAgent, ...] | None = None
        # The monotonic time gathering must stop by, set by ``run`` under
        # --budget-seconds; None is no deadline.
        self._gather_by: float | None = None
        # The mngr calls the deadline cut short, as subcommand -> targets.
        self._cut_short: dict[str, set[str]] = {}

    def select_agent_log_dbs(self, agent_id: str) -> list[str]:
        """One agent's harness log databases, newest first.

        Unlike the text logs these carry no recency filter: a db is written through
        for the life of the harness rather than rotated, so its mtime describes the
        last write and not the span it covers, and the rows carry their own times
        anyway.
        """
        if not self.agents_dir:
            return []
        agent_dir = os.path.join(self.agents_dir, agent_id)
        paths: set[str] = set()
        for pattern in AGENT_LOG_DB_GLOBS:
            paths.update(glob.glob(os.path.join(agent_dir, pattern)))
        return sorted(paths, key=safe_mtime, reverse=True)

    def select_log_files(self) -> list[str]:
        """Every supervisord log file worth sending, newest first and capped.

        Deliberately unfiltered by owner or stream: any program's log -- app or
        service, user-created or built-in, stdout or stderr -- can carry the bug,
        so all of them ride (the user consented via the logs checkbox, and every
        member still passes the secret scan before it leaves).

        Only logs written to inside ``LOG_RECENCY_WINDOW_SECONDS`` are sent: a
        program that has been silent for over a day describes some earlier state of
        the workspace, not the one the bug was filed from.
        """
        return recent_files_matching(self.supervisor_log_dir, ("*.log",))[
            :MAX_LOG_FILES
        ]

    def build_metadata(self) -> dict[str, object]:
        """The report's structured context: what this workspace is and how it is doing.

        A json member rather than headed sections in a text blob, so a reader (or a
        tool) gets fields instead of something to re-parse. Values that are
        inherently text -- df, meminfo, supervisord's status -- stay as their own
        string fields rather than being given an invented schema; what matters is
        that they are separately addressable instead of concatenated together.
        """
        return {
            "workspace": {
                "commit": run_command(
                    [
                        "git",
                        "-C",
                        self.workspace_dir,
                        "log",
                        "-1",
                        "--format=%H %cI %s",
                    ],
                    GIT_TIMEOUT_SECONDS,
                ),
                "branch": run_command(
                    [
                        "git",
                        "-C",
                        self.workspace_dir,
                        "rev-parse",
                        "--abbrev-ref",
                        "HEAD",
                    ],
                    GIT_TIMEOUT_SECONDS,
                ),
                "local_changes": run_command(
                    ["git", "-C", self.workspace_dir, "status", "--short"],
                    GIT_TIMEOUT_SECONDS,
                )
                or "(clean)",
            },
            "host_health": {
                "disk": run_command(["df", "-h"], DF_TIMEOUT_SECONDS),
                "disk_quota": read_head(HOST_DISKINFO_PATH, 3),
                # meminfo is head-ordered: MemTotal/MemFree/MemAvailable/Buffers/Cached
                # lead the file, and the tail is Hugetlb/Vmalloc detail nobody reads.
                "memory": read_head(MEMINFO_PATH, MAX_MEMINFO_LINES),
                "uptime_seconds_up_and_idle": read_head(UPTIME_PATH, 2),
                "loadavg": read_head(LOADAVG_PATH, 2),
                "recent_memory_shed_events": read_tail(SHED_LEDGER, MAX_SHED_LINES),
            },
            "services": {
                "status": self.supervisor_status(),
                "log_lines_per_file": MAX_LINES_PER_LOG,
            },
        }

    def supervisor_status(self) -> str:
        """supervisord's programs, or a note when it could not be asked."""
        try:
            infos = all_process_info(
                Path(self.supervisor_socket), SUPERVISOR_STATUS_TIMEOUT_SECONDS
            )
        except SupervisorError as e:
            return "(failed: {})".format(e)
        return format_supervisor_status(infos)

    def collect_log_members(self) -> tuple[list[tuple[str, str, float]], int]:
        """One member per log file, as ``(member name, content, mtime)``, and the budget's drop count.

        Separate members rather than one concatenated file: the payload is an
        archive, so there is no reason to make a reader split headed sections apart
        again.
        """
        members = []
        used_names: set[str] = set()
        for path in self.select_log_files():
            stem = safe_member_component(program_name_for_log(path))
            member = unique_member_name(
                "{}/{}.log".format(LOG_MEMBER_DIR, stem), used_names
            )
            members.append(
                (member, read_tail(path, MAX_LINES_PER_LOG), safe_mtime(path))
            )
        return take_within_byte_budget(members, self.max_log_class_bytes)

    def collect_update_apply_members(self) -> tuple[list[tuple[str, str, float]], int]:
        """The update flow's records and the dispatcher log's tail, as members, and the budget's drop count.

        A workspace that never armed or ran an update has none of them, and contributes nothing.
        """
        state_dir = os.path.join(self.workspace_dir, UPDATE_APPLY_STATE_REL)
        members: list[tuple[str, str, float]] = []
        for name in UPDATE_APPLY_RECORD_FILES:
            path = os.path.join(state_dir, name)
            if os.path.isfile(path):
                members.append(
                    (
                        "{}/{}".format(UPDATE_APPLY_MEMBER_DIR, name),
                        read_bounded(path, False),
                        safe_mtime(path),
                    )
                )
        log_path = os.path.join(state_dir, UPDATE_APPLY_LOG_FILE)
        if os.path.isfile(log_path):
            members.append(
                (
                    "{}/{}".format(UPDATE_APPLY_MEMBER_DIR, UPDATE_APPLY_LOG_FILE),
                    read_tail(log_path, MAX_UPDATE_APPLY_LOG_LINES),
                    safe_mtime(log_path),
                )
            )
        return take_within_byte_budget(members, MAX_UPDATE_APPLY_CLASS_BYTES)

    def task_log_owners(self, timeout: float) -> list[tuple[str, str]]:
        """Each checkout whose ``data/.tasks/`` holds flow logs, as ``(owner name, checkout path)``.

        The workspace's own comes first; then every worktree mngr lists an agent
        working in, named for that agent. A checkout is named once however many
        agents work in it -- every chat works in the workspace's own -- so each is
        compared by its resolved path (the workspace is reached through a symlink).
        """
        owners = [(WORKSPACE_TASK_LOG_OWNER, self.workspace_dir)]
        seen = {os.path.realpath(self.workspace_dir)}
        for agent in self.list_agents(timeout):
            if not agent.work_dir:
                continue
            resolved = os.path.realpath(agent.work_dir)
            if resolved in seen:
                continue
            seen.add(resolved)
            owners.append((agent.name, agent.work_dir))
        return owners

    def select_task_log_files(self, checkout: str) -> list[str]:
        """One checkout's flow logs under ``data/.tasks/``, within the services' recency window."""
        return recent_files_matching(
            os.path.join(checkout, TASKS_DIR_REL), TASK_LOG_GLOBS
        )

    def collect_task_log_members(
        self, timeout: float
    ) -> tuple[list[tuple[str, str, float]], int]:
        """The flows' recent logs from every checkout, as ``(member name, content, mtime)``, and the drop count.

        What a flow ran is often the whole account of why it failed, and the
        agent's transcript holds at most the excerpt it chose to read. Ordered
        newest-first across every checkout and capped before any is read, so the
        class budget keeps whatever ran last.
        """
        candidates: list[tuple[float, str, str, str]] = []
        for owner, checkout in self.task_log_owners(timeout):
            for path in self.select_task_log_files(checkout):
                candidates.append((safe_mtime(path), owner, checkout, path))
        candidates.sort(key=lambda candidate: candidate[0], reverse=True)
        members: list[tuple[str, str, float]] = []
        used_names: set[str] = set()
        for mtime, owner, checkout, path in candidates[:MAX_LOG_FILES]:
            tasks_dir = os.path.join(checkout, TASKS_DIR_REL)
            relative_parts = os.path.relpath(path, tasks_dir).split(os.sep)
            member = unique_member_name(
                "/".join(
                    [
                        TASK_LOG_MEMBER_DIR,
                        safe_member_component(owner),
                        *(safe_member_component(part) for part in relative_parts),
                    ]
                ),
                used_names,
            )
            members.append((member, read_tail(path, MAX_LINES_PER_LOG), mtime))
        kept, dropped = take_within_byte_budget(members, MAX_TASK_LOG_CLASS_BYTES)
        return kept, dropped + max(0, len(candidates) - MAX_LOG_FILES)

    def select_agent_log_files(self, agent_id: str) -> list[str]:
        """One agent's harness log files, newest first, within the same recency window as the services'.

        Ordered newest-first so the class byte budget spends itself on whatever was
        written to most recently -- for a bug filed against a chat, that is the
        harness that was running when it broke.
        """
        if not self.agents_dir:
            return []
        return recent_files_matching(
            os.path.join(self.agents_dir, agent_id), AGENT_LOG_GLOBS
        )

    def capture_panes(self, targets: Sequence[str], timeout: float) -> dict[str, str]:
        """Each agent's tmux scrollback, by target; an agent whose pane could not be captured is absent.

        ``targets`` are the pinned ``id@host-id.provider`` forms from ``list_agents``,
        all captured in one ``mngr capture``.

        ``--no-start`` for the same reason the host's ``mngr exec`` passes it: a bug
        report asks a workspace what happened, it does not boot anything to find
        out. An agent that is stopped therefore contributes no pane, which is
        correct -- its pane no longer exists.
        """
        captured_by_target = self.run_mngr_for_each_target(
            "capture", targets, ["--full", "--no-start"], render_pane_record, timeout
        )
        return {
            target: "\n".join(captured.splitlines()[-MAX_PANE_LINES:])
            for target, captured in captured_by_target.items()
            if captured is not None and captured.strip()
        }

    def collect_agent_log_db_members(
        self,
        timeout: float,
    ) -> tuple[list[tuple[str, str, float]], int]:
        """Every agent's rendered harness log db, as ``(member name, content, mtime)``, and the drop count.

        Separate from the harness log files, with a byte budget of its own: a log
        db is the harness's whole TRACE stream, so sharing their budget would let it
        push ``app_server.log`` and every agent's ``stderr.log`` out of the report --
        the logs most likely to explain the bug.
        """
        members: list[tuple[str, str, float]] = []
        used_names: set[str] = set()
        for agent in self.list_agents(timeout):
            agent_dir_member = safe_member_component(agent.name)
            for path in self.select_agent_log_dbs(agent.agent_id):
                # Rendered to text under a ``.log`` member name: the db is packed for
                # a reader, not for a sqlite client.
                member = unique_member_name(
                    "{}/{}/{}.log".format(
                        AGENT_LOG_MEMBER_DIR,
                        agent_dir_member,
                        safe_member_component(os.path.basename(path)),
                    ),
                    used_names,
                )
                members.append((member, read_log_db(path), safe_mtime(path)))
        members.sort(key=lambda item: item[2], reverse=True)
        return take_within_byte_budget(members, MAX_LOG_DB_CLASS_BYTES)

    def collect_agent_log_members(
        self, timeout: float, is_pane_included: bool
    ) -> tuple[list[tuple[str, str, float]], int]:
        """The harness diagnostics for every agent, as ``(member name, content, mtime)``, and the drop count.

        Agents run in tmux, not under supervisord, so none of this reaches the
        service logs the other half collects: without it a report carries what a
        chat *said* and nothing about why its harness misbehaved.

        Every agent contributes, for the same reason every agent contributes a
        transcript -- the chat a user filed from is rarely the only one that
        matters. Log files are ordered newest-first before the class budget is
        applied, so a quiet agent never crowds out the busy one; panes fill their own
        budget so the two never compete (see ``MAX_PANE_CLASS_BYTES``).

        ``is_pane_included`` carries the chats consent: the pane holds the rendered
        conversation, so it rides only when the user asked for their chats too.

        The two budgets' drop counts are summed: the note they feed says the archive
        is short, and which of the two did the trimming is not something a reader
        can act on.
        """
        log_members: list[tuple[str, str, float]] = []
        pane_members: list[tuple[str, str, float]] = []
        used_names: set[str] = set()
        agents = self.list_agents(timeout)
        pane_by_agent_id: dict[str, str | None] = {}
        if is_pane_included:
            # A stopped agent's pane is gone, so asking mngr for it only gets a failure.
            capturable = [
                agent for agent in agents if agent.state != STOPPED_AGENT_STATE
            ]
            pane_by_target = self.capture_panes(
                [agent.target for agent in capturable], timeout
            )
            pane_by_agent_id = {
                agent.agent_id: pane_by_target.get(agent.target) for agent in capturable
            }
        for agent in agents:
            agent_dir_member = safe_member_component(agent.name)
            for path in self.select_agent_log_files(agent.agent_id):
                member = unique_member_name(
                    "{}/{}/{}".format(
                        AGENT_LOG_MEMBER_DIR,
                        agent_dir_member,
                        safe_member_component(os.path.basename(path)),
                    ),
                    used_names,
                )
                log_members.append(
                    (member, read_tail(path, MAX_LINES_PER_LOG), safe_mtime(path))
                )
            pane = pane_by_agent_id.get(agent.agent_id)
            if pane is not None:
                member = unique_member_name(
                    "{}/{}/{}".format(
                        AGENT_LOG_MEMBER_DIR, agent_dir_member, PANE_MEMBER_NAME
                    ),
                    used_names,
                )
                pane_members.append((member, pane, time.time()))
        log_members.sort(key=lambda item: item[2], reverse=True)
        kept_logs, dropped_logs = take_within_byte_budget(
            log_members, self.max_log_class_bytes
        )
        kept_panes, dropped_panes = take_within_byte_budget(
            pane_members, self.max_pane_class_bytes
        )
        return kept_logs + kept_panes, dropped_logs + dropped_panes

    def run_mngr(self, args: Sequence[str], timeout: float) -> str | None:
        """Stdout of a ``mngr`` subcommand, or None when it could not be run.

        The workspace's own mngr is the source of truth for what agents exist and
        what was said in them, so the collector asks it rather than re-deriving
        either from the files under ~/.mngr. Any failure returns None and the
        caller reports no transcript: a collector that guessed at mngr's state
        would be the duplicate this exists to avoid.

        Under a deadline the call gets no longer than the time left before the
        gathering cutoff, and is not started at all when that is under
        MIN_MNGR_CALL_SECONDS. A call never started, or stopped by that shortened
        timeout, is recorded as cut short (see ``was_cut_short``), so the archive
        can say what is missing for want of time rather than leave it to read as
        absent.
        """
        subcommand, target = args[0], args[1] if len(args) > 1 else ""
        call_timeout = self._call_timeout(timeout)
        if call_timeout is None:
            self._record_cut_short(subcommand, [target])
            return None
        timeout, is_deadline_bound = call_timeout
        try:
            proc = subprocess.run(
                [self.mngr_binary, *args],
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            if is_deadline_bound:
                self._record_cut_short(subcommand, [target])
            return None
        except Exception:
            return None
        if proc.returncode != 0:
            return None
        return proc.stdout

    def run_mngr_for_each_target(
        self,
        subcommand: str,
        targets: Sequence[str],
        flags: Sequence[str],
        render_record: Callable[[dict[str, object]], str | None],
        timeout: float,
    ) -> dict[str, str | None]:
        """Ask one mngr subcommand about every target in a single call: each target's payload, by target.

        One call rather than one per target because each mngr call costs a Python
        start and a discovery pass, seconds apiece under gVisor. With several
        targets mngr writes one JSONL record per target as soon as that target is
        done, so a call stopped by its timeout still answers for every target it
        finished; ``render_record`` turns a record into the text a single-target
        call prints, which is what a lone target gets instead. A target mngr
        reported failed maps to None, and one it never answered for is absent.

        The deadline applies as in ``run_mngr``, and every target a call the
        deadline skipped or stopped left unanswered is recorded as cut short.
        """
        if not targets:
            return {}
        call_timeout = self._call_timeout(timeout)
        if call_timeout is None:
            self._record_cut_short(subcommand, targets)
            return {}
        timeout, is_deadline_bound = call_timeout
        try:
            proc = subprocess.run(
                [self.mngr_binary, subcommand, *targets, *flags, "--format", "jsonl"],
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as e:
            # A killed call's output arrives as bytes whatever mode it ran in.
            partial = e.stdout.decode("utf-8", errors="replace") if e.stdout else ""
            answered = payloads_from_records(partial, targets, render_record)
            if is_deadline_bound:
                self._record_cut_short(
                    subcommand, [t for t in targets if t not in answered]
                )
            return answered
        except Exception:
            return {}
        if len(targets) == 1:
            return {targets[0]: proc.stdout if proc.returncode == 0 else None}
        return payloads_from_records(proc.stdout, targets, render_record)

    def _call_timeout(self, timeout: float) -> tuple[float, bool] | None:
        """A mngr call's timeout under the deadline (see ``run_mngr``), and whether the deadline set it; None when it is too late to start one."""
        if self._gather_by is None:
            return timeout, False
        remaining = self._gather_by - time.monotonic()
        if remaining < MIN_MNGR_CALL_SECONDS:
            return None
        if remaining < timeout:
            return remaining, True
        return timeout, False

    def _record_cut_short(self, subcommand: str, targets: Iterable[str]) -> None:
        self._cut_short.setdefault(subcommand, set()).update(targets)

    def was_cut_short(self, subcommand: str, target: str | None = None) -> bool:
        """Whether a ``subcommand`` call (for ``target``, or for any target) ran out of the collection's time."""
        targets = self._cut_short.get(subcommand, set())
        return bool(targets) if target is None else target in targets

    def _query_agents(self, timeout: float) -> tuple[ListedAgent, ...]:
        """Ask mngr which agents exist, at most once per run.

        Cached because it is the collector's most expensive call (see the fan-out
        note below) and each half of a report needs the same answer. ``timeout``
        here is most of the whole collection's budget, so asking three times is how
        a slow mngr turns a trimmed report into no report at all.

        A failed listing is cached too: retrying a wedged mngr is exactly what the
        budget cannot afford. Returned as a tuple, so what is cached cannot be
        mutated through a caller's copy.

        Deliberately unfiltered by kind: any agent's conversation can carry the bug,
        so all of them are asked for a transcript (an agent with none simply
        contributes no member, which is how the primary services agent usually
        drops out).

        Scoped to the local provider on purpose: every agent inside a workspace is
        the inner mngr's own, and asking the cloud providers baked into the
        settings only makes mngr probe backends that cannot answer from inside a
        container -- that probing, not the listing, is what used to cost the
        collection most of its budget. The returned ``id@host-id.provider`` target
        pins each later ``mngr event`` and ``mngr capture`` the same way, so they
        skip the fan-out too (a bare id is only pinned when mngr's discovery event
        stream already knows it, and a provider-scoped listing never writes that
        stream). It is built from ids alone: the host's recorded name, which the
        outer provider stamps, never enters it.

        The pipe-delimited template is used rather than ``--format json``: inside a
        workspace container mngr cannot reach the providers that back its hosts, and
        the json path fails outright on that where the template still answers from
        local state. A label the agent does not carry renders empty rather than
        failing the listing, so the chat columns cost nothing in a workspace whose
        agents have none. ``agent_activity_time`` is what picks the chats worth
        fetching, and ``work_dir`` is where each worker's task logs are. It comes
        last, so even a path holding the delimiter cannot shift another column.
        """
        if self._listed_agents is not None:
            return self._listed_agents
        listed = self.run_mngr(
            [
                "list",
                "--provider",
                "local",
                "--format",
                "{name}|{id}|{id}@{host.id}.{host.provider_name}|{labels.chat_id}|{labels.chat_seq}|{state}|{agent_activity_time}|{work_dir}",
            ],
            timeout,
        )
        if listed is None:
            self._listed_agents = ()
            return self._listed_agents
        agents: list[ListedAgent] = []
        for line in listed.splitlines():
            parts = line.split("|", 7)
            if len(parts) != 8:
                continue
            name, agent_id, target, chat_id, chat_seq, state, active, work_dir = (
                p.strip() for p in parts
            )
            if not name or not agent_id or not target:
                continue
            agents.append(
                ListedAgent(
                    name,
                    agent_id,
                    target,
                    chat_id,
                    parse_chat_seq(chat_seq),
                    state,
                    parse_listed_time(active),
                    work_dir,
                )
            )
        self._listed_agents = tuple(agents)
        return self._listed_agents

    def list_agents(self, timeout: float) -> list[ListedAgent]:
        """Every agent mngr reports -- chat segment, worker, or the services agent.

        The id is what names an agent's state directory, so it is asked for here
        rather than derived: mngr owns the mapping from an agent to its own files.

        One listing serves the whole report, so the harness logs, the log databases
        and the chats all describe the same set of agents.
        """
        return list(self._query_agents(timeout))

    def fetch_transcripts(
        self, targets: Sequence[str], timeout: float
    ) -> dict[str, str]:
        """Each agent's conversation as raw JSONL, by target; an agent with none is absent.

        ``targets`` are the pinned ``id@host-id.provider`` forms from
        ``list_agents``, so resolving them never fans out to the unreachable cloud
        providers, and all of them are read in one ``mngr transcript``.

        ``mngr transcript`` rather than ``mngr event``: it writes the stream's ATIF
        records verbatim, where the event reader overwrites each record's ``source``
        -- which in ATIF names who spoke -- with the path the stream was read from,
        losing the speaker of every line it attaches. It also finds the stream
        itself, so the harness stays mngr's business rather than a list kept here
        (an agent of type ``chat`` writes its events under ``claude/``), and the
        converter's own stdout under ``logs/`` is already not what it reads.

        Inline images are stubbed here, as soon as mngr answers, so a chat's image
        bytes are never held beside the rest of the collection.
        """
        events_by_target = self.run_mngr_for_each_target(
            "transcript", targets, [], render_transcript_record, timeout
        )
        return {
            target: stub_inline_images(events)
            for target, events in events_by_target.items()
            if events is not None and events.strip()
        }

    def select_chats_to_read(
        self, chats: Sequence[Sequence[ListedAgent]]
    ) -> list[Sequence[ListedAgent]]:
        """The chats worth fetching, in their listed order: those that could be selected.

        Every chat fetched costs mngr a transcript read, and a busy workspace holds
        far more chats than a report keeps, so the selection
        ``collect_transcript_members`` makes is applied here first, by when mngr
        last saw each chat's agents working: every chat inside the recency window,
        and the newest up to the floor. That clock is refreshed on a poll while an
        agent works, so it can trail a chat's newest event by an interval and miss
        a turn shorter than one; a chat whose recent turns were all that short can
        be left out. That is accepted: this only narrows what is fetched.

        A chat any of whose segments mngr reports no activity time for is always
        fetched: its recency is unknown, and ``mngr transcript`` is the authority on
        whether it has a conversation.
        """
        known: list[tuple[float, int]] = []
        unknown: set[int] = set()
        for index, segments in enumerate(chats):
            active_times = [s.active_at for s in segments if s.active_at is not None]
            if len(active_times) < len(segments):
                unknown.add(index)
            else:
                known.append((max(active_times), index))
        known.sort(reverse=True)
        kept = kept_chat_count(stamp for stamp, _ in known)
        chosen = unknown | {index for _, index in known[:kept]}
        return [chat for index, chat in enumerate(chats) if index in chosen]

    def read_chat(
        self, segments: Sequence[ListedAgent], events_by_target: Mapping[str, str]
    ) -> tuple[str, str] | None:
        """One chat's whole conversation and the harness it is running on, or None when it has none.

        The segments arrive oldest first, so the conversation reads in the order it
        was held, across whatever harnesses it passed through. Each segment keeps
        its own stream header, which is what says where one harness took over. The
        harness returned is the newest segment's: it is what the chat is on now.
        """
        conversation = []
        harness = ""
        for segment in segments:
            events = events_by_target.get(segment.target)
            if events is None:
                continue
            if not events.endswith("\n"):
                events += "\n"
            conversation.append(events)
            harness = transcript_source(events)
        if not conversation:
            return None
        return "".join(conversation), harness

    def collect_transcript_members(
        self, timeout: float
    ) -> list[tuple[str, str, float]]:
        """The conversations to attach, as ``(member name, content, last-written epoch)``.

        One member per CHAT, not per agent: handing a chat to another harness
        retires one agent and starts another, so a conversation the user held in
        one place is spread over several agents' streams. Attaching them separately
        would leave a reader stitching a conversation back together, and would let
        the selection below rank the halves against each other -- dropping the
        beginning of the very conversation whose end it kept.

        Every chat is a candidate -- the user's own, a background worker's, or the
        services agent's. A bug is rarely about exactly one conversation, so every
        chat written to inside the recency window rides along, newest first -- and
        never fewer than the ``MIN_TRANSCRIPT_COUNT`` newest (all of them, when the
        workspace holds fewer), so a report filed from a quiet workspace still
        carries its recent history rather than nothing. Only the chats that could
        make that cut are fetched at all (see ``select_chats_to_read``).
        """
        fetched = []
        used_names: set[str] = set()
        chats = self.select_chats_to_read(group_into_chats(self.list_agents(timeout)))
        events_by_target = self.fetch_transcripts(
            [segment.target for segments in chats for segment in segments], timeout
        )
        for segments in chats:
            chat = self.read_chat(segments, events_by_target)
            if chat is None:
                continue
            events, harness = chat
            # Named for the segment the chat is live on: the name the user sees in
            # the app, where the archived segments carry their retirement in theirs.
            member = transcript_member_name(segments[-1].name, harness, used_names)
            fetched.append((member, events, newest_event_time(events)))
        if not fetched:
            return []
        fetched.sort(key=lambda item: item[2], reverse=True)
        # Sorted newest first, so the in-window chats are a prefix: one slice keeps
        # every recent chat and tops up to the floor from the newest of the rest.
        return fetched[: kept_chat_count(item[2] for item in fetched)]

    def scan_targets(
        self, target_paths: Sequence[str], timeout_seconds: float
    ) -> ScanOutcome:
        """Run the template's secret-scan gate over the staged files; each path's verdict, and the lines flagged in it.

        One invocation covers every file (several would multiply the scanners'
        startup cost against a budget that cannot afford it) and findings are
        attributed back to a file by the path in scan_secrets.sh's own finding
        lines, which print a file target exactly as it was passed, followed by the
        flagged line's number when the scanner gives one.

        scan_secrets.sh exits 1 both for findings and for a scanner it could not run,
        and the two can happen in the same run: one scanner can break while the other
        flags a different file. So a malfunction marker is checked before any finding
        line is read, and it disqualifies every target -- a file that only one of the
        two mandatory scanners looked at has not been scanned. Anything else
        ambiguous -- findings that match no target, or a nonzero exit with no marker
        and no findings (including the gate script itself being absent) -- also drops
        every file: a file must only be released on positive evidence that it is clean.
        Only a verdict reached from attributed finding lines carries flagged lines.
        """
        script = os.path.join(self.scan_gate_dir, "scan_secrets.sh")
        config = os.path.join(self.scan_gate_dir, "betterleaks.toml")
        argv = ["bash", script, "--config", config] + list(target_paths)

        def every_target(reason: str | None) -> ScanOutcome:
            return ScanOutcome({path: reason for path in target_paths}, {})

        try:
            proc = subprocess.run(
                argv, capture_output=True, text=True, timeout=timeout_seconds
            )
        except Exception:
            return every_target(NOTE_SCANNER_UNAVAILABLE)
        if proc.returncode == 0:
            return every_target(None)
        # scan_secrets.sh reports on stderr, but stdout is folded in so that a
        # failure printed anywhere still counts against the scan.
        output = proc.stdout + "\n" + proc.stderr
        if any(marker in output for marker in SCANNER_MALFUNCTION_MARKERS):
            return every_target(NOTE_SCANNER_UNAVAILABLE)
        if UNPARSEABLE_REPORT_MARKER in output:
            return every_target(NOTE_SECRETS_FOUND)
        finding_lines = [line for line in output.splitlines() if FINDING_MARKER in line]
        if not finding_lines:
            return every_target(NOTE_SCANNER_UNAVAILABLE)
        unattributed = [
            line
            for line in finding_lines
            if not any(path in line for path in target_paths)
        ]
        if unattributed:
            return every_target(NOTE_SECRETS_FOUND)
        verdicts: dict[str, str | None] = {}
        flagged_lines: dict[str, frozenset[int] | None] = {}
        for path in target_paths:
            matched = [line for line in finding_lines if path in line]
            verdicts[path] = NOTE_SECRETS_FOUND if matched else None
            if matched:
                flagged_lines[path] = flagged_line_numbers(path, matched)
        return ScanOutcome(verdicts, flagged_lines)

    def release_flagged_records(
        self,
        staging_dir: str,
        label: str,
        class_members: Sequence[tuple[str, str, float]],
        staged: Sequence[StagedMember],
        outcome: ScanOutcome,
        timeout_seconds: float,
    ) -> tuple[
        list[tuple[str, str, float]],
        list[StagedMember],
        dict[str, str | None],
        list[str],
    ]:
        """The chats the scan flagged, with only the flagged records left out where that is enough.

        A chat is JSONL, one record per line, so a finding's line is one record.
        For each chat whose content was flagged on lines the findings name (and
        whose member name scanned clean), those records are replaced with
        WITHHELD_RECORD and the result is scanned again; a chat whose rescan is
        clean ships that way. Anything else -- a finding with no line, a line the
        content does not have, a rescan that still flags it or could not run --
        leaves the chat withheld whole. Nothing a scanner flagged
        ships: the flagged lines are gone, and what remains has passed a scan of
        its own.

        Returns the class's members and staged files with the stripped chats
        swapped in, the verdicts for the newly staged files, and a note per chat
        saying how many of its records were left out.
        """
        members = list(class_members)
        staged_members = list(staged)
        candidates: list[tuple[int, str, int]] = []
        for index, ((_name, content, _mtime), staged_member) in enumerate(
            zip(members, staged_members, strict=True)
        ):
            name_reason = outcome.verdicts.get(
                staged_member.name_path, NOTE_SCANNER_UNAVAILABLE
            )
            if name_reason is not None:
                continue
            if outcome.verdicts.get(staged_member.content_path) != NOTE_SECRETS_FOUND:
                continue
            line_numbers = outcome.flagged_lines.get(staged_member.content_path)
            if not line_numbers:
                continue
            stripped = strip_records(content, line_numbers)
            if stripped is not None:
                candidates.append((index, stripped, len(line_numbers)))
        rescan_path_by_index: dict[int, str] = {}
        for index, stripped, _count in candidates:
            path = stage_for_scan(
                staging_dir, "{}-{}-records".format(TRANSCRIPT_KEY, index), stripped
            )
            if path is not None:
                rescan_path_by_index[index] = path
        if not rescan_path_by_index:
            return members, staged_members, {}, []
        rescan = self.scan_targets(list(rescan_path_by_index.values()), timeout_seconds)
        verdicts: dict[str, str | None] = {}
        notes: list[str] = []
        for index, stripped, count in candidates:
            path = rescan_path_by_index.get(index)
            if (
                path is None
                or rescan.verdicts.get(path, NOTE_SCANNER_UNAVAILABLE) is not None
            ):
                continue
            name, _content, mtime = members[index]
            members[index] = (name, stripped, mtime)
            staged_members[index] = staged_members[index]._replace(content_path=path)
            verdicts[path] = None
            notes.append(
                "{}: {}: {}".format(label, name, NOTE_RECORDS_WITHHELD.format(count))
            )
        return members, staged_members, verdicts, notes

    def notes_for_time_run_out(
        self, *, is_logs_requested: bool, is_chats_requested: bool
    ) -> list[str]:
        """A note for each part of the collection the deadline cut short; empty when it cut nothing."""
        if self.was_cut_short("list"):
            unlisted = [
                what
                for what, is_requested in (
                    ("agent logs", is_logs_requested),
                    ("task logs from agents' own worktrees", is_logs_requested),
                    ("chats", is_chats_requested),
                )
                if is_requested
            ]
            listed_in_words = (
                unlisted[0]
                if len(unlisted) == 1
                else "{} or {}".format(", ".join(unlisted[:-1]), unlisted[-1])
            )
            return [NOTE_LISTING_OUT_OF_TIME.format(listed_in_words)]
        notes: list[str] = []
        agents = self._listed_agents or ()
        chats_cut = sum(
            1
            for segments in group_into_chats(agents)
            if any(self.was_cut_short("transcript", s.target) for s in segments)
        )
        if chats_cut:
            notes.append(NOTE_CHATS_OUT_OF_TIME.format(chats_cut))
        panes_cut = sum(
            1 for agent in agents if self.was_cut_short("capture", agent.target)
        )
        if panes_cut:
            notes.append(NOTE_PANES_OUT_OF_TIME.format(panes_cut))
        return notes

    def run(self, argv: Sequence[str]) -> None:
        flags = set(argv)
        scan_timeout_seconds = parse_scan_timeout(list(flags))
        budget_seconds = parse_budget_seconds(list(flags))
        started = time.monotonic()
        scan_by: float | None = None
        if budget_seconds is not None:
            self._gather_by = started + budget_seconds * (
                1 - SCAN_AND_PACK_RESERVE_FRACTION
            )
            scan_by = started + budget_seconds * (1 - PACK_RESERVE_FRACTION)

        # --scan-timeout is the scan's whole share, the rescan of flagged chats
        # included, so both passes are timed from when the first one starts.
        def scan_time_left(scan_started: float) -> float:
            scan_ends_by = scan_started + scan_timeout_seconds
            if scan_by is not None:
                scan_ends_by = min(scan_ends_by, scan_by)
            return max(0.0, scan_ends_by - time.monotonic())

        # Plain-words lines for the notes member: whenever something requested is
        # not in the archive, one line here says so. The archive is the only
        # channel back to the report.
        notes: list[str] = []
        # How many files each class's byte budget left out, said in the notes only
        # for a class that actually ships: a class the scan then withholds sent
        # nothing at all, and "it arrived minus one file" is the wrong thing to hand
        # a reader who is holding none of it.
        dropped_by_key: dict[str, int] = {}

        # The classes the archive is built from. Every file in them is released or
        # withheld on its own, so one chat carrying a secret costs the report that
        # chat alone, or only its flagged records. The label is what a note calls
        # the class in plain words; members ride the archive in this order.
        collected: list[tuple[str, str, list[tuple[str, str, float]]]] = []
        # Chats are gathered before the agent logs, though they ride after them:
        # under a deadline whatever is gathered first is what a slow workspace
        # still sends, and the conversation is what a report most often needs.
        chat_members: list[tuple[str, str, float]] = []
        if "--transcript" in flags:
            chat_members = self.collect_transcript_members(scan_timeout_seconds)
        if "--logs" in flags:
            log_members, dropped_logs = self.collect_log_members()
            dropped_by_key[WORKSPACE_LOGS_KEY] = dropped_logs
            collected.append(
                (
                    WORKSPACE_LOGS_KEY,
                    "workspace logs",
                    [
                        (
                            METADATA_MEMBER_NAME,
                            json.dumps(self.build_metadata(), indent=2),
                            time.time(),
                        ),
                        *log_members,
                    ],
                )
            )
            # Its own class, so the records fill a byte budget of their own rather
            # than crowding the service logs out of theirs.
            update_members, dropped_update = self.collect_update_apply_members()
            dropped_by_key[UPDATE_APPLY_KEY] = dropped_update
            collected.append((UPDATE_APPLY_KEY, "update records", update_members))

            task_log_members, dropped_task_logs = self.collect_task_log_members(
                scan_timeout_seconds
            )
            dropped_by_key[TASK_LOGS_KEY] = dropped_task_logs
            collected.append((TASK_LOGS_KEY, "task logs", task_log_members))

            # The pane needs the chats consent as well as this one: it is where a TUI
            # harness renders the conversation, so its scrollback is chat content and
            # not only diagnostics.
            agent_log_members, dropped_agent_logs = self.collect_agent_log_members(
                scan_timeout_seconds, is_pane_included="--transcript" in flags
            )
            if not agent_log_members and not self.was_cut_short("list"):
                notes.append("agent logs: " + NOTE_NO_AGENT_LOGS)
            dropped_by_key[AGENT_LOGS_KEY] = dropped_agent_logs
            collected.append((AGENT_LOGS_KEY, "agent logs", agent_log_members))

            # Its own class, not part of the agent logs above: a harness log db is
            # the harness's whole TRACE stream, so it fills a byte budget of its own
            # rather than crowding the harness logs out of theirs.
            log_db_members, dropped_log_dbs = self.collect_agent_log_db_members(
                scan_timeout_seconds
            )
            dropped_by_key[AGENT_LOG_DB_KEY] = dropped_log_dbs
            collected.append((AGENT_LOG_DB_KEY, "agent log databases", log_db_members))

        notes.extend(
            self.notes_for_time_run_out(
                is_logs_requested="--logs" in flags,
                is_chats_requested="--transcript" in flags,
            )
        )
        if "--transcript" in flags:
            were_chats_cut_short = self.was_cut_short("list") or self.was_cut_short(
                "transcript"
            )
            if not chat_members and not were_chats_cut_short:
                notes.append("recent chats: " + NOTE_NO_CHAT_TRANSCRIPT)
            collected.append((TRANSCRIPT_KEY, "recent chats", chat_members))

        # A credential riding in a URL's query string is blanked before the scan, so
        # a link pasted into a chat or logged by a service costs the report that
        # value rather than the whole file the scan would otherwise withhold. The
        # scan still reads the result, so a credential the blanking misses is still
        # withheld. Inline images are stubbed here too, for every class: files, log
        # dbs and chats were stubbed as they were read, and this catches anything
        # read another way, such as a pane. A pane wraps a long image onto several
        # lines, so only its first is stubbed; the scan reads the rest.
        collected = [
            (
                key,
                label,
                [
                    (name, redact_url_credentials(stub_inline_images(content)), mtime)
                    for name, content, mtime in class_members
                ],
            )
            for key, label, class_members in collected
        ]

        # Nothing leaves the container unscanned, so a payload that cannot even be
        # staged for the scanner is dropped exactly as one the scanner could not
        # read. Each member stages as plaintext, because the scanner has to read the
        # content itself -- it cannot see inside the archive it is packed into
        # afterwards.
        staging_dir = tempfile.mkdtemp(prefix="bug-report-scan-")
        unstaged_keys: set[str] = set()
        staged_by_key: dict[str, list[StagedMember]] = {}
        verdicts: dict[str, str | None] = {}
        try:
            for key, _label, class_members in collected:
                if not class_members:
                    continue
                staged = stage_members(staging_dir, key, class_members)
                if staged is None:
                    unstaged_keys.add(key)
                else:
                    staged_by_key[key] = staged

            if staged_by_key:
                targets = [
                    path
                    for staged in staged_by_key.values()
                    for staged_member in staged
                    for path in (staged_member.name_path, staged_member.content_path)
                ]
                scan_started = time.monotonic()
                outcome = self.scan_targets(targets, scan_time_left(scan_started))
                verdicts = dict(outcome.verdicts)
                for position, (key, label, class_members) in enumerate(collected):
                    if key != TRANSCRIPT_KEY or key not in staged_by_key:
                        continue
                    released_members, restaged, rescan_verdicts, record_notes = (
                        self.release_flagged_records(
                            staging_dir,
                            label,
                            class_members,
                            staged_by_key[key],
                            outcome,
                            scan_time_left(scan_started),
                        )
                    )
                    collected[position] = (key, label, released_members)
                    staged_by_key[key] = restaged
                    verdicts.update(rescan_verdicts)
                    notes.extend(record_notes)
        finally:
            shutil.rmtree(staging_dir, ignore_errors=True)

        members: list[tuple[str, str, float]] = []
        for key, label, class_members in collected:
            if key in unstaged_keys:
                notes.append("{}: {}".format(label, NOTE_SCANNER_UNAVAILABLE))
                continue
            released, class_notes = release_scanned_members(
                label,
                class_members,
                staged_by_key.get(key, []),
                verdicts,
                dropped_by_key.get(key, 0),
            )
            notes.extend(class_notes)
            members.extend(released)

        # The notes ride inside the archive itself, so a reader learns what was
        # withheld from the same file that holds what was not. Collector-authored
        # text, plus the names of withheld members, each of which scanned clean.
        if notes:
            members.append((NOTES_MEMBER_NAME, "\n".join(notes) + "\n", time.time()))
        # Base64 because stdout is text; the host decodes the one line and stages
        # the archive verbatim. Nothing prints when nothing was requested.
        encoded = encode_zip(members)
        if encoded is not None:
            print(encoded)


def main(argv: Sequence[str]) -> None:
    Collector().run(argv)
