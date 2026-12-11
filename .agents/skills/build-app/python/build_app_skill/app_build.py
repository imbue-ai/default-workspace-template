"""Start, steer and finish the real build of a new app behind its UI sketch.

A new app is built for real by a background worker from the start, while its lead (the
chat that took the ask) draws the sketch and takes the user's reactions to it. This
script is the lead's side of that build. Every command names the app; the worker's
name, its task file and its reports follow from it.

``start`` scaffolds the app (``scaffold_flask_lib.py``, unchanged, with ``--start``),
writes the worker's task from the contract, commits what the scaffold wrote, and arms
``wait`` in the background, which launches the worker and then waits for its first
report. It returns as soon as that is armed, so the lead draws the sketch while the
worker is being created. The worker is created from the committed scaffold alone, so
sketch edits made meanwhile never reach its checkout.

``wait`` is what the lead arms again after each report it handles, through
``run_in_background.py --waiter``: it launches the current worker when that has not
happened yet, and then blocks on the worker's next report as ``create_worker.py await``
does, printing it. A launch that fails ends it with the launch's exit code and output.

``amend`` is the one way a change to the contract reaches the build. It appends the
change to the build's copy of the contract, records it as a requirement that changed
after the build started (the record a later harden pass is given), and sends it to the
worker. A change made while the worker is still being created is sent once it exists.
With no build under way, or once the worker has reported ``done``, it only records.

``relaunch`` replaces the worker: the current one is destroyed and its branch kept, and
a new one is launched whose task names that branch as a reference. With ``--contract``
the new worker builds to a new contract; without it, to the current one with its
amendments (for a launch that failed).

``side`` creates the app's side checkout, a git worktree in which the lead joins the
worker's build to the page while the running app keeps serving the sketch, or brings it
up to date with the live checkout. It merges the worker's branch once the worker has
reported ``done`` (``--with-worker`` merges it as it stands, for a build the lead
finishes itself), and prints the checkout's path. ``side --checked`` records that the
lead checked the joined app as the side checkout now holds it.

``go-real`` swaps the real app in: it shows the sketch's window as finalizing, merges
the side checkout into the live one, restarts the app and checks it answers, takes the
sketch's frame down, opens the app's own window, and removes the worker, its branches
and the side checkout. It refuses, changing nothing, unless ``side --checked`` recorded
the commit the side checkout is at and that commit holds every change the live checkout
made to the app.

``stop`` drops the build: the worker and every branch the build made are destroyed with
their work, the side checkout is removed, and the record of changed requirements goes
with them. The app itself and its sketch are left for the lead to remove.

Run from the repo root via ``uv run --no-sync``:

    APP_BUILD=.agents/skills/build-app/python/build_app_skill/app_build.py
    uv run --no-sync $APP_BUILD start --name <name> --contract <file> \\
        [--staged-scripts <dir>] [--reference-branch <branch>]... <the scaffold's other arguments>
    uv run --no-sync $APP_BUILD amend --app <name> -m "<the change>"
    uv run --no-sync $APP_BUILD relaunch --app <name> [--contract <file>]
    uv run --no-sync $APP_BUILD side --app <name> [--with-worker | --checked]
    uv run --no-sync $APP_BUILD go-real --app <name> [--marker "<text in the served page>"]
    uv run --no-sync $APP_BUILD stop --app <name>
    python3 system/scripts/workspace_bare_scripts/run_in_background.py --description "Build the real app" \\
        --waiter -- uv run --no-sync $APP_BUILD wait --app <name>

Exit codes:
    0  Success.
    2  Refused before anything changed: a missing contract or staged-scripts directory, a
       build already or not yet recorded for the app, sketch edits not committed, a side
       checkout that is not checked or lacks a later sketch commit (``go-real``) or not
       clean or not joined (``side --checked``).
    Any other code is that of the command that failed (the scaffold, git, the worker
    launcher, the app's restart), whose own output says why.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Final

from agents_shared.parse_task_frontmatter import parse
from launch_task_skill import create_worker
from workspace_bare_scripts import run_in_background
from workspace_layout.agent_identity import chat_id_from_environment
from workspace_scripts import verify_app

from build_app_skill import mock_frame, scaffold_flask_lib
from build_app_skill.build_record import (
    BuildRecord,
    build_directory,
    read_record,
    record_path,
    worker_agent_id,
    write_record,
    write_whole,
)

# Beside the per-creation records a harden pass keeps there, under a name of its own.
CHANGED_REQUIREMENTS_DIRECTORY: Final[Path] = Path("data/.state/hardening/app")
CHANGED_REQUIREMENTS_SUFFIX: Final[str] = ".changed-requirements.json"

_APP_BUILD: Final[str] = ".agents/skills/build-app/python/build_app_skill/app_build.py"
_WORKER_GUIDE: Final[str] = ".agents/skills/build-app/references/build-worker.md"
# What the chat shows the lead as waiting on while the worker builds.
_WAIT_DESCRIPTION: Final[str] = "Build the real app"

_REFUSED: Final[int] = 2


def _exit_code(entry_point: Callable[[], object]) -> int:
    """Call an entry point that reports a failure by exiting, and return its exit code."""
    try:
        entry_point()
    except SystemExit as exc:
        if exc.code is None or isinstance(exc.code, int):
            return exc.code or 0
        sys.stderr.write(f"{exc.code}\n")
        return 1
    return 0


def launch_log_path(name: str, task_file: Path) -> Path:
    """Where what creating the worker ``name`` printed as it went is kept, beside the worker's directory."""
    return task_file.parent.parent / f"{name}.launch.log"


