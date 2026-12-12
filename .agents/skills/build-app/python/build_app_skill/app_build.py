"""Start, steer and finish the real build of a new app behind its UI sketch.

A new app is built for real by a background worker from the start, while its lead (the
chat that took the ask) draws the sketch and takes the user's reactions to it. This
script is the lead's side of that build. Every command names the app; the worker's
name, its task file and its reports follow from it.

The sketch's page is the real page: it calls the routes the contract names, and while
the app is a sketch the scaffold's ``assets/sketch.js`` answers them from made-up data
in the page. So the worker's routes and the lead's page never touch the same file, and
making the app real is merging the worker's branch and deleting the sketch's scripts.

``launch`` starts the build before the app exists: it records the build, writes the
worker's task, and arms ``wait`` in the background, which creates the worker. So the
worker is created, and reads what it needs, while the lead draws the icon and writes the
contract.

``start`` scaffolds the app (``scaffold_flask_lib.py``, with ``--start``), commits what the
scaffold wrote, and gives the build its contract, which the worker then takes. A build
that was not launched first is launched by ``start``.

``take-contract`` is the worker's command, the last step of its getting ready: it waits
until the app is scaffolded, takes that commit into the worker's checkout, fills the
app's venv, and prints the contract with the file the routes go in. So the contract
reaches the worker inside the turn it is already in, with no message and no turn to end
first.

``wait`` is what the lead arms again after each report it handles, through
``run_in_background.py --waiter``: it launches the current worker when that has not
happened yet, sends it every change it is owed, sends it the contract as a message when
it has ended its turn without taking it, and then blocks on
its next report as ``create_worker.py await`` does, printing it. A ``done`` that crossed
with a change to the contract is printed and waited past, so the lead is woken by the
report it can act on. A launch that fails ends it with the launch's exit code and output.

``amend`` is the one way a change to the contract reaches the build. It appends the
change to the build's copy of the contract, records it as a requirement that changed
after the build started (the record a later harden pass is given), and sends it to the
worker. Each change names the report the worker sends once it is built
(``done-after-change-<n>``), so a ``done`` that crossed with the change is never taken
for it; for a worker that had already reported, ``amend`` arms the wait for that
report. With no build under way, or one the lead took over, it only records.

``relaunch`` replaces the worker: the current one is destroyed and its branch kept, and
a new one is launched whose task names that branch as a reference. With ``--contract``
the new worker builds to a new contract; without it, to the current one with its
amendments (for a launch that failed).

``take-over`` is for a worker that cannot finish: it destroys the worker and merges
what the worker committed into the live checkout, where the lead finishes the build
itself. The sketch stays on screen meanwhile, since its script still answers the page.

``go-real`` swaps the real app in, once the worker has reported everything it was sent
as built or the lead has taken the build over: it shows the sketch's window as
finalizing, merges the worker's branch into the live checkout, deletes the sketch's
scripts, restarts the app and checks that its page loads cleanly on the real routes,
takes the sketch's frame down, opens the app's own window, and removes the worker and
its branches. When the check fails it puts the sketch's scripts back and restarts the
app on them, so the user is never left on a page that does not work. With no build
under way it does the same for an app the lead built itself behind its sketch, which
has no worker's build to merge or remove.

``stop`` drops the build: the worker and every branch the build made are destroyed with
their work, and the record of changed requirements and the build's own directory (the
task, the contract, the worker's reports) go with them. The app itself and its sketch
are left for the lead to remove.

Run from the repo root via ``uv run --no-sync``:

    APP_BUILD=.agents/skills/build-app/python/build_app_skill/app_build.py
    uv run --no-sync $APP_BUILD launch --name <name> \\
        [--staged-scripts <dir>] [--reference-branch <branch>]...
    uv run --no-sync $APP_BUILD start --name <name> --contract <file> <the scaffold's other arguments>
    uv run --no-sync $APP_BUILD amend --app <name> -m "<the change>"
    uv run --no-sync $APP_BUILD relaunch --app <name> [--contract <file>]
    uv run --no-sync $APP_BUILD take-over --app <name>
    uv run --no-sync $APP_BUILD go-real --app <name> [--marker "<text on the real app's page>"]
    uv run --no-sync $APP_BUILD stop --app <name>
    uv run --no-sync $APP_BUILD take-contract --app <name> --task-file <the worker's task file>
    python3 system/scripts/workspace_bare_scripts/run_in_background.py --description "Build the real app" \\
        --waiter -- uv run --no-sync $APP_BUILD wait --app <name>

Exit codes:
    0  Success.
    2  Refused before anything changed: a missing contract or staged-scripts directory, a
       name no app can take, a build already launched or started, a page with
       changes not committed or a control still marked as not built, a worker that has not
       finished (``go-real``). ``wait`` also exits 2 when its worker is ready and no
       contract came within ten minutes of it. ``take-contract`` exits 2 when its task file
       does not lead to the build, or the build is no longer waiting on this worker.
    3``take-contract`` waited 100 seconds and the app is not scaffolded yet.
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
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Final

from agents_shared.parse_task_frontmatter import parse
from launch_task_skill import create_worker
from workspace_bare_scripts import run_in_background, venv_links
from workspace_layout.agent_identity import chat_id_from_environment
from workspace_scripts import verify_app

from build_app_skill import mock_frame, scaffold_flask_lib
from build_app_skill.build_record import (
    BuildRecord,
    build_directory,
    build_locked,
    read_record,
    record_path,
    update_record,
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
# What marks a control of the page as shown but not working, while the app is a sketch.
_NOT_BUILT_MARKER: Final[str] = "data-not-built"
# How long the background wait gives the lead to write the contract before it says none came, and how often it
# looks for one. A contract takes the lead well under a minute.
_CONTRACT_DEADLINE_SECONDS: Final[float] = 600.0
_CONTRACT_POLL_SECONDS: Final[float] = 0.5
# How long one `take-contract` waits for the app, under the two minutes a harness gives a command by default.
_TAKE_CONTRACT_WAIT_SECONDS: Final[float] = 100.0
# How often the wait asks whether a worker that has not taken the scaffolded app has ended its turn without
# it: each ask lists every agent, and a worker that takes the app does so within seconds of it existing.
_UNTAKEN_CONTRACT_CHECK_SECONDS: Final[float] = 10.0
# How soon after it lands the worker's report is handed over: the user is waiting on `done`.
_REPORT_CHECK_SECONDS: Final[float] = 1.0

_REFUSED: Final[int] = 2
# `take-contract` waited its whole time and the app is not scaffolded yet.
_NOT_YET: Final[int] = 3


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

    def check_name(self, app_name: str, repo_root: Path) -> int:
        """Whether a new app can be scaffolded as ``app_name``; the scaffold says why when it cannot."""
        return _exit_code(
            lambda: scaffold_flask_lib.validate_new_app_name(app_name, repo_root)
        )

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
        state_dir = os.environ.get("MNGR_AGENT_STATE_DIR")
        launched = False
        try:
            with log_path.open("w") as log, contextlib.redirect_stderr(log):
                code = create_worker.launch(
                    name=name,
                    template="worker",
                    runtime_dir=task_file.parent,
                    task_file=task_file,
                    state_dir=Path(state_dir) if state_dir else None,
                    runner=LaunchLogged(log),
                )
            launched = code == 0
        finally:
            if not launched:
                sys.stderr.write(log_path.read_text())
        return code

    def await_worker(
        self, name: str, task_file: Path, is_still_wanted: Callable[[], bool]
    ) -> int | None:
        """Block on the worker's next report and print it, as ``create_worker.py await`` does; None once
        ``is_still_wanted`` says nothing waits on this worker any more."""
        code = create_worker.await_worker(
            name,
            task_file,
            report_check_interval_seconds=_REPORT_CHECK_SECONDS,
            should_stop=lambda: not is_still_wanted(),
        )
        return None if code == create_worker.AWAIT_STOPPED_RC else code

    def send_to_worker(self, task_file: Path, message: str) -> int:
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
        """Restart the app's program and check its page loads cleanly, with ``marker`` on it when given."""
        return _exit_code(
            lambda: verify_app.check_app(
                app_name, marker=marker, is_restarting=True, is_checking_load=True
            )
        )

    def restart(self, app_name: str) -> int:
        """Restart the app's program and wait for it to answer."""
        return _exit_code(lambda: verify_app.check_app(app_name, is_restarting=True))

    def open_window(self, app_name: str, repo_root: Path) -> int:
        return mock_frame.Layout(repo_root).run(["open", app_name, "--beside"])

    def fill_app_venv(self, app_name: str, checkout: Path) -> int:
        """Link and fill the app's own venv in ``checkout``, saying why when it cannot."""
        project = checkout / "system" / "apps" / package_of(app_name)
        try:
            venv_links.ensure(None, [project.resolve()])
        except (OSError, RuntimeError) as exc:
            sys.stderr.write(
                f"app build: could not link the venv of {project}: {exc}\n"
            )
            return 1
        synced = subprocess.run(
            ["uv", "sync", "--locked", "--project", str(project)],
            check=False,
            capture_output=True,
            text=True,
        )
        if synced.returncode != 0:
            sys.stderr.write(synced.stdout + synced.stderr)
        return synced.returncode

    def is_worker_idle(self, name: str, task_file: Path) -> bool:
        """Whether the worker has its task and has ended its turn with nothing of its own still running."""
        return create_worker.worker_is_idle(name, task_file, create_worker.Runner())

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    def clock(self) -> float:
        return time.monotonic()


