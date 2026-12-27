"""Unit tests for the bootstrap first-boot setup helpers."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Callable
from pathlib import Path

import pytest
from loguru import logger
from mngr_cli_contract.contract import assert_mngr_argv_valid
from oom_priority import first_page_hold
from workspace_initial_data import apply as initial_data_apply

from bootstrap.manager import (
    _DRI_WAKE_TIMEOUT_SECONDS,
    _UPDATE_RECOVER_TIMEOUT_SECONDS,
    APP_REGISTRATION_SCRIPT,
    BOOTSTRAP_COMPLETED_EVENT,
    BOOTSTRAP_EVENTS_RELATIVE_PATH,
    BOOTSTRAP_STEP_COMPLETED_EVENT,
    BOOTSTRAP_STEP_STARTED_EVENT,
    INITIAL_DATA_FILE_NAME,
    MAIN_BRANCH_SIGNAL,
    RETIRED_STATE_FILES,
    ROUTINES_ENV_WRAPPER,
    ROUTINES_TICK_CRON_NAME,
    RUNTIME_CRON_DIR,
    STATE_DIR,
    SUPERVISOR_LOG_DIR,
    UPDATE_APPLY_MARKER,
    UPDATE_APPLY_SCRIPT,
    UPDATE_DISPATCHER_CRON_SCRIPT,
    UPDATE_RECOVER_CRON_NAME,
    UPDATE_RECOVER_EXIT_EMERGENCY,
    WORKSPACE_ROOT_DIR,
    _apply_container_timezone,
    _apply_initial_data,
    _configure_git_global,
    _converge_machine_origin_registration,
    _ensure_git_identity,
    _hold_other_programs_on_a_creations_boot,
    _initialize_workspace_main_branch,
    _install_runtime_cron_entries,
    _is_creation_boot,
    _migrate_cron_entries_to_routines,
    _read_host_name,
    _read_update_marker_dri_agent,
    _recover_interrupted_update,
    _remove_retired_registrations,
    _set_container_timezone,
    _supervisord_environment,
    _wake_update_dri_agent,
    _write_routines_tick_cron_entry,
    _write_update_dispatcher_cron_entry,
    _write_update_recovery_cron_entry,
    machine_origin_url,
    main,
)

# _configure_git_global


def test_configure_git_global_sets_insteadof_but_not_hookspath(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Isolate the global git config to a tmp file so the test does not touch the
    # developer's real ~/.gitconfig. _configure_git_global should set both
    # insteadOf rewrites (git@ and ssh://). core.hooksPath must NOT be set:
    # the post-commit auto-push hook only becomes active when the opt-in
    # github-sync skill wires it up.
    gitconfig = tmp_path / ".gitconfig"
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(gitconfig))

    _configure_git_global()

    insteadof = subprocess.run(
        ["git", "config", "--global", "--get-all", "url.https://github.com/.insteadOf"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.split()
    assert "git@github.com:" in insteadof
    assert "ssh://git@github.com/" in insteadof

    hooks_path = subprocess.run(
        ["git", "config", "--global", "core.hooksPath"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    assert hooks_path == ""


# _read_host_name


def test_read_host_name_returns_value_from_data_json(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    (tmp_path / "data.json").write_text(json.dumps({"host_name": "my-workspace"}))
    assert _read_host_name() == "my-workspace"


def test_read_host_name_returns_none_when_data_json_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    assert _read_host_name() is None


def test_read_host_name_returns_none_when_host_dir_env_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("MNGR_HOST_DIR", raising=False)
    assert _read_host_name() is None


def test_read_host_name_returns_none_when_field_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    (tmp_path / "data.json").write_text(json.dumps({"other": "value"}))
    assert _read_host_name() is None


# the shared subprocess double (the recovery path, the DRI wake)


class _StubSubprocess:
    """Capture-and-replay double for ``subprocess.run``.

    ``calls`` and ``kwargs`` record each invocation. ``on_command`` (when set)
    runs for every argv, which is how the recovery tests model the script
    clearing the apply marker on a successful rollback. ``raise_on`` maps a
    token in the argv to the exception that call raises, for the "the
    executable is missing / hangs" paths.
    """

    def __init__(self, returncode: int = 0, stdout: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = ""
        self.calls: list[list[str]] = []
        self.kwargs: list[dict[str, object]] = []
        self.on_command: Callable[[list[str]], None] | None = None
        self.raise_on: dict[str, BaseException] = {}

    def run(self, cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        self.calls.append(cmd)
        self.kwargs.append(dict(kwargs))
        if self.on_command is not None:
            self.on_command(cmd)
        for token, error in self.raise_on.items():
            if token in cmd:
                raise error
        return subprocess.CompletedProcess(
            args=cmd, returncode=self.returncode, stdout=self.stdout, stderr=self.stderr
        )


# _initialize_workspace_main_branch


def _git_in(work_dir: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Helper for tests: run a real git command inside `work_dir`."""
    return subprocess.run(
        ["git", *args], cwd=work_dir, capture_output=True, text=True, check=False
    )


def test_initialize_workspace_main_branch_commits_and_renames(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """End-to-end: a real git repo on `mngr/foo` with uncommitted changes ends
    up on `main` with the working tree committed."""
    monkeypatch.chdir(tmp_path)
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    _git_in(work_dir, "init", "--initial-branch=main", "-q")
    _git_in(work_dir, "config", "user.email", "seed@test.local")
    _git_in(work_dir, "config", "user.name", "seed")
    (work_dir / "README.md").write_text("seed\n")
    _git_in(work_dir, "add", "-A")
    _git_in(work_dir, "commit", "-qm", "seed")
    # Branch the way agent_creator.py:447 does: `:mngr/<host_name>` makes a
    # new branch off current. Then add some uncommitted content (simulating
    # the desktop client's _rsync_worktree_over_clone).
    _git_in(work_dir, "checkout", "-q", "-b", "mngr/foo")
    (work_dir / "rsynced.txt").write_text("uncommitted from rsync\n")

    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(work_dir))
    _initialize_workspace_main_branch()

    branch = _git_in(work_dir, "branch", "--show-current").stdout.strip()
    status = _git_in(work_dir, "status", "--porcelain").stdout.strip()
    head_msg = _git_in(work_dir, "log", "-1", "--format=%s").stdout.strip()
    assert branch == "main"
    assert status == ""  # all the uncommitted rsync content was captured
    assert head_msg == "Initial workspace commit"


def test_initialize_workspace_main_branch_skips_when_work_dir_unset(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """If MNGR_AGENT_WORK_DIR isn't set, no git invocations happen."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("MNGR_AGENT_WORK_DIR", raising=False)
    stub = _StubSubprocess(returncode=0)
    monkeypatch.setattr("bootstrap.manager.subprocess.run", stub.run)
    _initialize_workspace_main_branch()
    assert stub.calls == []


def test_initialize_workspace_main_branch_is_idempotent_on_clean_main(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Second invocation on an already-clean `main` branch is a no-op for
    the user (we make an empty allow-empty commit, but it's harmless)."""
    monkeypatch.chdir(tmp_path)
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    _git_in(work_dir, "init", "--initial-branch=main", "-q")
    _git_in(work_dir, "config", "user.email", "seed@test.local")
    _git_in(work_dir, "config", "user.name", "seed")
    (work_dir / "README.md").write_text("seed\n")
    _git_in(work_dir, "add", "-A")
    _git_in(work_dir, "commit", "-qm", "seed")
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(work_dir))
    _initialize_workspace_main_branch()
    branch = _git_in(work_dir, "branch", "--show-current").stdout.strip()
    assert branch == "main"


def test_initialize_workspace_main_branch_runs_once_per_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`git add -A` + commit is a once-ever operation: on a later boot it would sweep up
    whatever the user happened to have in flight. Its own signal, separate from the chat's."""
    monkeypatch.chdir(tmp_path)
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    _git_in(work_dir, "init", "--initial-branch=main", "-q")
    _git_in(work_dir, "config", "user.email", "seed@test.local")
    _git_in(work_dir, "config", "user.name", "seed")
    (work_dir / "README.md").write_text("seed\n")
    _git_in(work_dir, "add", "-A")
    _git_in(work_dir, "commit", "-qm", "seed")
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(work_dir))
    _initialize_workspace_main_branch()
    assert (tmp_path / "data" / ".state" / "workspace_main_branch_initialized").exists()

    # The user's work-in-progress, on a later boot.
    (work_dir / "wip.txt").write_text("half-finished\n")
    _initialize_workspace_main_branch()

    assert _git_in(work_dir, "status", "--porcelain").stdout.strip() != "", (
        "a second boot committed the user's working tree"
    )