@dataclass(frozen=True)
class LaunchLogged(create_worker.Runner):
    """Runs the launcher's commands with what they print as they go (creating a worker prints tens of
    kilobytes of progress) sent to ``log``, so the output that wakes the chat holds the worker's report and
    little else. A command whose error output the launcher reads itself keeps it."""

    log: IO[str]

    def run(self, argv: Sequence[str], **kwargs):
        if "stderr" not in kwargs and not kwargs.get("capture_output"):
            kwargs["stderr"] = self.log
            # What was written to the log before this command precedes the command's own output in it.
            self.log.flush()
        return super().run(argv, **kwargs)


class Runner:
    """Indirection over git and the workspace's own code this script calls, so tests can stand in for both.

    The workspace's code is imported and called in this process, from the repo root, where each of them
    resolves its paths.
    """

    def run(self, argv: Sequence[str], **kwargs):
        """Run one git command."""
        return subprocess.run(list(argv), **kwargs)

    def scaffold(self, arguments: Sequence[str]) -> int:
        return _exit_code(lambda: scaffold_flask_lib.main(list(arguments)))

    def arm_wait(self, app_name: str) -> int:
        """Start ``wait`` for the app detached, reporting to the caller's chat when it ends."""
        return run_in_background.main(
            Path(run_in_background.__file__).resolve(),
            [
                "--description",
                _WAIT_DESCRIPTION,
                "--waiter",
                "--",
                "uv",
                "run",
                "--no-sync",
                _APP_BUILD,
                "wait",
                "--app",
                app_name,
            ],
        )

    def launch_worker(self, name: str, task_file: Path) -> int:
        """Create the worker, keeping what the launcher and its commands print in a file, in the order they
        printed it, and printing that file only when the launch failed."""
        log_path = launch_log_path(name, task_file)
        launched = False
        try:
            with log_path.open("w") as log, contextlib.redirect_stderr(log):
                code = create_worker.main(
                    [
                        "launch",
                        "--name",
                        name,
                        "--template",
                        "worker",
                        "--runtime-dir",
                        str(task_file.parent),
                        "--task-file",
                        str(task_file),
                    ],
                    LaunchLogged(log),
                )
            launched = code == 0
        finally:
            if not launched:
                sys.stderr.write(log_path.read_text())
        return code

    def await_worker(self, name: str, task_file: Path) -> int:
        return create_worker.main(
            ["await", "--name", name, "--task-file", str(task_file)]
        )

    def reply_to_worker(self, task_file: Path, message: str) -> int:
        return create_worker.reply(task_file, message, None)

    def destroy_worker(
        self, name: str, *, delete_branches: bool, discard_unmerged: bool
    ) -> int:
        return create_worker.destroy(
            name, delete_branches=delete_branches, discard_unmerged=discard_unmerged
        )

    def show_finalizing(self, app_name: str, repo_root: Path) -> int:
        return mock_frame.finalizing(
            app_name,
            repo_root,
            caller_chat_id=chat_id_from_environment(),
            worker_agent_id=worker_agent_id(app_name, repo_root),
            frames=mock_frame.Frames(),
        )

    def take_frame_down(self, app_name: str, repo_root: Path) -> int:
        try:
            return mock_frame.down(app_name, repo_root, frames=mock_frame.Frames())
        except mock_frame.MockFrameError as exc:
            sys.stderr.write(f"mock frame: {exc}\n")
            return 1

    def restart_and_check(self, app_name: str, marker: str | None) -> int:
        """Restart the app's program and check it answers, with ``marker`` on its page when given."""
        arguments = [app_name, "--restart"]
        if marker is not None:
            arguments += ["--marker", marker]
        return _exit_code(lambda: verify_app.main(arguments))

    def open_window(self, app_name: str, repo_root: Path) -> int:
        return mock_frame.Layout(repo_root).run(["open", app_name, "--beside"])