def package_of(app_name: str) -> str:
    return app_name.replace("-", "_")


def contract_path(app_name: str) -> Path:
    """The build's own copy of the contract, to which every change since the build started is appended: the
    lead's file is only its starting text."""
    return build_directory(app_name) / "contract.md"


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
    """Each requirement of the app that changed after its build started, in the order they changed."""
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


def _may_have_a_worker(
    app_name: str, repo_root: Path, generation: int, runner: Runner
) -> bool:
    """Whether an agent of that generation's worker may exist with nothing recorded of it: its launch was
    tried (one that fails partway leaves its agent behind, stopped), or its branch is there."""
    name = worker_name(app_name, generation)
    was_launched = (
        repo_root / launch_log_path(name, _task_file(app_name, generation))
    ).is_file()
    return was_launched or _branch_exists(
        runner, worker_branch(app_name, generation), repo_root
    )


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

Your lead is making a new app, `{app}`, at `system/apps/{package}/`. The user
will be looking at a sketch of it, whose page your lead draws in its own
checkout while you work. You build what makes the app real, to a contract your
lead is writing now.

Get ready first, and change nothing: read `{worker_guide}` and what it has you
read before the contract arrives. Then take the app and its contract, as that
guide says, with this command from your checkout's root, which waits for them:

```bash
uv run --no-sync {app_build} take-contract --app {app} --task-file {task_file}
```
{staged_section}{reference_section}
## Reporting back

Write the report's body to a file, then deliver it from your checkout's root:

```bash
eval "$(uv run --no-sync .agents/shared/scripts/agents_shared/parse_task_frontmatter.py {task_file})"
uv run --no-sync .agents/skills/launch-task/scripts/create_worker.py report \\
    --task-file "$TASK_FILE" --type status --name done --body-file <body-file>
```

- Terminal (`--type status`): `done`, or the name your lead's last change to the
  contract gave for it, and `stuck`.
