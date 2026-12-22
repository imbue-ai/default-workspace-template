"""Tests for the resident bug-report diagnostics collector.

Each test builds its own ``Collector`` with the container paths it would read
(the workspace layout, the supervisord log dir, mngr's agent tree, the
secret-scan gate) pointed at tmp fixtures, then drives its methods or ``run``
directly. The scan gate is exercised end to end through
stub ``scan_secrets.sh`` scripts on disk that reproduce the real gate's output
markers verbatim.
"""

import base64
import io
import json
import os
import random
import shlex
import shutil
import sqlite3
import string
import sys
import time
import zipfile
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path

import pytest
from mngr_cli_contract.contract import assert_mngr_argv_valid
from supervisord_client.testing import fake_supervisord

from workspace_bare_scripts import collect_bug_report_diagnostics as diagnostics

# A control socket nobody serves, so no test reads the supervisord of the machine it runs on.
_NO_SUPERVISORD = Path("/var/empty/no-supervisord.sock")


def _collector(
    *,
    supervisor_log_dir: Path | None = None,
    mngr_binary: Path | None = None,
    supervisor_socket: Path = _NO_SUPERVISORD,
    workspace_dir: Path | None = None,
    scan_gate_dir: Path | None = None,
    agents_dir: Path | None = None,
    max_log_class_bytes: int = diagnostics.MAX_LOG_CLASS_BYTES,
    max_pane_class_bytes: int = diagnostics.MAX_PANE_CLASS_BYTES,
) -> diagnostics.Collector:
    """A collector with the named container paths pointed at fixtures, and the rest left at its defaults.

    ``agents_dir`` is left at the collector's own default when a test does not
    name one -- that default is empty outside an agent's env, so a test that
    says nothing about agent logs collects none rather than reading whatever
    mngr tree the machine running the suite happens to have.
    """
    paths = {
        "supervisor_log_dir": supervisor_log_dir,
        "mngr_binary": mngr_binary,
        "supervisor_socket": supervisor_socket,
        "workspace_dir": workspace_dir,
        "scan_gate_dir": scan_gate_dir,
        "agents_dir": agents_dir,
    }
    return diagnostics.Collector(
        **{name: str(value) for name, value in paths.items() if value is not None},
        max_log_class_bytes=max_log_class_bytes,
        max_pane_class_bytes=max_pane_class_bytes,
    )


def _write_log(log_dir: Path, name: str, *, mtime: float, content: str = "") -> Path:
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / name
    path.write_text(content, encoding="utf-8")
    os.utime(path, (mtime, mtime))
    return path


def _write_agent_log(
    agents_dir: Path,
    agent_name: str,
    relative_path: str,
    *,
    mtime: float,
    content: str = "",
) -> Path:
    """One harness log inside an agent's state dir, at the layout mngr writes.

    ``relative_path`` is written verbatim under the agent's own directory, so a
    test names the real shape it is standing in for (``app_server.log``,
    ``logs/agy_cli.log``, ``plugin/codex/home/tui_log/codex-tui.log``).
    """
    path = agents_dir / _agent_id_for(agent_name) / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    os.utime(path, (mtime, mtime))
    return path


