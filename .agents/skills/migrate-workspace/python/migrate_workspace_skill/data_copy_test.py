from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

import pytest
from imbue.chat.auto_open import LEDGER_FILENAME
from imbue.chat.config import DEFAULT_CHAT_DATA_DIR
from imbue.chat.main_chat import MAIN_CHAT_FILENAME
from imbue.chat.mentions import MENTIONS_DIRNAME
from imbue.chat.message_stamps import REPLY_STAMPS_FILENAME, STAMPS_FILENAME
from imbue.chat.recurring_chats import RECURRING_CHATS_FILENAME
from imbue.imbue_common.model_update import to_update
from notification_sender.outbox_client import OUTBOX_DIR

from migrate_workspace_skill import (
    data_copy,
    migrate_workspace,
    source_layout,
    source_ssh,
)
from migrate_workspace_skill.testing import (
    put_a_local_ssh_on_path,
    put_executable_on_path,
)
from routines.data_types import CurrentRun, RoutineState
from routines.paths import RoutinesPaths
from routines.primitives import RoutineId, RunId, RunTrigger
from routines.state import FileStateStore


def _copy_data(tmp_path: Path, source_repo_root: Path, checkout: Path) -> int:
    return migrate_workspace.main(
        [
            "copy-data",
            "--ssh-host",
            "source-host",
            "--ssh-port",
            "22",
            "--ssh-user",
            "root",
            "--ssh-key",
            str(tmp_path / "key"),
            "--repo-root",
            str(source_repo_root),
            "--local-repo-root",
            str(checkout),
        ]
    )