- Gate (`--type gate`): `question`, only where `{worker_guide}` says to ask.
- Milestones: `contract-change` and `spend-estimate`, which carry a note and
  never stop your turn. Before you declare one, read
  `.agents/shared/references/worker-reporting.md` ("Milestone reports").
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
build to the contract you are sent, which may differ from what that worker was
given.
"""

_CONTRACT_MESSAGE: Final[
    str
] = """The app `{app}` is scaffolded at commit `{commit}`. Take it into your \
checkout first (`git merge --ff-only {commit}`, then `uv sync --locked` in `system/apps/{package}/`), then build \
to this contract exactly, as your guide says, and report `done`.

{contract}
"""

_TAKEN_CONTRACT: Final[
    str
] = """The app `{app}` is scaffolded at commit `{commit}`, which is now in your \
checkout. Build to this contract exactly, as your guide says, and report `done`.

{contract}

## `{runner_path}`, where your routes go

```python
{runner}
```
"""

_CHANGE_MESSAGE: Final[
    str
] = """The contract changed. Build to it with this change in it, and commit. \
When everything is built, this change included, report with `--name {report}` in place of `done`: that name \
is how your lead knows the report covers this change. If you have already reported, build the change and \
report again under that name. No reply is needed.

{change}
"""

# The terminal report of a worker that was sent the contract and no change since.
_DONE: Final[str] = "done"


def _done_after_change(number: int) -> str:
    """The terminal report a worker sends once it has built the contract's change ``number`` (counted from 1)
    and every one before it."""
    return f"{_DONE}-after-change-{number}"


def _task_text(app_name: str, record: BuildRecord) -> str:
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
        app_build=_APP_BUILD,
        package=package_of(app_name),
        reports=reports,
        task_file=_task_file(app_name, record.generation),
        artifacts_field=f"source_artifacts_dir: {record.staged_scripts}\n"
        if record.staged_scripts is not None
        else "",
        worker_guide=_WORKER_GUIDE,
        staged_section=staged_section,
        reference_section=reference_section,
    )


def _write_task_and_record(app_name: str, repo_root: Path, record: BuildRecord) -> None:
    """Write the current worker's task, and record the build."""
    write_whole(
        repo_root / _task_file(app_name, record.generation),
        _task_text(app_name, record),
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


def _new_build(
    staged_scripts: str | None, reference_branches: Sequence[str]
) -> BuildRecord:
    return BuildRecord(
        generation=1,
        reference_branches=tuple(reference_branches),
        staged_scripts=staged_scripts,
        worker_agent_id=None,
        scaffold_commit=None,
        is_contract_delivered=False,
        changes_delivered=0,
        awaited_report=_DONE,
        is_taken_over=False,
    )


def _refusal_to_begin(
    app_name: str, repo_root: Path, staged_scripts: str | None
) -> str | None:
    """Why no build of the app can begin, or None when one can."""
    if staged_scripts is not None and not (repo_root / staged_scripts).is_dir():
        return f"the staged scripts directory {staged_scripts} does not exist."
    if read_record(app_name, repo_root) is not None:
        return f"a build of {app_name!r} is already under way; `stop` it before starting another."
    return None


def _record_new_build(
    app_name: str,
    repo_root: Path,
    staged_scripts: str | None,
    reference_branches: Sequence[str],
) -> None:
    # The name is free, so anything left under it is an earlier app's: a new app has no contract yet and no changed
    # requirements.
    _remove_earlier_worker_directories(app_name, repo_root)
    (repo_root / contract_path(app_name)).unlink(missing_ok=True)
    (repo_root / changed_requirements_path(app_name)).unlink(missing_ok=True)
    _write_task_and_record(
        app_name, repo_root, _new_build(staged_scripts, reference_branches)
    )


def launch(
    app_name: str,
    repo_root: Path,
    *,
    staged_scripts: str | None = None,
    reference_branches: Sequence[str] = (),
    runner: Runner,
) -> int:
    """Start the app's build before the app exists: record it, and start its worker in the background, armed
    to report to the caller."""
    refusal = _refusal_to_begin(app_name, repo_root, staged_scripts)
    if refusal is not None:
        return _refuse(refusal)
    code = runner.check_name(app_name, repo_root)
    if code != 0:
        return _REFUSED
    _record_new_build(app_name, repo_root, staged_scripts, reference_branches)
    code = runner.arm_wait(app_name)
    if code == 0:
        sys.stdout.write(
            f"app build: the build of {app_name} is starting in the background; its "
            "reports arrive in your chat. Draw the icon and write the contract, then "
            "run `start`.\n"
        )
    return code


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
    """Scaffold the app, commit it, and give the build its contract, launching the build first unless ``launch``
    already did."""
    if not contract.is_file():
        return _refuse(f"the contract {contract} does not exist; write it first.")
    record = read_record(app_name, repo_root)
    is_launched = record is not None
    if record is None:
        refusal = _refusal_to_begin(app_name, repo_root, staged_scripts)
        if refusal is not None:
            return _refuse(refusal)
    elif record.scaffold_commit is not None:
        return _refuse(
            f"the build of {app_name!r} is already started. A change to its contract "
            "goes through `amend`, and a contract that replaces most of it through "
            "`relaunch --contract`."
        )
    elif staged_scripts is not None or reference_branches:
        return _refuse(
            "the staged scripts and reference branches go to `launch`, which has "
            "already given the worker its task."
        )
    contract_text = contract.read_text()

    code = runner.scaffold(["--name", app_name, *scaffold_arguments, "--start"])
    if code != 0:
        if is_launched:
            sys.stderr.write(
                f"app build: {app_name} was not scaffolded (see above), and its "
                "worker is waiting. Fix what the scaffold names and run `start` "
                f"again, or drop the build with `stop --app {app_name}`.\n"
            )
        return code
    if not is_launched:
        # Recorded before the commit, so a build whose commit fails keeps all it was given for `relaunch`.
        _record_new_build(app_name, repo_root, staged_scripts, reference_branches)
    write_whole(repo_root / contract_path(app_name), contract_text)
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
                f"exited {code}), so the worker was not given it. Commit it, then run "
                f"`relaunch --app {app_name}`.\n"
            )
            return code
    _, scaffold_commit = _git_output(runner, ["rev-parse", "HEAD"], repo_root)
    update_record(
        app_name,
        repo_root,
        lambda current: current._replace(scaffold_commit=scaffold_commit),
    )

    code = 0 if is_launched else runner.arm_wait(app_name)
    if code == 0:
        sys.stdout.write(
            f"app build: {app_name} is scaffolded and committed, and its worker takes "
            "it with the contract as soon as it is ready; its reports arrive in your "
            "chat. Draw the sketch now.\n"
        )
    return code