def _write_log_db(
    agents_dir: Path,
    agent_name: str,
    rows: Sequence[tuple[int, int, str, str, str]],
    *,
    relative_path: str = "plugin/codex/home/logs_2.sqlite",
    mtime: float | None = None,
) -> Path:
    """One harness log db inside an agent's state dir, at the layout codex writes.

    ``rows`` are ``(ts, ts_nanos, level, target, body)`` in insertion order, so a
    test controls both what the allowlist sees and what order the rows come back
    in. The schema mirrors codex's own ``logs`` table.
    """
    path = agents_dir / _agent_id_for(agent_name) / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    with connection:
        connection.execute(
            "CREATE TABLE logs ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL,"
            " ts_nanos INTEGER NOT NULL, level TEXT NOT NULL, target TEXT NOT NULL,"
            " feedback_log_body TEXT)"
        )
        connection.executemany(
            "INSERT INTO logs (ts, ts_nanos, level, target, feedback_log_body)"
            " VALUES (?, ?, ?, ?, ?)",
            rows,
        )
    connection.close()
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def _stamp_seconds_ago(age_seconds: float) -> str:
    """An ISO-8601 ``Z`` timestamp that many seconds before now, as transcripts carry them."""
    return (
        datetime.fromtimestamp(time.time() - age_seconds, tz=timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _chat_events(
    marker: str, *, age_seconds: float = 60.0, source: str = "claude"
) -> str:
    """One conversation's JSONL, carrying ``marker`` and a timestamp of that age.

    The timestamp is what the collector reads for recency (mngr's
    user_activity_time is unpopulated on real agents), and ``marker`` is what a
    content assertion looks for inside the archived member.
    """
    return (
        json.dumps(
            {
                "timestamp": _stamp_seconds_ago(age_seconds),
                "type": "step",
                "emitter": f"{source}/common_transcript",
                "source": "user",
                "seq": marker,
            }
        )
        + "\n"
    )


def _mngr_stub_for_chats(tmp_path: Path, chats: Mapping[str, str]) -> Path:
    """An mngr stub answering for exactly these ``agent name -> events`` conversations."""
    return _write_mngr_stub(tmp_path, agents=tuple(chats), events_by_agent=chats)


def _agent_id_for(name: str) -> str:
    """The stub's agent id for an agent name, matching what its listing reports."""
    return f"agent-{name}"


def _target_for(name: str) -> str:
    """The pinned ``id@host-id.provider`` target the stub's listing reports for an agent."""
    return f"{_agent_id_for(name)}@stub-host-id.local"


_MNGR_STUB_SCRIPT = """\
import json
import sys
import time

config = json.load(open(CONFIG_PATH, encoding="utf-8"))
with open(config["argv_log"], "a", encoding="utf-8") as log:
    log.write(" ".join(sys.argv[1:]) + "\\n")
if config["exit_code"]:
    sys.exit(config["exit_code"])
command, rest = sys.argv[1], sys.argv[2:]
if command in config["hanging_subcommands"]:
    time.sleep(600)
if command == "list":
    sys.stdout.write(config["listing"])
    sys.exit(0)
if command not in ("capture", "transcript"):
    sys.exit(1)
targets = []
for arg in rest:
    if arg.startswith("--"):
        break
    targets.append(arg)


def answer(target):
    agent_id = target.split("@", 1)[0]
    if command == "capture":
        pane = config["panes"].get(agent_id)
        if pane is None:
            return None, "Agent is stopped and automatic starting is disabled."
        return pane, None
    events = config["events"].get(agent_id)
    if events is None:
        return None, "No common transcript found."
    return events, None


if len(targets) == 1:
    payload, error = answer(targets[0])
    if error is not None:
        sys.exit(1)
    sys.stdout.write(payload)
    sys.exit(0)
stall_after = config["stall_after_records"].get(command)
is_any_failed = False
for index, target in enumerate(targets):
    if stall_after is not None and index == stall_after:
        time.sleep(600)
    payload, error = answer(target)
    is_any_failed = is_any_failed or error is not None
    agent_id = target.split("@", 1)[0]
    record = {"target": target, "agent_id": agent_id, "name": agent_id, "error": error}
    if command == "capture":
        record["content"] = payload
    else:
        record["events"] = (
            None
            if payload is None
            else [json.loads(line) for line in payload.splitlines() if line.strip()]
        )
    sys.stdout.write(json.dumps(record, separators=(",", ":")) + "\\n")
    sys.stdout.flush()
sys.exit(1 if is_any_failed else 0)
"""


def _write_mngr_stub(
    tmp_path: Path,
    *,
    agents: Sequence[str] = (),
    events_by_agent: Mapping[str, str] | None = None,
    panes_by_agent: Mapping[str, str] | None = None,
    chat_of_agent: Mapping[str, tuple[str, int]] | None = None,
    stopped_agents: Sequence[str] = (),
    active_by_agent: Mapping[str, float] | None = None,
    work_dir_by_agent: Mapping[str, Path] | None = None,
    exit_code: int = 0,
    hanging_subcommands: Sequence[str] = (),
    stall_after_records: Mapping[str, int] | None = None,
) -> Path:
    """Write a stub standing in for the workspace's mngr.

    The collector asks mngr three things -- which agents exist, what was said in
    them, and what is on their panes -- so the stub answers exactly those three
    shapes: the pipe template
    ``{name}|{id}|{id}@{host.id}.{host.provider_name}|{labels.chat_id}|{labels.chat_seq}|{state}|{agent_activity_time}|{work_dir}``
    for ``list``, and for ``transcript`` and ``capture`` what the real CLI
    prints: a lone target's plain output (the canned JSONL, or the pane text),
    or one JSONL record per target when there are several, written as each
    target is done. Targets arrive as the pinned ``id@host-id.provider`` form
    the listing handed out, so the stub keys its canned answers by the id in
    front of the ``@``. An agent with no canned pane fails, as the real
    ``mngr capture`` does for an agent that is not running, and one with no
    canned events fails as an agent with no transcript does.

    ``chat_of_agent`` maps an agent name to the ``(chat id, sequence)`` it is a
    segment of; an agent absent from it lists with both label columns empty,
    which is what mngr prints for an agent carrying neither. Every agent lists as
    ``RUNNING`` but those in ``stopped_agents``, which list as ``STOPPED``. An
    agent in ``active_by_agent`` lists that epoch as its activity
    time, rendered to the second as mngr renders a datetime; any other lists none.
    An agent in ``work_dir_by_agent`` lists that checkout as its work dir; any
    other lists none.

    Every call of a subcommand in ``hanging_subcommands`` (``list``,
    ``transcript``, ``capture``) hangs before answering anything, as a wedged or
    badly overloaded mngr does. ``stall_after_records`` instead makes a
    multi-target call hang after writing that many of its records, so a test can
    watch the collection's deadline cut it short part way.
    """
    chat_labels = chat_of_agent or {}
    active_times = active_by_agent or {}
    work_dirs = work_dir_by_agent or {}
    listing = "".join(
        "{}|{}|{}|{}|{}|{}|{}|{}\n".format(
            name,
            _agent_id_for(name),
            _target_for(name),
            *(chat_labels.get(name) or ("", "")),
            "STOPPED" if name in stopped_agents else "RUNNING",
            datetime.fromtimestamp(int(active_times[name]), tz=timezone.utc)
            if name in active_times
            else "",
            work_dirs.get(name, ""),
        )
        for name in agents
    )
    config_path = tmp_path / "stub-config.json"
    config_path.write_text(
        json.dumps(
            {
                "argv_log": str(tmp_path / "stub-argv.log"),
                "exit_code": exit_code,
                "listing": listing,
                "events": {
                    _agent_id_for(name): events
                    for name, events in (events_by_agent or {}).items()
                },
                "panes": {
                    _agent_id_for(name): pane
                    for name, pane in (panes_by_agent or {}).items()
                },
                "hanging_subcommands": list(hanging_subcommands),
                "stall_after_records": dict(stall_after_records or {}),
            }
        ),
        encoding="utf-8",
    )
    script = tmp_path / "mngr-stub"
    script.write_text(
        "#!{}\nCONFIG_PATH = {!r}\n".format(sys.executable, str(config_path))
        + _MNGR_STUB_SCRIPT,
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def _transcript_events(
    *messages: str, source: str = "claude", timestamp: str = "2026-08-17T12:00:00Z"
) -> str:
    """JSONL in the shape ``mngr transcript`` returns, one ATIF step per message."""
    return "".join(
        json.dumps(
            {
                "timestamp": timestamp,
                "type": "step",
                "emitter": f"{source}/common_transcript",
                "source": "user",
                "message": message,
            }
        )
        + "\n"
        for message in messages
    )


def _write_stub_scan_gate(
    scan_gate_dir: Path, *, exit_code: int, stderr: str = "", stdout: str = ""
) -> None:
    """Stand in for the template's scan gate, reproducing one of its outcomes verbatim.

    The real scan_secrets.sh is driven as a subprocess, so a stub on disk
    exercises ``scan_targets`` end to end rather than around it.
    """
    scan_gate_dir.mkdir(parents=True, exist_ok=True)
    (scan_gate_dir / "betterleaks.toml").write_text("", encoding="utf-8")
    lines = ["#!/bin/sh"]
    for line in stdout.splitlines():
        lines.append(f"echo {json.dumps(line)}")
    for line in stderr.splitlines():
        lines.append(f"echo {json.dumps(line)} >&2")
    lines.append(f"exit {exit_code}")
    (scan_gate_dir / "scan_secrets.sh").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )


def _write_content_matching_stub_scan_gate(scan_gate_dir: Path, *, secret: str) -> None:
    """A stub gate that flags whichever staged targets actually contain ``secret``.

    ``_write_stub_scan_gate``'s canned output has to name a staged path the test
    predicts. This one reads its targets instead, so what it reports is evidence
    about the bytes the collector staged rather than about a filename -- which is
    the whole question for an attachment assembled from several files.

    Each finding names the file alone, as a path-only rule's does, so a flagged
    chat is withheld whole; ``_write_line_reporting_stub_scan_gate`` gives lines.
    """
    scan_gate_dir.mkdir(parents=True, exist_ok=True)
    (scan_gate_dir / "betterleaks.toml").write_text("", encoding="utf-8")
    # The gate is invoked as ``bash <script> --config <config> <target>...``,
    # so the two leading arguments are skipped rather than scanned.
    (scan_gate_dir / "scan_secrets.sh").write_text(
        "#!/bin/sh\n"
        "status=0\n"
        'for target in "$@"; do\n'
        '  case "$target" in --config|*.toml) continue ;; esac\n'
        f'  if grep -qF {shlex.quote(secret)} "$target"; then\n'
        '    echo "scan_secrets.sh: SECRET SCAN FINDING [betterleaks] aws-key: $target (value redacted)" >&2\n'
        "    status=1\n"
        "  fi\n"
        "done\n"
        "exit $status\n",
        encoding="utf-8",
    )


def _write_line_reporting_stub_scan_gate(
    scan_gate_dir: Path,
    *,
    secret: str,
    sleep_seconds: float = 0,
    is_first_line_only: bool = False,
) -> None:
    """A stub gate that flags every line of every target containing ``secret``, by number.

    The real gate's finding lines carry the 1-based line after the path, which is
    what lets a chat lose only its flagged records. Each run takes
    ``sleep_seconds`` before it answers, as a slow scan does. With
    ``is_first_line_only`` it names only the first such line in each target, as a
    scanner reporting one occurrence per file would.
    """
    scan_gate_dir.mkdir(parents=True, exist_ok=True)
    (scan_gate_dir / "betterleaks.toml").write_text("", encoding="utf-8")
    (scan_gate_dir / "scan_secrets.sh").write_text(
        "#!/bin/sh\n"
        f"sleep {sleep_seconds}\n"
        "status=0\n"
        'for target in "$@"; do\n'
        '  case "$target" in --config|*.toml) continue ;; esac\n'
        f'  for n in $(grep -nF {"-m 1 " if is_first_line_only else ""}{shlex.quote(secret)} "$target" | cut -d: -f1); do\n'
        '    echo "scan_secrets.sh: SECRET SCAN FINDING [betterleaks] generic-api-key: $target:$n (value redacted)" >&2\n'
        "    status=1\n"
        "  done\n"
        "done\n"
        "exit $status\n",
        encoding="utf-8",
    )


def _write_sleeping_stub_scan_gate(
    scan_gate_dir: Path, *, sleep_seconds: float
) -> None:
    scan_gate_dir.mkdir(parents=True, exist_ok=True)
    (scan_gate_dir / "betterleaks.toml").write_text("", encoding="utf-8")
    (scan_gate_dir / "scan_secrets.sh").write_text(
        f"#!/bin/sh\nsleep {sleep_seconds}\nexit 0\n", encoding="utf-8"
    )


def _zip_from_stdout(stdout: str) -> zipfile.ZipFile:
    """The archive main() printed: exactly one line, the base64 of a zip."""
    assert stdout.endswith("\n") and stdout.count("\n") == 1, (
        "the collector must print exactly one line"
    )
    return zipfile.ZipFile(io.BytesIO(base64.b64decode(stdout.strip(), validate=True)))


def _notes_lines(archive: zipfile.ZipFile) -> list[str]:
    """The collection-notes member's lines; empty when the archive carries none."""
    if "collection-notes.txt" not in archive.namelist():
        return []
    return archive.read("collection-notes.txt").decode("utf-8").splitlines()


def test_the_scan_gate_path_points_at_a_gate_that_exists_in_this_repo() -> None:
    """The gate is addressed by a hardcoded path, so a rename silently disables it.

    Failing closed means a missing gate costs the report every attachment rather
    than leaking anything -- correct, but indistinguishable from a workspace
    that simply has no scanner. This caught exactly that: the skill was renamed
    publish-inspiration -> publish-template in the template, and the collector
    kept pointing at the old path, so every CI collection reported
    scanner_unavailable.
    """
    gate_dir = _repo_scan_gate_dir()

    assert (gate_dir / "scan_secrets.sh").is_file(), f"no scan gate at {gate_dir}"
    assert (gate_dir / "betterleaks.toml").is_file(), f"no scanner config at {gate_dir}"


def _repo_scan_gate_dir() -> Path:
    repo_root = Path(__file__).resolve().parents[3]
    return repo_root / Path(diagnostics.SCAN_GATE_DIR).relative_to(
        diagnostics.WORKSPACE_DIR
    )


def _kingfisher_only_credential() -> str:
    """A value kingfisher's ZeroTier rule flags and betterleaks has no rule for.

    Built at run time, so the test file carries nothing a scanner of this repo
    would flag. The rule wants 32 alphanumerics with at least three digits,
    three upper- and three lower-case letters, after ``zerotier`` or ``zt``.
    """
    rng = random.SystemRandom()
    characters = [rng.choice(string.digits) for _ in range(4)]
    characters += [rng.choice(string.ascii_uppercase) for _ in range(4)]
    characters += [rng.choice(string.ascii_lowercase) for _ in range(4)]
    characters += [rng.choice(string.ascii_letters + string.digits) for _ in range(20)]
    rng.shuffle(characters)
    return "".join(characters)


@pytest.mark.skipif(
    any(shutil.which(tool) is None for tool in ("betterleaks", "kingfisher")),
    reason="needs the workspace image's secret scanners (betterleaks, kingfisher)",
)
@pytest.mark.timeout(120)
def test_a_credential_in_two_chats_is_left_out_of_both_through_the_real_scan_gate(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each file is released unless a finding line names it, so the gate has to
    name every file a credential is in. kingfisher reports a value once across
    all its targets by default; the same credential pasted into two chats would
    have been cut from one and shipped in the other. With the gate naming both,
    each chat ships without the record that carried it."""
    credential = _kingfisher_only_credential()
    chats = {
        "first": _transcript_events(f"our zerotier network {credential} is down"),
        "second": _transcript_events(
            "earlier today", f"zerotier member {credential}", "thanks"
        ),
        "clean": _transcript_events("nothing to see"),
    }
    collector = _collector(
        mngr_binary=_mngr_stub_for_chats(tmp_path, chats),
        scan_gate_dir=_repo_scan_gate_dir(),
        workspace_dir=tmp_path / "workspace",
    )

    collector.run(["--transcript", "--scan-timeout=100"])

    with _zip_from_stdout(capsys.readouterr().out) as archive:
        shipped = {
            name: archive.read(name).decode("utf-8")
            for name in archive.namelist()
            if name.startswith("chats/")
        }
        notes = sorted(_notes_lines(archive))
    assert sorted(shipped) == [
        "chats/clean-claude.jsonl",
        "chats/first-claude.jsonl",
        "chats/second-claude.jsonl",
    ]
    assert not any(credential in content for content in shipped.values())
    assert "thanks" in shipped["chats/second-claude.jsonl"]
    assert notes == [
        "recent chats: chats/first-claude.jsonl: 1 record(s) left out: the secret scan reported findings in them",
        "recent chats: chats/second-claude.jsonl: 1 record(s) left out: the secret scan reported findings in them",
    ]


def test_collector_caps_match_the_documented_limits() -> None:
    assert diagnostics.MAX_LOG_FILES == 100
    assert diagnostics.MAX_LINES_PER_LOG == 2000
    assert diagnostics.MIN_TRANSCRIPT_COUNT == 5
    assert diagnostics.LOG_RECENCY_WINDOW_SECONDS == 24 * 60 * 60


def test_select_log_files_caps_at_the_newest_hundred_files(tmp_path: Path) -> None:
    log_dir = tmp_path / "supervisor"
    over_cap_count = 120
    now = time.time()
    # All inside the day window (the recency filter has its own test); one
    # second apart so newest-first is a strict order.
    for index in range(over_cap_count):
        _write_log(log_dir, f"svc-{index:03d}-stderr.log", mtime=now - index)
    collector = _collector(supervisor_log_dir=log_dir)

    selected = collector.select_log_files()

    assert len(selected) == diagnostics.MAX_LOG_FILES
    expected_newest_first = [
        str(log_dir / f"svc-{index:03d}-stderr.log")
        for index in range(diagnostics.MAX_LOG_FILES)
    ]
    assert selected == expected_newest_first


def test_select_log_files_drops_logs_not_written_to_in_the_last_day(
    tmp_path: Path,
) -> None:
    """A service that has been silent for over a day is history, not diagnostics."""
    log_dir = tmp_path / "supervisor"
    now = time.time()
    _write_log(log_dir, "system_interface-stderr.log", mtime=now - 60)
    _write_log(log_dir, "terminal-stderr.log", mtime=now - 23 * 60 * 60)
    _write_log(log_dir, "xvfb-stderr.log", mtime=now - 25 * 60 * 60)
    collector = _collector(supervisor_log_dir=log_dir)

    selected = collector.select_log_files()

    assert [os.path.basename(path) for path in selected] == [
        "system_interface-stderr.log",
        "terminal-stderr.log",
    ]


def test_select_log_files_keeps_every_programs_logs_both_streams(
    tmp_path: Path,
) -> None:
    """No log is filtered by owner or stream: an app's log -- user-created or
    built-in, stdout or stderr, supervisord's own included -- can carry the bug,
    so all of them ride (still day-bounded, capped, and secret-scanned)."""
    log_dir = tmp_path / "supervisor"
    now = time.time()
    _write_log(log_dir, "supervisord.log", mtime=now)
    _write_log(log_dir, "system_interface-stderr.log", mtime=now - 1)
    _write_log(log_dir, "system_interface-stdout.log", mtime=now - 2)
    _write_log(log_dir, "terminal-stdout.log", mtime=now - 3)
    _write_log(log_dir, "geopolitical-dashboard-stderr.log", mtime=now - 4)
    collector = _collector(supervisor_log_dir=log_dir)

    selected = collector.select_log_files()

    assert [os.path.basename(path) for path in selected] == [
        "supervisord.log",
        "system_interface-stderr.log",
        "system_interface-stdout.log",
        "terminal-stdout.log",
        "geopolitical-dashboard-stderr.log",
    ]


def test_every_agent_is_a_transcript_candidate(
    tmp_path: Path,
) -> None:
    """No agent is filtered out: chat, background worker, or the primary services
    agent -- any of their conversations can carry the bug. An agent with no
    transcript simply contributes no member downstream.
    """
    stub = _write_mngr_stub(
        tmp_path,
        agents=("chatty", "system-services", "worker"),
        active_by_agent={"chatty": 1767355200},
        work_dir_by_agent={"worker": tmp_path / "worktrees" / "worker"},
    )
    collector = _collector(mngr_binary=stub)

    assert collector.list_agents(5.0) == [
        (
            "chatty",
            "agent-chatty",
            "agent-chatty@stub-host-id.local",
            "",
            1,
            "RUNNING",
            1767355200.0,
            "",
        ),
        (
            "system-services",
            "agent-system-services",
            "agent-system-services@stub-host-id.local",
            "",
            1,
            "RUNNING",
            None,
            "",
        ),
        (
            "worker",
            "agent-worker",
            "agent-worker@stub-host-id.local",
            "",
            1,
            "RUNNING",
            None,
            str(tmp_path / "worktrees" / "worker"),
        ),
    ]


def test_a_transcript_is_named_for_the_harness_that_wrote_it_not_the_agent_type(
    tmp_path: Path,
) -> None:
    """An agent of type ``chat`` writes its events under ``claude/``.

    The two do not map onto each other, so the harness is read from the events'
    own source rather than derived from the type -- deriving it produced a
    source that does not exist and silently collected nothing.
    """
    stub = _write_mngr_stub(
        tmp_path,
        agents=("chatty",),
        events_by_agent={"chatty": _transcript_events("hello", source="claude")},
    )
    collector = _collector(mngr_binary=stub)

    members = collector.collect_transcript_members(5.0)

    assert [name for name, _, _ in members] == ["chats/chatty-claude.jsonl"]


def test_the_collector_reads_conversations_with_the_transcript_command(
    tmp_path: Path,
) -> None:
    """What the collector ASKS mngr for is the contract, and it is easy to get wrong.

    ``transcript`` is what preserves the records as the harness wrote them,
    speaker included; the event reader overwrites each record's ``source`` with
    the path it read the stream from. It also picks the stream itself, so the
    collector names neither the harness nor the converter's own stdout under
    ``logs/``. Asserting the arguments is what catches a wrong query: a stub that
    answered regardless of them let a deliberately broken one stay green.
    """
    chats = {"chatty": _chat_events("hello")}
    stub = _mngr_stub_for_chats(tmp_path, chats)
    collector = _collector(mngr_binary=stub)

    collector.collect_transcript_members(5.0)

    invocations = (tmp_path / "stub-argv.log").read_text(encoding="utf-8")
    transcript_calls = [
        line for line in invocations.splitlines() if line.startswith("transcript ")
    ]
    assert len(transcript_calls) == 1, invocations
    assert transcript_calls[0].endswith(" --format jsonl"), transcript_calls[0]
    assert not [line for line in invocations.splitlines() if line.startswith("event ")]


def test_a_chat_handed_to_another_harness_attaches_as_one_conversation(
    tmp_path: Path,
) -> None:
    """A chat outlives the agent running it, and the report is about the chat.

    Handing one to another harness archives the agent and starts a successor,
    so the conversation the user held in one place is spread over two agents'
    streams. Attached separately, a reader has to stitch them back together --
    and the selection below would rank the halves against each other.
    """
    stub = _write_mngr_stub(
        tmp_path,
        agents=("archived-1-Chat-1-agent-x", "Chat-1"),
        events_by_agent={
            "archived-1-Chat-1-agent-x": _chat_events(
                "first-half", age_seconds=600, source="claude"
            ),
            "Chat-1": _chat_events("second-half", age_seconds=60, source="codex"),
        },
        chat_of_agent={
            "archived-1-Chat-1-agent-x": ("agent-chat-1", 1),
            "Chat-1": ("agent-chat-1", 2),
        },
    )
    collector = _collector(mngr_binary=stub)

    members = collector.collect_transcript_members(5.0)

    # Named for the segment the chat is live on, and for the harness it is on now.
    assert [name for name, _, _ in members] == ["chats/Chat-1-codex.jsonl"]
    conversation = members[0][1]
    assert conversation.index("first-half") < conversation.index("second-half")


def test_an_unlabelled_agent_is_a_chat_of_its_own(tmp_path: Path) -> None:
    """Every agent in a workspace whose chat app predates handoffs carries no chat labels."""
    stub = _write_mngr_stub(
        tmp_path,
        agents=("chatty", "worker"),
        events_by_agent={
            "chatty": _chat_events("chatty-said"),
            "worker": _chat_events("worker-said"),
        },
    )
    collector = _collector(mngr_binary=stub)

    members = collector.collect_transcript_members(5.0)

    assert sorted(name for name, _, _ in members) == [
        "chats/chatty-claude.jsonl",
        "chats/worker-claude.jsonl",
    ]


def test_an_older_segment_rides_along_with_the_chat_it_belongs_to(
    tmp_path: Path,
) -> None:
    """The floor counts conversations, so a chat's own beginning never competes with other chats.

    Ranked as its own agent, a segment last written to before the window would
    fall below the newest MIN_TRANSCRIPT_COUNT and take the start of a live
    conversation with it.
    """
    chats = {
        f"other-{index}": _chat_events(f"other-{index}", age_seconds=60 * (index + 1))
        for index in range(5)
    }
    stub = _write_mngr_stub(
        tmp_path,
        agents=("archived-1-Chat-1-agent-x", "Chat-1", *chats),
        events_by_agent={
            "archived-1-Chat-1-agent-x": _chat_events(
                "the-beginning", age_seconds=60 * 60 * 24
            ),
            "Chat-1": _chat_events("the-end", age_seconds=30),
            **chats,
        },
        chat_of_agent={
            "archived-1-Chat-1-agent-x": ("agent-chat-1", 1),
            "Chat-1": ("agent-chat-1", 2),
        },
    )
    collector = _collector(mngr_binary=stub)

    members = collector.collect_transcript_members(5.0)

    handed_off = [
        content for name, content, _ in members if name.startswith("chats/Chat-1-")
    ]
    assert len(handed_off) == 1, [name for name, _, _ in members]
    assert "the-beginning" in handed_off[0]
    assert "the-end" in handed_off[0]


def test_an_agent_with_no_conversation_contributes_no_member(tmp_path: Path) -> None:
    stub = _write_mngr_stub(tmp_path, agents=("chatty",))
    collector = _collector(mngr_binary=stub)

    assert collector.collect_transcript_members(5.0) == []


def test_every_chat_written_to_inside_the_window_rides_along_newest_first(
    tmp_path: Path,
) -> None:
    """A bug is rarely about exactly one conversation: a busy window sends more
    than the floor, and a chat outside the window past the floor stays home."""
    # Six chats inside the two-hour window (one more than the floor) and one
    # outside it: every recent chat rides, the idle one does not.
    recent_names = [f"busy-{index}" for index in range(6)]
    events_by_agent = {
        name: _transcript_events(name, timestamp=_stamp_seconds_ago(60 * (index + 1)))
        for index, name in enumerate(recent_names)
    }
    events_by_agent["idle"] = _transcript_events(
        "idle", timestamp=_stamp_seconds_ago(10_000)
    )
    stub = _write_mngr_stub(
        tmp_path,
        agents=tuple([*recent_names, "idle"]),
        events_by_agent=events_by_agent,
    )
    collector = _collector(mngr_binary=stub)

    members = collector.collect_transcript_members(5.0)

    assert [name for name, _, _ in members] == [
        f"chats/busy-{index}-claude.jsonl" for index in range(6)
    ]


def test_a_quiet_window_still_sends_the_five_newest_chats(
    tmp_path: Path,
) -> None:
    """The floor: at least MIN_TRANSCRIPT_COUNT chats ride when the workspace has
    them, however quiet the window -- a bug filed from a quiet workspace still
    needs its recent history."""
    # One chat inside the window, six outside it: the window's one plus the
    # next-newest four make the floor of five; the two oldest stay home.
    events_by_agent = {
        "fresh": _transcript_events("fresh", timestamp=_stamp_seconds_ago(60)),
        **{
            f"stale-{index}": _transcript_events(
                f"stale-{index}", timestamp=_stamp_seconds_ago(10_000 + 100 * index)
            )
            for index in range(6)
        },
    }
    stub = _write_mngr_stub(
        tmp_path,
        agents=tuple(events_by_agent),
        events_by_agent=events_by_agent,
    )
    collector = _collector(mngr_binary=stub)

    members = collector.collect_transcript_members(5.0)

    assert [name for name, _, _ in members] == [
        "chats/fresh-claude.jsonl",
        "chats/stale-0-claude.jsonl",
        "chats/stale-1-claude.jsonl",
        "chats/stale-2-claude.jsonl",
        "chats/stale-3-claude.jsonl",
    ]


def test_an_idle_workspace_still_carries_its_most_recent_chats(
    tmp_path: Path,
) -> None:
    """Nothing was touched in the window, and a stale workspace is exactly where
    the conversation is hardest to reconstruct from anything else. Fewer chats
    than the floor means all of them ride."""
    stub = _write_mngr_stub(
        tmp_path,
        agents=("stale", "staler"),
        events_by_agent={
            "stale": _transcript_events("recent-ish", timestamp="2026-08-01T12:00:00Z"),
            "staler": _transcript_events("ancient", timestamp="2025-01-01T12:00:00Z"),
        },
    )
    collector = _collector(mngr_binary=stub)

    members = collector.collect_transcript_members(5.0)

    assert [name for name, _, _ in members] == [
        "chats/stale-claude.jsonl",
        "chats/staler-claude.jsonl",
    ]


def _fetched_transcripts(tmp_path: Path) -> set[str]:
    """The agent names the stub was asked for a transcript of."""
    invocations = (tmp_path / "stub-argv.log").read_text(encoding="utf-8")
    return {
        target.split("@", 1)[0].removeprefix("agent-")
        for line in invocations.splitlines()
        if line.startswith("transcript ")
        for target in line.split()[1:]
        if not target.startswith("--") and target != "jsonl"
    }


def test_only_the_chats_a_report_can_keep_are_fetched(tmp_path: Path) -> None:
    """Every chat fetched costs mngr a transcript read, so a busy workspace's chats
    past the window and the floor are never asked for."""
    now = time.time()
    events_by_agent = {
        "fresh": _transcript_events("fresh", timestamp=_stamp_seconds_ago(60))
    }
    active_by_agent = {"fresh": now - 60}
    for index in range(6):
        name = f"stale-{index}"
        age = 10_000 + 100 * index
        events_by_agent[name] = _transcript_events(
            name, timestamp=_stamp_seconds_ago(age)
        )
        active_by_agent[name] = now - age
    stub = _write_mngr_stub(
        tmp_path,
        agents=tuple(events_by_agent),
        events_by_agent=events_by_agent,
        active_by_agent=active_by_agent,
    )
    collector = _collector(mngr_binary=stub)

    members = collector.collect_transcript_members(5.0)

    assert [name for name, _, _ in members] == [
        "chats/fresh-claude.jsonl",
        *(f"chats/stale-{index}-claude.jsonl" for index in range(4)),
    ]
    assert _fetched_transcripts(tmp_path) == {
        "fresh",
        "stale-0",
        "stale-1",
        "stale-2",
        "stale-3",
    }


def test_a_chat_with_a_segment_mngr_reports_no_activity_time_for_is_still_fetched(
    tmp_path: Path,
) -> None:
    """The listed activity time is only a shortcut: a segment mngr gives none for
    (a harness that does not keep that clock) leaves its
    chat's recency unknown, and an unknown chat is asked for rather than lost.
    Here the chat's archived segment is the oldest stream in the workspace, so
    ranking the chat by the segments that had a time would drop the conversation
    the user is holding right now."""
    now = time.time()
    events_by_agent = {}
    active_by_agent = {}
    for index in range(5):
        name = f"stale-{index}"
        age = 10_000 + 100 * index
        events_by_agent[name] = _transcript_events(
            name, timestamp=_stamp_seconds_ago(age)
        )
        active_by_agent[name] = now - age
    events_by_agent["handed-off-archived"] = _transcript_events(
        "before the handoff", timestamp=_stamp_seconds_ago(90_000)
    )
    active_by_agent["handed-off-archived"] = now - 90_000
    events_by_agent["handed-off-live"] = _transcript_events(
        "after the handoff", timestamp=_stamp_seconds_ago(30), source="codex"
    )
    stub = _write_mngr_stub(
        tmp_path,
        agents=tuple(events_by_agent),
        events_by_agent=events_by_agent,
        chat_of_agent={
            "handed-off-archived": ("chat-h", 1),
            "handed-off-live": ("chat-h", 2),
        },
        active_by_agent=active_by_agent,
    )
    collector = _collector(mngr_binary=stub)

    members = collector.collect_transcript_members(5.0)

    assert [name for name, _, _ in members][0] == "chats/handed-off-live-codex.jsonl"
    assert "before the handoff" in members[0][1]
    assert {"handed-off-archived", "handed-off-live"} <= _fetched_transcripts(tmp_path)


def _png_data_url(payload_bytes: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(payload_bytes).decode("ascii")


def test_an_image_inlined_into_a_chat_rides_as_a_stub_and_cannot_cost_the_chat(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A codex chat carries the images its tools returned as data URLs: most of its
    bytes, and long random runs the scanners' short random-token rules match by
    chance, withholding the whole chat. Stubbed before
    staging, a match inside an image can no longer cost the chat, and the reader
    still sees that an image was there, its type and its size."""
    image = os.urandom(1000)
    data_url = _png_data_url(image)
    # The run the stub gate flags sits inside the image, where the scanners'
    # random-token rules match by chance.
    flagged_run = data_url[200:240]
    events = (
        json.dumps(
            {
                "timestamp": _stamp_seconds_ago(60),
                "type": "observation",
                "emitter": "codex/common_transcript",
                "results": [{"content": data_url}],
            }
        )
        + "\n"
        + _transcript_events("look at this screenshot", source="codex")
    )
    gate = tmp_path / "gate"
    _write_content_matching_stub_scan_gate(gate, secret=flagged_run)
    collector = _collector(
        mngr_binary=_mngr_stub_for_chats(tmp_path, {"viewer": events}),
        scan_gate_dir=gate,
        workspace_dir=tmp_path / "workspace",
    )

    collector.run(["--transcript"])

    with _zip_from_stdout(capsys.readouterr().out) as archive:
        assert _notes_lines(archive) == []
        shipped = archive.read("chats/viewer-codex.jsonl").decode("utf-8")
    records = [json.loads(line) for line in shipped.splitlines()]
    assert records[0]["results"][0]["content"] == (
        "[image/png image, 1000 bytes, left out of the bug report]"
    )
    assert records[1]["message"] == "look at this screenshot"
    assert base64.b64encode(image).decode("ascii")[:40] not in shipped


def test_a_chat_ships_without_the_records_the_scan_flagged(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A chat is one record per line, so a finding costs the record it is in rather
    than the whole conversation. Nothing flagged ships either way -- the record is
    gone and the rest is scanned again."""
    secret = "flagged-value-" + "q" * 24
    gate = tmp_path / "gate"
    _write_line_reporting_stub_scan_gate(gate, secret=secret)
    chats = {
        "leaky": _transcript_events("before", f"the key is {secret}", "after"),
        "clean": _chat_events("clean"),
    }
    collector = _collector(
        mngr_binary=_mngr_stub_for_chats(tmp_path, chats), scan_gate_dir=gate
    )

    collector.run(["--transcript"])

    with _zip_from_stdout(capsys.readouterr().out) as archive:
        shipped = archive.read("chats/leaky-claude.jsonl").decode("utf-8")
        assert _notes_lines(archive) == [
            "recent chats: chats/leaky-claude.jsonl: 1 record(s) left out: the secret scan reported findings in them"
        ]
    records = [json.loads(line) for line in shipped.splitlines()]
    assert [record.get("message") for record in records] == ["before", None, "after"]
    assert records[1] == json.loads(diagnostics.WITHHELD_RECORD)
    assert secret not in shipped


def test_a_chat_still_carrying_the_value_after_its_flagged_record_is_cut_stays_home(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Cutting the records the findings name is only safe because what is left is
    scanned again: a finding names where a match was, not every place the value is.
    Here the gate names only the first of two records carrying it, and the rescan
    of the stripped chat finds the second."""
    secret = "flagged-value-" + "q" * 24
    gate = tmp_path / "gate"
    _write_line_reporting_stub_scan_gate(gate, secret=secret, is_first_line_only=True)
    chats = {
        "leaky": _transcript_events(
            f"the key is {secret}", "between", f"again: {secret}"
        )
    }
    collector = _collector(
        mngr_binary=_mngr_stub_for_chats(tmp_path, chats), scan_gate_dir=gate
    )

    collector.run(["--transcript"])

    with _zip_from_stdout(capsys.readouterr().out) as archive:
        assert archive.namelist() == ["collection-notes.txt"]
        assert _notes_lines(archive) == [
            "recent chats: withheld: the secret scan reported findings"
        ]


def test_a_finding_that_names_no_line_still_withholds_the_whole_chat(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A rule that matches a file rather than a line gives nothing to cut out, so
    the chat it names stays home whole."""
    secret = "flagged-value-" + "q" * 24
    gate = tmp_path / "gate"
    _write_content_matching_stub_scan_gate(gate, secret=secret)
    chats = {"leaky": _transcript_events("before", f"the key is {secret}", "after")}
    collector = _collector(
        mngr_binary=_mngr_stub_for_chats(tmp_path, chats), scan_gate_dir=gate
    )

    collector.run(["--transcript"])

    with _zip_from_stdout(capsys.readouterr().out) as archive:
        assert archive.namelist() == ["collection-notes.txt"]
        assert _notes_lines(archive) == [
            "recent chats: withheld: the secret scan reported findings"
        ]


@pytest.mark.timeout(30)
def test_the_rescan_of_a_flagged_chat_shares_the_scan_timeout(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """--scan-timeout is the scan's whole share of the host's exec budget, so the
    rescan of a chat stripped of its flagged records gets only what the first scan
    left of it. A second full share could outlast the exec, which then ships
    nothing; a rescan that runs out of time keeps the chat home whole instead."""
    secret = "flagged-value-" + "q" * 24
    gate = tmp_path / "gate"
    _write_line_reporting_stub_scan_gate(gate, secret=secret, sleep_seconds=2)
    chats = {"leaky": _transcript_events("before", f"the key is {secret}", "after")}
    collector = _collector(
        mngr_binary=_mngr_stub_for_chats(tmp_path, chats), scan_gate_dir=gate
    )

    collector.run(["--transcript", "--scan-timeout=3"])

    with _zip_from_stdout(capsys.readouterr().out) as archive:
        assert archive.namelist() == ["collection-notes.txt"]
        assert _notes_lines(archive) == [
            "recent chats: withheld: the secret scan reported findings"
        ]


@pytest.mark.timeout(30)
def test_a_collection_that_runs_out_of_its_budget_still_ships_what_it_gathered(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The host's exec is all-or-nothing: a collector still working when it times
    out sends nothing. Under --budget-seconds the collector stops gathering in
    time to scan and ship what it has, and says what it could not get to, instead
    of letting one wedged mngr call cost the report every log it had already read."""
    gate = tmp_path / "gate"
    _write_stub_scan_gate(gate, exit_code=0)
    log_dir = tmp_path / "supervisor"
    _write_log(
        log_dir, "system_interface-stdout.log", mtime=time.time(), content="up\n"
    )
    names = ("first", "second")
    stub = _write_mngr_stub(
        tmp_path,
        agents=names,
        events_by_agent={name: _chat_events(name) for name in names},
        panes_by_agent={name: "on screen\n" for name in names},
        hanging_subcommands=("transcript", "capture"),
    )
    collector = _collector(
        supervisor_log_dir=log_dir,
        mngr_binary=stub,
        workspace_dir=tmp_path / "workspace",
        scan_gate_dir=gate,
    )

    started = time.monotonic()
    collector.run(
        ["--logs", "--transcript", "--scan-timeout=300", "--budget-seconds=8"]
    )
    elapsed = time.monotonic() - started

    with _zip_from_stdout(capsys.readouterr().out) as archive:
        assert "metadata.json" in archive.namelist()
        assert "logs/system_interface.log" in archive.namelist()
        notes = _notes_lines(archive)
    assert (
        "recent chats: 2 chat(s) could not be read in full before the collection's time ran out"
        in notes
    )
    assert (
        "agent logs: 2 agent pane(s) could not be captured before the collection's time ran out"
        in notes
    )
    assert not any(diagnostics.NOTE_NO_CHAT_TRANSCRIPT in note for note in notes)
    assert elapsed < 8


def test_panes_cut_short_by_the_budget_do_not_hide_that_there_were_no_chats(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each absence note answers for its own part of the collection: a workspace
    whose chats were all read and held nothing still says so when the deadline
    only cut its panes short."""
    gate = tmp_path / "gate"
    _write_stub_scan_gate(gate, exit_code=0)
    stub = _write_mngr_stub(
        tmp_path,
        agents=("quiet",),
        panes_by_agent={"quiet": "on screen\n"},
        hanging_subcommands=("capture",),
    )
    collector = _collector(
        mngr_binary=stub,
        workspace_dir=tmp_path / "workspace",
        scan_gate_dir=gate,
    )

    collector.run(["--logs", "--transcript", "--budget-seconds=8"])

    with _zip_from_stdout(capsys.readouterr().out) as archive:
        notes = _notes_lines(archive)
    assert (
        "agent logs: 1 agent pane(s) could not be captured before the collection's time ran out"
        in notes
    )
    assert "recent chats: " + diagnostics.NOTE_NO_CHAT_TRANSCRIPT in notes


@pytest.mark.parametrize(
    ("flags", "unlisted"),
    [
        (
            ["--logs", "--transcript"],
            "agent logs, task logs from agents' own worktrees or chats",
        ),
        (["--logs"], "agent logs or task logs from agents' own worktrees"),
    ],
)
def test_an_agent_listing_cut_short_by_the_budget_is_not_reported_as_no_agents(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    flags: list[str],
    unlisted: str,
) -> None:
    """When the deadline stops the agent listing itself, nothing is known about
    agent logs or chats, so the archive says the listing ran out of time rather
    than that no agent wrote a log and no chat exists -- naming only what was
    asked for."""
    gate = tmp_path / "gate"
    _write_stub_scan_gate(gate, exit_code=0)
    stub = _write_mngr_stub(tmp_path, agents=("quiet",), hanging_subcommands=("list",))
    collector = _collector(
        mngr_binary=stub,
        workspace_dir=tmp_path / "workspace",
        scan_gate_dir=gate,
    )

    collector.run([*flags, "--budget-seconds=4"])

    with _zip_from_stdout(capsys.readouterr().out) as archive:
        notes = _notes_lines(archive)
    assert (
        "agents: the agent list could not be read before the collection's time"
        f" ran out, so no {unlisted} were collected"
    ) in notes
    assert not any(diagnostics.NOTE_NO_AGENT_LOGS in note for note in notes)
    assert not any(diagnostics.NOTE_NO_CHAT_TRANSCRIPT in note for note in notes)


def test_a_collection_asked_for_nothing_asks_mngr_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """With neither consent given there is nothing to collect, so not even the
    agent listing is worth a CLI start, and nothing is printed."""
    stub = _write_mngr_stub(tmp_path, agents=("quiet",))
    collector = _collector(mngr_binary=stub)

    collector.run(["--budget-seconds=4"])

    assert capsys.readouterr().out == ""
    assert not (tmp_path / "stub-argv.log").exists()


def test_an_image_in_a_harness_log_is_stubbed_and_cannot_cost_the_log(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Harness logs can carry the same data URLs a codex chat does, and logs are
    withheld whole, so a chance match inside an image would cost the whole log."""
    image = os.urandom(1000)
    data_url = _png_data_url(image)
    gate = tmp_path / "gate"
    _write_content_matching_stub_scan_gate(gate, secret=data_url[200:240])
    agents_dir = tmp_path / "agents"
    _write_agent_log(
        agents_dir,
        "viewer",
        "app_server.log",
        mtime=time.time(),
        content=f"tool result {data_url}\nturn done\n",
    )
    collector = _collector(
        supervisor_log_dir=tmp_path / "supervisor",
        mngr_binary=_write_mngr_stub(tmp_path, agents=("viewer",)),
        workspace_dir=tmp_path / "workspace",
        scan_gate_dir=gate,
        agents_dir=agents_dir,
    )

    collector.run(["--logs"])

    with _zip_from_stdout(capsys.readouterr().out) as archive:
        shipped = archive.read("agent-logs/viewer/app_server.log").decode("utf-8")
    assert shipped == (
        "tool result [image/png image, 1000 bytes, left out of the bug report]\nturn done"
    )


def test_a_harness_log_carrying_an_image_is_budgeted_at_the_size_of_its_stub(
    tmp_path: Path,
) -> None:
    """The image ships as a few dozen bytes, so costing the log at its raw size
    would spend the class's byte budget on bytes that never ship and push the
    older logs out of the report."""
    agents_dir = tmp_path / "agents"
    now = time.time()
    _write_agent_log(
        agents_dir,
        "viewer",
        "app_server.log",
        mtime=now,
        content="tool result {}\n".format(_png_data_url(os.urandom(50_000))),
    )
    _write_agent_log(
        agents_dir, "viewer", "stderr.log", mtime=now - 60, content="turn failed\n"
    )
    collector = _collector(
        mngr_binary=_write_mngr_stub(tmp_path, agents=("viewer",)),
        agents_dir=agents_dir,
        max_log_class_bytes=10_000,
    )

    members, dropped = collector.collect_agent_log_members(5.0, is_pane_included=False)

    assert dropped == 0
    assert [(name, content) for name, content, _ in members] == [
        (
            "agent-logs/viewer/app_server.log",
            "tool result [image/png image, 50000 bytes, left out of the bug report]",
        ),
        ("agent-logs/viewer/stderr.log", "turn failed"),
    ]


def test_a_log_tail_that_begins_inside_an_image_cannot_cost_the_log(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A log's tail is read from a byte offset, which in an image-heavy log lands
    inside an image: the part kept has lost the ``data:`` prefix a stub is
    recognized by, so it would reach the scan as a bare random run."""
    data_url = _png_data_url(os.urandom(diagnostics.MAX_READ_BYTES))
    gate = tmp_path / "gate"
    _write_content_matching_stub_scan_gate(gate, secret=data_url[-100:-60])
    agents_dir = tmp_path / "agents"
    _write_agent_log(
        agents_dir,
        "viewer",
        "app_server.log",
        mtime=time.time(),
        content=f"turn started\ntool result {data_url}\nturn done\n",
    )
    collector = _collector(
        supervisor_log_dir=tmp_path / "supervisor",
        mngr_binary=_write_mngr_stub(tmp_path, agents=("viewer",)),
        workspace_dir=tmp_path / "workspace",
        scan_gate_dir=gate,
        agents_dir=agents_dir,
    )

    collector.run(["--logs"])

    with _zip_from_stdout(capsys.readouterr().out) as archive:
        assert archive.read("agent-logs/viewer/app_server.log").decode() == "turn done"


def test_a_log_tail_that_begins_on_a_line_boundary_keeps_its_first_line(
    tmp_path: Path,
) -> None:
    """Only a fragment is dropped from the start of a tail: a read window that
    begins exactly where a line does holds that line whole."""
    first = "kept line\n"
    filler = "x" * (diagnostics.MAX_READ_BYTES - len(first) - 1) + "\n"
    log = tmp_path / "service.log"
    log.write_text("older line\n" + first + filler, encoding="utf-8")

    assert diagnostics.read_tail(str(log), 10).splitlines()[0] == "kept line"


def test_a_workspace_whose_mngr_cannot_be_asked_reports_no_chats(
    tmp_path: Path,
) -> None:
    """A failing mngr must read as no transcript, never as a crash: the collector
    asks mngr precisely so it does not re-derive this from the files itself."""
    stub = _write_mngr_stub(tmp_path, agents=("chatty",), exit_code=3)
    collector = _collector(mngr_binary=stub)

    assert collector.list_agents(5.0) == []
    assert collector.collect_transcript_members(5.0) == []


def test_transcript_member_names_live_under_chats_and_cannot_escape_an_extraction_directory() -> (
    None
):
    """Member names are built from names mngr reports, so they are sanitized
    before they can reach a reader's filesystem on extraction."""

    name = diagnostics.transcript_member_name("../../../etc/passwd", "claude", set())

    assert name.startswith("chats/"), name
    remainder = name[len("chats/") :]
    assert "/" not in remainder, name
    assert ".." not in remainder, name
    assert not remainder.startswith("."), name


def test_transcript_member_names_stay_unique_within_one_archive() -> None:
    """Two chats that resolve to the same agent and harness must not collide: a
    zip member silently overwriting another would drop a whole conversation."""
    used: set[str] = set()

    first = diagnostics.transcript_member_name("agent-a", "claude", used)
    second = diagnostics.transcript_member_name("agent-a", "claude", used)

    assert first == "chats/agent-a-claude.jsonl"
    assert second != first
    assert second.endswith(".jsonl")


def test_zip_records_an_epoch_fallback_mtime_at_the_formats_floor() -> None:
    """A transcript whose mtime falls back to the 1970 epoch is clamped to the
    earliest instant a zip can record, rather than failing the whole archive --
    zip rejects any timestamp before 1980."""

    archive_bytes = diagnostics.build_zip(
        [("chats/agent-a-claude.jsonl", '{"seq": 1}\n', 0.0)]
    )

    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
        assert (
            archive.read("chats/agent-a-claude.jsonl").decode("utf-8") == '{"seq": 1}\n'
        )
        assert archive.infolist()[0].date_time[0] == 1980


def test_zip_records_a_far_future_chat_at_the_formats_ceiling() -> None:
    """A zip date packs the year into 7 bits from 1980, so 2108 does not fit.

    An unclamped far-future mtime raises mid-archive, after the scan cleared
    everything, which would cost the report every attachment. Clock skew and a
    restored or touched file both reach this.
    """
    far_future = time.mktime((2110, 5, 1, 12, 0, 0, 0, 0, -1))

    archive_bytes = diagnostics.build_zip(
        [("chats/agent-a-claude.jsonl", '{"seq": 1}\n', far_future)]
    )

    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
        # The last instant the format holds, read back a second early because a
        # DOS time records seconds in two-second steps.
        assert archive.infolist()[0].date_time == (2107, 12, 31, 23, 59, 58)


def test_scan_targets_releases_every_file_on_a_clean_scan(tmp_path: Path) -> None:
    gate = tmp_path / "gate"
    _write_stub_scan_gate(gate, exit_code=0)
    collector = _collector(scan_gate_dir=gate)

    verdicts = collector.scan_targets(
        ["/tmp/logs.txt", "/tmp/transcript.txt"], 10
    ).verdicts

    assert verdicts == {"/tmp/logs.txt": None, "/tmp/transcript.txt": None}


def test_scan_targets_drops_only_the_file_a_finding_names(tmp_path: Path) -> None:
    gate = tmp_path / "gate"
    _write_stub_scan_gate(
        gate,
        exit_code=1,
        stderr="scan_secrets.sh: SECRET SCAN FINDING [betterleaks] aws-key: /tmp/transcript.txt:4 (value redacted)",
    )
    collector = _collector(scan_gate_dir=gate)

    verdicts = collector.scan_targets(
        ["/tmp/logs.txt", "/tmp/transcript.txt"], 10
    ).verdicts

    assert verdicts == {
        "/tmp/logs.txt": None,
        "/tmp/transcript.txt": diagnostics.NOTE_SECRETS_FOUND,
    }


@pytest.mark.parametrize(
    "marker",
    [
        "scan_secrets.sh: TARGET MISSING: /tmp/logs.txt does not exist (refusing to scan-as-clean)",
        "scan_secrets.sh: SCANNER MISSING: 'kingfisher' is not installed. Refusing to scan without it.",
        "scan_secrets.sh: CONFIG MISSING: betterleaks config not found at /tmp/betterleaks.toml",
        "scan_secrets.sh: SCANNER ERROR: betterleaks exited 2 (not a clean/findings exit); failing the scan",
    ],
)
def test_scan_targets_disqualifies_every_file_when_a_scanner_did_not_complete(
    tmp_path: Path, marker: str
) -> None:
    """A file only one of the two mandatory scanners looked at has not been scanned.

    The malfunction markers can arrive alongside a genuine finding for some other
    file, so they are decided before any finding line is read.
    """
    gate = tmp_path / "gate"
    _write_stub_scan_gate(
        gate,
        exit_code=1,
        stderr=marker
        + "\nscan_secrets.sh: SECRET SCAN FINDING [kingfisher] aws-key: /tmp/transcript.txt:4 (value redacted)",
    )
    collector = _collector(scan_gate_dir=gate)

    verdicts = collector.scan_targets(
        ["/tmp/logs.txt", "/tmp/transcript.txt"], 10
    ).verdicts

    assert verdicts == {
        "/tmp/logs.txt": diagnostics.NOTE_SCANNER_UNAVAILABLE,
        "/tmp/transcript.txt": diagnostics.NOTE_SCANNER_UNAVAILABLE,
    }


def test_scan_targets_drops_every_file_when_a_report_could_not_be_parsed(
    tmp_path: Path,
) -> None:
    gate = tmp_path / "gate"
    _write_stub_scan_gate(
        gate,
        exit_code=1,
        stderr="scan_secrets.sh: SECRET SCAN FAILED (kingfisher found leaks but its report could not be parsed)",
    )
    collector = _collector(scan_gate_dir=gate)

    verdicts = collector.scan_targets(
        ["/tmp/logs.txt", "/tmp/transcript.txt"], 10
    ).verdicts

    assert verdicts == {
        "/tmp/logs.txt": diagnostics.NOTE_SECRETS_FOUND,
        "/tmp/transcript.txt": diagnostics.NOTE_SECRETS_FOUND,
    }


def test_scan_targets_drops_every_file_when_a_finding_names_none_of_them(
    tmp_path: Path,
) -> None:
    gate = tmp_path / "gate"
    _write_stub_scan_gate(
        gate,
        exit_code=1,
        stderr="scan_secrets.sh: SECRET SCAN FINDING [betterleaks] aws-key: /tmp/elsewhere.txt:9 (value redacted)",
    )
    collector = _collector(scan_gate_dir=gate)

    verdicts = collector.scan_targets(
        ["/tmp/logs.txt", "/tmp/transcript.txt"], 10
    ).verdicts

    assert verdicts == {
        "/tmp/logs.txt": diagnostics.NOTE_SECRETS_FOUND,
        "/tmp/transcript.txt": diagnostics.NOTE_SECRETS_FOUND,
    }


def test_scan_targets_drops_every_file_when_a_failed_scan_said_nothing(
    tmp_path: Path,
) -> None:
    gate = tmp_path / "gate"
    _write_stub_scan_gate(gate, exit_code=1)
    collector = _collector(scan_gate_dir=gate)

    verdicts = collector.scan_targets(["/tmp/logs.txt"], 10).verdicts

    assert verdicts == {"/tmp/logs.txt": diagnostics.NOTE_SCANNER_UNAVAILABLE}


def test_scan_targets_fails_closed_when_the_scan_gate_is_absent(tmp_path: Path) -> None:
    """A workspace missing the template's gate must never release anything."""
    collector = _collector(scan_gate_dir=tmp_path / "no-such-gate")

    verdicts = collector.scan_targets(["/tmp/logs.txt"], 10).verdicts

    assert verdicts == {"/tmp/logs.txt": diagnostics.NOTE_SCANNER_UNAVAILABLE}


def test_scan_targets_fails_closed_when_the_scan_times_out(tmp_path: Path) -> None:
    gate = tmp_path / "gate"
    _write_sleeping_stub_scan_gate(gate, sleep_seconds=5)
    collector = _collector(scan_gate_dir=gate)

    verdicts = collector.scan_targets(
        ["/tmp/logs.txt", "/tmp/transcript.txt"], 0.5
    ).verdicts

    assert verdicts == {
        "/tmp/logs.txt": diagnostics.NOTE_SCANNER_UNAVAILABLE,
        "/tmp/transcript.txt": diagnostics.NOTE_SCANNER_UNAVAILABLE,
    }


def test_main_prints_only_the_base64_zip_line_with_all_content_on_a_clean_scan(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The clean path: exactly one line of base64, decoding to one zip with the
    service logs, each agent's harness logs and captured pane, and each recent
    chat as its own member, newest chat first, and no notes member -- nothing
    was withheld, so there is nothing to say."""
    gate = tmp_path / "gate"
    _write_stub_scan_gate(gate, exit_code=0)
    log_dir = tmp_path / "supervisor"
    _write_log(
        log_dir,
        "system_interface-stderr.log",
        mtime=time.time(),
        content="interface started\n",
    )
    now = time.time()
    chats = {
        "agent-older": _chat_events("agent-older", age_seconds=600, source="claude"),
        "agent-newer": _chat_events("agent-newer", age_seconds=60, source="codex"),
    }
    # The codex-shaped agent writes a daemon log; the claude-shaped one writes
    # nothing and is only readable through its pane, which is the split B1 and
    # B2 exist to cover.
    agents_dir = tmp_path / "agents"
    _write_agent_log(
        agents_dir,
        "agent-newer",
        "app_server.log",
        mtime=now,
        content="op.dispatch.shutdown\n",
    )
    mngr_stub = _write_mngr_stub(
        tmp_path,
        agents=tuple(chats),
        events_by_agent=chats,
        panes_by_agent={"agent-older": "claude crashed here\n"},
    )
    collector = _collector(
        supervisor_log_dir=log_dir,
        mngr_binary=mngr_stub,
        workspace_dir=tmp_path / "workspace",
        scan_gate_dir=gate,
        agents_dir=agents_dir,
    )

    collector.run(["--logs", "--transcript"])

    with _zip_from_stdout(capsys.readouterr().out) as archive:
        assert archive.testzip() is None
        assert archive.namelist() == [
            "metadata.json",
            "logs/system_interface.log",
            "agent-logs/agent-newer/app_server.log",
            "agent-logs/agent-older/pane.txt",
            "chats/agent-newer-codex.jsonl",
            "chats/agent-older-claude.jsonl",
        ]
        # The service log is its own member; the structured context is json.
        assert "interface started" in archive.read("logs/system_interface.log").decode(
            "utf-8"
        )
        assert "op.dispatch.shutdown" in archive.read(
            "agent-logs/agent-newer/app_server.log"
        ).decode("utf-8")
        assert "claude crashed here" in archive.read(
            "agent-logs/agent-older/pane.txt"
        ).decode("utf-8")
        metadata = json.loads(archive.read("metadata.json").decode("utf-8"))
        assert set(metadata) == {"workspace", "host_health", "services"}
        assert [
            json.loads(line)["seq"]
            for line in archive.read("chats/agent-newer-codex.jsonl").splitlines()
        ] == ["agent-newer"]
        assert [
            json.loads(line)["seq"]
            for line in archive.read("chats/agent-older-claude.jsonl").splitlines()
        ] == ["agent-older"]
        # Each chat's own last-modified time rides on its member.
        modified_year_by_name = {
            info.filename: info.date_time[0] for info in archive.infolist()
        }
        assert (
            modified_year_by_name["chats/agent-newer-codex.jsonl"]
            == time.gmtime(now).tm_year
        )


def test_main_reports_no_chat_transcript_when_the_agent_tree_is_empty(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    collector = _collector(mngr_binary=_mngr_stub_for_chats(tmp_path, {}))

    collector.run(["--transcript"])

    with _zip_from_stdout(capsys.readouterr().out) as archive:
        assert archive.namelist() == ["collection-notes.txt"]
        assert _notes_lines(archive) == [
            "recent chats: no chat transcripts exist in this workspace"
        ]


def test_main_omits_an_unrequested_content_type_from_both_members_and_notes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """--logs alone must not mention the transcript anywhere, even in a workspace
    that has chats -- an unrequested type appears in neither the members nor the
    notes. The agent logs ride this flag rather than --transcript, so they are
    here: they are diagnostics about the harness, not the conversation."""
    gate = tmp_path / "gate"
    _write_stub_scan_gate(gate, exit_code=0)
    log_dir = tmp_path / "supervisor"
    _write_log(
        log_dir,
        "system_interface-stderr.log",
        mtime=time.time(),
        content="interface started\n",
    )
    chats = {"agent-a": _chat_events("chatty")}
    agents_dir = tmp_path / "agents"
    _write_agent_log(
        agents_dir,
        "agent-a",
        "app_server.log",
        mtime=time.time(),
        content="daemon up\n",
    )
    collector = _collector(
        supervisor_log_dir=log_dir,
        mngr_binary=_write_mngr_stub(
            tmp_path,
            agents=tuple(chats),
            events_by_agent=chats,
            panes_by_agent={"agent-a": "the whole conversation\n"},
        ),
        workspace_dir=tmp_path / "workspace",
        scan_gate_dir=gate,
        agents_dir=agents_dir,
    )

    collector.run(["--logs"])

    with _zip_from_stdout(capsys.readouterr().out) as archive:
        # Logs only: metadata, the service logs and the agent's own -- no chats,
        # and no notes. The pane is absent too: it holds the rendered
        # conversation, so declining chats declines it.
        assert archive.namelist() == [
            "metadata.json",
            "logs/system_interface.log",
            "agent-logs/agent-a/app_server.log",
        ]


def test_main_withholds_only_the_chat_that_carries_a_secret_and_names_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """One chat's finding costs that chat alone, and the notes name it.

    The name is what keeps the chats that did arrive from reading as the whole
    set: without it, a dropped conversation would look like one that never
    happened.
    """
    secret = "AKIAIOSFODNN7EXAMPLE"
    gate = tmp_path / "gate"
    _write_content_matching_stub_scan_gate(gate, secret=secret)
    chats = {
        "agent-clean": _chat_events("agent-clean"),
        "agent-leaky": _chat_events("agent-leaky") + f'{{"note": "{secret}"}}\n',
    }
    collector = _collector(
        mngr_binary=_mngr_stub_for_chats(tmp_path, chats), scan_gate_dir=gate
    )

    collector.run(["--transcript"])

    with _zip_from_stdout(capsys.readouterr().out) as archive:
        assert archive.namelist() == [
            "chats/agent-clean-claude.jsonl",
            "collection-notes.txt",
        ]
        assert _notes_lines(archive) == [
            "recent chats: chats/agent-leaky-claude.jsonl: withheld: the secret scan reported findings"
        ]


def test_main_scans_the_member_name_a_chat_will_be_archived_under(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The member name goes into the zip's directory in plaintext, so it is
    scanned too. Names are built from agent directory names inside the
    workspace, and the sanitizer that shapes them keeps every character a
    credential is written with. Here the conversation itself is clean and only
    the directory name is not.
    """
    secret = "AKIAIOSFODNN7EXAMPLE"
    gate = tmp_path / "gate"
    _write_content_matching_stub_scan_gate(gate, secret=secret)
    chats = {f"agent-{secret}": _chat_events("clean")}
    collector = _collector(
        mngr_binary=_mngr_stub_for_chats(tmp_path, chats), scan_gate_dir=gate
    )

    collector.run(["--transcript"])

    with _zip_from_stdout(capsys.readouterr().out) as archive:
        assert archive.namelist() == ["collection-notes.txt"]
        assert _notes_lines(archive) == [
            "recent chats: withheld: the secret scan reported findings"
        ]


def test_a_withheld_member_whose_name_the_scan_flagged_is_not_named_in_the_notes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The notes ride the archive unscanned, so a name that is itself a finding
    stays out of them; the member is counted without it."""
    secret = "AKIAIOSFODNN7EXAMPLE"
    gate = tmp_path / "gate"
    _write_content_matching_stub_scan_gate(gate, secret=secret)
    chats = {
        "agent-clean": _chat_events("agent-clean"),
        f"agent-{secret}": _chat_events("clean"),
    }
    collector = _collector(
        mngr_binary=_mngr_stub_for_chats(tmp_path, chats), scan_gate_dir=gate
    )

    collector.run(["--transcript"])

    with _zip_from_stdout(capsys.readouterr().out) as archive:
        assert archive.namelist() == [
            "chats/agent-clean-claude.jsonl",
            "collection-notes.txt",
        ]
        assert _notes_lines(archive) == [
            "recent chats: an item whose name the scan flagged: withheld: the secret scan reported findings"
        ]


def test_a_credential_in_a_url_query_string_is_blanked_and_its_chat_still_ships(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A sign-in link pasted into a chat would otherwise cost the report that
    chat. The gate flags the token's own bytes, so the chat shipping is
    evidence the scanner was handed the blanked text, and the archive carries
    that same text."""
    secret = "eyJhbGciOiJIUzI1NiJ9.c2lnbmVkLWluLXRva2Vu.QXk3c2VjcmV0"
    gate = tmp_path / "gate"
    _write_content_matching_stub_scan_gate(gate, secret=secret)
    link = f"https://news.example.com/p/article?token={secret}&utm_source=email"
    chats = {"agent-reader": _chat_events("reader") + json.dumps({"note": link}) + "\n"}
    collector = _collector(
        mngr_binary=_mngr_stub_for_chats(tmp_path, chats), scan_gate_dir=gate
    )

    collector.run(["--transcript"])

    with _zip_from_stdout(capsys.readouterr().out) as archive:
        assert archive.namelist() == ["chats/agent-reader-claude.jsonl"]
        chat = archive.read("chats/agent-reader-claude.jsonl").decode("utf-8")
        assert secret not in chat
        assert (
            "https://news.example.com/p/article?token=REDACTED&utm_source=email" in chat
        )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "GET /_auth/callback?token=eyJ.a.b&state=keep HTTP/1.1",
            "GET /_auth/callback?token=REDACTED&state=keep HTTP/1.1",
        ),
        (
            '<a href="https://x.test/p.gif?accessToken=abc.def&amp;sig=QQ">',
            '<a href="https://x.test/p.gif?accessToken=REDACTED&amp;sig=REDACTED">',
        ),
        (
            '{"url": "https://x.test/?api_key=k-123\\"}',
            '{"url": "https://x.test/?api_key=REDACTED\\"}',
        ),
        (
            "https://b.s3.amazonaws.com/f?X-Amz-Algorithm=AWS4-HMAC-SHA256"
            "&X-Amz-Credential=ASIAIOSFODNN7EXAMPLE%2F20250101%2Fus-east-1%2Fs3%2Faws4_request"
            "&X-Amz-Date=20250101T000000Z&X-Amz-Security-Token=IQo.b3JpZ2lu"
            "&X-Amz-Signature=8f2a",
            "https://b.s3.amazonaws.com/f?X-Amz-Algorithm=AWS4-HMAC-SHA256"
            "&X-Amz-Credential=REDACTED&X-Amz-Date=20250101T000000Z"
            "&X-Amz-Security-Token=REDACTED&X-Amz-Signature=REDACTED",
        ),
        (
            "https://x.test/?monkey=1&keyboard=2&post_id=3#key=4",
            "https://x.test/?monkey=1&keyboard=2&post_id=3#key=4",
        ),
        ("a token=abc outside any URL stays", "a token=abc outside any URL stays"),
    ],
)
def test_redact_url_credentials_blanks_only_credential_named_query_parameters(
    text: str, expected: str
) -> None:
    assert diagnostics.redact_url_credentials(text) == expected


def test_main_withholds_only_the_log_file_the_finding_is_in(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A finding in one service log costs that file alone; the report's metadata,
    the clean agent logs and the chats still ship. The content-matching gate
    proves the scan read the staged log PLAINTEXT -- the finding is against
    bytes the collector staged, not a predicted name."""
    secret = "AKIAIOSFODNN7EXAMPLE"
    gate = tmp_path / "gate"
    _write_content_matching_stub_scan_gate(gate, secret=secret)
    log_dir = tmp_path / "supervisor"
    _write_log(
        log_dir,
        "system_interface-stderr.log",
        mtime=time.time(),
        content=f"token leaked: {secret}\n",
    )
    chats = {"agent-clean": _chat_events("clean")}
    agents_dir = tmp_path / "agents"
    _write_agent_log(
        agents_dir,
        "agent-clean",
        "app_server.log",
        mtime=time.time(),
        content="nothing secret here\n",
    )
    collector = _collector(
        supervisor_log_dir=log_dir,
        mngr_binary=_mngr_stub_for_chats(tmp_path, chats),
        workspace_dir=tmp_path / "workspace",
        scan_gate_dir=gate,
        agents_dir=agents_dir,
    )

    collector.run(["--logs", "--transcript"])

    with _zip_from_stdout(capsys.readouterr().out) as archive:
        assert archive.namelist() == [
            "metadata.json",
            "agent-logs/agent-clean/app_server.log",
            "chats/agent-clean-claude.jsonl",
            "collection-notes.txt",
        ]
        assert _notes_lines(archive) == [
            "workspace logs: logs/system_interface.log: withheld: the secret scan reported findings"
        ]


def _write_update_apply_state(
    workspace: Path, *, log_lines: int, line_padding: str = ""
) -> Path:
    """The update flow's state directory as the app's dispatcher and an update pass leave it,
    with the pre-apply snapshots and the dispatcher program beside the records."""
    state = workspace / "data" / ".state" / "update-apply"
    (state / "snapshots" / "frontend").mkdir(parents=True)
    (state / "snapshots" / "frontend" / "index.html").write_text(
        "<html>the old shell</html>"
    )
    (state / "dispatcher.pyz").write_text("print('the app program')\n")
    (state / "schedule.json").write_text('{"schema": 1, "ceiling": "minds-v0.9.0"}\n')
    (state / "skipped-target.json").write_text(
        '{"schema": 1, "target_ref": "minds-v0.9.0"}\n'
    )
    (state / "dismissals.json").write_text(
        '{"schema": 1, "outcome_run_started_at": 1761600000.0}\n'
    )
    (state / "run.json").write_text(
        '{"chat_agent_name": "update-to-minds-v0-9-0", "verdict": null}\n'
    )
    (state / "last-dispatch.json").write_text(
        '{"schema": 1, "started_by": "scheduled"}\n'
    )
    (state / "dispatch-attempt.json").write_text(
        '{"schema": 1, "attempt_id": "0123456789abcdef0123456789abcdef"}\n'
    )
    (state / "provision-incomplete.json").write_text(
        '{"ref": "minds-v0.9.0", "error": "npm ci failed"}\n'
    )
    (state / "dispatcher.log").write_text(
        "".join(
            f"2026-10-20T02:00:{i:02d} dispatched{line_padding} line {i}\n"
            for i in range(log_lines)
        )
    )
    return state


def test_the_update_records_ride_with_the_logs_but_never_the_snapshots_or_the_dispatcher(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Why an update ran or did not is in these files, so a report carries them whole -- and the
    dispatcher log's tail -- while the workspace copies under snapshots/ and the app's own
    dispatcher program stay behind."""
    gate = tmp_path / "gate"
    _write_stub_scan_gate(gate, exit_code=0)
    workspace = tmp_path / "workspace"
    collector = _collector(
        supervisor_log_dir=tmp_path / "supervisor",
        mngr_binary=_mngr_stub_for_chats(tmp_path, {}),
        workspace_dir=workspace,
        scan_gate_dir=gate,
    )
    lines = diagnostics.MAX_UPDATE_APPLY_LOG_LINES + 20
    _write_update_apply_state(workspace, log_lines=lines)

    collector.run(["--logs"])

    with _zip_from_stdout(capsys.readouterr().out) as archive:
        update_members = [
            name for name in archive.namelist() if name.startswith("update-apply/")
        ]
        assert update_members == [
            "update-apply/schedule.json",
            "update-apply/skipped-target.json",
            "update-apply/dismissals.json",
            "update-apply/run.json",
            "update-apply/last-dispatch.json",
            "update-apply/dispatch-attempt.json",
            "update-apply/provision-incomplete.json",
            "update-apply/dispatcher.log",
        ]
        assert (
            json.loads(archive.read("update-apply/last-dispatch.json"))["started_by"]
            == "scheduled"
        )
        log_lines = (
            archive.read("update-apply/dispatcher.log").decode("utf-8").splitlines()
        )
    assert len(log_lines) == diagnostics.MAX_UPDATE_APPLY_LOG_LINES
    assert log_lines[-1].endswith(f"dispatched line {lines - 1}")


def test_a_dispatcher_log_as_long_as_a_read_still_rides_beside_the_records(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Failing ticks write long lines, so the tail can fill a whole read; the log is the member
    that says why, and must not be the one the class budget drops."""
    gate = tmp_path / "gate"
    _write_stub_scan_gate(gate, exit_code=0)
    workspace = tmp_path / "workspace"
    collector = _collector(
        supervisor_log_dir=tmp_path / "supervisor",
        mngr_binary=_mngr_stub_for_chats(tmp_path, {}),
        workspace_dir=workspace,
        scan_gate_dir=gate,
    )
    _write_update_apply_state(
        workspace,
        log_lines=diagnostics.MAX_UPDATE_APPLY_LOG_LINES,
        line_padding=" x" * 400,
    )

    collector.run(["--logs"])

    with _zip_from_stdout(capsys.readouterr().out) as archive:
        assert "update-apply/dispatcher.log" in archive.namelist()
        assert "update-apply/schedule.json" in archive.namelist()


def test_a_secret_in_the_dispatcher_log_withholds_that_log_and_nothing_else(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The records that say why an update ran still ship beside the service logs."""
    secret = "AKIAIOSFODNN7EXAMPLE"
    gate = tmp_path / "gate"
    _write_content_matching_stub_scan_gate(gate, secret=secret)
    log_dir = tmp_path / "supervisor"
    _write_log(log_dir, "chat-stderr.log", mtime=time.time(), content="chat started\n")
    workspace = tmp_path / "workspace"
    state = _write_update_apply_state(workspace, log_lines=3)
    (state / "dispatcher.log").write_text(f"created the chat with token {secret}\n")
    collector = _collector(
        supervisor_log_dir=log_dir,
        mngr_binary=_mngr_stub_for_chats(tmp_path, {}),
        workspace_dir=workspace,
        scan_gate_dir=gate,
    )

    collector.run(["--logs"])

    with _zip_from_stdout(capsys.readouterr().out) as archive:
        update_members = [
            name for name in archive.namelist() if name.startswith("update-apply/")
        ]
        assert update_members == [
            "update-apply/schedule.json",
            "update-apply/skipped-target.json",
            "update-apply/dismissals.json",
            "update-apply/run.json",
            "update-apply/last-dispatch.json",
            "update-apply/dispatch-attempt.json",
            "update-apply/provision-incomplete.json",
        ]
        assert "logs/chat.log" in archive.namelist()
        assert (
            "update records: update-apply/dispatcher.log: withheld: the secret scan reported findings"
            in _notes_lines(archive)
        )


def _write_task_log(
    checkout: Path, relative_path: str, *, content: str, age_seconds: float = 60.0
) -> Path:
    """One flow log under a checkout's ``data/.tasks/``, last written ``age_seconds`` ago."""
    path = checkout / "data" / ".tasks" / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    written_at = time.time() - age_seconds
    os.utime(path, (written_at, written_at))
    return path


def test_a_workers_test_gate_logs_ride_from_its_own_worktree_beside_the_workspaces(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An update pass's worker runs its test gate in a worktree only mngr knows the location of,
    so the report finds it through the agent listing and carries the gate's logs under the
    worker's name, beside the workspace's own backgrounded command output. A chat working in the
    workspace, reached through a symlink, adds no second copy; a log more than a day old, one
    deeper than a flow's own logs, and the staged skill copy's files stay home."""
    gate = tmp_path / "gate"
    _write_stub_scan_gate(gate, exit_code=0)
    workspace = tmp_path / "workspace"
    workspace_link = tmp_path / "home-user-workspace"
    workspace.mkdir()
    workspace_link.symlink_to(workspace)
    worker_worktree = tmp_path / "worktrees" / "update-self-0123"
    _write_task_log(
        worker_worktree,
        "update-self/gate5/target-attrib.log",
        content="collected 1 item\nFAILED test_send_revives_shed_daemon_real_codex.py\n",
    )
    _write_task_log(
        worker_worktree,
        "update-self/skill-at-target/.agents/skills/update-self/stale.log",
        content="a staged copy\n",
    )
    _write_task_log(
        workspace,
        "run-in-background/0a1b2c/output.log",
        content="4560 passed, 6 failed\n",
        age_seconds=120.0,
    )
    _write_task_log(
        workspace,
        "run-in-background/old/output.log",
        content="last week's run\n",
        age_seconds=diagnostics.LOG_RECENCY_WINDOW_SECONDS + 60,
    )
    _write_task_log(workspace, "build-app/notes/w1/deep/extra.log", content="deep\n")
    collector = _collector(
        supervisor_log_dir=tmp_path / "supervisor",
        mngr_binary=_write_mngr_stub(
            tmp_path,
            agents=("Update-to-v0120", "update-self"),
            work_dir_by_agent={
                "Update-to-v0120": workspace_link,
                "update-self": worker_worktree,
            },
        ),
        workspace_dir=workspace,
        scan_gate_dir=gate,
    )

    collector.run(["--logs"])

    with _zip_from_stdout(capsys.readouterr().out) as archive:
        task_members = [
            name for name in archive.namelist() if name.startswith("task-logs/")
        ]
        assert task_members == [
            "task-logs/update-self/update-self/gate5/target-attrib.log",
            "task-logs/workspace/run-in-background/0a1b2c/output.log",
        ]
        assert "FAILED test_send_revives_shed_daemon_real_codex.py" in archive.read(
            "task-logs/update-self/update-self/gate5/target-attrib.log"
        ).decode("utf-8")


def test_a_secret_in_one_task_log_withholds_that_log_and_nothing_else(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    secret = "AKIAIOSFODNN7EXAMPLE"
    gate = tmp_path / "gate"
    _write_content_matching_stub_scan_gate(gate, secret=secret)
    workspace = tmp_path / "workspace"
    _write_task_log(
        workspace, "run-in-background/a/output.log", content=f"export KEY={secret}\n"
    )
    _write_task_log(workspace, "run-in-background/b/output.log", content="1 passed\n")
    collector = _collector(
        supervisor_log_dir=tmp_path / "supervisor",
        mngr_binary=_mngr_stub_for_chats(tmp_path, {}),
        workspace_dir=workspace,
        scan_gate_dir=gate,
    )

    collector.run(["--logs"])

    with _zip_from_stdout(capsys.readouterr().out) as archive:
        assert [
            name for name in archive.namelist() if name.startswith("task-logs/")
        ] == ["task-logs/workspace/run-in-background/b/output.log"]
        assert (
            "task logs: task-logs/workspace/run-in-background/a/output.log:"
            " withheld: the secret scan reported findings"
        ) in _notes_lines(archive)


def test_task_logs_past_the_file_cap_are_the_oldest_across_every_checkout(
    tmp_path: Path,
) -> None:
    """The cap is applied to the workspace's and the workers' logs together, newest
    first, and the files it leaves out count toward the class's drop note."""
    workspace = tmp_path / "workspace"
    worker_worktree = tmp_path / "worktrees" / "worker"
    for index in range(diagnostics.MAX_LOG_FILES + 1):
        _write_task_log(
            workspace if index % 2 == 0 else worker_worktree,
            f"run-in-background/run-{index:03d}/output.log",
            content="ran\n",
            age_seconds=60.0 + index,
        )
    collector = _collector(
        mngr_binary=_write_mngr_stub(
            tmp_path,
            agents=("worker",),
            work_dir_by_agent={"worker": worker_worktree},
        ),
        workspace_dir=workspace,
    )

    members, dropped = collector.collect_task_log_members(60.0)

    names = [name for name, _content, _written_at in members]
    assert len(names) == diagnostics.MAX_LOG_FILES
    assert names[:2] == [
        "task-logs/workspace/run-in-background/run-000/output.log",
        "task-logs/worker/run-in-background/run-001/output.log",
    ]
    oldest = "run-{:03d}".format(diagnostics.MAX_LOG_FILES)
    assert not any(oldest in name for name in names)
    assert dropped == 1


def test_main_reports_everything_scanner_unavailable_when_the_gate_is_missing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A workspace without the scan gate fails closed for every requested type."""
    log_dir = tmp_path / "supervisor"
    _write_log(
        log_dir,
        "system_interface-stderr.log",
        mtime=time.time(),
        content="interface started\n",
    )
    chats = {"agent-a": _chat_events("chatty")}
    agents_dir = tmp_path / "agents"
    _write_agent_log(
        agents_dir,
        "agent-a",
        "app_server.log",
        mtime=time.time(),
        content="daemon up\n",
    )
    collector = _collector(
        supervisor_log_dir=log_dir,
        mngr_binary=_mngr_stub_for_chats(tmp_path, chats),
        workspace_dir=tmp_path / "workspace",
        scan_gate_dir=tmp_path / "absent-gate",
        agents_dir=agents_dir,
    )

    collector.run(["--logs", "--transcript"])

    with _zip_from_stdout(capsys.readouterr().out) as archive:
        assert archive.namelist() == ["collection-notes.txt"]
        assert _notes_lines(archive) == [
            "workspace logs: withheld: the secret scanner could not run, so nothing it was to check was released",
            "agent logs: withheld: the secret scanner could not run, so nothing it was to check was released",
            "recent chats: withheld: the secret scanner could not run, so nothing it was to check was released",
        ]


def test_main_packs_every_collected_chat_with_no_size_cap(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Nothing is trimmed to fit: every chat that was collected and scanned clean
    is packed.

    The payload returns on stdout, which carries it whole, so there is no
    transport ceiling to stay under. A collection that grows past what the
    host's budget allows fails loudly as a timeout instead of quietly shipping a
    subset a reader could not tell from the complete set.
    """
    gate = tmp_path / "gate"
    _write_stub_scan_gate(gate, exit_code=0)
    # Hex of random bytes barely deflates, so each chat stays ~2KB in the zip.
    chats = {
        agent_id: _chat_events(agent_id, age_seconds=age)
        + json.dumps({"blob": os.urandom(2048).hex()})
        + "\n"
        for agent_id, age in (("agent-a", 180), ("agent-b", 120), ("agent-c", 60))
    }
    collector = _collector(
        mngr_binary=_mngr_stub_for_chats(tmp_path, chats), scan_gate_dir=gate
    )

    collector.run(["--transcript"])

    with _zip_from_stdout(capsys.readouterr().out) as archive:
        assert archive.namelist() == [
            "chats/agent-c-claude.jsonl",
            "chats/agent-b-claude.jsonl",
            "chats/agent-a-claude.jsonl",
        ]


def test_agent_logs_are_collected_from_every_shape_a_harness_writes(
    tmp_path: Path,
) -> None:
    """The globs have to cover where each harness actually logs, or a report is
    silent about the harness that broke.

    codex writes a bare ``app_server.log`` next to a ``tui_log`` tail under its
    plugin dir, antigravity writes under ``logs/``. ``events/`` must stay out:
    it holds the conversation the chats half already collects.
    """
    agents_dir = tmp_path / "agents"
    now = time.time()
    for relative_path in (
        "app_server.log",
        "logs/agy_cli.log",
        "plugin/codex/home/tui_log/codex-tui.log",
    ):
        _write_agent_log(agents_dir, "chatty", relative_path, mtime=now, content="x\n")
    _write_agent_log(
        agents_dir,
        "chatty",
        "events/logs/converted.log",
        mtime=now,
        content="converted\n",
    )
    collector = _collector(agents_dir=agents_dir)

    collected = {
        os.path.basename(p) for p in collector.select_agent_log_files("agent-chatty")
    }

    assert collected == {"app_server.log", "agy_cli.log", "codex-tui.log"}


def test_an_agent_log_nothing_has_written_to_in_a_day_is_left_behind(
    tmp_path: Path,
) -> None:
    """Same recency rule as the service logs: a harness that has been quiet for
    over a day describes an earlier workspace, not the one the bug was filed
    from, and only spends the class budget."""
    agents_dir = tmp_path / "agents"
    now = time.time()
    _write_agent_log(
        agents_dir, "chatty", "app_server.log", mtime=now, content="fresh\n"
    )
    _write_agent_log(
        agents_dir,
        "chatty",
        "logs/stale.log",
        mtime=now - 25 * 60 * 60,
        content="old\n",
    )
    collector = _collector(agents_dir=agents_dir)

    collected = [
        os.path.basename(p) for p in collector.select_agent_log_files("agent-chatty")
    ]

    assert collected == ["app_server.log"]


def test_only_allowlisted_targets_are_read_out_of_a_log_db(tmp_path: Path) -> None:
    """The allowlist is what keeps the harness's own credentials out of a report.

    A log db is the harness's whole TRACE stream, and codex's includes its HTTP
    client logging the Authorization header it just sent. Measured on a live
    workspace: bearer JWTs under two targets and a separate API key under a
    third, which is why this is an allowlist and not a denylist of the targets
    seen carrying one.
    """
    agents_dir = tmp_path / "agents"
    _write_log_db(
        agents_dir,
        "chatty",
        [
            (
                1789078900,
                1,
                "TRACE",
                "codex_app_server::message_processor",
                "app-server request: thread/read",
            ),
            (
                1789078901,
                2,
                "DEBUG",
                "codex_http_client::client",
                "authorization: Bearer SECRET-TOKEN",
            ),
            (1789078902, 3, "TRACE", "codex_core::session::turn", "api_key=SECRET-KEY"),
        ],
    )
    collector = _collector(agents_dir=agents_dir)

    rendered = diagnostics.read_log_db(
        str(collector.select_agent_log_dbs("agent-chatty")[0])
    )

    assert "app-server request: thread/read" in rendered
    assert "SECRET-TOKEN" not in rendered
    assert "SECRET-KEY" not in rendered


def test_a_log_db_target_allowlist_entry_does_not_match_underscores_as_wildcards(
    tmp_path: Path,
) -> None:
    """The module match has to be literal.

    SQL ``LIKE`` reads ``_`` as a single-character wildcard, and every allowlist
    module name is full of them, so a ``LIKE`` match would admit targets nobody
    listed -- widening a filter whose whole job is to be narrow.
    """
    agents_dir = tmp_path / "agents"
    _write_log_db(
        agents_dir,
        "chatty",
        [
            (1789078900, 1, "TRACE", "codex_app_server::message_processor", "wanted"),
            (1789078901, 2, "TRACE", "codexXappXserver::impostor", "SECRET-IMPOSTOR"),
        ],
    )
    collector = _collector(agents_dir=agents_dir)

    rendered = diagnostics.read_log_db(
        str(collector.select_agent_log_dbs("agent-chatty")[0])
    )

    assert "wanted" in rendered
    assert "SECRET-IMPOSTOR" not in rendered


def test_a_log_db_target_allowlist_entry_does_not_admit_a_crate_sharing_its_name(
    tmp_path: Path,
) -> None:
    """The match ends at the module boundary, not wherever the name runs out.

    A bare character prefix would also admit every crate whose name merely
    starts the same way -- ``codex_app_server_protocol`` carries the serialized
    app-server protocol messages, including the login exchange. Admitting a
    target nobody listed is the denylist failure mode this allowlist was chosen
    over, so the allowlist must not have it either.
    """
    agents_dir = tmp_path / "agents"
    _write_log_db(
        agents_dir,
        "chatty",
        [
            (1789078900, 1, "TRACE", "codex_app_server", "wanted-from-the-root"),
            (1789078901, 2, "TRACE", "codex_app_server::client", "wanted-from-below"),
            (
                1789078902,
                3,
                "TRACE",
                "codex_app_server_protocol::auth",
                "SECRET-SIBLING",
            ),
            (
                1789078903,
                4,
                "TRACE",
                "codex_app_server_transport::transport::unix_socket",
                "wanted-from-a-listed-sibling",
            ),
        ],
    )
    collector = _collector(agents_dir=agents_dir)

    rendered = diagnostics.read_log_db(
        str(collector.select_agent_log_dbs("agent-chatty")[0])
    )

    assert "wanted-from-the-root" in rendered
    assert "wanted-from-below" in rendered
    assert "SECRET-SIBLING" not in rendered
    # A sibling crate rides only by being named. The transport crate is, because
    # it is where the socket and websocket come up -- the whole record of a
    # daemon that never started.
    assert "wanted-from-a-listed-sibling" in rendered


def test_a_log_db_read_sees_rows_a_live_harness_has_not_checkpointed(
    tmp_path: Path,
) -> None:
    """The newest rows are the ones a bug report is about, and in a running
    workspace they are still in the write-ahead log.

    Reading a db without writing to it can be done two ways, and only one of them
    is correct here: ``immutable=1`` skips the WAL entirely, so a report filed
    while the harness is running would carry everything except what just
    happened. This holds a writer open, which is the state the collector always
    finds a live harness in.
    """
    agents_dir = tmp_path / "agents"
    db_path = _write_log_db(
        agents_dir,
        "chatty",
        [
            (
                1789078900,
                1,
                "TRACE",
                "codex_app_server::message_processor",
                "checkpointed",
            )
        ],
    )
    writer = sqlite3.connect(db_path)
    try:
        writer.execute("PRAGMA journal_mode=WAL")
        with writer:
            writer.execute(
                "INSERT INTO logs (ts, ts_nanos, level, target, feedback_log_body)"
                " VALUES (?, ?, ?, ?, ?)",
                (
                    1789078999,
                    2,
                    "TRACE",
                    "codex_app_server::message_processor",
                    "still-in-the-wal",
                ),
            )

        rendered = diagnostics.read_log_db(str(db_path))
    finally:
        writer.close()

    assert "still-in-the-wal" in rendered


def test_a_log_db_renders_oldest_first_and_drops_whole_oldest_rows_to_fit(
    tmp_path: Path,
) -> None:
    """Forward-reading like every other log in the archive, trimmed from the end
    that is not the news.

    Whole rows only: the member is rendered here rather than read off disk, so
    unlike a byte-offset tail of a text log it can be cut where a reader would
    cut it, instead of leaving the first line a fragment starting mid-timestamp.
    """
    agents_dir = tmp_path / "agents"
    _write_log_db(
        agents_dir,
        "chatty",
        [
            (
                1789078900 + index,
                0,
                "TRACE",
                "codex_app_server::message_processor",
                "row-{:02d} {}".format(index, "x" * 200),
            )
            for index in range(10)
        ],
    )
    collector = _collector(agents_dir=agents_dir)

    rendered = diagnostics.read_log_db(
        str(collector.select_agent_log_dbs("agent-chatty")[0]), max_bytes=800
    )
    lines = rendered.splitlines()
    kept = [line.split()[-2] for line in lines]

    # A contiguous suffix of the rows, still in ascending order: the trim drops
    # the oldest, and what survives reads forward.
    assert kept == ["row-{:02d}".format(index) for index in range(10 - len(kept), 10)]
    assert 0 < len(kept) < 10, (
        "the budget has to actually bite for this to test the trim"
    )
    assert len(rendered.encode("utf-8")) <= 800
    # Every surviving line is a whole row, not a fragment starting mid-timestamp.
    assert all(line.startswith("2026-") for line in lines)


def test_a_log_db_row_carrying_an_image_is_budgeted_at_the_size_of_its_stub(
    tmp_path: Path,
) -> None:
    """The image is replaced by a few dozen bytes before anything is staged, so
    counting its raw size against the byte ceiling would spend the member on bytes
    that never ship: an image larger than the ceiling in the newest row would
    leave the member empty."""
    image = os.urandom(diagnostics.MAX_READ_BYTES)
    agents_dir = tmp_path / "agents"
    _write_log_db(
        agents_dir,
        "viewer",
        [
            (
                1789078900,
                0,
                "TRACE",
                "codex_app_server::message_processor",
                "turn started",
            ),
            (
                1789078901,
                0,
                "TRACE",
                "codex_app_server::message_processor",
                "tool result {}".format(_png_data_url(image)),
            ),
        ],
    )
    collector = _collector(agents_dir=agents_dir)

    rendered = diagnostics.read_log_db(
        str(collector.select_agent_log_dbs("agent-viewer")[0])
    )

    assert [line.split(": ", 1)[1] for line in rendered.splitlines()] == [
        "turn started",
        "tool result [image/png image, {} bytes, left out of the bug report]".format(
            len(image)
        ),
    ]


def test_a_log_db_the_collector_cannot_read_reports_itself_rather_than_raising(
    tmp_path: Path,
) -> None:
    """A harness that bumps its schema must cost the report that one member, not
    the run. The db filename carries a schema version codex bumps on migration,
    so the collector will meet a shape it does not know."""
    agents_dir = tmp_path / "agents"
    db_path = (
        agents_dir
        / _agent_id_for("chatty")
        / "plugin"
        / "codex"
        / "home"
        / "logs_9.sqlite"
    )
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db_path.write_text("not a database at all", encoding="utf-8")

    assert diagnostics.read_log_db(str(db_path)).startswith("(unreadable:")


@pytest.mark.parametrize(
    "ts",
    ["not-a-number", 1789078900123456789],
    ids=["ts_written_as_text", "ts_bumped_to_nanoseconds"],
)
def test_a_log_db_row_the_render_cannot_format_reports_itself_rather_than_raising(
    tmp_path: Path, ts: object
) -> None:
    """A shape change inside a row costs the report the db, not the whole run.

    A db that opens and queries fine can still hand back a value the render
    cannot use: SQLite stores what it was given rather than what the column was
    declared as, so a bumped schema writing a text ``ts``, or one that moved
    ``ts`` to nanoseconds, survives ``NOT NULL`` and ``INTEGER`` alike. Neither
    is a ``sqlite3.Error``, and the two raise different exceptions out of
    ``datetime.fromtimestamp`` -- ``ValueError`` for the text, ``OSError`` for
    the nanoseconds, which is outside the platform's ``time_t``. Unguarded,
    either propagates out of ``main()`` and the host gets no archive at all.
    """
    agents_dir = tmp_path / "agents"
    db_path = _write_log_db(agents_dir, "chatty", [])
    connection = sqlite3.connect(db_path)
    with connection:
        connection.execute(
            "INSERT INTO logs (ts, ts_nanos, level, target, feedback_log_body)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                ts,
                1,
                "TRACE",
                "codex_app_server::message_processor",
                "unformattable",
            ),
        )
    connection.close()

    assert diagnostics.read_log_db(str(db_path)).startswith("(unreadable:")


def test_a_secret_in_a_log_db_does_not_cost_the_report_its_harness_logs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A row the allowlist did not anticipate costs the report the db and
    nothing else.

    Losing ``app_server.log`` with it -- the log most likely to explain the
    bug -- would be the opposite of what collecting the db is for.
    """
    agents_dir = tmp_path / "agents"
    now = time.time()
    _write_agent_log(
        agents_dir, "chatty", "app_server.log", mtime=now, content="harmless\n"
    )
    _write_log_db(
        agents_dir,
        "chatty",
        [
            (
                1789078900,
                1,
                "TRACE",
                "codex_app_server::message_processor",
                "leaked-token",
            )
        ],
    )
    scan_gate_dir = tmp_path / "gate"
    _write_content_matching_stub_scan_gate(scan_gate_dir, secret="leaked-token")
    stub = _write_mngr_stub(tmp_path, agents=("chatty",))
    collector = _collector(
        mngr_binary=stub,
        agents_dir=agents_dir,
        scan_gate_dir=scan_gate_dir,
        supervisor_log_dir=tmp_path / "supervisor",
    )

    collector.run(["--logs"])

    with _zip_from_stdout(capsys.readouterr().out) as archive:
        assert "agent-logs/chatty/app_server.log" in archive.namelist()
        assert "agent-logs/chatty/logs_2.sqlite.log" not in archive.namelist()
        assert any("agent log databases" in line for line in _notes_lines(archive))


def test_capturing_a_pane_never_starts_a_stopped_agent(tmp_path: Path) -> None:
    """A bug report asks a workspace what happened; it does not boot anything in
    order to ask. ``--no-start`` is what keeps filing a report from waking a
    stopped agent, and ``--full`` is what makes the capture worth having -- the
    visible pane alone is usually just the prompt."""
    stub = _write_mngr_stub(
        tmp_path, agents=("chatty",), panes_by_agent={"chatty": "on screen\n"}
    )
    collector = _collector(mngr_binary=stub)

    assert collector.capture_panes([_target_for("chatty")], 5.0) == {
        _target_for("chatty"): "on screen"
    }

    invocations = (tmp_path / "stub-argv.log").read_text(encoding="utf-8")
    capture_calls = [
        line for line in invocations.splitlines() if line.startswith("capture ")
    ]
    assert capture_calls == [
        "capture agent-chatty@stub-host-id.local --full --no-start --format jsonl"
    ]


@pytest.mark.parametrize("is_alone", [True, False])
def test_an_agent_that_is_not_running_contributes_no_pane(
    tmp_path: Path, is_alone: bool
) -> None:
    """A stopped agent has no pane to read, and mngr says so by failing -- the
    whole call when it is the only target, its own record when there are several.
    That is an absence, not an error the report should carry, and it costs the
    other agents nothing."""
    stub = _write_mngr_stub(
        tmp_path, agents=("chatty", "awake"), panes_by_agent={"awake": "awake pane\n"}
    )
    collector = _collector(mngr_binary=stub)
    names = ("chatty",) if is_alone else ("chatty", "awake")

    panes = collector.capture_panes([_target_for(name) for name in names], 5.0)

    assert panes == ({} if is_alone else {_target_for("awake"): "awake pane"})


def test_a_stopped_agent_is_never_asked_for_its_pane(tmp_path: Path) -> None:
    """A stopped agent's tmux session is gone, so asking mngr for its pane only
    gets a failure."""
    stub = _write_mngr_stub(
        tmp_path,
        agents=("awake", "asleep"),
        panes_by_agent={"awake": "awake pane\n", "asleep": "asleep pane\n"},
        stopped_agents=("asleep",),
    )
    collector = _collector(mngr_binary=stub, agents_dir=tmp_path / "agents")

    members, _dropped = collector.collect_agent_log_members(5.0, is_pane_included=True)

    assert [content for _name, content, _mtime in members] == ["awake pane"]
    invocations = (tmp_path / "stub-argv.log").read_text(encoding="utf-8")
    assert [
        line for line in invocations.splitlines() if line.startswith("capture ")
    ] == ["capture agent-awake@stub-host-id.local --full --no-start --format jsonl"]


def test_every_chat_and_pane_is_read_in_one_mngr_call(tmp_path: Path) -> None:
    """Each mngr call is a whole CLI start and discovery pass, seconds apiece
    under gVisor, so the conversations are read in one ``mngr transcript`` and
    the panes in one ``mngr capture``, however many agents there are -- and each
    agent's records still land in its own member."""
    names = ("first", "second", "third", "fourth")
    agents_dir = tmp_path / "agents"
    stub = _write_mngr_stub(
        tmp_path,
        agents=names,
        events_by_agent={name: _chat_events(name) for name in names},
        panes_by_agent={name: f"{name} pane\n" for name in names},
    )
    collector = _collector(mngr_binary=stub, agents_dir=agents_dir)

    chats = collector.collect_transcript_members(30.0)
    panes, _dropped = collector.collect_agent_log_members(30.0, is_pane_included=True)

    assert sorted(name for name, _, _ in chats) == sorted(
        f"chats/{name}-claude.jsonl" for name in names
    )
    for name, content, _ in chats:
        speaker = name.removeprefix("chats/").removesuffix("-claude.jsonl")
        assert [json.loads(line)["seq"] for line in content.splitlines()] == [speaker]
    assert sorted(content for _, content, _ in panes) == sorted(
        f"{name} pane" for name in names
    )
    invocations = (tmp_path / "stub-argv.log").read_text(encoding="utf-8").splitlines()
    every_target = " ".join(_target_for(name) for name in names)
    assert [line for line in invocations if line.startswith("transcript ")] == [
        f"transcript {every_target} --format jsonl"
    ]
    assert [line for line in invocations if line.startswith("capture ")] == [
        f"capture {every_target} --full --no-start --format jsonl"
    ]
    # The expected argvs above are hand-written, so the live CLI is what says they are well-formed.
    for invocation in invocations:
        assert_mngr_argv_valid(["mngr", *invocation.split()])


@pytest.mark.timeout(30)
def test_a_deadline_that_cuts_a_call_short_keeps_the_agents_it_finished(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """mngr writes each agent's record as soon as that agent is done, so a call
    the deadline stops part way still ships the agents it got through, and the
    notes count only the ones it did not."""
    gate = tmp_path / "gate"
    _write_stub_scan_gate(gate, exit_code=0)
    names = ("first", "second", "third")
    stub = _write_mngr_stub(
        tmp_path,
        agents=names,
        events_by_agent={name: _chat_events(name) for name in names},
        panes_by_agent={name: f"{name} pane\n" for name in names},
        stall_after_records={"transcript": 1},
    )
    collector = _collector(
        mngr_binary=stub,
        workspace_dir=tmp_path / "workspace",
        scan_gate_dir=gate,
        agents_dir=tmp_path / "agents",
    )

    started = time.monotonic()
    collector.run(
        ["--logs", "--transcript", "--scan-timeout=300", "--budget-seconds=8"]
    )
    elapsed = time.monotonic() - started

    with _zip_from_stdout(capsys.readouterr().out) as archive:
        names_in_archive = archive.namelist()
        notes = _notes_lines(archive)
    assert [n for n in names_in_archive if n.startswith("chats/")] == [
        "chats/first-claude.jsonl"
    ]
    # The transcript call spent the time the panes would have had.
    assert [n for n in names_in_archive if n.endswith("/pane.txt")] == []
    assert (
        "recent chats: 2 chat(s) could not be read in full before the collection's time ran out"
        in notes
    )
    assert (
        "agent logs: 3 agent pane(s) could not be captured before the collection's time ran out"
        in notes
    )
    assert elapsed < 8


def test_a_chatty_agent_log_cannot_crowd_the_rest_out_of_the_archive(
    tmp_path: Path,
) -> None:
    """The class budget is what keeps one busy harness from spending the whole
    scan on itself.

    codex's app-server writes megabytes an hour, so without a budget across the
    class a workspace with several codex chats would hand the scanner more
    plaintext than it can read inside the host's budget -- and the report would
    time out rather than arrive trimmed. Newest-first, so what survives is what
    was being written when the bug was filed.
    """
    agents_dir = tmp_path / "agents"
    now = time.time()
    for name, age, content in (
        ("oldest", 300, "o" * 400),
        ("middle", 200, "m" * 400),
        ("newest", 100, "n" * 400),
    ):
        _write_agent_log(
            agents_dir, name, "app_server.log", mtime=now - age, content=content
        )
    stub = _write_mngr_stub(tmp_path, agents=("oldest", "middle", "newest"))
    collector = _collector(
        mngr_binary=stub, agents_dir=agents_dir, max_log_class_bytes=900
    )

    members, dropped = collector.collect_agent_log_members(5.0, is_pane_included=True)

    assert [name for name, _, _ in members] == [
        "agent-logs/newest/app_server.log",
        "agent-logs/middle/app_server.log",
    ]
    # The count is what lets the archive say it is short rather than look complete.
    assert dropped == 1


def test_one_outsized_agent_log_still_rides_rather_than_emptying_the_class(
    tmp_path: Path,
) -> None:
    """A single log bigger than the whole budget must not leave the class empty:
    the one file that overran is far likelier to hold the bug than nothing at
    all is."""
    agents_dir = tmp_path / "agents"
    _write_agent_log(
        agents_dir, "chatty", "app_server.log", mtime=time.time(), content="x" * 5000
    )
    stub = _write_mngr_stub(tmp_path, agents=("chatty",))
    collector = _collector(
        mngr_binary=stub, agents_dir=agents_dir, max_log_class_bytes=100
    )

    members, _dropped = collector.collect_agent_log_members(5.0, is_pane_included=True)

    assert [name for name, _, _ in members] == ["agent-logs/chatty/app_server.log"]


def test_agent_log_members_stay_unique_when_two_agent_names_sanitize_alike(
    tmp_path: Path,
) -> None:
    """Two agents whose names reduce to the same safe component would otherwise
    pack the same member twice, and the second would clobber the first when a
    reader extracts the archive."""
    agents_dir = tmp_path / "agents"
    now = time.time()
    for name in ("chat 1", "chat+1"):
        _write_agent_log(
            agents_dir, name, "app_server.log", mtime=now, content=f"from {name}\n"
        )
    stub = _write_mngr_stub(tmp_path, agents=("chat 1", "chat+1"))
    collector = _collector(mngr_binary=stub, agents_dir=agents_dir)

    members, _dropped = collector.collect_agent_log_members(5.0, is_pane_included=True)

    assert sorted(name for name, _, _ in members) == [
        "agent-logs/chat_1/app_server-2.log",
        "agent-logs/chat_1/app_server.log",
    ]


def test_the_service_log_class_stops_at_its_byte_budget(tmp_path: Path) -> None:
    """The per-file read cap does not bound the class: a hundred logs at that cap
    is 25MB of plaintext for the scanner to read inside the host's budget."""
    log_dir = tmp_path / "supervisor"
    now = time.time()
    for index, name in enumerate(("oldest", "middle", "newest")):
        _write_log(
            log_dir,
            f"{name}-stdout.log",
            mtime=now - 300 + index * 100,
            content="x" * 400,
        )
    collector = _collector(supervisor_log_dir=log_dir, max_log_class_bytes=900)

    members, dropped = collector.collect_log_members()

    assert [name for name, _, _ in members] == [
        "logs/newest.log",
        "logs/middle.log",
    ]
    assert dropped == 1


def test_a_pane_is_not_captured_when_the_user_declined_to_send_their_chats(
    tmp_path: Path,
) -> None:
    """The pane is the conversation, rendered.

    A TUI harness draws the chat into its pane, so `mngr capture --full` returns
    the conversation whatever else it also returns. The two checkboxes are
    independent, so a user who asks for logs and declines chats must not have
    their conversation shipped anyway under the logs consent -- the UI has
    already told them the chats were withheld. The harness log files, which are
    diagnostics and not conversation, still ride.
    """
    agents_dir = tmp_path / "agents"
    _write_agent_log(
        agents_dir, "chatty", "app_server.log", mtime=time.time(), content="daemon up\n"
    )
    stub = _write_mngr_stub(
        tmp_path,
        agents=("chatty",),
        panes_by_agent={"chatty": "the whole conversation\n"},
    )
    collector = _collector(mngr_binary=stub, agents_dir=agents_dir)

    members, _dropped = collector.collect_agent_log_members(5.0, is_pane_included=False)

    assert [name for name, _, _ in members] == ["agent-logs/chatty/app_server.log"]
    # Not merely absent from the archive -- never captured, so nothing to leak.
    invocations = (tmp_path / "stub-argv.log").read_text(encoding="utf-8")
    assert "capture " not in invocations


def test_panes_do_not_displace_the_harness_logs_of_the_agent_that_broke(
    tmp_path: Path,
) -> None:
    """Panes are captured at collection time, so under one shared newest-first
    budget every pane would sort above every real harness log and spend the
    budget before the log of the agent that actually broke was reached. Their own
    budget is what keeps the two from competing."""
    agents_dir = tmp_path / "agents"
    now = time.time()
    for name in ("one", "two", "three"):
        _write_agent_log(
            agents_dir,
            name,
            "app_server.log",
            mtime=now - 100,
            content="log-" + "x" * 300,
        )
    stub = _write_mngr_stub(
        tmp_path,
        agents=("one", "two", "three"),
        panes_by_agent={name: "pane-" + "y" * 300 for name in ("one", "two", "three")},
    )
    # Room for two members in each class, had they been competing for one budget.
    collector = _collector(
        mngr_binary=stub,
        agents_dir=agents_dir,
        max_log_class_bytes=700,
        max_pane_class_bytes=700,
    )

    members, _dropped = collector.collect_agent_log_members(5.0, is_pane_included=True)
    names = [name for name, _, _ in members]

    assert sum(1 for name in names if name.endswith("app_server.log")) == 2
    assert sum(1 for name in names if name.endswith("pane.txt")) == 2


def test_a_secret_rendered_on_a_pane_withholds_that_pane_and_nothing_else(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pane is scanned like everything else that leaves the container.

    The pane is the only content the collector reads off a screen rather than
    out of a file, and it is the class a credential is most likely to be
    rendered into. The content-matching gate flags whichever staged file holds
    the secret, so a pass here is evidence the scanner was handed the pane's own
    text -- not that a member name was predicted. The agent's clean log file
    still ships.
    """
    secret = "AKIAIOSFODNN7EXAMPLE"
    gate = tmp_path / "gate"
    _write_content_matching_stub_scan_gate(gate, secret=secret)
    log_dir = tmp_path / "supervisor"
    _write_log(
        log_dir,
        "system_interface-stdout.log",
        mtime=time.time(),
        content="interface started\n",
    )
    chats = {"agent-clean": _chat_events("clean")}
    agents_dir = tmp_path / "agents"
    _write_agent_log(
        agents_dir,
        "agent-clean",
        "app_server.log",
        mtime=time.time(),
        content="nothing secret here\n",
    )
    collector = _collector(
        supervisor_log_dir=log_dir,
        mngr_binary=_write_mngr_stub(
            tmp_path,
            agents=tuple(chats),
            events_by_agent=chats,
            panes_by_agent={"agent-clean": f"$ export API_KEY={secret}\n"},
        ),
        workspace_dir=tmp_path / "workspace",
        scan_gate_dir=gate,
        agents_dir=agents_dir,
    )

    collector.run(["--logs", "--transcript"])

    with _zip_from_stdout(capsys.readouterr().out) as archive:
        assert archive.namelist() == [
            "metadata.json",
            "logs/system_interface.log",
            "agent-logs/agent-clean/app_server.log",
            "chats/agent-clean-claude.jsonl",
            "collection-notes.txt",
        ]
        assert _notes_lines(archive) == [
            "agent logs: agent-logs/agent-clean/pane.txt: withheld: the secret scan reported findings"
        ]


def test_a_class_the_budget_could_not_fit_whole_says_so_in_the_notes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A trimmed class must not read like a complete one.

    The archive is the only channel back to the report, so a reader who opens
    `agent-logs/` and finds one agent has to be able to tell "the others wrote
    nothing" from "the others did not fit". Without the note, the wrong reading
    is the natural one -- and it is the wrong reading exactly when it matters,
    because the budget bites on the busy multi-agent workspaces.
    """
    gate = tmp_path / "gate"
    _write_stub_scan_gate(gate, exit_code=0)
    log_dir = tmp_path / "supervisor"
    _write_log(
        log_dir,
        "system_interface-stdout.log",
        mtime=time.time(),
        content="interface started\n",
    )
    agents_dir = tmp_path / "agents"
    now = time.time()
    for index, name in enumerate(("oldest", "newest")):
        _write_agent_log(
            agents_dir,
            name,
            "app_server.log",
            mtime=now - 100 + index,
            content="x" * 400,
        )
    collector = _collector(
        supervisor_log_dir=log_dir,
        mngr_binary=_write_mngr_stub(tmp_path, agents=("oldest", "newest")),
        workspace_dir=tmp_path / "workspace",
        scan_gate_dir=gate,
        agents_dir=agents_dir,
        max_log_class_bytes=500,
    )

    collector.run(["--logs"])

    with _zip_from_stdout(capsys.readouterr().out) as archive:
        assert archive.namelist() == [
            "metadata.json",
            "logs/system_interface.log",
            "agent-logs/newest/app_server.log",
            "collection-notes.txt",
        ]
        assert _notes_lines(archive) == [
            "agent logs: 1 file(s) were left out to fit the collection's size budget"
        ]


def test_a_withheld_class_does_not_also_claim_it_was_merely_trimmed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The two notes a class can carry contradict each other.

    A class can be trimmed by its byte budget and then withheld by the scan, and
    the trimmed note is the one that reads as reassurance: "one file was left
    out" says the rest arrived. When nothing arrived, that is the wrong
    conclusion to leave a reader holding -- the very reading the trimmed note
    was added to prevent, pointed the other way.
    """
    secret = "AKIAIOSFODNN7EXAMPLE"
    gate = tmp_path / "gate"
    _write_content_matching_stub_scan_gate(gate, secret=secret)
    log_dir = tmp_path / "supervisor"
    _write_log(
        log_dir, "system_interface-stdout.log", mtime=time.time(), content="up\n"
    )
    agents_dir = tmp_path / "agents"
    now = time.time()
    _write_agent_log(
        agents_dir, "oldest", "app_server.log", mtime=now - 100, content="x" * 400
    )
    # The newest is what the budget keeps and the scan then finds a secret in,
    # so the class is both trimmed and withheld.
    _write_agent_log(
        agents_dir,
        "newest",
        "app_server.log",
        mtime=now,
        content="export API_KEY={}\n{}".format(secret, "y" * 400),
    )
    collector = _collector(
        supervisor_log_dir=log_dir,
        mngr_binary=_write_mngr_stub(tmp_path, agents=("oldest", "newest")),
        workspace_dir=tmp_path / "workspace",
        scan_gate_dir=gate,
        agents_dir=agents_dir,
        max_log_class_bytes=500,
    )

    collector.run(["--logs"])

    with _zip_from_stdout(capsys.readouterr().out) as archive:
        assert not any(name.startswith("agent-logs/") for name in archive.namelist()), (
            archive.namelist()
        )
        assert _notes_lines(archive) == [
            "agent logs: withheld: the secret scan reported findings"
        ]


def test_a_whole_collection_asks_mngr_for_the_agent_listing_once(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every half of a report needs the same listing, and it is the expensive call.

    Its provider fan-out is what the ``--provider local`` scoping exists to
    avoid, and the host hands each mngr call most of the whole collection's
    budget -- so asking once per half is how a slow mngr turns a trimmed report
    into no report at all. One listing also means the harness logs, the log
    databases and the chats describe the same set of agents.
    """
    gate = tmp_path / "gate"
    _write_stub_scan_gate(gate, exit_code=0)
    log_dir = tmp_path / "supervisor"
    _write_log(
        log_dir, "system_interface-stdout.log", mtime=time.time(), content="up\n"
    )
    chats = {"agent-a": _chat_events("chatty")}
    agents_dir = tmp_path / "agents"
    _write_agent_log(
        agents_dir, "agent-a", "app_server.log", mtime=time.time(), content="daemon\n"
    )
    _write_log_db(
        agents_dir,
        "agent-a",
        [(1789078900, 1, "TRACE", "codex_app_server::message_processor", "served")],
    )
    worktree = tmp_path / "worktrees" / "agent-a"
    _write_task_log(worktree, "launch-task/a/output.log", content="ran\n")
    collector = _collector(
        supervisor_log_dir=log_dir,
        mngr_binary=_write_mngr_stub(
            tmp_path,
            agents=tuple(chats),
            events_by_agent=chats,
            panes_by_agent={"agent-a": "on screen\n"},
            work_dir_by_agent={"agent-a": worktree},
        ),
        workspace_dir=tmp_path / "workspace",
        scan_gate_dir=gate,
        agents_dir=agents_dir,
    )

    collector.run(["--logs", "--transcript"])

    # Every half that reads the listing landed, so every one of them did ask.
    with _zip_from_stdout(capsys.readouterr().out) as archive:
        assert "agent-logs/agent-a/app_server.log" in archive.namelist()
        assert "agent-logs/agent-a/logs_2.sqlite.log" in archive.namelist()
        assert "agent-logs/agent-a/pane.txt" in archive.namelist()
        assert "chats/agent-a-claude.jsonl" in archive.namelist()
        assert "task-logs/agent-a/launch-task/a/output.log" in archive.namelist()
    invocations = (tmp_path / "stub-argv.log").read_text(encoding="utf-8")
    list_calls = [line for line in invocations.splitlines() if line.startswith("list ")]
    assert list_calls == [
        "list --provider local --format "
        "{name}|{id}|{id}@{host.id}.{host.provider_name}|{labels.chat_id}|{labels.chat_seq}|{state}|{agent_activity_time}|{work_dir}"
    ], invocations


def test_the_services_status_lists_supervisords_programs_as_supervisorctl_prints_them() -> (
    None
):
    programs = [
        {
            "name": "chat",
            "group": "chat",
            "statename": "RUNNING",
            "description": "pid 25, uptime 1:02:03",
        },
        {
            "name": "screen-xorg",
            "group": "screen-stack",
            "statename": "STOPPED",
            "description": "Not started",
        },
        {"name": "notes", "group": "notes", "statename": "FATAL", "description": ""},
    ]
    with fake_supervisord(getAllProcessInfo=lambda: programs) as sock:
        status = _collector(supervisor_socket=sock).supervisor_status()

    assert status.splitlines() == [
        "chat" + " " * 29 + "RUNNING   pid 25, uptime 1:02:03",
        "screen-stack:screen-xorg" + " " * 9 + "STOPPED   Not started",
        "notes" + " " * 28 + "FATAL",
    ]


def test_the_services_status_says_why_supervisord_could_not_be_asked() -> None:
    status = _collector().supervisor_status()

    assert status.startswith(
        "(failed: cannot reach supervisord at {}: ".format(_NO_SUPERVISORD)
    )