def package_of(app_name: str) -> str:
    return app_name.replace("-", "_")


def contract_path(app_name: str) -> Path:
    """The build's copy of the contract, with every change made since appended: what the worker builds to and
    the page is wired against."""
    return build_directory(app_name) / "contract.md"


def side_checkout_path(app_name: str) -> Path:
    return build_directory(app_name) / "side"


def side_branch(app_name: str) -> str:
    return f"mngr/join-{app_name}"


def worker_name(app_name: str, generation: int) -> str:
    return f"build-{app_name}" if generation == 1 else f"build-{app_name}-{generation}"


def worker_branch(app_name: str, generation: int) -> str:
    return f"mngr/{worker_name(app_name, generation)}"


def _worker_directory(app_name: str, generation: int) -> Path:
    return build_directory(app_name) / worker_name(app_name, generation)


def _task_file(app_name: str, generation: int) -> Path:
    return _worker_directory(app_name, generation) / "task.md"


def _consumed_reports(app_name: str, generation: int) -> Path:
    return _worker_directory(app_name, generation) / "reports" / "consumed"


def changed_requirements_path(app_name: str) -> Path:
    return (
        CHANGED_REQUIREMENTS_DIRECTORY
        / f"{package_of(app_name)}{CHANGED_REQUIREMENTS_SUFFIX}"
    )


def _read_changed_requirement_entries(path: Path) -> list[dict[str, str]]:
    try:
        return list(json.loads(path.read_text())["changes"])
    except FileNotFoundError:
        return []


def read_changed_requirements(app_name: str, repo_root: Path) -> list[str]:
    """Each requirement of ``app_name`` that changed after its build started, oldest first."""
    entries = _read_changed_requirement_entries(
        repo_root / changed_requirements_path(app_name)
    )
    return [entry["change"] for entry in entries]


def _record_changed_requirement(app_name: str, repo_root: Path, change: str) -> None:
    path = repo_root / changed_requirements_path(app_name)
    made_at = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    entries = [
        *_read_changed_requirement_entries(path),
        {"at": made_at, "change": change},
    ]
    write_whole(path, json.dumps({"app": app_name, "changes": entries}, indent=2))


def _refuse(message: str) -> int:
    sys.stderr.write(f"app build: {message}\n")
    return _REFUSED


def _run(runner: Runner, argv: Sequence[str], repo_root: Path) -> int:
    """Run one git command from the repo root, its output going where this script's does; its exit code."""
    return int(runner.run(list(argv), cwd=str(repo_root), check=False).returncode)


def _git_output(runner: Runner, argv: Sequence[str], cwd: Path) -> tuple[int, str]:
    result = runner.run(
        ["git", *argv], cwd=str(cwd), check=False, capture_output=True, text=True
    )
    return int(result.returncode), (result.stdout or "").strip()


def _branch_exists(runner: Runner, branch: str, repo_root: Path) -> bool:
    code, _ = _git_output(
        runner, ["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"], repo_root
    )
    return code == 0


def _app_paths(app_name: str) -> list[str]:
    """What the scaffold writes for an app: its directory, its record and its generated program."""
    return [
        f"system/apps/{package_of(app_name)}",
        f"system/config/apps/{app_name}.toml",
        f"system/supervisord.conf.d/{app_name}.conf",
    ]


def _uncommitted_app_changes(runner: Runner, app_name: str, checkout: Path) -> str:
    _, changes = _git_output(
        runner,
        ["status", "--porcelain", "--", f"system/apps/{package_of(app_name)}"],
        checkout,
    )
    return changes


_TASK_TEMPLATE: Final[str] = """---
finish_report_path: {reports}/report.md
{artifacts_field}---

# Task: build the real `{app}` app behind its sketch

The app `{app}` is scaffolded at `system/apps/{package}/` and committed. The
user is looking at a sketch of it, which your lead draws and changes in its own
checkout while you work. Build what makes the app real, to the contract below.

Before you start, read `{worker_guide}` and follow it. It says what is yours to
build and what is your lead's, how to check your work, and how to report.

## The contract

{contract}
{staged_section}{reference_section}
## Reporting back

Follow `.agents/shared/references/worker-reporting.md` for the report
procedure: parse this task's frontmatter for `TASK_FILE`, `LEAD_WORK_DIR` and
`FINISH_REPORT_PATH`, then write your report body to a file and deliver it with
the launcher's `report` subcommand:

`create_worker.py report --task-file "$TASK_FILE" --type <gate|status> --name <name> --body-file <body-file>`

- Gate: `question`, only where `{worker_guide}` says to ask.
- Milestones: `contract-change` and `spend-estimate`, which carry a note and
  never stop your turn.
- Terminal: `done`, `stuck`.
"""