def _deliver_owed(
    app_name: str, repo_root: Path, runner: Runner, *, must_send_contract: bool
) -> tuple[int, BuildRecord | None]:
    """Send the current worker every recorded change it has not been sent, once it has the contract; the exit
    code of a send that failed, and the record as it then stands (None with no build). The worker takes the
    scaffolded app and its contract itself (``take-contract``), and is sent them as a message only when
    ``must_send_contract``."""
    with build_locked(app_name, repo_root):
        record = read_record(app_name, repo_root)
        if record is None or record.worker_agent_id is None or record.is_taken_over:
            return 0, record
        task_file = _task_file(app_name, record.generation)
        changes = read_changed_requirements(app_name, repo_root)
        if not record.is_contract_delivered:
            if record.scaffold_commit is None or not must_send_contract:
                return 0, record
            contract = (repo_root / contract_path(app_name)).read_text()
            code = runner.send_to_worker(
                task_file,
                _CONTRACT_MESSAGE.format(
                    app=app_name,
                    package=package_of(app_name),
                    commit=record.scaffold_commit,
                    contract=contract.strip(),
                ),
            )
            if code != 0:
                return code, record
            # The contract as sent holds every change so far, so none of them is owed.
            record = record._replace(
                is_contract_delivered=True,
                changes_delivered=len(changes),
                awaited_report=_DONE,
            )
            write_record(app_name, repo_root, record)
        for index in range(record.changes_delivered, len(changes)):
            report = _done_after_change(index + 1)
            code = runner.send_to_worker(
                task_file, _CHANGE_MESSAGE.format(report=report, change=changes[index])
            )
            if code != 0:
                return code, record
            record = record._replace(changes_delivered=index + 1, awaited_report=report)
            write_record(app_name, repo_root, record)
        return 0, record


def amend(app_name: str, change: str, repo_root: Path, *, runner: Runner) -> int:
    """Record a change to the contract and, with a worker building the app, send it the change."""
    change = change.strip()
    if not change:
        return _refuse("a contract change needs its text.")
    contract = repo_root / contract_path(app_name)
    record = read_record(app_name, repo_root)
    if record is not None and record.scaffold_commit is None:
        return _refuse(
            f"{app_name} has no contract yet to change; write it with this change in "
            "it and run `start`."
        )
    if record is None:
        _record_changed_requirement(app_name, repo_root, change)
        sys.stdout.write(
            f"app build: recorded for {app_name}'s harden pass; no worker is building it.\n"
        )
        return 0
    # Held, so the wait never sends a contract without this change while counting it as sent.
    with build_locked(app_name, repo_root):
        text = contract.read_text().rstrip("\n")
        if "\n## Changes since the build started\n" not in f"\n{text}\n":
            text += "\n\n## Changes since the build started"
        write_whole(contract, f"{text}\n\n- {change}\n")
        _record_changed_requirement(app_name, repo_root, change)
    if record.is_taken_over:
        sys.stdout.write(
            "app build: recorded; you took this build over, so build the change yourself.\n"
        )
        return 0
    was_finished = _is_worker_finished(app_name, repo_root, record)
    code, record = _deliver_owed(app_name, repo_root, runner, must_send_contract=False)
    if code != 0 or record is None:
        return code
    if record.worker_agent_id is None or not record.is_contract_delivered:
        sys.stdout.write(
            "app build: recorded; the worker does not have the contract yet, and "
            "gets it with the change in it.\n"
        )
        return 0
    if not was_finished:
        sys.stdout.write("app build: recorded, and the worker has the change.\n")
        return 0
    code = runner.arm_wait(app_name)
    if code == 0:
        sys.stdout.write(
            "app build: recorded. The worker had finished, so it is building the "
            "change and will report again; go real on that report.\n"
        )
    return code


def _is_worker_finished(app_name: str, repo_root: Path, record: BuildRecord) -> bool:
    """Whether the current worker has reported everything it was sent as built, by whichever await handed
    the report over."""
    return create_worker.consumed_report_exists(
        repo_root / _task_file(app_name, record.generation),
        "status",
        record.awaited_report,
        repo_root,
    )


def _dones_handed_over(app_name: str, repo_root: Path, record: BuildRecord) -> set[str]:
    """The names of the ``done`` reports the current worker has sent that an await has handed over."""
    task_file = repo_root / _task_file(app_name, record.generation)
    names = [_DONE] + [
        _done_after_change(number) for number in range(1, record.changes_delivered + 1)
    ]
    return {
        name
        for name in names
        if create_worker.consumed_report_exists(task_file, "status", name, repo_root)
    }


def _say_nothing_to_act_on(name: str) -> None:
    """What a wait whose worker no longer builds the app says as it ends, so its exit 0 is not read as a report."""
    sys.stdout.write(
        f"app build: the worker this waited on ({name}) was replaced, or its build "
        "stopped or taken over. There is nothing to act on.\n"
    )