def test_copy_data_lands_in_this_checkout_and_keeps_what_is_already_here(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    put_a_local_ssh_on_path(tmp_path, monkeypatch)
    source = tmp_path / "source" / "workspace"
    for relative, text in (
        ("data/documents/notes.md", "written in the old workspace\n"),
        ("data/documents/README.md", "the same on both sides\n"),
        ("data/memories/MEMORY.md", "the old workspace's memory index\n"),
        ("data/documents/résumé.md", "the old workspace's resume\n"),
        ("data/.secrets/anthropic.env", "ANTHROPIC_API_KEY=old\n"),
        ("data/.secrets/restic.env", "RESTIC_PASSWORD=old\n"),
        ("data/.state/user_timezone", "America/Los_Angeles\n"),
        ("data/.state/update-apply/run.json", "{}\n"),
        ("data/.state/share_gateway/Caddyfile", "old.example.com\n"),
        ("data/.state/paseo-relay/snapshot.json", "{}\n"),
    ):
        (source / relative).parent.mkdir(parents=True, exist_ok=True)
        (source / relative).write_text(text)
    checkout = tmp_path / "workspace"
    for relative, text in (
        ("data/documents/README.md", "the same on both sides\n"),
        ("data/memories/MEMORY.md", "a memory made here\n"),
        ("data/documents/résumé.md", "a resume written here\n"),
    ):
        (checkout / relative).parent.mkdir(parents=True, exist_ok=True)
        (checkout / relative).write_text(text)
    # The README is the same file with another timestamp, as a template's seeded
    # files are in any two workspaces: it must not be reported as differing.
    os.utime(checkout / "data/documents/README.md", (1_700_000_000, 1_700_000_000))
    # The migrator runs in its own worktree, whose data/ a merge never carries.
    worktree = tmp_path / "worktrees" / "migrate-workspace-1cd2"
    worktree.mkdir(parents=True)
    monkeypatch.chdir(worktree)
    # A container may run with no locale set, where rsync escapes a non-ASCII
    # file name in what it prints unless told not to.
    monkeypatch.setenv("LC_ALL", "C")

    code = _copy_data(tmp_path, source, checkout)

    captured = capfd.readouterr()
    assert code == 0, captured.err
    assert (checkout / "data/documents/notes.md").read_text() == (
        "written in the old workspace\n"
    )
    assert (checkout / "data/.secrets/anthropic.env").read_text() == (
        "ANTHROPIC_API_KEY=old\n"
    )
    assert not (checkout / "data/.secrets/restic.env").exists()
    assert (checkout / "data/memories/MEMORY.md").read_text() == "a memory made here\n"
    report = json.loads(captured.out)
    assert report["kept_here"] == ["documents/résumé.md", "memories/MEMORY.md"]
    assert (checkout / "data/.state/user_timezone").read_text() == (
        "America/Los_Angeles\n"
    )
    # The old machine's own state stays, and so does state nobody has sorted.
    assert not (checkout / "data/.state/share_gateway").exists()
    assert not (checkout / "data/.state/paseo-relay").exists()
    assert not (worktree / "data").exists()


def _with_run_in_flight(
    pid: int, is_enabled: bool | None
) -> Callable[[RoutineState], RoutineState]:
    current_run = CurrentRun(
        run_id=RunId.generate(),
        pid=pid,
        trigger=RunTrigger.SCHEDULED,
        started_at=datetime(2026, 12, 9, 18, 0, tzinfo=timezone.utc),
        command_pgid=pid,
    )

    def transform(state: RoutineState) -> RoutineState:
        return state.model_copy_update(
            to_update(state.field_ref().current_run, current_run),
            to_update(state.field_ref().is_enabled, is_enabled),
            to_update(state.field_ref().chat_id, f"agent-chat-of-{pid}"),
        )

    return transform


def test_copy_data_brings_a_routines_history_without_the_run_it_had_in_flight(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    # A run in flight names a process and a process group of the old machine.
    # Here the tick would take the run for one a dead runner left, and stop
    # whatever process group has that number on this machine, so the tick here
    # stays off until the copy has landed and cleared it.
    source = tmp_path / "source" / "workspace"
    checkout = tmp_path / "workspace"
    theirs = FileStateStore(paths=RoutinesPaths(repo_root=source))
    ours = FileStateStore(paths=RoutinesPaths(repo_root=checkout))
    tick_probes = tmp_path / "tick-probes.txt"
    put_a_local_ssh_on_path(
        tmp_path,
        monkeypatch,
        prelude=(
            "import fcntl\n"
            f"with open({str(ours.paths.tick_lock_path)!r}, 'a+') as lock:\n"
            "    try:\n"
            "        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
            "        probe = 'free'\n"
            "    except BlockingIOError:\n"
            "        probe = 'held'\n"
            f"with open({str(tick_probes)!r}, 'a') as probes:\n"
            "    probes.write(probe + '\\n')\n"
        ),
    )
    digest, caretaker = RoutineId("daily-digest"), RoutineId("caretaker")
    theirs.update(digest, _with_run_in_flight(4242, is_enabled=False))
    run_log = theirs.paths.run_log_path(digest, RunId.generate())
    run_log.parent.mkdir(parents=True)
    run_log.write_text("sent the digest\n")
    ours.update(caretaker, _with_run_in_flight(os.getpid(), is_enabled=None))

    code = _copy_data(tmp_path, source, checkout)

    captured = capfd.readouterr()
    assert code == 0, captured.err
    # The routine state the copy brought and then cleared was not here before it.
    assert json.loads(captured.out)["kept_here"] == []
    brought = ours.read(digest)
    assert brought.is_enabled is False
    assert brought.current_run is None
    assert brought.chat_id is None
    assert (checkout / run_log.relative_to(source)).read_text() == "sent the digest\n"
    here = ours.read(caretaker)
    assert here.current_run is not None and here.current_run.pid == os.getpid()
    assert here.chat_id == f"agent-chat-of-{os.getpid()}"
    # The first ssh is the copy's; the last is the comparison's, after it.
    probes = tick_probes.read_text().split()
    assert (probes[0], probes[-1]) == ("held", "free")


def test_copy_data_carries_on_when_files_vanish_from_the_live_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "source" / "workspace"
    checkout = tmp_path / "workspace"
    for root, text in (
        (source, "a draft there\n"),
        (checkout, "a longer draft here\n"),
    ):
        (root / "data/documents").mkdir(parents=True)
        (root / "data/documents/draft.md").write_text(text)
    real_rsync = shutil.which("rsync")
    assert real_rsync is not None
    put_a_local_ssh_on_path(tmp_path, monkeypatch)
    # The copy run ends as rsync's does when a file vanishes mid-transfer, and
    # the draft is deleted on the source between the quick check and the
    # checksum run.
    put_executable_on_path(
        tmp_path,
        monkeypatch,
        "rsync",
        "#!/usr/bin/env python3\n"
        "import os, subprocess, sys\n"
        f"real = {real_rsync!r}\n"
        "args = sys.argv[1:]\n"
        "if '--server' in args:\n"
        "    os.execv(real, [real, *args])\n"
        "if '--checksum' in args:\n"
        f"    os.remove({str(source / 'data/documents/draft.md')!r})\n"
        "code = subprocess.call([real, *args])\n"
        "if code == 0 and '--ignore-existing' in args:\n"
        "    print('file has vanished: \"/source/data/scratch.tmp\"', file=sys.stderr)\n"
        "    code = 24\n"
        "sys.exit(code)\n",
    )

    code = _copy_data(tmp_path, source, checkout)

    captured = capfd.readouterr()
    assert code == 0, captured.err
    assert json.loads(captured.out)["kept_here"] == []
    assert "file has vanished" in captured.err


def test_copy_data_reports_an_unreachable_source_as_a_lapsed_grant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    put_executable_on_path(
        tmp_path,
        monkeypatch,
        "ssh",
        "#!/bin/sh\necho 'Permission denied (publickey).' >&2\nexit 255\n",
    )
    checkout = tmp_path / "workspace"
    checkout.mkdir()

    code = _copy_data(tmp_path, tmp_path / "source" / "workspace", checkout)

    assert code == source_ssh.EXIT_SSH_UNREACHABLE
    assert json.loads(capfd.readouterr().err)["error"] == "ssh_unreachable"


def test_copy_data_reports_a_lapsed_grant_when_rsync_exits_with_its_own_stream_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    """rsync exits 12, not ssh's 255, when it sees the closed connection before ssh's exit."""
    put_executable_on_path(
        tmp_path,
        monkeypatch,
        "ssh",
        "#!/bin/sh\necho 'Permission denied (publickey).' >&2\nexit 255\n",
    )
    put_executable_on_path(
        tmp_path,
        monkeypatch,
        "rsync",
        "#!/bin/sh\necho 'rsync error: error in rsync protocol data stream (code 12)' >&2\nexit 12\n",
    )
    checkout = tmp_path / "workspace"
    checkout.mkdir()

    code = _copy_data(tmp_path, tmp_path / "source" / "workspace", checkout)

    assert code == source_ssh.EXIT_SSH_UNREACHABLE
    assert json.loads(capfd.readouterr().err)["error"] == "ssh_unreachable"


def test_the_data_copy_leaves_the_sources_run_state_behind_and_brings_its_backlog(
    tmp_path: Path,
) -> None:
    """Run through rsync itself, as the worker runs it: the flags must say what the copy does."""
    source = tmp_path / "source-data"
    kept = [
        ".tickets/wor-22lw.md",
        ".tickets/wor-92bv.md",
        ".tasks/holiday-flights/notes.md",
        ".tasks/fetch-process-show/flights/sample.json",
        ".apps/work-list/links.json",
        ".apps/chat/settings.json",
        ".secrets/anthropic.env",
        # What the user chose, and what their routines have run, of the machine state.
        ".state/jobs/work-dashboard-refresh/last_success",
        ".state/caretaker/permissions.md",
        ".state/user_timezone",
        ".state/user_timezone_source",
        ".state/update-apply/settings.json",
        ".state/update-apply/skipped-target.json",
        ".state/update-apply/dismissals.json",
        ".state/routines/daily-digest/state.json",
        ".state/routines/daily-digest/runs/run-8f2c/log",
        ".state/routines/events/runs/events.jsonl",
        ".state/system_interface/avatar_selection.json",
        ".state/system_interface/tour.json",
        ".state/system_interface/resource_gauge_state.json",
        # The neighbour of the notification outbox, which is not the old workspace's.
        "system/profile/unsent.json",
    ]
    left_behind = [
        ".tickets/wor-step-kr6n.md",
        ".tickets/cod-step-jivt.md",
        ".tasks/update-self/task.md",
        ".tasks/migrate-workspace/recreated-agents.jsonl",
        ".tasks/launch-task/daily-digest/task.md",
        ".tasks/harden/update-instagram-dms/reports/consumed/done.md",
        ".tasks/critical-live/update-chat/.git",
        ".tasks/run-in-background/backup-this/output.log",
        ".apps/chat/background_tasks/agent-d10a7b7a/run_in_background-backup-this.json",
        ".secrets/restic.env",
        ".secrets/restic.env.pending",
        ".secrets/share_tls/cert.pem",
        # The chat app's pointers at chats by id, which name none of the recreated chats.
        ".apps/chat/main_chat.json",
        ".apps/chat/auto_opened_chats.json",
        ".apps/chat/last_messaged.json",
        ".apps/chat/last_replied.json",
        ".apps/chat/mentions/owner.jsonl",
        ".apps/chat/recurring_chats.json",
        # The undelivered notifications, addressed to the old share's inbox and naming its chats.
        "system/notification_outbox/pending/n-4f1c.json",
        "system/notification_outbox/permission_requests.json",
        "system/notification_outbox/incoming/n-9a2e.json",
        # The rest of the machine state stays with its machine, whatever wrote it.
        ".state/apps.toml",
        ".state/backup_setup/state.json",
        ".state/initial_data/state.json",
        ".state/update-apply/run.json",
        ".state/update-apply/schedule.json",
        ".state/share_gateway/Caddyfile",
        ".state/system_interface/desktops.json",
        ".state/system_interface/placements/work/c-studio.json",
        ".state/routines/tick.lock",
        ".state/routines/housekeeping.json",
        ".state/routines/daily-digest/run.lock",
        ".state/routines/events/runs/ledger.lock",
        ".state/a-program-written-later/state.json",
    ]
    for relative in [*kept, *left_behind]:
        (source / relative).parent.mkdir(parents=True, exist_ok=True)
        (source / relative).write_text(relative)
    destination = tmp_path / "data"
    destination.mkdir()

    subprocess.run(
        [
            "rsync",
            "-a",
            *data_copy.data_rsync_filter_args(),
            f"{source}/",
            f"{destination}/",
        ],
        check=True,
        capture_output=True,
    )

    arrived = sorted(
        str(path.relative_to(destination))
        for path in destination.rglob("*")
        if path.is_file()
    )
    assert arrived == sorted(kept)


def test_the_chat_files_left_behind_are_the_ones_the_chat_app_keeps_ids_in() -> None:
    assert {
        f"{source_layout.SOURCE_DATA_DIR}/{path}"
        for path in data_copy.CHAT_FILES_NAMING_IDS
    } == {
        (DEFAULT_CHAT_DATA_DIR / name).as_posix()
        for name in (
            MAIN_CHAT_FILENAME,
            LEDGER_FILENAME,
            STAMPS_FILENAME,
            REPLY_STAMPS_FILENAME,
            MENTIONS_DIRNAME,
            RECURRING_CHATS_FILENAME,
        )
    }


def test_the_notification_outbox_left_behind_is_where_the_sender_keeps_it() -> None:
    assert (
        f"{source_layout.SOURCE_DATA_DIR}/{data_copy.NOTIFICATION_OUTBOX_LEFT_BEHIND}"
        == OUTBOX_DIR.as_posix()
    )