_STAGED_SECTION: Final[str] = """
## Staged fetch scripts

`{staged}` holds the scripts your lead fetched the sample with, and the sample
itself (`sample.json`). It is copied into your checkout at the same path.
"""

_REFERENCE_SECTION: Final[str] = """
## Earlier work to draw on

{branches} from an earlier worker on this app. It is a reference, not a base:
read what helps (`git show <branch>:<path>`, `git diff HEAD...<branch>`) and
build to the contract above, which may differ from what that worker was given.
"""


def _task_text(app_name: str, record: BuildRecord, contract: str) -> str:
    reports = _worker_directory(app_name, record.generation) / "reports"
    staged_section = (
        _STAGED_SECTION.format(staged=record.staged_scripts)
        if record.staged_scripts is not None
        else ""
    )
    branches = " and ".join(f"`{branch}`" for branch in record.reference_branches)
    reference_section = (
        _REFERENCE_SECTION.format(
            branches=f"The branch {branches} holds work"
            if len(record.reference_branches) == 1
            else f"The branches {branches} hold work"
        )
        if record.reference_branches
        else ""
    )
    return _TASK_TEMPLATE.format(
        app=app_name,
        package=package_of(app_name),
        reports=reports,
        artifacts_field=f"source_artifacts_dir: {record.staged_scripts}\n"
        if record.staged_scripts is not None
        else "",
        worker_guide=_WORKER_GUIDE,
        contract=contract.strip(),
        staged_section=staged_section,
        reference_section=reference_section,
    )


def _write_task_and_record(app_name: str, repo_root: Path, record: BuildRecord) -> None:
    """Write the current worker's task from the build's contract, and record the build."""
    contract = (repo_root / contract_path(app_name)).read_text()
    write_whole(
        repo_root / _task_file(app_name, record.generation),
        _task_text(app_name, record, contract),
    )
    write_record(app_name, repo_root, record)


def _remove_earlier_worker_directories(app_name: str, repo_root: Path) -> None:
    """Delete the task and reports of an earlier app of the same name's workers, whose ``done`` would read as
    the new worker's."""
    builds = repo_root / build_directory(app_name)
    if not builds.is_dir():
        return
    first = worker_name(app_name, 1)
    for child in builds.iterdir():
        if child.is_dir() and (
            child.name == first or child.name.startswith(f"{first}-")
        ):
            shutil.rmtree(child)


def start(
    app_name: str,
    contract: Path,
    scaffold_arguments: Sequence[str],
    repo_root: Path,
    *,
    staged_scripts: str | None = None,
    reference_branches: Sequence[str] = (),
    runner: Runner,
) -> int:
    """Scaffold the app, commit it, and start its build worker in the background, armed to report to the caller."""
    if not contract.is_file():
        return _refuse(f"the contract {contract} does not exist; write it first.")
    if staged_scripts is not None and not (repo_root / staged_scripts).is_dir():
        return _refuse(f"the staged scripts directory {staged_scripts} does not exist.")
    if read_record(app_name, repo_root) is not None:
        return _refuse(
            f"a build of {app_name!r} is already under way; `stop` it before starting another."
        )
    contract_text = contract.read_text()

    code = runner.scaffold(["--name", app_name, *scaffold_arguments, "--start"])
    if code != 0:
        return code
    # The name was free, so anything left under it is an earlier app's: a new app has no changed requirements.
    _remove_earlier_worker_directories(app_name, repo_root)
    (repo_root / changed_requirements_path(app_name)).unlink(missing_ok=True)
    write_whole(repo_root / contract_path(app_name), contract_text)
    # Recorded before the commit, so a build whose commit fails keeps all it was given for `relaunch`.
    _write_task_and_record(
        app_name,
        repo_root,
        BuildRecord(
            generation=1,
            reference_branches=tuple(reference_branches),
            staged_scripts=staged_scripts,
            worker_agent_id=None,
            changes_delivered=0,
            checked_commit=None,
        ),
    )
    paths = _app_paths(app_name)
    for argv in (
        ["git", "add", "--", *paths],
        [
            "git",
            "commit",
            "--quiet",
            "-m",
            f"Scaffold the {app_name} app",
            "--",
            *paths,
        ],
    ):
        code = _run(runner, argv, repo_root)
        if code != 0:
            sys.stderr.write(
                f"app build: could not commit the scaffolded app ({' '.join(argv[:2])} "
                f"exited {code}), so no worker was started. Commit it, then run "
                f"`relaunch --app {app_name}`.\n"
            )
            return code

    code = runner.arm_wait(app_name)
    if code == 0:
        sys.stdout.write(
            f"app build: {app_name} is scaffolded and committed, and its real build is "
            "starting in the background; its reports arrive in your chat. Draw the "
            "sketch now.\n"
        )
    return code