def wait(app_name: str, repo_root: Path, *, runner: Runner) -> int:
    """Launch the app's current worker unless it is launched, send it what it is owed, then block on its next
    report and print it. A ``done`` that does not cover the last change it was sent is printed and waited
    past."""
    record = read_record(app_name, repo_root)
    if record is None:
        return _refuse(f"no build of {app_name!r} is under way.")
    if record.is_taken_over:
        return _refuse(f"you took the build of {app_name!r} over; no worker reports.")
    generation = record.generation
    name = worker_name(app_name, generation)
    task_file = _task_file(app_name, generation)
    if record.worker_agent_id is None:
        code = runner.launch_worker(name, task_file)
        if code != 0:
            sys.stderr.write(
                f"app build: the worker for {app_name} was not launched (see above). "
                f"Fix what it names, then run `relaunch --app {app_name}`.\n"
            )
            return code
        launched_id = parse(repo_root / task_file)["worker_agent_id"]
        launched = update_record(
            app_name,
            repo_root,
            lambda current: (
                current._replace(worker_agent_id=launched_id)
                if current.generation == generation
                else current
            ),
        )
        if launched is None or launched.generation != generation:
            # The build was stopped, or its worker replaced, while this one was being created.
            _say_nothing_to_act_on(name)
            code = runner.destroy_worker(
                name, delete_branches=True, discard_unmerged=True
            )
            if launched is None and code == 0:
                # What `stop` left for this launch to finish with.
                shutil.rmtree(repo_root / build_directory(app_name))
            return code

    deadline = runner.clock() + _CONTRACT_DEADLINE_SECONDS
    next_untaken_check: float | None = None
    while True:
        untaken = read_record(app_name, repo_root)
        is_untaken = (
            untaken is not None
            and untaken.generation == generation
            and untaken.scaffold_commit is not None
            and not untaken.is_contract_delivered
        )
        now = runner.clock()
        if is_untaken and next_untaken_check is None:
            next_untaken_check = now + _UNTAKEN_CONTRACT_CHECK_SECONDS
        # A worker that ended its turn without the contract can only be reached by a message.
        must_send_contract = False
        if is_untaken and now >= deadline:
            # Past the deadline it is sent whatever the worker is doing, to wait for the end of its turn.
            must_send_contract = True
        elif (
            is_untaken and next_untaken_check is not None and now >= next_untaken_check
        ):
            must_send_contract = runner.is_worker_idle(name, repo_root / task_file)
            next_untaken_check = now + _UNTAKEN_CONTRACT_CHECK_SECONDS
        code, record = _deliver_owed(
            app_name, repo_root, runner, must_send_contract=must_send_contract
        )
        if code != 0:
            return code
        if record is None or record.generation != generation or record.is_taken_over:
            _say_nothing_to_act_on(name)
            return 0
        if record.is_contract_delivered:
            break
        if runner.clock() >= deadline:
            sys.stderr.write(
                f"app build: the worker for {app_name} is ready, and the app is not "
                "scaffolded with its contract yet. Run `start`, and arm this wait "
                "again.\n"
            )
            return _REFUSED
        runner.sleep(_CONTRACT_POLL_SECONDS)

    def is_still_wanted() -> bool:
        current = read_record(app_name, repo_root)
        return (
            current is not None
            and current.generation == generation
            and not current.is_taken_over
        )

    dones_seen = _dones_handed_over(app_name, repo_root, record)
    while True:
        code = runner.await_worker(name, task_file, is_still_wanted)
        if code is None:
            _say_nothing_to_act_on(name)
            return 0
        current = read_record(app_name, repo_root)
        if code != 0 or current is None or current.generation != generation:
            return code
        new_dones = _dones_handed_over(app_name, repo_root, current) - dones_seen
        if not new_dones or current.awaited_report in new_dones:
            return code
        # The lead can do nothing with this one, so it is not woken for it.
        dones_seen |= new_dones
        sys.stdout.write(
            "\napp build: the report above crossed with a change to the contract and "
            f"does not cover it. Still waiting for `{current.awaited_report}`.\n\n"
        )
        sys.stdout.flush()


def take_contract(
    app_name: str, task_file: Path, checkout: Path, *, runner: Runner
) -> int:
    """The worker's side of the handoff: wait until the lead has scaffolded the app, take that commit into
    ``checkout``, fill the app's venv there, and print the contract with the file the routes go in.

    ``task_file`` is the worker's own task, in its checkout: it names the lead's checkout, which holds the
    build's record, and its directory names the worker. Running it again prints the same again.
    """
    try:
        lead_work_dir = parse(task_file).get("lead_work_dir")
    except ValueError as exc:
        return _refuse(f"{exc}")
    if lead_work_dir is None:
        return _refuse(
            f"{task_file} names no lead_work_dir, so the build's record cannot be found. "
            "End your turn: the app and its contract arrive as a message."
        )
    repo_root = Path(lead_work_dir)
    own_name = task_file.resolve().parent.name
    deadline = runner.clock() + _TAKE_CONTRACT_WAIT_SECONDS
    while True:
        # Read without the hold: taking it would put the build's directory back after a `stop`.
        record = read_record(app_name, repo_root)
        if (
            record is None
            or record.is_taken_over
            or worker_name(app_name, record.generation) != own_name
        ):
            return _refuse(
                f"the build of {app_name!r} is no longer waiting on this worker. End your turn."
            )
        if record.scaffold_commit is not None:
            break
        if runner.clock() >= deadline:
            sys.stderr.write(
                f"app build: {app_name} is not scaffolded yet. Run this command again.\n"
            )
            return _NOT_YET
        runner.sleep(_CONTRACT_POLL_SECONDS)
    with build_locked(app_name, repo_root):
        record = read_record(app_name, repo_root)
        if (
            record is None
            or record.is_taken_over
            or record.scaffold_commit is None
            or worker_name(app_name, record.generation) != own_name
        ):
            return _refuse(
                f"the build of {app_name!r} changed as you took its contract. Run this command again."
            )
        commit = record.scaffold_commit
        contract = (repo_root / contract_path(app_name)).read_text()
        if not record.is_contract_delivered:
            # The contract as taken holds every change so far, so none of them is owed.
            write_record(
                app_name,
                repo_root,
                record._replace(
                    is_contract_delivered=True,
                    changes_delivered=len(
                        read_changed_requirements(app_name, repo_root)
                    ),
                    awaited_report=_DONE,
                ),
            )
    runner_path = (
        Path("system/apps")
        / package_of(app_name)
        / "src"
        / package_of(app_name)
        / "runner.py"
    )
    # The contract is the worker's from here, so it is printed whatever the two steps below come to.
    if _run(runner, ["git", "merge", "--ff-only", "--quiet", commit], checkout) != 0:
        sys.stderr.write(
            f"app build: could not take commit {commit} into this checkout (see "
            f"above). Take it yourself (`git merge {commit}`, then `uv sync --locked` "
            f"in `{runner_path.parents[2]}/`) before you build.\n"
        )
    elif runner.fill_app_venv(app_name, checkout) != 0:
        sys.stderr.write(
            "app build: the app's venv was not filled (see above). Fill it yourself: "
            f"`uv sync --locked` in `{runner_path.parents[2]}/`.\n"
        )
    scaffolded_runner = checkout / runner_path
    sys.stdout.write(
        _TAKEN_CONTRACT.format(
            app=app_name,
            commit=commit,
            contract=contract.strip(),
            runner_path=runner_path,
            runner=scaffolded_runner.read_text().rstrip()
            if scaffolded_runner.is_file()
            else "(not in this checkout yet)",
        )
    )
    return 0


