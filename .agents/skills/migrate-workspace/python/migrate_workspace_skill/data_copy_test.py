from __future__ import annotations

import subprocess
from pathlib import Path

from migrate_workspace_skill import data_copy, migrate_workspace


def test_data_rsync_exclude_args_anchor_every_per_workspace_secret_at_the_data_root() -> (
    None
):
    current = data_copy.data_rsync_exclude_args("current")
    assert "--exclude=/.secrets/restic.env" in current
    # The credentials of a setup the source had not finished, and every copy it kept aside.
    assert "--exclude=/.secrets/restic.env.*" in current
    assert "--exclude=/.state/backup_setup/" in current
    # What the source's boot recorded of its own initial data, which this workspace's boot would read as its own.
    assert "--exclude=/.state/initial_data/" in current
    assert "--exclude=/.secrets/share.env" in current
    assert "--exclude=/.secrets/share_tls/" in current
    assert "--exclude=/.secrets/agent_access/" in current
    # What the source recorded of its own update runs, which this workspace's dispatcher would read as its own.
    update_records = [
        "run.json",
        "schedule.json",
        "schedule-origin.json",
        "last-dispatch.json",
        "last-start.json",
        "installed-version.json",
        "release-tags-fetch.json",
        "client-ceiling.json",
        "watchdog.json",
        "dispatch-attempt.json",
    ]
    for name in update_records:
        assert f"--exclude=/.state/update-apply/{name}" in current
    assert (
        len(current)
        == len(data_copy.DATA_SECRETS_EXCLUDED_FROM_COPY) + 2 + len(update_records) + 4
    )
    # The update settings and the version the owner skipped are the workspace's own, and come over.
    assert not any("settings.json" in flag for flag in current)
    assert not any("skipped-target.json" in flag for flag in current)
    # The sign-in file the migration is supposed to carry is not excluded.
    assert not any("anthropic.env" in flag for flag in current)
    # A pre-declutter source keeps its secrets under runtime/secrets/.
    assert "--exclude=/secrets/share_grants.toml" in data_copy.data_rsync_exclude_args(
        "pre-declutter"
    )


def test_the_data_copy_leaves_the_sources_run_state_behind_and_brings_its_backlog(
    tmp_path: Path,
) -> None:
    """Run through rsync itself, as the worker runs it: the flags must say what the copy does."""
    source = tmp_path / "source-data"
    kept = [
        ".tickets/wor-22lw.md",
        ".tickets/wor-92bv.md",
        ".tasks/holiday-flights/notes.md",
        ".apps/work-list/links.json",
        ".secrets/anthropic.env",
    ]
    left_behind = [
        ".tickets/wor-step-kr6n.md",
        ".tickets/cod-step-jivt.md",
        ".tasks/update-self/task.md",
        ".tasks/migrate-workspace/recreated-agents.jsonl",
        ".tasks/run-in-background/backup-this/output.log",
        ".secrets/restic.env",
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
            *data_copy.data_rsync_exclude_args("current"),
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


def test_data_excludes_subcommand_prints_the_flags_for_a_shell_expansion(
    tmp_path: Path,
) -> None:
    result = subprocess.run(
        [
            "python3",
            str(Path(migrate_workspace.__file__)),
            "data-excludes",
            "--layout",
            "current",
            "--checkpoint-dir",
            str(tmp_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == data_copy.data_rsync_exclude_args("current")