def _deliver_changes(
    app_name: str, repo_root: Path, record: BuildRecord, runner: Runner
) -> int:
    """Send the worker every recorded contract change it has not been sent yet."""
    changes = read_changed_requirements(app_name, repo_root)
    for index in range(record.changes_delivered, len(changes)):
        code = runner.reply_to_worker(
            _task_file(app_name, record.generation),
            "The contract changed. Build to it with this change in it, and carry "
            f"on; no reply is needed.\n\n{changes[index]}",
        )
        if code != 0:
            return code
        record = record._replace(changes_delivered=index + 1)
        write_record(app_name, repo_root, record)
    return 0


def amend(app_name: str, change: str, repo_root: Path, *, runner: Runner) -> int:
    """Record a change to the contract and, with a worker building the app, send it the change."""
    change = change.strip()
    if not change:
        return _refuse("a contract change needs its text.")
    contract = repo_root / contract_path(app_name)
    if contract.is_file():
        text = contract.read_text().rstrip("\n")
        if "\n## Changes since the build started\n" not in f"\n{text}\n":
            text += "\n\n## Changes since the build started\n"
        write_whole(contract, f"{text}\n\n- {change}\n")
    _record_changed_requirement(app_name, repo_root, change)
    record = read_record(app_name, repo_root)
    if record is None:
        sys.stdout.write(
            f"app build: recorded for {app_name}'s harden pass; no worker is building it.\n"
        )
        return 0
    if record.worker_agent_id is None:
        sys.stdout.write(
            "app build: recorded; the worker is still being created and is sent the "
            "change once it exists.\n"
        )
        return 0
    if _has_reported_done(app_name, repo_root, record):
        sys.stdout.write(
            "app build: recorded; the worker has finished, so build the change "
            "yourself in the side checkout.\n"
        )
        return 0
    return _deliver_changes(app_name, repo_root, record, runner)


def wait(app_name: str, repo_root: Path, *, runner: Runner) -> int:
    """Launch the app's current worker unless it is launched, then block on its next report and print it."""
    record = read_record(app_name, repo_root)
    if record is None:
        return _refuse(f"no build of {app_name!r} is under way.")
    name = worker_name(app_name, record.generation)
    task_file = _task_file(app_name, record.generation)
    if record.worker_agent_id is None:
        code = runner.launch_worker(name, task_file)
        if code != 0:
            sys.stderr.write(
                f"app build: the worker for {app_name} was not launched (see above). "
                f"Fix what it names, then run `relaunch --app {app_name}`.\n"
            )
            return code
        current = read_record(app_name, repo_root)
        if current is None or current.generation != record.generation:
            # The build was stopped, or its worker replaced, while this one was being created.
            return runner.destroy_worker(
                name, delete_branches=True, discard_unmerged=True
            )
        record = current._replace(
            worker_agent_id=parse(repo_root / task_file)["worker_agent_id"]
        )
        write_record(app_name, repo_root, record)
        code = _deliver_changes(app_name, repo_root, record, runner)
        if code != 0:
            return code
    return runner.await_worker(name, task_file)


def relaunch(
    app_name: str, repo_root: Path, *, contract: Path | None = None, runner: Runner
) -> int:
    """Replace the app's worker with a new one, which is given the old one's branch as a reference."""
    if contract is not None and not contract.is_file():
        return _refuse(f"the contract {contract} does not exist; write it first.")
    record = read_record(app_name, repo_root)
    if record is None:
        if contract is None:
            return _refuse(
                f"no build of {app_name!r} is under way; pass --contract to start one "
                "for an app that is already scaffolded and committed."
            )
        _remove_earlier_worker_directories(app_name, repo_root)
        write_whole(repo_root / contract_path(app_name), contract.read_text())
        record = BuildRecord(
            generation=1,
            reference_branches=(),
            staged_scripts=None,
            worker_agent_id=None,
            changes_delivered=0,
            checked_commit=None,
        )
    else:
        old_branch = worker_branch(app_name, record.generation)
        has_branch = _branch_exists(runner, old_branch, repo_root)
        if record.worker_agent_id is not None or has_branch:
            code = runner.destroy_worker(
                worker_name(app_name, record.generation),
                delete_branches=False,
                discard_unmerged=False,
            )
            # A launch that failed may have left no agent behind, only its branch.
            if code != 0 and record.worker_agent_id is not None:
                return code
        if contract is not None:
            write_whole(repo_root / contract_path(app_name), contract.read_text())
        record = record._replace(
            generation=record.generation + 1,
            reference_branches=(
                *record.reference_branches,
                *((old_branch,) if has_branch else ()),
            ),
            worker_agent_id=None,
            checked_commit=None,
        )
    # The new task holds the contract with every change so far, so none of them is owed.
    record = record._replace(
        changes_delivered=len(read_changed_requirements(app_name, repo_root))
    )
    _write_task_and_record(app_name, repo_root, record)
    return runner.arm_wait(app_name)