def relaunch(
    app_name: str, repo_root: Path, *, contract: Path | None = None, runner: Runner
) -> int:
    """Replace the app's worker with a new one, which is given the old one's branch as a reference."""
    if contract is not None and not contract.is_file():
        return _refuse(f"the contract {contract} does not exist; write it first.")
    is_scaffolded = (repo_root / _app_paths(app_name)[0]).is_dir()
    if contract is not None and not is_scaffolded:
        return _refuse(
            f"{app_name} is not scaffolded yet, so there is no app for a new worker "
            "to build: its contract goes to `start`."
        )
    record = read_record(app_name, repo_root)
    if record is None:
        if contract is None:
            return _refuse(
                f"no build of {app_name!r} is under way; pass --contract to start one "
                "for an app that is already scaffolded and committed."
            )
        _remove_earlier_worker_directories(app_name, repo_root)
        record = _new_build(None, ())
    else:
        old_branch = worker_branch(app_name, record.generation)
        has_branch = _branch_exists(runner, old_branch, repo_root)
        if record.worker_agent_id is not None or _may_have_a_worker(
            app_name, repo_root, record.generation, runner
        ):
            code = runner.destroy_worker(
                worker_name(app_name, record.generation),
                delete_branches=False,
                discard_unmerged=False,
            )
            # A launch that failed may have left no agent behind.
            if code != 0 and record.worker_agent_id is not None:
                return code
        record = record._replace(
            generation=record.generation + 1,
            reference_branches=(
                *record.reference_branches,
                *((old_branch,) if has_branch else ()),
            ),
            worker_agent_id=None,
            is_contract_delivered=False,
            awaited_report=_DONE,
            is_taken_over=False,
        )
    if contract is not None:
        write_whole(repo_root / contract_path(app_name), contract.read_text())
    if is_scaffolded and (repo_root / contract_path(app_name)).is_file():
        # The new worker is created from this checkout as it stands, which holds the scaffolded app.
        _, head = _git_output(runner, ["rev-parse", "HEAD"], repo_root)
        record = record._replace(scaffold_commit=head)
    with build_locked(app_name, repo_root):
        _write_task_and_record(app_name, repo_root, record)
    return runner.arm_wait(app_name)


def _is_merged(runner: Runner, branch: str, checkout: Path) -> bool:
    code, _ = _git_output(
        runner, ["merge-base", "--is-ancestor", branch, "HEAD"], checkout
    )
    return code == 0


def _join_worker_build(
    app_name: str, repo_root: Path, record: BuildRecord, runner: Runner
) -> int:
    """Merge the current worker's branch into the live checkout, unless it is there already or was never made."""
    branch = worker_branch(app_name, record.generation)
    if not _branch_exists(runner, branch, repo_root) or _is_merged(
        runner, branch, repo_root
    ):
        return 0
    code = _run(runner, ["git", "merge", "--no-ff", "--no-edit", branch], repo_root)
    if code != 0:
        _run(runner, ["git", "merge", "--abort"], repo_root)
        sys.stderr.write(
            "app build: the worker's build does not merge into the live checkout "
            f"cleanly (see above); nothing was applied. Merge `{branch}` yourself, "
            "keeping your page and its routes, commit, and run this again.\n"
        )
    return code


def take_over(app_name: str, repo_root: Path, *, runner: Runner) -> int:
    """Destroy the worker and merge what it committed into the live checkout, for the lead to finish there."""
    record = read_record(app_name, repo_root)
    if record is None:
        return _refuse(f"no build of {app_name!r} is under way.")
    if _uncommitted_app_changes(runner, app_name, repo_root):
        return _refuse(
            f"{app_name} has changes that are not committed; commit them first."
        )
    if record.worker_agent_id is not None or _may_have_a_worker(
        app_name, repo_root, record.generation, runner
    ):
        code = runner.destroy_worker(
            worker_name(app_name, record.generation),
            delete_branches=False,
            discard_unmerged=False,
        )
        # A launch that failed may have left no agent behind.
        if code != 0 and record.worker_agent_id is not None:
            return code
    update_record(
        app_name,
        repo_root,
        lambda current: current._replace(worker_agent_id=None, is_taken_over=True),
    )
    code = _join_worker_build(app_name, repo_root, record, runner)
    if code == 0:
        sys.stdout.write(
            f"app build: the build of {app_name} is yours, with what the worker "
            "committed in this checkout. The sketch is still what the user sees. "
            "Finish the routes here, commit, and run `go-real`.\n"
        )
    return code