# _ensure_git_identity


def test_ensure_git_identity_sets_one_when_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The workspace's only committer identity. `pool_bake` unsets it on finalize expecting
    bootstrap to put it back, so this runs every boot rather than once."""
    # Isolate the global git config so a developer machine's own identity does
    # not satisfy the only-if-unset check the test is about.
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    _git_in(work_dir, "init", "--initial-branch=main", "-q")
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(work_dir))

    _ensure_git_identity()

    assert (
        _git_in(work_dir, "config", "user.email").stdout.strip()
        == "bootstrap@minds.local"
    )


def test_ensure_git_identity_never_overwrites_the_users_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    _git_in(work_dir, "init", "--initial-branch=main", "-q")
    _git_in(work_dir, "config", "user.email", "me@example.com")
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(work_dir))

    _ensure_git_identity()

    assert _git_in(work_dir, "config", "user.email").stdout.strip() == "me@example.com"


def test_initialize_workspace_main_branch_no_longer_sets_an_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It moved to `_ensure_git_identity`. Leaving it here tied the workspace's only identity
    to a one-shot signal, which is what broke an adopted pool workspace."""
    monkeypatch.chdir(tmp_path)
    # Isolate the global git config so a developer machine's own identity does
    # not leak into the "no identity was set" assertion below.
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    _git_in(work_dir, "init", "--initial-branch=main", "-q")
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(work_dir))

    _initialize_workspace_main_branch()

    assert _git_in(work_dir, "config", "user.email").returncode != 0


# _install_runtime_cron_entries