def _has_reported_done(app_name: str, repo_root: Path, record: BuildRecord) -> bool:
    """Whether the current worker's ``done`` report has been handed to the lead (``await`` archives it by its
    type and name)."""
    consumed = repo_root / _consumed_reports(app_name, record.generation)
    return any(consumed.glob("*-status-done*"))


def _is_merged(runner: Runner, branch: str, checkout: Path) -> bool:
    code, _ = _git_output(
        runner, ["merge-base", "--is-ancestor", branch, "HEAD"], checkout
    )
    return code == 0


def side(
    app_name: str,
    repo_root: Path,
    *,
    with_worker: bool = False,
    runner: Runner,
) -> int:
    """Create the app's side checkout or bring it up to date, joining the worker's branch once it is finished (or
    as it stands, ``with_worker``), and print its path."""
    record = read_record(app_name, repo_root)
    if record is None:
        return _refuse(f"no build of {app_name!r} is under way.")
    if _uncommitted_app_changes(runner, app_name, repo_root):
        return _refuse(
            f"the sketch of {app_name} has changes that are not committed, which the "
            "side checkout would lack; commit them first."
        )
    checkout = repo_root / side_checkout_path(app_name)
    if not checkout.is_dir():
        code = _run(
            runner,
            [
                "git",
                "worktree",
                "add",
                "--quiet",
                "-b",
                side_branch(app_name),
                str(side_checkout_path(app_name)),
                "HEAD",
            ],
            repo_root,
        )
        if code != 0:
            return code
    _, live_head = _git_output(runner, ["rev-parse", "HEAD"], repo_root)
    merges = [(live_head, "the live checkout")]
    branch = worker_branch(app_name, record.generation)
    if with_worker or _has_reported_done(app_name, repo_root, record):
        if _branch_exists(runner, branch, repo_root):
            merges.append((branch, "the worker's build"))
        else:
            # A worker whose launch failed left no branch.
            sys.stderr.write(
                f"app build: {branch} does not exist, so there is no worker's build to join.\n"
            )
    for commit, what in merges:
        code = int(
            runner.run(
                ["git", "merge", "--no-ff", "--no-edit", commit],
                cwd=str(checkout),
                check=False,
            ).returncode
        )
        if code != 0:
            sys.stderr.write(
                f"app build: merging {what} into the side checkout stopped (see above). "
                f"Settle it in {side_checkout_path(app_name)} (your page, the worker's "
                "routes), commit there, and run `side` again.\n"
            )
            return code
    sys.stdout.write(f"{side_checkout_path(app_name)}\n")
    return 0


def mark_side_checked(app_name: str, repo_root: Path, *, runner: Runner) -> int:
    """Record the side checkout's commit as the joined app the lead checked."""
    record = read_record(app_name, repo_root)
    checkout = repo_root / side_checkout_path(app_name)
    if record is None or not checkout.is_dir():
        return _refuse(f"{app_name!r} has no side checkout; run `side` first.")
    _, changes = _git_output(runner, ["status", "--porcelain"], checkout)
    if changes:
        return _refuse(
            f"{side_checkout_path(app_name)} has changes that are not committed; "
            "commit them, check the app again, then record the check."
        )
    branch = worker_branch(app_name, record.generation)
    if _branch_exists(runner, branch, repo_root) and not _is_merged(
        runner, branch, checkout
    ):
        return _refuse(
            "the worker's build is not in the side checkout yet; run `side` once the "
            "worker reports done (or `side --with-worker` to finish its build yourself)."
        )
    _, head = _git_output(runner, ["rev-parse", "HEAD"], checkout)
    write_record(app_name, repo_root, record._replace(checked_commit=head))
    return 0