def _remove_worker_and_branches(
    app_name: str,
    repo_root: Path,
    generation: int,
    has_worker: bool,
    runner: Runner,
    *,
    discard: bool,
) -> int:
    """Remove the build's worker and every branch the build made; the first failure's exit code, after
    everything was attempted. ``discard`` drops work nothing else holds."""
    worst = 0
    if has_worker or _may_have_a_worker(app_name, repo_root, generation, runner):
        code = runner.destroy_worker(
            worker_name(app_name, generation),
            delete_branches=True,
            discard_unmerged=discard,
        )
        # A launch that failed may have left no agent behind.
        worst = code if has_worker else 0
    # Earlier workers were destroyed with their branches kept, as references.
    for earlier in range(1, generation + 1):
        branch = worker_branch(app_name, earlier)
        if _branch_exists(runner, branch, repo_root):
            code = _run(runner, ["git", "branch", "-D", "--quiet", branch], repo_root)
            worst = worst or code
    return worst


def _files_marking_a_control_not_built(
    app_name: str, repo_root: Path, runner: Runner
) -> list[str]:
    """The page's files that still mark a control as shown but not working."""
    sketch_paths = scaffold_flask_lib.sketch_script_paths(app_name)
    assets = sketch_paths[0].parent
    _, found = _git_output(
        runner, ["grep", "-l", "-e", _NOT_BUILT_MARKER, "--", str(assets)], repo_root
    )
    sketch_only = {str(path) for path in sketch_paths}
    return [path for path in found.splitlines() if path not in sketch_only]


def _report_failed_swap(
    app_name: str, repo_root: Path, removal: str | None, runner: Runner
) -> None:
    """After the real app failed its check: put back the sketch's scripts that ``removal`` deleted, restart the
    app on them, and tell the lead where that leaves the app."""
    if removal is None:
        restored = "there were no sketch's scripts to put back"
    elif (
        _run(runner, ["git", "revert", "--no-edit", removal], repo_root) == 0
        and runner.restart(app_name) == 0
    ):
        restored = "the sketch's scripts are back and the app runs on them again"
    else:
        sys.stderr.write(
            f"app build: the real {app_name} did not come up cleanly, and putting the "
            f"sketch's scripts back (reverting {removal}) or restarting the app on them "
            "failed too (see above), so the user's sketch may not work. Restore them "
            "first: finish that revert, commit, and run `verify_app.py "
            f"{app_name} --restart`. Then fix what the check named, commit, and run "
            "`go-real` again.\n"
        )
        return
    sys.stderr.write(
        f"app build: the real {app_name} did not come up cleanly (see above), and "
        f"{restored}; the sketch's window still says it is being finalized. The "
        "real routes are in this checkout: fix what the check names here (the "
        "page's files, or a route), commit, and run `go-real` again.\n"
    )


def go_real(
    app_name: str, repo_root: Path, *, marker: str | None = None, runner: Runner
) -> int:
    """Swap the real app in for the sketch: merge the worker's build, delete the sketch's scripts, restart the
    app and check its page, take the sketch's frame down, open the app's window and remove the worker. A page
    that does not load cleanly on the real routes gets the sketch's scripts back. With no build under way the
    app is one the lead built itself behind its sketch, and there is no worker's build to merge or remove."""
    record = read_record(app_name, repo_root)
    sketch_scripts = [
        str(path)
        for path in scaffold_flask_lib.sketch_script_paths(app_name)
        if (repo_root / path).is_file()
    ]
    if record is None and not sketch_scripts:
        return _refuse(
            f"no build of {app_name!r} is under way, and it is not a sketch: there is "
            "nothing to swap in."
        )
    if record is not None and not (
        record.is_taken_over or _is_worker_finished(app_name, repo_root, record)
    ):
        return _refuse(
            f"the worker building {app_name} has not reported `{record.awaited_report}`, "
            "the report that covers everything it was sent. Arm the wait again and go "
            "real on that report (or `take-over` a worker that cannot finish)."
        )
    if _uncommitted_app_changes(runner, app_name, repo_root):
        return _refuse(
            f"{app_name} has changes that are not committed; commit them first."
        )
    not_built = _files_marking_a_control_not_built(app_name, repo_root, runner)
    if not_built:
        return _refuse(
            f"the page still marks a control `{_NOT_BUILT_MARKER}` in "
            f"{', '.join(not_built)}. In the real app every control does what it says: "
            "wire each to its route or take it off the page, commit, and run this again."
        )

    # Best-effort: the user may have closed the sketch's window, or the frame may be down already.
    runner.show_finalizing(app_name, repo_root)
    if record is not None:
        code = _join_worker_build(app_name, repo_root, record, runner)
        if code != 0:
            return code
    removal = None
    if sketch_scripts:
        code = _run(runner, ["git", "rm", "--quiet", "--", *sketch_scripts], repo_root)
        if code != 0:
            return code
        code = _run(
            runner,
            [
                "git",
                "commit",
                "--quiet",
                "-m",
                f"{app_name}: the real routes take the sketch's place",
                "--",
                *sketch_scripts,
            ],
            repo_root,
        )
        if code != 0:
            # The running app loads the sketch's script only while the file is there, so it goes back at once.
            _run(runner, ["git", "checkout", "HEAD", "--", *sketch_scripts], repo_root)
            return code
        _, removal = _git_output(runner, ["rev-parse", "HEAD"], repo_root)
    code = runner.restart_and_check(app_name, marker)
    if code != 0:
        _report_failed_swap(app_name, repo_root, removal, runner)
        return code
    mock_frame.remove_sketch_data(app_name, repo_root)
    for show in (runner.take_frame_down, runner.open_window):
        code = show(app_name, repo_root)
        if code != 0:
            return code
    sys.stdout.write(
        f"app build: the real {app_name} is on the user's screen, and its page loaded "
        "on the real routes with no error. Do not try it out by adding, changing or "
        "deleting records: what it holds now is the user's data.\n"
    )
    # Ahead of what removing the worker prints, which a lead reading the top of this output would stop at.
    sys.stdout.flush()
    if record is None:
        return 0
    # The app is on screen, so the build is over whatever removing its worker comes to.
    with build_locked(app_name, repo_root):
        (repo_root / record_path(app_name)).unlink(missing_ok=True)
    code = _remove_worker_and_branches(
        app_name,
        repo_root,
        record.generation,
        record.worker_agent_id is not None,
        runner,
        discard=False,
    )
    if code != 0:
        branches = ", ".join(
            f"`{worker_branch(app_name, generation)}`"
            for generation in range(1, record.generation + 1)
        )
        sys.stderr.write(
            "app build: the swap is done, and only removing the build's worker or its "
            "branches failed (see above). Do not run `go-real` again: remove what is "
            "left with `uv run --no-sync .agents/skills/launch-task/scripts/"
            f"create_worker.py destroy --name {worker_name(app_name, record.generation)} "
            f"--delete-branches`, then `git branch -D` whichever of {branches} is left.\n"
        )
    return code