def test_install_runtime_cron_entries_copies_files_with_0644(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    source = tmp_path / "data" / ".state" / "cron.d"
    source.mkdir(parents=True)
    (source / "minds-caretaker").write_text("* * * * * root true\n")
    target = tmp_path / "etc-cron-d"
    target.mkdir()

    _install_runtime_cron_entries(target_dir=target)

    installed = target / "minds-caretaker"
    assert installed.read_text() == "* * * * * root true\n"
    assert (installed.stat().st_mode & 0o777) == 0o644


def test_install_runtime_cron_entries_skips_names_cron_would_ignore(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    source = tmp_path / "data" / ".state" / "cron.d"
    source.mkdir(parents=True)
    (source / "bad.name").write_text("* * * * * root true\n")
    (source / "good-name").write_text("* * * * * root true\n")
    target = tmp_path / "etc-cron-d"
    target.mkdir()

    _install_runtime_cron_entries(target_dir=target)

    assert not (target / "bad.name").exists()
    assert (target / "good-name").exists()


def test_install_runtime_cron_entries_no_ops_without_source_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "etc-cron-d"
    target.mkdir()
    _install_runtime_cron_entries(target_dir=target)
    assert list(target.iterdir()) == []


def test_install_runtime_cron_entries_tolerates_unwritable_target(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    source = tmp_path / "data" / ".state" / "cron.d"
    source.mkdir(parents=True)
    (source / "minds-caretaker").write_text("* * * * * root true\n")
    # Target dir does not exist: the per-file OSError is logged, not raised.
    _install_runtime_cron_entries(target_dir=tmp_path / "missing")


# _write_update_recovery_cron_entry


def test_update_recovery_cron_entry_is_rewritten_every_boot(tmp_path: Path) -> None:
    # The whole point of moving this off setup_system.sh: /etc/cron.d does not
    # survive container recreation, so the guard has to be laid down again at
    # each boot rather than once at provision time -- and an entry already
    # sitting there (a baked-in one, or a previous boot's) has to be replaced
    # rather than left alone, or a workspace stays pinned to whatever its image
    # shipped.
    target = tmp_path / "etc-cron-d"
    target.mkdir()
    installed = target / UPDATE_RECOVER_CRON_NAME
    installed.write_text("*/5 * * * * root true  # a stale entry\n")

    _write_update_recovery_cron_entry(target_dir=target)

    entry = installed.read_text()
    assert "stale entry" not in entry
    assert str(UPDATE_APPLY_SCRIPT) in entry
    assert (installed.stat().st_mode & 0o777) == 0o644


def test_update_recovery_cron_entry_can_run_from_cron(tmp_path: Path) -> None:
    # cron gives a drop-in its own compiled-in /usr/bin:/bin and its own cwd,
    # and `recover`'s live path shells out to mngr, uv and npm -- so an entry
    # without a PATH line or an absolute cd rolls the tree back and leaves the
    # live workspace broken, silently.
    target = tmp_path / "etc-cron-d"
    target.mkdir()
    _write_update_recovery_cron_entry(target_dir=target)
    entry = (target / UPDATE_RECOVER_CRON_NAME).read_text()

    assert entry.startswith("PATH=/root/.local/bin:")
    assert f"cd {WORKSPACE_ROOT_DIR} &&" in entry
    # Composed from the one constant that says where the script lives, so the
    # path cannot drift from the boot-time recovery's own invocation.
    assert str(UPDATE_APPLY_SCRIPT) in entry
    # A tmpfs /run starts empty, so the lock has to sit directly in it.
    flock_match = re.search(r"flock -n (\S+)", entry)
    assert flock_match is not None
    assert Path(flock_match.group(1)).parent == Path("/run")


def test_update_recovery_cron_entry_starts_recover_only_while_a_marker_is_there(
    tmp_path: Path,
) -> None:
    workspace_root = tmp_path / "workspace"
    workspace_root.mkdir()
    target = tmp_path / "etc-cron-d"
    target.mkdir()
    _write_update_recovery_cron_entry(target_dir=target, workspace_root=workspace_root)
    schedule_line = (target / UPDATE_RECOVER_CRON_NAME).read_text().splitlines()[1]
    fields = schedule_line.split(maxsplit=6)
    assert fields[:6] == ["*/5", "*", "*", "*", "*", "root"]
    log_dir = tmp_path / "log"
    log_dir.mkdir()
    command = fields[6].replace(str(SUPERVISOR_LOG_DIR), str(log_dir))
    # Stand-ins: flock runs its command, and python3 records where it ran and what it was asked.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "python3-calls"
    (bin_dir / "flock").write_text('#!/bin/sh\nshift 3\nexec sh -c "$1"\n')
    (bin_dir / "python3").write_text(f'#!/bin/sh\necho "$PWD $*" >> {calls}\n')
    for stub in bin_dir.iterdir():
        stub.chmod(0o755)

    def run_as_cron() -> int:
        return subprocess.run(
            ["sh", "-c", command],
            env={"PATH": f"{bin_dir}{os.pathsep}/usr/bin:/bin"},
            cwd=tmp_path,
            capture_output=True,
            check=False,
            timeout=60,
        ).returncode

    assert run_as_cron() == 0
    assert not calls.exists()

    marker = workspace_root / UPDATE_APPLY_MARKER
    marker.parent.mkdir(parents=True)
    marker.write_text("{}")

    assert run_as_cron() == 0
    assert calls.read_text().splitlines() == [
        f"{workspace_root} {UPDATE_APPLY_SCRIPT} recover --if-stale"
    ]


def test_update_recovery_cron_entry_tolerates_an_unwritable_target(
    tmp_path: Path,
) -> None:
    # This runs on the path to supervisord; a boot that reaches the services is
    # worth more than the guard.
    _write_update_recovery_cron_entry(target_dir=tmp_path / "missing")


# _write_update_dispatcher_cron_entry


def _stage_the_update_dispatchers_entry(
    workspace_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Lay the real cron-line entry and its library out under ``workspace_root`` as the template holds them,
    with a stand-in ``cron`` on PATH, and make it the working directory."""
    repo_root = Path(__file__).resolve().parents[5]
    scripts = workspace_root / "system" / "scripts"
    scripts.mkdir(parents=True)
    shutil.copy(repo_root / UPDATE_DISPATCHER_CRON_SCRIPT, scripts)
    library = workspace_root / "system" / "libs" / "workspace_update_control"
    library.mkdir(parents=True)
    (library / "src").symlink_to(
        repo_root / "system" / "libs" / "workspace_update_control" / "src",
        target_is_directory=True,
    )
    bin_dir = workspace_root.parent / "stub-bin"
    bin_dir.mkdir()
    (bin_dir / "cron").write_text("#!/bin/sh\nexit 0\n")
    (bin_dir / "cron").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.chdir(workspace_root)


def test_the_update_dispatchers_cron_entry_is_written_at_boot_under_its_one_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A workspace no client has armed or started an update in has no line yet, so until the boot
    # writes it nothing there runs the dispatcher that arms the workspace's own updates.
    workspace_root = tmp_path / "workspace"
    _stage_the_update_dispatchers_entry(workspace_root, monkeypatch)
    target = tmp_path / "etc-cron-d"
    target.mkdir()

    _write_update_dispatcher_cron_entry(target_dir=target)
    _install_runtime_cron_entries(target_dir=target)

    assert [entry.name for entry in target.iterdir()] == ["update-self-dispatch"]
    entry = (target / "update-self-dispatch").read_text()
    assert (
        f"cd {workspace_root.resolve()} && python3 system/scripts/update_dispatcher_tick.py"
        in entry
    )
    # The durable copy is the one the routes write, so a later boot installs the same line again.
    assert (RUNTIME_CRON_DIR / "update-self-dispatch").read_text() == entry


def test_the_update_dispatchers_cron_entry_tolerates_a_tree_without_its_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # This runs on the path to supervisord; a boot that reaches the services is worth more than
    # the line.
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "etc-cron-d"
    target.mkdir()

    _write_update_dispatcher_cron_entry(target_dir=target)

    assert list(target.iterdir()) == []


# _remove_retired_registrations


_REGISTRY_WITH_RETIRED_ROWS = (
    '[[apps]]\nname = "chat"\nurl = "http://localhost:8010"\n\n'
    '[[apps]]\nname = "owner-exec"\nurl = "http://127.0.0.1:8793"\ninternal = true\n\n'
    '[[apps]]\nname = "vm-exec"\nurl = "http://127.0.0.1:8794"\ninternal = true\n\n'
    '[[apps]]\nname = "files"\nurl = "http://localhost:8300"\n'
)


def _stage_the_registration_entry(
    workspace_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Lay the real registration entry and its library out under ``workspace_root`` as the template holds
    them, and make it the working directory."""
    repo_root = Path(__file__).resolve().parents[5]
    scripts = workspace_root / "system" / "scripts"
    scripts.mkdir(parents=True)
    shutil.copy(repo_root / APP_REGISTRATION_SCRIPT, scripts)
    library = workspace_root / "system" / "libs" / "app_registration"
    library.mkdir(parents=True)
    (library / "src").symlink_to(
        repo_root / "system" / "libs" / "app_registration" / "src",
        target_is_directory=True,
    )
    monkeypatch.delenv("MINDS_APPS_FILE", raising=False)
    monkeypatch.chdir(workspace_root)


def _registered_names() -> list[str]:
    registry = tomllib.loads((STATE_DIR / "apps.toml").read_text())
    return [row["name"] for row in registry["apps"]]


def test_the_boot_removes_the_rows_and_state_of_the_retired_programs_and_leaves_the_rest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A workspace updated from a release that ran the owner-exec daemon still holds its row and its
    # rendered configuration, and one from before that the VM exec service's row; no program of
    # this release registers either, so nothing else would take them out.
    _stage_the_registration_entry(tmp_path, monkeypatch)
    STATE_DIR.mkdir(parents=True)
    (STATE_DIR / "apps.toml").write_text(_REGISTRY_WITH_RETIRED_ROWS)
    for state_file in RETIRED_STATE_FILES:
        state_file.write_text('role = "inner"\n')

    _remove_retired_registrations()

    assert _registered_names() == ["chat", "files"]
    assert [state_file.exists() for state_file in RETIRED_STATE_FILES] == [False]

    # Every later boot runs it again over a registry that holds none of them.
    registry_after_the_first_boot = (STATE_DIR / "apps.toml").read_text()
    _remove_retired_registrations()

    assert (STATE_DIR / "apps.toml").read_text() == registry_after_the_first_boot


def test_the_boot_removes_nothing_from_a_workspace_that_never_held_a_retired_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stage_the_registration_entry(tmp_path, monkeypatch)
    STATE_DIR.mkdir(parents=True)
    registry = '[[apps]]\nname = "chat"\nurl = "http://localhost:8010"\n'
    (STATE_DIR / "apps.toml").write_text(registry)

    _remove_retired_registrations()

    assert (STATE_DIR / "apps.toml").read_text() == registry


def test_the_boot_reaches_supervisord_when_the_retired_rows_cannot_be_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # No registration entry in this tree, so each removal fails; the rows stay and the boot goes on.
    monkeypatch.chdir(tmp_path)
    STATE_DIR.mkdir(parents=True)
    (STATE_DIR / "apps.toml").write_text(_REGISTRY_WITH_RETIRED_ROWS)
    warnings: list[str] = []
    sink_id = logger.add(warnings.append, level="WARNING", format="{message}")
    try:
        _remove_retired_registrations()
    finally:
        logger.remove(sink_id)

    assert (STATE_DIR / "apps.toml").read_text() == _REGISTRY_WITH_RETIRED_ROWS
    assert [line.split(" (exit")[0] for line in warnings] == [
        "Could not remove the registry row of owner-exec",
        "Could not remove the registry row of vm-exec",
    ]


# _converge_machine_origin_registration


@pytest.mark.parametrize(
    ("gateway", "expected"),
    [
        # A machine's doorway, on the docker bridge.
        ("http://host.docker.internal:1989", "http://host.docker.internal:1990"),
        # The doorway of the user's own computer, through a tunnel to this container's loopback.
        ("http://127.0.0.1:1989", "http://127.0.0.1:1990"),
        ("http://127.0.0.1:1989/", "http://127.0.0.1:1990"),
        ("http://[::1]:1989", "http://[::1]:1990"),
        ("", None),
        ("   ", None),
        # No scheme, so no host to read.
        ("host.docker.internal:1989", None),
        ("http://[not-an-address", None),
    ],
)
def test_the_machine_origin_is_the_signed_listeners_port_on_the_gateways_host(
    gateway: str, expected: str | None
) -> None:
    assert machine_origin_url({"LATCHKEY_GATEWAY": gateway}) == expected
    assert machine_origin_url({}) is None


def _registered_rows() -> list[dict[str, object]]:
    return tomllib.loads((STATE_DIR / "apps.toml").read_text()).get("apps", [])


@pytest.mark.parametrize(
    ("gateway", "expected_url"),
    [
        ("http://host.docker.internal:1989", "http://host.docker.internal:1990"),
        ("http://127.0.0.1:1989", "http://127.0.0.1:1990"),
    ],
)
def test_the_boot_registers_the_machine_origin_where_the_environment_names_a_gateway(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, gateway: str, expected_url: str
) -> None:
    monkeypatch.delenv("MINDS_APPS_FILE", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LATCHKEY_GATEWAY", gateway)
    STATE_DIR.mkdir(parents=True)
    (STATE_DIR / "apps.toml").write_text(
        '[[apps]]\nname = "chat"\nurl = "http://localhost:8010"\nlabel = "chat-aaaa1111"\n'
    )

    _converge_machine_origin_registration()

    chat, machine = _registered_rows()
    assert chat == {
        "name": "chat",
        "url": "http://localhost:8010",
        "label": "chat-aaaa1111",
    }
    assert machine == {
        "name": "machine",
        "url": expected_url,
        "label": machine["label"],
        "internal": True,
    }
    assert re.fullmatch(r"machine-[a-z0-9]{8}", str(machine["label"]))

    # Every later boot writes the same row under the label it has.
    registry_after_the_first_boot = (STATE_DIR / "apps.toml").read_text()
    _converge_machine_origin_registration()

    assert (STATE_DIR / "apps.toml").read_text() == registry_after_the_first_boot


def test_the_boot_moves_the_machine_origin_with_the_gateway_and_keeps_its_label(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MINDS_APPS_FILE", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LATCHKEY_GATEWAY", "http://127.0.0.1:1989")
    _converge_machine_origin_registration()
    (on_the_users_computer,) = _registered_rows()

    monkeypatch.setenv("LATCHKEY_GATEWAY", "http://host.docker.internal:1989")
    _converge_machine_origin_registration()

    assert _registered_rows() == [
        {**on_the_users_computer, "url": "http://host.docker.internal:1990"}
    ]


@pytest.mark.parametrize("gateway", [None, "", "host.docker.internal:1989"])
def test_the_boot_registers_no_machine_origin_where_the_environment_names_no_gateway(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, gateway: str | None
) -> None:
    monkeypatch.delenv("MINDS_APPS_FILE", raising=False)
    monkeypatch.chdir(tmp_path)
    if gateway is None:
        monkeypatch.delenv("LATCHKEY_GATEWAY", raising=False)
    else:
        monkeypatch.setenv("LATCHKEY_GATEWAY", gateway)
    STATE_DIR.mkdir(parents=True)
    registry = '[[apps]]\nname = "chat"\nurl = "http://localhost:8010"\n'
    (STATE_DIR / "apps.toml").write_text(registry)

    _converge_machine_origin_registration()

    assert (STATE_DIR / "apps.toml").read_text() == registry


def test_the_boot_removes_the_machine_origin_an_earlier_boot_registered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MINDS_APPS_FILE", raising=False)
    monkeypatch.chdir(tmp_path)
    STATE_DIR.mkdir(parents=True)
    (STATE_DIR / "apps.toml").write_text(
        '[[apps]]\nname = "chat"\nurl = "http://localhost:8010"\n'
    )
    monkeypatch.setenv("LATCHKEY_GATEWAY", "http://host.docker.internal:1989")
    _converge_machine_origin_registration()
    assert [row["name"] for row in _registered_rows()] == ["chat", "machine"]

    monkeypatch.delenv("LATCHKEY_GATEWAY")
    _converge_machine_origin_registration()

    assert _registered_rows() == [{"name": "chat", "url": "http://localhost:8010"}]


def test_the_boot_reaches_supervisord_when_the_machine_origin_cannot_be_registered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MINDS_APPS_FILE", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LATCHKEY_GATEWAY", "http://host.docker.internal:1989")
    STATE_DIR.mkdir(parents=True)
    unreadable = "this is = not toml ["
    (STATE_DIR / "apps.toml").write_text(unreadable)
    warnings: list[str] = []
    sink_id = logger.add(warnings.append, level="WARNING", format="{message}")
    try:
        _converge_machine_origin_registration()
    finally:
        logger.remove(sink_id)

    assert (STATE_DIR / "apps.toml").read_text() == unreadable
    (warning,) = warnings
    assert warning.startswith("Could not write the registry row of the machine origin")


# _supervisord_environment


def _write_executable(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n")
    path.chmod(0o755)


def test_supervisords_programs_resolve_bare_entry_points_in_the_workspace_venv(
    tmp_path: Path,
) -> None:
    venv = tmp_path / "workspace" / ".venv"
    tool_bin = tmp_path / "root" / ".local" / "bin"
    # A user-built app exists only as the venv's console script; a built-in one
    # also has a tool copy on the inherited PATH.
    _write_executable(venv / "bin" / "user-app")
    _write_executable(venv / "bin" / "chat-app")
    _write_executable(tool_bin / "chat-app")
    _write_executable(tool_bin / "uv")

    environment = _supervisord_environment(
        {"PATH": str(tool_bin), "MNGR_HOST_DIR": "/home/user/.mngr"}, venv
    )

    path = environment["PATH"]
    assert shutil.which("user-app", path=path) == str(venv / "bin" / "user-app")
    assert shutil.which("chat-app", path=path) == str(venv / "bin" / "chat-app")
    assert shutil.which("uv", path=path) == str(tool_bin / "uv")
    assert environment["VIRTUAL_ENV"] == str(venv)
    assert environment["MNGR_HOST_DIR"] == "/home/user/.mngr"


# _apply_container_timezone


def _make_zoneinfo_tree(tmp_path: Path) -> Path:
    """Build a fake zoneinfo dir with a single America/New_York zone file."""
    zoneinfo = tmp_path / "zoneinfo"
    (zoneinfo / "America").mkdir(parents=True)
    (zoneinfo / "America" / "New_York").write_bytes(b"TZif-fake")
    return zoneinfo


def test_apply_container_timezone_symlinks_and_writes_name(tmp_path: Path) -> None:
    zoneinfo = _make_zoneinfo_tree(tmp_path)
    etc = tmp_path / "etc"
    etc.mkdir()
    localtime = etc / "localtime"
    timezone_file = etc / "timezone"

    assert _apply_container_timezone(
        "America/New_York",
        zoneinfo_dir=zoneinfo,
        localtime_path=localtime,
        timezone_path=timezone_file,
    )

    assert localtime.is_symlink()
    assert Path(os.readlink(localtime)) == zoneinfo / "America" / "New_York"
    assert timezone_file.read_text() == "America/New_York\n"


def test_apply_container_timezone_replaces_existing_localtime(tmp_path: Path) -> None:
    """The common container case: /etc/localtime already exists (a regular file
    baked into the image) and must be atomically replaced by the symlink."""
    zoneinfo = _make_zoneinfo_tree(tmp_path)
    etc = tmp_path / "etc"
    etc.mkdir()
    localtime = etc / "localtime"
    localtime.write_bytes(b"stale UTC zone data")
    timezone_file = etc / "timezone"

    assert _apply_container_timezone(
        "America/New_York",
        zoneinfo_dir=zoneinfo,
        localtime_path=localtime,
        timezone_path=timezone_file,
    )
    assert localtime.is_symlink()
    assert Path(os.readlink(localtime)) == zoneinfo / "America" / "New_York"


@pytest.mark.parametrize(
    "bad_name",
    [
        "",
        "../../etc",
        "America/../../etc/passwd",
        "America/New York",
        "UTC;rm -rf /",
        "/America/New_York",
        "America/",
    ],
)
def test_apply_container_timezone_rejects_malformed_names(
    tmp_path: Path, bad_name: str
) -> None:
    zoneinfo = _make_zoneinfo_tree(tmp_path)
    etc = tmp_path / "etc"
    etc.mkdir()
    localtime = etc / "localtime"

    assert not _apply_container_timezone(
        bad_name,
        zoneinfo_dir=zoneinfo,
        localtime_path=localtime,
        timezone_path=etc / "timezone",
    )
    assert not localtime.exists()


def test_apply_container_timezone_rejects_unknown_zone(tmp_path: Path) -> None:
    """A well-formed name whose zoneinfo file does not exist is rejected."""
    zoneinfo = _make_zoneinfo_tree(tmp_path)
    etc = tmp_path / "etc"
    etc.mkdir()
    localtime = etc / "localtime"

    assert not _apply_container_timezone(
        "Mars/Olympus_Mons",
        zoneinfo_dir=zoneinfo,
        localtime_path=localtime,
        timezone_path=etc / "timezone",
    )
    assert not localtime.exists()


def test_apply_container_timezone_tolerates_oserror(tmp_path: Path) -> None:
    """A failing filesystem write (here: parent dir absent) returns False
    instead of raising -- bootstrap must never die on the timezone step."""
    zoneinfo = _make_zoneinfo_tree(tmp_path)
    missing_dir = tmp_path / "does-not-exist"

    assert not _apply_container_timezone(
        "America/New_York",
        zoneinfo_dir=zoneinfo,
        localtime_path=missing_dir / "localtime",
        timezone_path=missing_dir / "timezone",
    )


# _set_container_timezone


def _set_timezone_in(
    tmp_path: Path, timezone_file_content: str | None
) -> tuple[Path, Path]:
    """Run _set_container_timezone against tmp paths; return (localtime, timezone file).

    ``timezone_file_content`` is what the creating client wrote to
    ``data/.state/user_timezone`` (None leaves the file as it is, absent on the
    first call). Repeat calls on one ``tmp_path`` share the file, like
    successive boots.
    """
    zoneinfo = tmp_path / "zoneinfo"
    if not zoneinfo.exists():
        _make_zoneinfo_tree(tmp_path)
    etc = tmp_path / "etc"
    etc.mkdir(exist_ok=True)
    timezone_file = tmp_path / "data" / ".state" / "user_timezone"
    if timezone_file_content is not None:
        timezone_file.parent.mkdir(parents=True, exist_ok=True)
        timezone_file.write_text(timezone_file_content)
    _set_container_timezone(
        timezone_file_path=timezone_file,
        zoneinfo_dir=zoneinfo,
        localtime_path=etc / "localtime",
        timezone_path=etc / "timezone",
    )
    return etc / "localtime", timezone_file


def test_set_container_timezone_applies_the_zone_the_file_names(tmp_path: Path) -> None:
    localtime, _ = _set_timezone_in(tmp_path, "America/New_York\n")

    assert Path(os.readlink(localtime)).name == "New_York"


def test_set_container_timezone_reapplies_on_a_fresh_rootfs(tmp_path: Path) -> None:
    # A recreated container loses /etc/localtime; the next boot must land back
    # on the user's zone rather than the image's UTC.
    localtime, _ = _set_timezone_in(tmp_path, "America/New_York\n")
    localtime.unlink()

    _set_timezone_in(tmp_path, None)

    assert Path(os.readlink(localtime)).name == "New_York"


def test_set_container_timezone_leaves_the_image_zone_with_nothing_to_apply(
    tmp_path: Path,
) -> None:
    localtime, timezone_file = _set_timezone_in(tmp_path, None)
    assert not localtime.exists()
    assert not timezone_file.exists()


def test_set_container_timezone_leaves_the_image_zone_on_an_unusable_name(
    tmp_path: Path,
) -> None:
    localtime, _ = _set_timezone_in(tmp_path, "Mars/Olympus_Mons\n")

    assert not localtime.exists()


def test_set_container_timezone_tolerates_a_non_utf8_file(tmp_path: Path) -> None:
    timezone_file = tmp_path / "data" / ".state" / "user_timezone"
    timezone_file.parent.mkdir(parents=True)
    timezone_file.write_bytes(b"\xff\xfe")

    localtime, _ = _set_timezone_in(tmp_path, None)

    assert not localtime.exists()


# _apply_initial_data


def _stage_the_initial_data_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, uv_script: str
) -> Path:
    """Make ``tmp_path`` the workspace root a boot runs from, with a host dir beside its data and a stand-in ``uv``
    first on PATH, followed by the bin dir of the venv this suite runs from; answers the host dir."""
    bin_dir = tmp_path / "stub-bin"
    bin_dir.mkdir()
    (bin_dir / "uv").write_text(uv_script)
    (bin_dir / "uv").chmod(0o755)
    venv_bin = Path(sys.executable).parent
    monkeypatch.setenv(
        "PATH",
        os.pathsep.join([str(bin_dir), str(venv_bin), os.environ.get("PATH", "")]),
    )
    host_dir = tmp_path / "host-dir"
    host_dir.mkdir()
    monkeypatch.setenv("MNGR_HOST_DIR", str(host_dir))
    monkeypatch.chdir(tmp_path)
    return host_dir


# ``uv run --no-sync <entry>`` as the venv this suite runs from resolves it: the entry itself.
_UV_RUNNING_THE_ENTRY = '#!/bin/sh\nshift 2\nexec "$@"\n'


def test_the_boot_applies_the_initial_data_a_machine_long_past_its_first_boot_was_handed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A pool host's first boot was its bake. Its document arrives when it is adopted, and the
    # boot that follows applies it before it sets the clock, so the zone it names is in force
    # from that boot on.
    host_dir = _stage_the_initial_data_entry(
        tmp_path, monkeypatch, _UV_RUNNING_THE_ENTRY
    )
    MAIN_BRANCH_SIGNAL.parent.mkdir(parents=True)
    MAIN_BRANCH_SIGNAL.touch()
    document = host_dir / "initial_data.json"
    document.write_text(
        json.dumps({"schema": 1, "timezone": {"zone": "America/New_York"}})
    )

    _apply_initial_data()
    localtime, timezone_file = _set_timezone_in(tmp_path, None)

    assert timezone_file.read_text() == "America/New_York\n"
    assert Path(os.readlink(localtime)).name == "New_York"
    assert not document.exists()
    assert (
        json.loads((tmp_path / "data/.state/initial_data/state.json").read_text())[
            "state"
        ]
        == "APPLIED"
    )

    # A later boot finds no document, and leaves what the owner has changed since alone.
    timezone_file.write_text("UTC\n")
    _apply_initial_data()

    assert timezone_file.read_text() == "UTC\n"


def test_the_document_the_boot_looks_for_is_the_one_the_initial_data_entry_applies() -> (
    None
):
    assert INITIAL_DATA_FILE_NAME == initial_data_apply.INITIAL_DATA_FILE_NAME


def test_the_boot_that_finds_the_creators_initial_data_holds_other_programs_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host_dir = _stage_the_initial_data_entry(
        tmp_path, monkeypatch, _UV_RUNNING_THE_ENTRY
    )
    (host_dir / INITIAL_DATA_FILE_NAME).write_text(json.dumps({"schema": 1}))
    hold_path = tmp_path / "run" / "first-page-hold"

    _hold_other_programs_on_a_creations_boot(hold_path, _is_creation_boot())
    _apply_initial_data()

    # The entry deleted the document, and the mark the boot set before it is what the programs read.
    assert not (host_dir / INITIAL_DATA_FILE_NAME).exists()
    assert first_page_hold.read_hold_end(hold_path) is not None


def test_a_boot_with_no_initial_data_holds_nothing_back_though_an_earlier_boot_did(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stage_the_initial_data_entry(tmp_path, monkeypatch, _UV_RUNNING_THE_ENTRY)
    hold_path = tmp_path / "run" / "first-page-hold"
    first_page_hold.begin_hold(hold_path)

    _hold_other_programs_on_a_creations_boot(hold_path, _is_creation_boot())

    assert first_page_hold.read_hold_end(hold_path) is None


def test_a_boot_that_cannot_tell_its_host_directory_holds_nothing_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MNGR_HOST_DIR", raising=False)
    hold_path = tmp_path / "first-page-hold"
    first_page_hold.begin_hold(hold_path)

    _hold_other_programs_on_a_creations_boot(hold_path, _is_creation_boot())

    assert first_page_hold.read_hold_end(hold_path) is None


@pytest.mark.parametrize(
    ("is_creation_boot", "expected_warning"),
    [(True, "could not be set"), (False, "could not be cleared")],
    ids=["a_creations_boot", "any_other_boot"],
)
def test_the_boot_goes_on_when_the_first_pages_hold_cannot_be_marked_or_cleared(
    tmp_path: Path, is_creation_boot: bool, expected_warning: str
) -> None:
    a_file_where_a_directory_is_needed = tmp_path / "not-a-directory"
    a_file_where_a_directory_is_needed.write_text("")

    warnings: list[str] = []
    sink = logger.add(lambda message: warnings.append(str(message)), level="WARNING")
    try:
        _hold_other_programs_on_a_creations_boot(
            a_file_where_a_directory_is_needed / "first-page-hold", is_creation_boot
        )
    finally:
        logger.remove(sink)

    assert len(warnings) == 1
    assert expected_warning in warnings[0]


def test_the_boot_goes_on_when_the_initial_data_cannot_be_applied(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host_dir = _stage_the_initial_data_entry(
        tmp_path, monkeypatch, "#!/bin/sh\necho broken venv >&2\nexit 1\n"
    )
    document = host_dir / "initial_data.json"
    document.write_text('{"schema": 1}')
    errors: list[str] = []
    sink = logger.add(lambda message: errors.append(str(message)), level="ERROR")
    try:
        _apply_initial_data()

        # An entry that cannot even be started is no different.
        monkeypatch.setenv("PATH", str(tmp_path / "no-such-dir"))
        _apply_initial_data()
    finally:
        logger.remove(sink)

    # Left where it is, for the boot that can apply it.
    assert document.exists()
    assert len(errors) == 2
    assert "broken venv" in errors[0]


def test_the_boot_goes_on_when_applying_the_initial_data_runs_out_of_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The stand-in becomes the sleeping process, so ending it closes the output the boot reads.
    host_dir = _stage_the_initial_data_entry(
        tmp_path, monkeypatch, "#!/bin/sh\nexec sleep 30\n"
    )
    document = host_dir / "initial_data.json"
    document.write_text('{"schema": 1}')
    errors: list[str] = []
    sink = logger.add(lambda message: errors.append(str(message)), level="ERROR")
    try:
        _apply_initial_data(timeout_seconds=0.2)
    finally:
        logger.remove(sink)

    assert document.exists()
    assert len(errors) == 1
    assert "timed out after 0.2 seconds" in errors[0]
    assert "continuing boot" in errors[0]


# _recover_interrupted_update


def _clear_marker_on_recover(cmd: list[str]) -> None:
    """Model the recovery script clearing the marker on a successful rollback --
    the signal the bootstrap reads as "a rollback really happened", as opposed to
    the guard declining."""
    if "recover" in cmd:
        UPDATE_APPLY_MARKER.unlink()


def _write_apply_marker(dri_agent: str = "the-lead") -> None:
    UPDATE_APPLY_MARKER.parent.mkdir(parents=True, exist_ok=True)
    UPDATE_APPLY_MARKER.write_text(
        json.dumps({"dri_agent": dri_agent, "phase": "merged"})
    )


def test_read_update_marker_dri_agent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    assert _read_update_marker_dri_agent() == ""  # no marker
    _write_apply_marker("agent-omega")
    assert _read_update_marker_dri_agent() == "agent-omega"
    UPDATE_APPLY_MARKER.write_text("not json {")
    assert _read_update_marker_dri_agent() == ""  # corrupt marker degrades
    # A write torn mid-multibyte -- the failure mode an interrupted apply
    # actually produces -- must degrade too, not raise out of boot.
    UPDATE_APPLY_MARKER.write_bytes(b'{"dri_agent": "\xff\xfe')
    assert _read_update_marker_dri_agent() == ""
    # Well-formed JSON of the wrong shape degrades the same way.
    UPDATE_APPLY_MARKER.write_text(json.dumps([{"dri_agent": "agent-omega"}]))
    assert _read_update_marker_dri_agent() == ""
    UPDATE_APPLY_MARKER.write_text(json.dumps({"dri_agent": 7}))
    assert _read_update_marker_dri_agent() == ""
    # An apply driven outside an agent records no name; that is not corruption.
    UPDATE_APPLY_MARKER.write_text(json.dumps({"dri_agent": ""}))
    assert _read_update_marker_dri_agent() == ""


def test_recover_skips_entirely_without_a_marker(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    stub = _StubSubprocess()
    monkeypatch.setattr("bootstrap.manager.subprocess.run", stub.run)

    assert _recover_interrupted_update() == ""

    assert stub.calls == []


def test_recover_rolls_back_and_names_the_dri_agent_to_wake(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    _write_apply_marker("agent-omega")
    stub = _StubSubprocess()
    # A successful recovery clears the marker; that clearing is what tells the
    # bootstrap a rollback really happened (vs the guard's silent no-op).
    stub.on_command = _clear_marker_on_recover
    monkeypatch.setattr("bootstrap.manager.subprocess.run", stub.run)

    dri_agent = _recover_interrupted_update()

    recover_call = stub.calls[0]
    assert recover_call[:2] == ["python3", str(UPDATE_APPLY_SCRIPT)]
    assert "recover" in recover_call
    # The boot path: disk state only, with the script's own staleness guard.
    assert "--no-restart" in recover_call
    assert "--if-stale" in recover_call
    assert stub.kwargs[0].get("timeout") == _UPDATE_RECOVER_TIMEOUT_SECONDS
    # The agent is named back to main(), not started here: starting it would
    # race _sync_workspace_venv, which runs after this.
    assert dri_agent == "agent-omega"
    assert len(stub.calls) == 1


def test_wake_starts_the_agent_and_hands_it_the_finding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stub = _StubSubprocess()
    monkeypatch.setattr("bootstrap.manager.subprocess.run", stub.run)

    _wake_update_dri_agent("agent-omega")

    assert stub.calls[0] == ["mngr", "start", "agent-omega"]
    assert stub.calls[1][:3] == ["mngr", "message", "agent-omega"]
    for argv in stub.calls:
        assert_mngr_argv_valid(argv)
    # Both gate boot, so neither may hang forever.
    assert [kwargs.get("timeout") for kwargs in stub.kwargs] == [
        _DRI_WAKE_TIMEOUT_SECONDS,
        _DRI_WAKE_TIMEOUT_SECONDS,
    ]


def test_wake_survives_an_unrunnable_mngr_so_boot_continues(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # `mngr` missing is a live possibility on this path -- an apply interrupted
    # mid `uv tool install` of the mngr tool is exactly why the recovery
    # runs. main() does not wrap this call, so an escaping FileNotFoundError
    # would kill bootstrap before supervisord starts and boot the container
    # with no services at all.
    stub = _StubSubprocess()
    stub.raise_on = {"start": FileNotFoundError("mngr")}
    monkeypatch.setattr("bootstrap.manager.subprocess.run", stub.run)

    _wake_update_dri_agent("agent-omega")

    assert stub.calls == [["mngr", "start", "agent-omega"]]


def test_wake_skips_the_message_when_the_start_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stub = _StubSubprocess(returncode=1)
    monkeypatch.setattr("bootstrap.manager.subprocess.run", stub.run)

    _wake_update_dri_agent("agent-omega")

    assert stub.calls == [["mngr", "start", "agent-omega"]]


def test_recover_names_nobody_when_the_guard_noops(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # The marker surviving the recover call means the guard declined to act
    # (e.g. the apply is live again); nothing was rolled back, so nobody is
    # messaged about a rollback.
    monkeypatch.chdir(tmp_path)
    _write_apply_marker("agent-omega")
    stub = _StubSubprocess()
    monkeypatch.setattr("bootstrap.manager.subprocess.run", stub.run)

    assert _recover_interrupted_update() == ""

    assert len(stub.calls) == 1  # only the recover invocation, no mngr calls


def test_recover_names_nobody_when_the_rollback_itself_failed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    _write_apply_marker("agent-omega")
    stub = _StubSubprocess()
    stub.raise_on = {"recover": OSError("no python3")}
    monkeypatch.setattr("bootstrap.manager.subprocess.run", stub.run)

    # Boot continues even though the recovery could not run at all.
    assert _recover_interrupted_update() == ""


def test_recover_failure_does_not_wake_or_raise(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    _write_apply_marker("agent-omega")
    stub = _StubSubprocess(returncode=1)
    monkeypatch.setattr("bootstrap.manager.subprocess.run", stub.run)

    # Must not raise: boot continues regardless, and nobody is woken.
    assert _recover_interrupted_update() == ""

    assert len(stub.calls) == 1


def test_a_partial_restore_at_boot_is_an_error_that_still_wakes_the_dri_agent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Exit 3: the tree is rolled back, the marker is gone, but a snapshot
    # could not be put back and the services are about to boot over that
    # mismatch. That is the state most in need of a person, so it is logged
    # as an error (a clean rollback is a warning) and the agent is still named.
    monkeypatch.chdir(tmp_path)
    _write_apply_marker("agent-omega")
    stub = _StubSubprocess(returncode=UPDATE_RECOVER_EXIT_EMERGENCY)
    stub.on_command = _clear_marker_on_recover
    monkeypatch.setattr("bootstrap.manager.subprocess.run", stub.run)
    errors: list[str] = []
    sink = logger.add(lambda message: errors.append(str(message)), level="ERROR")
    try:
        dri_agent = _recover_interrupted_update()
    finally:
        logger.remove(sink)

    assert dri_agent == "agent-omega"
    assert len(stub.calls) == 1
    assert any("could not put the pre-apply state back" in line for line in errors)


def _agent_state_dir(tmp_path: Path) -> Path:
    """Where a boot prepared by ``_prepare_boot`` records its step events."""
    return tmp_path / "agent-state"


def _first_page_hold_path(tmp_path: Path) -> Path:
    """Where a boot prepared by ``_prepare_boot`` marks the first page's hold."""
    return tmp_path / "run" / "first-page-hold"


def _prepare_boot(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> _StubSubprocess:
    """A ``main()`` run that touches nothing real: an ephemeral cwd holding an apply
    marker for agent-omega, a subprocess stub that models the rollback clearing it, and
    the steps that touch the host stubbed out. ``_exec_supervisord`` is left to the caller,
    since each test watches it differently."""
    # chdir into tmp_path so the marker and signal files land somewhere
    # ephemeral; MNGR_AGENT_WORK_DIR is unset so the git-identity and
    # main-branch steps short-circuit; MNGR_AGENT_STATE_DIR points into tmp_path
    # so the boot's step events never land in the state dir of the agent
    # running this suite.
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("MNGR_AGENT_WORK_DIR", raising=False)
    monkeypatch.setenv("MNGR_AGENT_STATE_DIR", str(_agent_state_dir(tmp_path)))
    _write_apply_marker("agent-omega")
    stub = _StubSubprocess()
    stub.on_command = _clear_marker_on_recover
    monkeypatch.setattr("bootstrap.manager.subprocess.run", stub.run)
    for name in (
        "_migrate_legacy_claude_state_best_effort",
        "_migrate_legacy_minds_state_best_effort",
        "_write_update_recovery_cron_entry",
        "_write_routines_tick_cron_entry",
        "_ensure_supervisor_log_dir",
    ):
        monkeypatch.setattr(f"bootstrap.manager.{name}", lambda: None)
    monkeypatch.delenv("LATCHKEY_GATEWAY", raising=False)
    monkeypatch.setattr(
        "bootstrap.manager.first_page_hold.HOLD_PATH", _first_page_hold_path(tmp_path)
    )
    return stub


def _boot_with_or_without_the_creators_document(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, is_creation_boot: bool
) -> tuple[_StubSubprocess, Path]:
    """Run ``main()`` from ``_prepare_boot``, with the creator's document in the host dir when ``is_creation_boot``;
    answers the stub and where the document was."""
    stub = _prepare_boot(monkeypatch, tmp_path)
    monkeypatch.setattr("bootstrap.manager._exec_supervisord", lambda: None)
    host_dir = tmp_path / "host-dir"
    host_dir.mkdir()
    monkeypatch.setenv("MNGR_HOST_DIR", str(host_dir))
    document = host_dir / INITIAL_DATA_FILE_NAME
    if is_creation_boot:
        document.write_text(json.dumps({"schema": 1}))

    def run_the_boots_commands(cmd: list[str]) -> None:
        _clear_marker_on_recover(cmd)
        # The entry deletes the document it applied, and the document is the only sign of a creation's boot.
        if "apply-initial-data" in cmd:
            document.unlink(missing_ok=True)

    stub.on_command = run_the_boots_commands

    main()

    return stub, document


def test_main_marks_the_first_pages_hold_before_the_initial_data_entry_deletes_the_creators_document(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _, document = _boot_with_or_without_the_creators_document(
        monkeypatch, tmp_path, is_creation_boot=True
    )

    assert not document.exists()
    assert first_page_hold.read_hold_end(_first_page_hold_path(tmp_path)) is not None


_CARETAKER_HANDED_OVER = ["uv", "run", "--no-sync", "caretaker", "handed-over"]


@pytest.mark.parametrize(
    "is_creation_boot",
    [True, False],
    ids=["the_boot_that_finds_the_creators_document", "any_other_boot"],
)
def test_main_restarts_the_caretakers_clock_only_on_the_boot_that_hands_the_workspace_over(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, is_creation_boot: bool
) -> None:
    # A pool host's routines ran at its bake, so the boot that finds its creator's document starts the
    # Caretaker's clock again, though the initial data entry has deleted that document by then.
    stub, _ = _boot_with_or_without_the_creators_document(
        monkeypatch, tmp_path, is_creation_boot
    )

    assert (_CARETAKER_HANDED_OVER in stub.calls) is is_creation_boot


def test_main_rolls_back_before_the_venv_sync_and_wakes_the_agent_after_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # The two orderings the boot path is built around: the rollback must run
    # before the venv converge (which has to converge against the restored
    # tree, not the half-applied one), and the DRI agent must be woken only
    # after it (a live agent's `uv run` would race the venv rewrite).
    stub = _prepare_boot(monkeypatch, tmp_path)
    monkeypatch.setattr("bootstrap.manager._exec_supervisord", lambda: None)

    main()

    recover_index = next(
        index for index, argv in enumerate(stub.calls) if "recover" in argv
    )
    sync_index = stub.calls.index(["uv", "sync", "--all-packages", "--frozen"])
    wake_index = stub.calls.index(["mngr", "start", "agent-omega"])
    assert recover_index < sync_index < wake_index


def test_main_registers_the_machine_origin_before_supervisord_starts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # The share gateway reads the registry as soon as supervisord starts it.
    _prepare_boot(monkeypatch, tmp_path)
    monkeypatch.delenv("MINDS_APPS_FILE", raising=False)
    monkeypatch.setenv("LATCHKEY_GATEWAY", "http://host.docker.internal:1989")
    rows_at_the_handoff: list[dict[str, object]] = []
    monkeypatch.setattr(
        "bootstrap.manager._exec_supervisord",
        lambda: rows_at_the_handoff.extend(_registered_rows()),
    )

    main()

    assert [(row["name"], row["url"]) for row in rows_at_the_handoff] == [
        ("machine", "http://host.docker.internal:1990")
    ]


def test_main_announces_each_boot_step_to_the_agent_events_in_order(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # The desktop that created the workspace tails these events to show the boot's
    # progress, so every step reports a start and a completion, in the order the
    # boot runs them, and the hand-off to supervisord is the last event.
    _prepare_boot(monkeypatch, tmp_path)
    monkeypatch.setattr("bootstrap.manager._exec_supervisord", lambda: None)

    main()

    lines = (
        (_agent_state_dir(tmp_path) / BOOTSTRAP_EVENTS_RELATIVE_PATH)
        .read_text()
        .splitlines()
    )
    events = [json.loads(line) for line in lines]
    assert all(event["source"] == "bootstrap" for event in events)
    assert all(
        re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{9}Z", event["timestamp"])
        for event in events
    )
    assert len({event["event_id"] for event in events}) == len(events)
    started = [
        event["step"]
        for event in events
        if event["type"] == BOOTSTRAP_STEP_STARTED_EVENT
    ]
    completed = [
        event["step"]
        for event in events
        if event["type"] == BOOTSTRAP_STEP_COMPLETED_EVENT
    ]
    assert started == [
        "migrate_claude_state",
        "configure_git",
        "recover_update",
        "initialize_main_branch",
        "sync_venv",
        # Before the clock is set, so a timezone the initial data carries is the one this boot applies.
        "apply_initial_data",
        "set_timezone",
        "converge_environment",
        "install_cron",
    ]
    assert completed == started
    assert all(
        "duration_seconds" in event
        for event in events
        if event["type"] == BOOTSTRAP_STEP_COMPLETED_EVENT
    )
    assert events[-1]["type"] == BOOTSTRAP_COMPLETED_EVENT
    assert [event["type"] for event in events[:2]] == [
        BOOTSTRAP_STEP_STARTED_EVENT,
        BOOTSTRAP_STEP_COMPLETED_EVENT,
    ]


def test_main_runs_the_migrations_after_the_recovery_guard_and_before_the_tick_entry(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # The cron migration rewrites what data/.state/cron.d holds, so it runs before the tick entry
    # and the runtime install lay down what is left, and after the guard, which a same-named
    # runtime entry may still override. The Caretaker's switch is settled before the tick can run
    # the routine.
    order: list[str] = []
    stub = _prepare_boot(monkeypatch, tmp_path)
    monkeypatch.setattr(
        "bootstrap.manager._write_update_recovery_cron_entry",
        lambda: order.append("guard"),
    )
    monkeypatch.setattr(
        "bootstrap.manager._write_routines_tick_cron_entry",
        lambda: order.append("tick"),
    )
    monkeypatch.setattr(
        "bootstrap.manager._install_runtime_cron_entries",
        lambda: order.append("runtime"),
    )
    clear_marker = stub.on_command

    def record_migration(cmd: list[str]) -> None:
        if clear_marker is not None:
            clear_marker(cmd)
        if cmd[-1] == "migrate-cron":
            order.append("migrate")
        if cmd[-1] == "reset-old-switch":
            order.append("switch")

    stub.on_command = record_migration
    monkeypatch.setattr("bootstrap.manager._exec_supervisord", lambda: None)

    main()

    migration = ["uv", "run", "--no-sync", "routines", "migrate-cron"]
    switch_reset = ["uv", "run", "--no-sync", "caretaker", "reset-old-switch"]
    assert order == ["guard", "migrate", "switch", "tick", "runtime"]
    # Each CLI's own INFO lines go to stderr; only its warnings belong in the boot log.
    for command, variable in (
        (migration, "ROUTINES_LOG_LEVEL"),
        (switch_reset, "CARETAKER_LOG_LEVEL"),
    ):
        environment = stub.kwargs[stub.calls.index(command)]["env"]
        assert isinstance(environment, dict)
        assert environment[variable] == "WARNING"


def test_main_boots_when_the_cron_migration_cannot_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # The venv may be mid-rebuild; the migration happens on the next boot and the boot still
    # reaches supervisord.
    stub = _prepare_boot(monkeypatch, tmp_path)
    stub.raise_on["migrate-cron"] = OSError("no routines yet")
    handed_off: list[bool] = []
    monkeypatch.setattr(
        "bootstrap.manager._exec_supervisord", lambda: handed_off.append(True)
    )

    main()

    assert handed_off == [True]


def test_a_cron_migration_that_fails_is_a_warning_in_its_own_words(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # The boot goes on without the migration; what the command said is what the boot log keeps.
    monkeypatch.chdir(tmp_path)
    stub = _StubSubprocess(returncode=1)
    stub.stderr = "a definition could not be written"
    monkeypatch.setattr("bootstrap.manager.subprocess.run", stub.run)
    warnings: list[str] = []
    sink = logger.add(lambda message: warnings.append(str(message)), level="WARNING")
    try:
        _migrate_cron_entries_to_routines()
    finally:
        logger.remove(sink)

    assert stub.calls == [["uv", "run", "--no-sync", "routines", "migrate-cron"]]
    assert any(
        "migration failed: a definition could not be written" in line
        for line in warnings
    )


def test_main_boots_without_an_agent_state_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # A bare dev run has no agent state dir: the boot runs exactly as before and records nothing.
    _prepare_boot(monkeypatch, tmp_path)
    monkeypatch.setattr("bootstrap.manager._exec_supervisord", lambda: None)
    monkeypatch.delenv("MNGR_AGENT_STATE_DIR", raising=False)

    main()

    assert not list(tmp_path.rglob("events.jsonl"))


def test_a_workspaces_first_boot_offers_it_the_tour(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # The work dir is set, so the main-branch step writes its signal in the same boot: the offer
    # has to be made before that signal exists.
    _prepare_boot(monkeypatch, tmp_path)
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path / "work"))
    monkeypatch.setattr("bootstrap.manager._exec_supervisord", lambda: None)

    main()

    assert (tmp_path / "data/.state/workspace_main_branch_initialized").exists()
    assert (tmp_path / "data/.state/system_interface/offer_tour").exists()


def test_a_workspaces_first_boot_has_its_owners_first_arrival_logged(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _prepare_boot(monkeypatch, tmp_path)
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path / "work"))
    monkeypatch.setattr("bootstrap.manager._exec_supervisord", lambda: None)

    main()

    assert (tmp_path / "data/.state/system_interface/log_owner_arrival").exists()


def test_a_workspaces_first_boot_owes_it_a_welcome_chat(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _prepare_boot(monkeypatch, tmp_path)
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path / "work"))
    monkeypatch.setattr("bootstrap.manager._exec_supervisord", lambda: None)

    main()

    assert (tmp_path / "data/.state/chat/owes_welcome_chat").exists()


@pytest.mark.parametrize(
    "first_boot_signal", ["workspace_main_branch_initialized", "initial_chat_created"]
)
def test_a_workspace_that_booted_before_is_owed_no_welcome_chat(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, first_boot_signal: str
) -> None:
    # An existing workspace that takes this build in an update has its chats already.
    _prepare_boot(monkeypatch, tmp_path)
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path / "work"))
    (tmp_path / "data/.state" / first_boot_signal).touch()
    monkeypatch.setattr("bootstrap.manager._exec_supervisord", lambda: None)

    main()

    assert not (tmp_path / "data/.state/chat/owes_welcome_chat").exists()


@pytest.mark.parametrize(
    "first_boot_signal", ["workspace_main_branch_initialized", "initial_chat_created"]
)
def test_a_workspace_that_booted_before_is_never_offered_the_tour(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, first_boot_signal: str
) -> None:
    # An existing workspace booting into a build that has the tour, whichever build first booted it.
    _prepare_boot(monkeypatch, tmp_path)
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path / "work"))
    (tmp_path / "data/.state" / first_boot_signal).touch()
    monkeypatch.setattr("bootstrap.manager._exec_supervisord", lambda: None)

    main()

    assert not (tmp_path / "data/.state/system_interface/offer_tour").exists()


@pytest.mark.parametrize(
    "first_boot_signal", ["workspace_main_branch_initialized", "initial_chat_created"]
)
def test_a_workspace_that_booted_before_never_has_its_owners_arrival_logged(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, first_boot_signal: str
) -> None:
    # Its owner arrived long before this build: an arrival written now would date its onboarding wrong.
    _prepare_boot(monkeypatch, tmp_path)
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(tmp_path / "work"))
    (tmp_path / "data/.state" / first_boot_signal).touch()
    monkeypatch.setattr("bootstrap.manager._exec_supervisord", lambda: None)

    main()

    assert not (tmp_path / "data/.state/system_interface/log_owner_arrival").exists()


def test_recover_names_nobody_when_the_marker_recorded_no_agent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # An apply driven outside an agent records dri_agent="". The rollback still
    # happens; there is simply nobody to hand the finding to.
    monkeypatch.chdir(tmp_path)
    _write_apply_marker("")
    stub = _StubSubprocess()
    stub.on_command = _clear_marker_on_recover
    monkeypatch.setattr("bootstrap.manager.subprocess.run", stub.run)

    assert _recover_interrupted_update() == ""

    assert len(stub.calls) == 1  # the recover invocation, and no mngr calls
    assert not UPDATE_APPLY_MARKER.exists()


# _write_routines_tick_cron_entry


def test_routines_tick_cron_entry_is_rewritten_every_boot(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Like the recovery guard: /etc/cron.d does not survive container recreation, and a stale
    # entry from an older image has to be replaced rather than left alone.
    monkeypatch.delenv("MNGR_HOST_DIR", raising=False)
    target = tmp_path / "etc-cron-d"
    target.mkdir()
    installed = target / ROUTINES_TICK_CRON_NAME
    installed.write_text("* * * * * root true  # a stale entry\n")

    _write_routines_tick_cron_entry(target_dir=target)

    entry = installed.read_text()
    assert "stale entry" not in entry
    assert entry.startswith("* * * * * root ")
    assert (
        f"{WORKSPACE_ROOT_DIR / ROUTINES_ENV_WRAPPER} uv run --no-sync routines tick"
        in entry
    )
    assert (installed.stat().st_mode & 0o777) == 0o644


def test_routines_tick_cron_entry_runs_through_the_env_wrapper_and_logs_to_the_supervisor_dir(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    # cron hands a drop-in a bare environment; the wrapper restores the services agent's and runs
    # from the repo root, which is what lets `uv run` find the venv and the library find its files.
    monkeypatch.delenv("MNGR_HOST_DIR", raising=False)
    target = tmp_path / "etc-cron-d"
    target.mkdir()
    _write_routines_tick_cron_entry(target_dir=target)
    entry = (target / ROUTINES_TICK_CRON_NAME).read_text()
    assert entry.count("\n") == 1
    assert ">> /var/log/supervisor/routines-tick.log 2>&1" in entry
    # cron's own PATH is bare: the wrapper is named by its absolute path, and the wrapper sets the rest.
    wrapper_in_entry = entry.split()[6]
    assert wrapper_in_entry == str(WORKSPACE_ROOT_DIR / ROUTINES_ENV_WRAPPER)
    assert Path(wrapper_in_entry).is_absolute()
    # The wrapper the line names has to be in the tree and runnable, or the tick fails at every fire.
    # This file sits at system/libs/bootstrap/src/bootstrap/, five levels under the checkout.
    wrapper = Path(__file__).resolve().parents[5] / ROUTINES_ENV_WRAPPER
    assert wrapper.is_file()
    assert os.access(wrapper, os.X_OK)


def test_routines_tick_cron_entry_states_the_boot_host_dir_for_the_wrapper(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    # The wrapper finds the agent environment inside mngr's host dir, and a host need not keep
    # that at the container's path. cron scrubs the variable, so the entry carries the boot's own.
    monkeypatch.setenv("MNGR_HOST_DIR", "/mngr")
    target = tmp_path / "etc-cron-d"
    target.mkdir()

    _write_routines_tick_cron_entry(target_dir=target)

    lines = (target / ROUTINES_TICK_CRON_NAME).read_text().splitlines()
    assert lines[0] == "MNGR_HOST_DIR=/mngr"
    assert lines[1].startswith(
        f"* * * * * root {WORKSPACE_ROOT_DIR / ROUTINES_ENV_WRAPPER} "
    )
    assert len(lines) == 2


def test_routines_tick_cron_entry_tolerates_an_unwritable_target(
    tmp_path: Path,
) -> None:
    # The target is not made on the way: the boot goes on, and the entry waits for a boot that can write it.
    _write_routines_tick_cron_entry(target_dir=tmp_path / "missing")

    assert not (tmp_path / "missing").exists()