def _remove_build(
    app_name: str,
    repo_root: Path,
    record: BuildRecord,
    runner: Runner,
    *,
    discard: bool,
) -> int:
    """Remove the build's worker, every branch the build made, its side checkout and its record; the first
    failure's exit code, after everything was attempted. ``discard`` drops work nothing else holds."""
    worst = 0

    def attempt(argv: Sequence[str]) -> None:
        nonlocal worst
        code = _run(runner, argv, repo_root)
        worst = worst or code

    current_branch = worker_branch(app_name, record.generation)
    if record.worker_agent_id is not None or _branch_exists(
        runner, current_branch, repo_root
    ):
        worst = runner.destroy_worker(
            worker_name(app_name, record.generation),
            delete_branches=True,
            discard_unmerged=discard,
        )
    if (repo_root / side_checkout_path(app_name)).is_dir():
        attempt(
            [
                "git",
                "worktree",
                "remove",
                *(["--force"] if discard else []),
                str(side_checkout_path(app_name)),
            ]
        )
    # Earlier workers were destroyed with their branches kept, as references.
    leftover = [
        worker_branch(app_name, generation)
        for generation in range(1, record.generation + 1)
    ]
    for branch in (*leftover, side_branch(app_name)):
        if _branch_exists(runner, branch, repo_root):
            attempt(["git", "branch", "-D", "--quiet", branch])
    (repo_root / record_path(app_name)).unlink(missing_ok=True)
    return worst


def go_real(
    app_name: str, repo_root: Path, *, marker: str | None = None, runner: Runner
) -> int:
    """Swap the checked real app in for the sketch: merge the side checkout, restart the app, take the sketch's
    frame down, open the app's window, and remove the worker and the side checkout."""
    record = read_record(app_name, repo_root)
    checkout = repo_root / side_checkout_path(app_name)
    if record is None or not checkout.is_dir():
        return _refuse(
            f"{app_name!r} has no side checkout holding the real app; run `side`, wire "
            "the page and check it there first."
        )
    _, side_head = _git_output(runner, ["rev-parse", "HEAD"], checkout)
    _, side_changes = _git_output(runner, ["status", "--porcelain"], checkout)
    if (
        record.checked_commit is None
        or record.checked_commit != side_head
        or side_changes
    ):
        return _refuse(
            f"the side checkout of {app_name} is not checked as it stands; check the "
            "app there on a private copy, then run `side --checked`."
        )
    if _uncommitted_app_changes(runner, app_name, repo_root):
        return _refuse(
            f"the sketch of {app_name} has changes that are not committed; commit "
            "them, run `side` to bring them into the side checkout, and check it again."
        )
    unjoined = runner.run(
        [
            "git",
            "diff",
            "--quiet",
            f"{record.checked_commit}...HEAD",
            "--",
            *_app_paths(app_name),
        ],
        cwd=str(repo_root),
        check=False,
    )
    if unjoined.returncode != 0:
        return _refuse(
            f"the live checkout changed {app_name} after the side checkout took it in; "
            "run `side` to bring the change in, check the app there again, and run "
            "`side --checked`."
        )

    # Best-effort: the user may have closed the sketch's window, or the frame may be down already.
    runner.show_finalizing(app_name, repo_root)
    code = _run(
        runner,
        ["git", "merge", "--no-ff", "--no-edit", side_branch(app_name)],
        repo_root,
    )
    if code != 0:
        _run(runner, ["git", "merge", "--abort"], repo_root)
        sys.stderr.write(
            "app build: the live checkout no longer takes the side checkout cleanly "
            "(see above); nothing was applied. Run `side` to bring it up to date, "
            "check the app there again, and go real again.\n"
        )
        return code
    code = runner.restart_and_check(app_name, marker)
    if code != 0:
        sys.stderr.write(
            f"app build: the real {app_name} is merged but did not come up (see above); "
            "the sketch's window still says it is being finalized. If only the marker "
            "was not found, and it is text a script draws after the page loads, run "
            "`go-real` again with text the served page holds. Otherwise fix it in "
            f"{side_checkout_path(app_name)} and commit there, check it again, run "
            "`side --checked`, then run `go-real` again.\n"
        )
        return code
    for show in (runner.take_frame_down, runner.open_window):
        code = show(app_name, repo_root)
        if code != 0:
            return code
    code = _remove_build(app_name, repo_root, record, runner, discard=False)
    sys.stdout.write(f"app build: the real {app_name} is on the user's screen.\n")
    return code