def stop(app_name: str, repo_root: Path, *, runner: Runner) -> int:
    """Drop the app's build: its worker, its branches, its changed requirements, and what the build kept of
    its own (the task, the contract, the worker's reports)."""
    if read_record(app_name, repo_root) is None:
        return _refuse(f"no build of {app_name!r} is under way.")
    # Read again in the hold that drops it, so a worker the wait records meanwhile is not missed.
    with build_locked(app_name, repo_root):
        record = read_record(app_name, repo_root)
        (repo_root / record_path(app_name)).unlink(missing_ok=True)
    if record is None:
        return _refuse(f"no build of {app_name!r} is under way.")
    code = _remove_worker_and_branches(
        app_name,
        repo_root,
        record.generation,
        record.worker_agent_id is not None,
        runner,
        discard=True,
    )
    (repo_root / changed_requirements_path(app_name)).unlink(missing_ok=True)
    if code == 0 and record.worker_agent_id is not None:
        # Last, since the worker may write a report there until it is gone. With no worker recorded, the
        # wait may be creating one from the task in there, and removes the directory once it has destroyed it.
        shutil.rmtree(repo_root / build_directory(app_name))
    return code


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Start, steer and finish the real build of a new app behind its sketch."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    launch_parser = subparsers.add_parser(
        "launch",
        help="Before the app exists: start its build worker in the background, so it is "
        "ready by the time the app is scaffolded and its contract written.",
    )
    start_parser = subparsers.add_parser(
        "start",
        # An abbreviation would take one of the scaffold's own arguments for one of these.
        allow_abbrev=False,
        help="Scaffold the app, commit it, and give the build its contract (launching "
        "the build first unless `launch` did). Every argument not listed here goes to "
        "the scaffold command as given.",
    )
    start_parser.add_argument(
        "--contract",
        required=True,
        type=Path,
        help="The contract the worker builds to: the routes, what each answers, where state is stored.",
    )
    for subparser in (launch_parser, start_parser):
        subparser.add_argument("--name", required=True, help="The app's name.")
        subparser.add_argument(
            "--staged-scripts",
            default=None,
            help="For an app over fetched data: the directory under data/ holding the fetch "
            "scripts and sample.json, which the worker is given a copy of.",
        )
        subparser.add_argument(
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

    take_over_parser = subparsers.add_parser(
        "take-over",
        help="For a worker that cannot finish: destroy it and merge what it committed "
        "into this checkout, where you finish the build yourself.",
    )

    go_real_parser = subparsers.add_parser(
        "go-real",
        help="Swap the real app in for the sketch, and remove the worker.",
    )
    go_real_parser.add_argument(
        "--marker",
        default=None,
        help="Text on the real app's page once it has loaded, checked after the restart.",
    )

    stop_parser = subparsers.add_parser(
        "stop",
        help="Drop the build: destroy the worker and its work.",
    )
    take_contract_parser = subparsers.add_parser(
        "take-contract",
        help="For the worker, from its own checkout: wait until the app is scaffolded, "
        "take it into that checkout, and print its contract.",
    )
    take_contract_parser.add_argument("--app", required=True, help="The app's name.")
    take_contract_parser.add_argument(
        "--task-file",
        required=True,
        type=Path,
        help="The worker's own task file, which names the lead's checkout.",
    )
    take_contract_parser.add_argument(
        "--checkout",
        default=".",
        type=Path,
        help="The worker's checkout, which takes the app (default: current directory).",
    )
    wait_parser = subparsers.add_parser(
        "wait",
        help="Launch the app's worker unless it is launched, then wait for its next report "
        "and print it. Run it through run_in_background.py --waiter.",
    )
    app_parsers = (
        amend_parser,
        relaunch_parser,
        take_over_parser,
        go_real_parser,
        stop_parser,
        wait_parser,
    )
    for subparser in app_parsers:
        subparser.add_argument("--app", required=True, help="The app's name.")
    for subparser in (launch_parser, start_parser, *app_parsers):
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
    if args.command == "take-contract":
        return take_contract(
            args.app, args.task_file.resolve(), args.checkout.resolve(), runner=runner
        )
    repo_root = Path(args.repo_root).resolve()
    # The workspace's code this calls resolves its paths from the repo root.
    os.chdir(repo_root)
    if args.command == "launch":
        return launch(
            args.name,
            repo_root,
            staged_scripts=args.staged_scripts,
            reference_branches=args.reference_branch,
            runner=runner,
        )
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
    if args.command == "take-over":
        return take_over(args.app, repo_root, runner=runner)
    if args.command == "go-real":
        return go_real(args.app, repo_root, marker=args.marker, runner=runner)
    if args.command == "stop":
        return stop(args.app, repo_root, runner=runner)
    return wait(args.app, repo_root, runner=runner)


if __name__ == "__main__":
    sys.exit(main())