def stop(app_name: str, repo_root: Path, *, runner: Runner) -> int:
    """Drop the app's build: its worker, its branches, its side checkout and its changed requirements."""
    record = read_record(app_name, repo_root)
    if record is None:
        return _refuse(f"no build of {app_name!r} is under way.")
    code = _remove_build(app_name, repo_root, record, runner, discard=True)
    (repo_root / changed_requirements_path(app_name)).unlink(missing_ok=True)
    return code


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Start, steer and finish the real build of a new app behind its sketch."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    start_parser = subparsers.add_parser(
        "start",
        # An abbreviation would take one of the scaffold's own arguments for one of these.
        allow_abbrev=False,
        help="Scaffold the app, commit it, and start its build worker in the background. "
        "Every argument not listed here goes to the scaffold command as given.",
    )
    start_parser.add_argument("--name", required=True, help="The app's name.")
    start_parser.add_argument(
        "--contract",
        required=True,
        type=Path,
        help="The contract the worker builds to: the routes, each record's shape, where state is stored.",
    )
    start_parser.add_argument(
        "--staged-scripts",
        default=None,
        help="For an app over fetched data: the directory under data/ holding the fetch "
        "scripts and sample.json, which the worker is given a copy of.",
    )
    start_parser.add_argument(
        "--reference-branch",
        action="append",
        default=[],
        help="A branch holding earlier work on the same data for the worker to draw on (repeatable).",
    )

    amend_parser = subparsers.add_parser(
        "amend",
        help="Record a change to the contract and send it to the worker building the app.",
    )
    amend_parser.add_argument(
        "-m",
        "--message",
        required=True,
        help="The change, in the user's terms and exact enough to build from.",
    )

    relaunch_parser = subparsers.add_parser(
        "relaunch",
        help="Replace the worker with a new one, which is given the old one's branch as a reference.",
    )
    relaunch_parser.add_argument(
        "--contract",
        type=Path,
        default=None,
        help="A new contract, when most of the old one is thrown away (default: the "
        "current contract with its changes).",
    )

    side_parser = subparsers.add_parser(
        "side",
        help="Create the app's side checkout or bring it up to date, joining the worker's "
        "finished build, and print its path.",
    )
    side_mode = side_parser.add_mutually_exclusive_group()
    side_mode.add_argument(
        "--with-worker",
        action="store_true",
        help="Join the worker's branch as it stands, for a build you finish yourself.",
    )
    side_mode.add_argument(
        "--checked",
        action="store_true",
        help="Record that you checked the joined app as the side checkout now holds it.",
    )

    go_real_parser = subparsers.add_parser(
        "go-real",
        help="Swap the checked real app in for the sketch, and remove the worker and the side checkout.",
    )
    go_real_parser.add_argument(
        "--marker",
        default=None,
        help="Text in the real app's page as it is served (not drawn later by a script), checked once it has restarted.",
    )

    stop_parser = subparsers.add_parser(
        "stop",
        help="Drop the build: destroy the worker and its work, and remove the side checkout.",
    )
    wait_parser = subparsers.add_parser(
        "wait",
        help="Launch the app's worker unless it is launched, then wait for its next report "
        "and print it. Run it through run_in_background.py --waiter.",
    )

    app_parsers = (
        amend_parser,
        relaunch_parser,
        side_parser,
        go_real_parser,
        stop_parser,
        wait_parser,
    )
    for subparser in app_parsers:
        subparser.add_argument("--app", required=True, help="The app's name.")
    for subparser in (start_parser, *app_parsers):
        subparser.add_argument(
            "--repo-root",
            default=".",
            help="Path to the repository root (default: current directory).",
        )
    return parser


def main(argv: Sequence[str] | None = None, runner: Runner | None = None) -> int:
    args, scaffold_arguments = build_parser().parse_known_args(argv)
    if scaffold_arguments and args.command != "start":
        sys.stderr.write(
            f"app build: unrecognized arguments: {' '.join(scaffold_arguments)}\n"
        )
        return _REFUSED
    runner = runner or Runner()
    repo_root = Path(args.repo_root).resolve()
    # The workspace's code this calls resolves its paths from the repo root.
    os.chdir(repo_root)
    if args.command == "start":
        return start(
            args.name,
            args.contract,
            scaffold_arguments,
            repo_root,
            staged_scripts=args.staged_scripts,
            reference_branches=args.reference_branch,
            runner=runner,
        )
    if args.command == "amend":
        return amend(args.app, args.message, repo_root, runner=runner)
    if args.command == "relaunch":
        return relaunch(args.app, repo_root, contract=args.contract, runner=runner)
    if args.command == "side":
        if args.checked:
            return mark_side_checked(args.app, repo_root, runner=runner)
        return side(args.app, repo_root, with_worker=args.with_worker, runner=runner)
    if args.command == "go-real":
        return go_real(args.app, repo_root, marker=args.marker, runner=runner)
    if args.command == "stop":
        return stop(args.app, repo_root, runner=runner)
    return wait(args.app, repo_root, runner=runner)


if __name__ == "__main__":
    sys.exit(main())
