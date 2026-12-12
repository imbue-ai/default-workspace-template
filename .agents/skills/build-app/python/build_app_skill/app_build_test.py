"""Tests for ``app_build.py``.

The build runs in a real git checkout under ``tmp_path``, since what the commands do to
it (what is committed before the worker starts, what going real merges and removes, what
a dropped build leaves behind) is the behavior that matters. The workspace's own code the
script calls (the scaffold, the worker launcher, the sketch's frame, the app's restart)
is stood in for by a runner that records each call and does to the checkout the little
the real one would that the script relies on: the scaffold writes the app's files, the
launcher stamps the worker's id into its task and cuts its branch, and a destroy that
deletes branches deletes them.
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from build_app_skill import app_build, build_record

_APP = "inbox-status"
_WORKER = "build-inbox-status"
_WORKER_ID = "agent-00000000000000000000000000abcdef"
_CONTRACT = "GET /api/items answers every saved item.\n"
# The first word of each call the stand-in runner records, by what was called.
_SCAFFOLD = "scaffold"
_CHECK_NAME = "check-name"
_ARM_WAIT = "arm-wait"
_CREATE_WORKER = "create-worker"
_MOCK_FRAME = "mock-frame"
_RESTART_AND_CHECK = "restart-and-check"
_RESTART = "restart"
_OPEN_WINDOW = "open-window"
_FILL_VENV = "fill-venv"
_ASSETS = Path("system/apps/inbox_status/src/inbox_status/assets")
_RUNNER_PY = Path("system/apps/inbox_status/src/inbox_status/runner.py")


def _git_env() -> dict[str, str]:
    return {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_AUTHOR_NAME": "Test Workspace",
        "GIT_AUTHOR_EMAIL": "workspace@example.invalid",
        "GIT_COMMITTER_NAME": "Test Workspace",
        "GIT_COMMITTER_EMAIL": "workspace@example.invalid",
    }


def _git(checkout: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(checkout), *args],
        capture_output=True,
        text=True,
        check=True,
        env=_git_env(),
    )
    return result.stdout.strip()


@dataclass
class _BuildRunner(app_build.Runner):
    """Runs git for real, and records every call to the workspace's own code as a list of words, answering it
    from ``codes`` (keyed by words the call contains, the longest match winning; 0 otherwise). Each ``await``
    hands over the next of ``reports`` (a report's name), and the report the worker was last told to send when
    none is left.
    Time passes only as the script sleeps."""

    repo: Path
    codes: dict[tuple[str, ...], int] = field(default_factory=dict)
    reports: list[str] = field(default_factory=list)
    calls: list[list[str]] = field(default_factory=list)
    now: float = 0.0
    # Whether the worker has ended its turn, as the launcher would report it.
    is_idle: bool = True

    def run(self, argv: Sequence[str], **kwargs):
        assert argv[0] == "git", argv
        return subprocess.run(list(argv), env=_git_env(), **kwargs)

    def _called(self, argv: list[str]) -> int:
        self.calls.append(argv)
        longest_first = sorted(self.codes.items(), key=lambda item: -len(item[0]))
        code = next(
            (
                code
                for words, code in longest_first
                if all(word in argv for word in words)
            ),
            0,
        )
        if code == 0:
            self._stand_in_for(argv)
        return code

    def scaffold(self, arguments: Sequence[str]) -> int:
        return self._called([_SCAFFOLD, *arguments])

    def check_name(self, app_name: str, repo_root: Path) -> int:
        return self._called([_CHECK_NAME, app_name])

    def arm_wait(self, app_name: str) -> int:
        return self._called([_ARM_WAIT, app_name])

    def launch_worker(self, name: str, task_file: Path) -> int:
        # The real launch keeps a log whether or not it succeeds.
        (self.repo / app_build.launch_log_path(name, task_file)).write_text("")
        return self._called(
            [_CREATE_WORKER, "launch", "--name", name, "--task-file", str(task_file)]
        )

    def await_worker(
        self, name: str, task_file: Path, is_still_wanted: Callable[[], bool]
    ) -> int | None:
        code = self._called(
            [_CREATE_WORKER, "await", "--name", name, "--task-file", str(task_file)]
        )
        return code if is_still_wanted() else None

    def send_to_worker(self, task_file: Path, message: str) -> int:
        return self._called(
            [_CREATE_WORKER, "reply", "--task-file", str(task_file), "-m", message]
        )

    def destroy_worker(
        self, name: str, *, delete_branches: bool, discard_unmerged: bool
    ) -> int:
        return self._called(
            [
                _CREATE_WORKER,
                "destroy",
                "--name",
                name,
                *(["--delete-branches"] if delete_branches else []),
                *(["--discard-unmerged"] if discard_unmerged else []),
            ]
        )

    def show_finalizing(self, app_name: str, repo_root: Path) -> int:
        return self._called([_MOCK_FRAME, "finalizing", app_name])

    def take_frame_down(self, app_name: str, repo_root: Path) -> int:
        return self._called([_MOCK_FRAME, "down", app_name])

    def restart_and_check(self, app_name: str, marker: str | None) -> int:
        return self._called(
            [
                _RESTART_AND_CHECK,
                app_name,
                *(["--marker", marker] if marker is not None else []),
            ]
        )

    def restart(self, app_name: str) -> int:
        return self._called([_RESTART, app_name])

    def open_window(self, app_name: str, repo_root: Path) -> int:
        return self._called([_OPEN_WINDOW, app_name])

    def fill_app_venv(self, app_name: str, checkout: Path) -> int:
        return self._called([_FILL_VENV, app_name, str(checkout)])

    def is_worker_idle(self, name: str, task_file: Path) -> bool:
        return self.is_idle

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def clock(self) -> float:
        return self.now

    def _stand_in_for(self, argv: list[str]) -> None:
        if _SCAFFOLD in argv:
            assets = self.repo / _ASSETS
            assets.mkdir(parents=True)
            (self.repo / _RUNNER_PY).write_text("ROUTES = ['/']\n")
            (assets / "page.html").write_text("<h1>inbox</h1>\n")
            (assets / "sketch.js").write_text("answerRoutes({});\n")
            (assets / "sketch_routes.js").write_text(
                "export function answerRoutes() {}\n"
            )
            for generated in ("system/config/apps", "system/supervisord.conf.d"):
                (self.repo / generated).mkdir(parents=True, exist_ok=True)
            (self.repo / "system/config/apps/inbox-status.toml").write_text(
                "port = 1\n"
            )
            (self.repo / "system/supervisord.conf.d/inbox-status.conf").write_text("")
        elif _CREATE_WORKER in argv and "launch" in argv:
            task = self.repo / argv[argv.index("--task-file") + 1]
            task.write_text(
                task.read_text().replace(
                    "---\n",
                    f"---\nlead_agent: lead\nworker_agent_id: {_WORKER_ID}\n",
                    1,
                )
            )
            _git(self.repo, "branch", f"mngr/{argv[argv.index('--name') + 1]}", "HEAD")
        elif _CREATE_WORKER in argv and "await" in argv:
            # With nothing else queued, the worker reports what it was last told to.
            report = (
                self.reports.pop(0)
                if self.reports
                else _record(self.repo).awaited_report
            )
            task = Path(argv[argv.index("--task-file") + 1])
            consumed = self.repo / task.parent / "reports" / "consumed"
            consumed.mkdir(parents=True, exist_ok=True)
            kind = "status" if report.startswith("done") else "milestone"
            (
                consumed / f"{len(list(consumed.iterdir())):04d}-{kind}-{report}.md"
            ).write_text(f"{report}\n")
        elif _CREATE_WORKER in argv and "destroy" in argv:
            branch = f"mngr/{argv[argv.index('--name') + 1]}"
            if "--delete-branches" in argv and branch in _branches(self.repo):
                _git(self.repo, "branch", "-D", branch)

    def commands(self, *words: str) -> list[list[str]]:
        """The recorded commands containing every one of ``words``."""
        return [argv for argv in self.calls if all(word in argv for word in words)]

    def messages(self) -> list[str]:
        """What the worker was sent, in order."""
        return [argv[-1] for argv in self.commands(_CREATE_WORKER, "reply")]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A workspace checkout with one commit, ``data/`` ignored as the workspace ignores it."""
    checkout = tmp_path / "workspace"
    checkout.mkdir()
    (checkout / ".gitignore").write_text("data/\n")
    _git(checkout, "init", "-q", "-b", "main")
    _git(checkout, "add", "-A")
    _git(checkout, "commit", "-q", "-m", "workspace")
    return checkout


def _contract(repo: Path, text: str = _CONTRACT) -> Path:
    path = repo / "data" / "my-contract.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def _launched(repo: Path, runner: _BuildRunner) -> None:
    assert app_build.launch(_APP, repo, runner=runner) == 0


def _started(repo: Path, runner: _BuildRunner) -> None:
    """A build launched before its app existed, then given the scaffolded app and its contract."""
    _launched(repo, runner)
    code = app_build.start(
        _APP, _contract(repo), ["--description", "inbox"], repo, runner=runner
    )
    assert code == 0


def _built(repo: Path, runner: _BuildRunner) -> None:
    """A build whose worker was launched, sent the contract, and has reported ``done``, as the background
    ``wait`` leaves it."""
    _started(repo, runner)
    assert app_build.wait(_APP, repo, runner=runner) == 0


def _record(repo: Path) -> build_record.BuildRecord:
    record = build_record.read_record(_APP, repo)
    assert record is not None
    return record


def _is_finished(repo: Path) -> bool:
    return app_build._is_worker_finished(_APP, repo, _record(repo))


def _task_text(repo: Path, generation: int = 1) -> str:
    return (repo / app_build._task_file(_APP, generation)).read_text()


def _worker_commits(
    repo: Path, tmp_path: Path, branch: str, path: Path, text: str
) -> None:
    """A commit on the worker's branch writing ``text`` to ``path``, made in a checkout of its own."""
    worktree = tmp_path / f"worker-{path.name}"
    _git(repo, "worktree", "add", "-q", str(worktree), branch)
    (worktree / path).write_text(text)
    _git(worktree, "add", "-A")
    _git(worktree, "commit", "-q", "-m", f"write {path.name}")
    _git(repo, "worktree", "remove", str(worktree))


def _lead_commits(repo: Path, path: Path, text: str) -> None:
    (repo / path).write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", f"sketch: {path.name}")


def _branches(repo: Path) -> list[str]:
    return _git(repo, "branch", "--format=%(refname:short)").splitlines()


def test_launch_arms_the_wait_before_the_app_exists(repo: Path) -> None:
    runner = _BuildRunner(repo)

    _launched(repo, runner)

    assert runner.calls == [[_CHECK_NAME, _APP], [_ARM_WAIT, _APP]]
    record = _record(repo)
    assert (record.worker_agent_id, record.scaffold_commit) == (None, None)
    # The worker's task gives the command that takes the app from this checkout, and how to report.
    task = _task_text(repo)
    assert (
        f"take-contract --app {_APP} --task-file {app_build._task_file(_APP, 1)}"
        in task
    )
    assert f"parse_task_frontmatter.py {app_build._task_file(_APP, 1)})" in task


def test_launch_refuses_a_name_no_app_can_take_and_a_second_build(
    repo: Path,
) -> None:
    refused = _BuildRunner(repo, codes={(_CHECK_NAME,): 1})
    assert app_build.launch(_APP, repo, runner=refused) == 2
    assert refused.commands(_ARM_WAIT) == []
    assert build_record.read_record(_APP, repo) is None

    runner = _BuildRunner(repo)
    _launched(repo, runner)
    assert app_build.launch(_APP, repo, runner=runner) == 2


def test_start_commits_the_scaffold_and_gives_a_launched_build_its_commit(
    repo: Path,
) -> None:
    runner = _BuildRunner(repo)
    _launched(repo, runner)
    runner.calls.clear()

    code = app_build.start(
        _APP, _contract(repo), ["--description", "inbox"], repo, runner=runner
    )

    assert code == 0
    assert _git(repo, "status", "--porcelain") == ""
    assert str(_RUNNER_PY) in _git(repo, "show", "--name-only", "--format=", "HEAD")
    # The wait is armed already, and the worker takes the commit itself.
    assert runner.calls == [
        [_SCAFFOLD, "--name", _APP, "--description", "inbox", "--start"]
    ]
    assert _record(repo).scaffold_commit == _git(repo, "rev-parse", "HEAD")


def test_start_alone_launches_the_build_once_the_scaffold_is_committed(
    repo: Path,
) -> None:
    runner = _BuildRunner(repo)

    code = app_build.start(
        _APP, _contract(repo), ["--description", "inbox"], repo, runner=runner
    )

    assert code == 0
    # The worker is created from the committed tip, so the app is in it before anything is armed.
    assert _git(repo, "status", "--porcelain") == ""
    assert runner.calls == [
        [_SCAFFOLD, "--name", _APP, "--description", "inbox", "--start"],
        [_ARM_WAIT, _APP],
    ]
    assert _record(repo).scaffold_commit == _git(repo, "rev-parse", "HEAD")


def test_a_failed_scaffold_starts_no_build_and_leaves_a_launched_one_waiting(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runner = _BuildRunner(repo, codes={(_SCAFFOLD,): 1})
    head = _git(repo, "rev-parse", "HEAD")

    assert app_build.start(_APP, _contract(repo), [], repo, runner=runner) == 1

    assert len(runner.calls) == 1
    assert build_record.read_record(_APP, repo) is None
    assert _git(repo, "rev-parse", "HEAD") == head

    _launched(repo, runner)
    assert app_build.start(_APP, _contract(repo), [], repo, runner=runner) == 1
    assert _record(repo).scaffold_commit is None
    assert f"stop --app {_APP}" in capsys.readouterr().err


def test_start_refuses_a_missing_contract_a_second_start_and_what_only_launch_takes(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runner = _BuildRunner(repo)
    missing = repo / "data" / "missing.md"
    assert app_build.start(_APP, missing, [], repo, runner=runner) == 2
    assert runner.calls == []
    _launched(repo, runner)
    staged = "data/.tasks/fetch-process-show/inbox"
    (repo / staged).mkdir(parents=True)

    code = app_build.start(
        _APP, _contract(repo), [], repo, staged_scripts=staged, runner=runner
    )
    assert code == 2
    assert runner.commands(_SCAFFOLD) == []
    # A change needs a contract to change.
    assert app_build.amend(_APP, "Add a done flag.", repo, runner=runner) == 2
    assert app_build.read_changed_requirements(_APP, repo) == []

    assert app_build.start(_APP, _contract(repo), [], repo, runner=runner) == 0
    assert app_build.start(_APP, _contract(repo), [], repo, runner=runner) == 2
    assert "relaunch --contract" in capsys.readouterr().err


def test_a_worker_that_ended_its_turn_without_taking_the_app_is_sent_it_as_a_message(
    repo: Path,
) -> None:
    runner = _BuildRunner(repo)
    _started(repo, runner)
    assert runner.messages() == []
    runner.calls.clear()
    task_file = str(app_build._task_file(_APP, 1))

    assert app_build.wait(_APP, repo, runner=runner) == 0
    assert app_build.wait(_APP, repo, runner=runner) == 0

    launch, contract, first_await, second_await = runner.calls
    assert launch == [
        _CREATE_WORKER,
        "launch",
        "--name",
        _WORKER,
        "--task-file",
        task_file,
    ]
    # The message has the worker do what `take-contract` would have done for it.
    assert f"git merge --ff-only {_record(repo).scaffold_commit}" in contract[-1]
    assert _CONTRACT.strip() in contract[-1]
    assert (
        first_await
        == second_await
        == [_CREATE_WORKER, "await", "--name", _WORKER, "--task-file", task_file]
    )
    assert build_record.worker_agent_id(_APP, repo) == _WORKER_ID


def test_a_build_started_while_its_worker_waits_sends_the_app_and_contract_once(
    repo: Path,
) -> None:
    """The worker is launched and ready before the lead has scaffolded the app, and never takes it: the wait
    holds off awaiting a report, and sends the contract exactly once."""

    runner = _StartedWhileTheWorkerWaits(repo)
    _launched(repo, runner)

    assert app_build.wait(_APP, repo, runner=runner) == 0

    (message,) = runner.messages()
    assert _CONTRACT.strip() in message
    assert len(runner.commands(_CREATE_WORKER, "await")) == 1


def test_a_worker_that_never_ends_its_turn_or_takes_the_app_is_sent_it_at_the_deadline(
    repo: Path,
) -> None:
    runner = _StartedWhileTheWorkerWaits(repo, is_idle=False)
    _launched(repo, runner)

    assert app_build.wait(_APP, repo, runner=runner) == 0

    (message,) = runner.messages()
    assert _CONTRACT.strip() in message
    assert runner.now >= app_build._CONTRACT_DEADLINE_SECONDS
    assert len(runner.commands(_CREATE_WORKER, "await")) == 1


class _StartedWhileTheWorkerWaits(_BuildRunner):
    """The lead runs ``start`` while something is sleeping on it."""

    def sleep(self, seconds: float) -> None:
        super().sleep(seconds)
        if _record(self.repo).scaffold_commit is None:
            code = app_build.start(
                _APP, _contract(self.repo), [], self.repo, runner=self
            )
            assert code == 0


def _worker_checkout(
    repo: Path, tmp_path: Path, generation: int = 1
) -> tuple[Path, Path]:
    """A checkout of the worker's own, cut from the lead's as it stands, and the worker's task file in it, as
    the launcher copies it in: naming the lead's checkout."""
    checkout = tmp_path / f"worker-checkout-{generation}"
    _git(repo, "worktree", "add", "-q", "-b", checkout.name, str(checkout), "HEAD")
    relative = app_build._task_file(_APP, generation)
    task_file = checkout.joinpath(relative)
    task_file.parent.mkdir(parents=True)
    stamped = (
        repo.joinpath(relative)
        .read_text()
        .replace("---\n", f"---\nlead_work_dir: {repo}\n", 1)
    )
    task_file.write_text(stamped)
    return checkout, task_file


def test_the_worker_takes_the_app_and_its_contract_as_soon_as_the_lead_has_scaffolded_it(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runner = _StartedWhileTheWorkerWaits(repo, is_idle=False)
    _launched(repo, runner)
    checkout, task_file = _worker_checkout(repo, tmp_path)
    assert not checkout.joinpath(_RUNNER_PY).exists()

    assert app_build.take_contract(_APP, task_file, checkout, runner=runner) == 0

    taken = capsys.readouterr().out
    assert _CONTRACT.strip() in taken
    # The scaffolded app is in the worker's checkout, with its venv filled, and the file its routes go in is shown.
    assert checkout.joinpath(_RUNNER_PY).read_text() == "ROUTES = ['/']\n"
    assert "ROUTES = ['/']" in taken
    assert runner.commands(_FILL_VENV) == [[_FILL_VENV, _APP, str(checkout)]]
    # Nothing is sent to a worker that took the contract itself, however long the wait then runs.
    runner.is_idle = True
    assert app_build.wait(_APP, repo, runner=runner) == 0
    assert runner.messages() == []
    # Asked again, the worker is given the same again, and nothing is counted twice.
    assert app_build.take_contract(_APP, task_file, checkout, runner=runner) == 0
    taken_again = capsys.readouterr().out
    assert _CONTRACT.strip() in taken_again and taken.endswith(taken_again)
    assert _record(repo).changes_delivered == 0


def test_a_change_made_before_the_worker_takes_the_contract_is_in_it_and_is_not_sent_again(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runner = _BuildRunner(repo)
    _started(repo, runner)
    assert app_build.amend(_APP, "Add a done flag.", repo, runner=runner) == 0
    checkout, task_file = _worker_checkout(repo, tmp_path)

    assert app_build.take_contract(_APP, task_file, checkout, runner=runner) == 0

    assert "- Add a done flag." in capsys.readouterr().out
    assert (_record(repo).changes_delivered, runner.messages()) == (1, [])
    assert app_build.wait(_APP, repo, runner=runner) == 0
    assert app_build.amend(_APP, "Add a due date.", repo, runner=runner) == 0
    (change,) = runner.messages()
    assert "`--name done-after-change-2`" in change


def test_a_worker_still_in_its_turn_is_not_sent_the_contract_it_has_yet_to_take(
    repo: Path, tmp_path: Path
) -> None:
    """The worker is still reading when the app exists: a message then would wait for the end of its turn."""

    class _TakesAfterReading(_BuildRunner):
        def sleep(self, seconds: float) -> None:
            super().sleep(seconds)
            if self.now >= 30 and not _record(self.repo).is_contract_delivered:
                checkout, task_file = _worker_checkout(self.repo, tmp_path)
                assert (
                    app_build.take_contract(_APP, task_file, checkout, runner=self) == 0
                )

    runner = _TakesAfterReading(repo, is_idle=False)
    _started(repo, runner)

    assert app_build.wait(_APP, repo, runner=runner) == 0

    assert runner.messages() == []
    assert len(runner.commands(_CREATE_WORKER, "await")) == 1


def test_taking_a_contract_that_has_not_come_says_to_ask_again_and_a_stopped_build_has_none(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runner = _BuildRunner(repo)
    _launched(repo, runner)
    checkout, task_file = _worker_checkout(repo, tmp_path)

    assert app_build.take_contract(_APP, task_file, checkout, runner=runner) == 3
    assert runner.now >= 100
    assert "Run this command again." in capsys.readouterr().err

    assert app_build.stop(_APP, repo, runner=runner) == 0
    assert app_build.take_contract(_APP, task_file, checkout, runner=runner) == 2


def test_a_worker_that_was_replaced_is_refused_the_contract_and_its_replacement_takes_it_at_once(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runner = _BuildRunner(repo)
    _started(repo, runner)
    replaced_checkout, replaced_task = _worker_checkout(repo, tmp_path)
    assert app_build.relaunch(_APP, repo, runner=runner) == 0
    checkout, task_file = _worker_checkout(repo, tmp_path, generation=2)

    assert (
        app_build.take_contract(_APP, replaced_task, replaced_checkout, runner=runner)
        == 2
    )
    assert app_build.take_contract(_APP, task_file, checkout, runner=runner) == 0

    assert runner.now == 0
    assert _CONTRACT.strip() in capsys.readouterr().out


def test_a_build_stopped_while_its_wait_waits_for_the_contract_ends_the_wait_saying_so(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The wait's exit code and output are what the lead reads; an exit 0 with nothing printed reads as a report
    that never came."""

    class _StoppedWhileWaiting(_BuildRunner):
        def sleep(self, seconds: float) -> None:
            super().sleep(seconds)
            assert app_build.stop(_APP, self.repo, runner=_BuildRunner(self.repo)) == 0

    runner = _StoppedWhileWaiting(repo)
    _launched(repo, runner)

    assert app_build.wait(_APP, repo, runner=runner) == 0

    assert "There is nothing to act on." in capsys.readouterr().out
    assert runner.commands(_CREATE_WORKER, "await") == []


def test_a_worker_left_without_its_app_is_not_awaited_and_the_wait_says_what_is_missing(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An idle worker with no report reads as a dead one, so the wait must not start watching for a report
    until the worker has something to build."""
    runner = _BuildRunner(repo)
    _launched(repo, runner)

    code = app_build.wait(_APP, repo, runner=runner)

    assert code == 2
    assert runner.commands(_CREATE_WORKER, "await") == []
    assert "Run `start`" in capsys.readouterr().err
    assert build_record.worker_agent_id(_APP, repo) == _WORKER_ID


def test_a_launch_keeps_its_commands_progress_out_of_what_wakes_the_chat(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    noisy = ["sh", "-c", "echo progress >&2; echo result"]
    log_path = tmp_path / "launch.log"
    with log_path.open("w") as log:
        runner = app_build.LaunchLogged(log)
        answered = runner.run(noisy, stdout=subprocess.PIPE, text=True)
        read_by_the_launcher = runner.run(noisy, capture_output=True, text=True)

    assert answered.stdout == "result\n"
    assert read_by_the_launcher.stderr == "progress\n"
    assert log_path.read_text() == "progress\n"
    assert capfd.readouterr().err == ""


def test_a_failed_launch_keeps_the_launchers_own_explanation_in_its_log_and_prints_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    worker_directory = tmp_path / _WORKER
    worker_directory.mkdir()

    code = app_build.Runner().launch_worker(_WORKER, worker_directory / "task.md")

    logged = (tmp_path / f"{_WORKER}.launch.log").read_text()
    assert code != 0
    assert "--task-file not found" in logged
    assert capsys.readouterr().err == logged


def test_a_failed_launch_ends_the_wait_with_its_code_and_awaits_nothing(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runner = _BuildRunner(repo, codes={(_CREATE_WORKER, "launch"): 2})
    _started(repo, runner)

    code = app_build.wait(_APP, repo, runner=runner)

    assert code == 2
    assert runner.commands(_CREATE_WORKER, "await") == []
    assert build_record.worker_agent_id(_APP, repo) is None
    assert f"relaunch --app {_APP}" in capsys.readouterr().err


def test_amend_reaches_the_worker_and_is_recorded_for_the_harden_pass(
    repo: Path,
) -> None:
    runner = _BuildRunner(repo, reports=["contract-change"])
    _built(repo, runner)
    runner.calls.clear()

    code = app_build.amend(
        _APP, "Each item also has `due`, an optional date.", repo, runner=runner
    )

    assert code == 0
    (message,) = runner.messages()
    assert "Each item also has `due`, an optional date." in message
    # The worker has not finished, so the wait that is armed is the one its next report ends.
    assert runner.commands(_ARM_WAIT) == []
    assert app_build.read_changed_requirements(_APP, repo) == [
        "Each item also has `due`, an optional date."
    ]
    contract = (repo / app_build.contract_path(_APP)).read_text()
    assert contract.startswith(_CONTRACT)
    assert (
        "## Changes since the build started\n\n- Each item also has `due`" in contract
    )
    recorded = json.loads(
        (repo / app_build.changed_requirements_path(_APP)).read_text()
    )
    assert recorded["app"] == _APP
    assert recorded["changes"][0]["at"]


def test_amend_writes_the_change_only_while_it_holds_the_build(repo: Path) -> None:
    """The wait sends the contract and counts the changes in it with the build held, so a change written
    between those two reads would be counted as sent without ever reaching the worker."""
    runner = _BuildRunner(repo)
    _started(repo, runner)
    contract = repo / app_build.contract_path(_APP)
    before = contract.read_text()

    with build_record.build_locked(_APP, repo):
        amending = threading.Thread(
            target=app_build.amend,
            args=(_APP, "Add a done flag.", repo),
            kwargs={"runner": runner},
        )
        amending.start()
        amending.join(timeout=0.5)
        assert amending.is_alive()
        assert contract.read_text() == before
        assert app_build.read_changed_requirements(_APP, repo) == []
    amending.join(timeout=10)

    assert not amending.is_alive()
    assert "- Add a done flag." in contract.read_text()
    assert app_build.read_changed_requirements(_APP, repo) == ["Add a done flag."]


def test_amend_only_records_when_no_worker_is_building_the_app(repo: Path) -> None:
    runner = _BuildRunner(repo)

    assert app_build.amend(_APP, "Items are shared.", repo, runner=runner) == 0

    assert runner.calls == []
    assert app_build.read_changed_requirements(_APP, repo) == ["Items are shared."]


def test_a_change_made_before_the_worker_has_the_contract_reaches_it_in_the_contract(
    repo: Path,
) -> None:
    runner = _BuildRunner(repo)
    _started(repo, runner)

    assert app_build.amend(_APP, "Add a done flag.", repo, runner=runner) == 0
    assert runner.messages() == []
    assert app_build.wait(_APP, repo, runner=runner) == 0

    (message,) = runner.messages()
    assert _CONTRACT.strip() in message and "- Add a done flag." in message
    assert _record(repo).changes_delivered == 1


def test_a_change_after_the_worker_finished_goes_back_to_it_and_holds_the_swap_until_it_reports_the_change(
    repo: Path,
) -> None:
    runner = _BuildRunner(repo)
    _built(repo, runner)
    assert _is_finished(repo)
    runner.calls.clear()

    assert app_build.amend(_APP, "Add a done flag.", repo, runner=runner) == 0

    (message,) = runner.messages()
    assert "`--name done-after-change-1`" in message
    assert runner.commands(_ARM_WAIT) == [[_ARM_WAIT, _APP]]
    assert app_build.go_real(_APP, repo, runner=runner) == 2
    assert app_build.wait(_APP, repo, runner=runner) == 0
    assert app_build.go_real(_APP, repo, runner=runner) == 0


def test_a_wait_goes_on_past_a_done_that_does_not_cover_the_last_change(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A change reaches the worker as it is finishing, and its plain ``done`` is handed over afterwards: the
    wait does not end on it, so the lead is woken only by the report that names the change."""
    runner = _BuildRunner(repo, reports=["contract-change", "done"])
    _built(repo, runner)
    assert app_build.amend(_APP, "Add a done flag.", repo, runner=runner) == 0
    runner.calls.clear()

    assert app_build.wait(_APP, repo, runner=runner) == 0

    assert len(runner.commands(_CREATE_WORKER, "await")) == 2
    assert "Still waiting for `done-after-change-1`" in capsys.readouterr().out
    assert app_build.go_real(_APP, repo, runner=runner) == 0


def test_a_done_handed_over_before_its_change_was_sent_does_not_let_the_app_go_real(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runner = _BuildRunner(repo)
    _built(repo, runner)
    assert app_build.amend(_APP, "Add a done flag.", repo, runner=runner) == 0

    assert app_build.go_real(_APP, repo, runner=runner) == 2
    assert "`done-after-change-1`" in capsys.readouterr().err


def test_a_wait_still_ends_on_a_milestone_while_a_change_is_owed(repo: Path) -> None:
    runner = _BuildRunner(repo, reports=["contract-change", "spend-estimate"])
    _built(repo, runner)
    assert app_build.amend(_APP, "Add a done flag.", repo, runner=runner) == 0
    runner.calls.clear()

    assert app_build.wait(_APP, repo, runner=runner) == 0

    assert len(runner.commands(_CREATE_WORKER, "await")) == 1
    assert not _is_finished(repo)


def test_only_a_done_report_finishes_the_worker(repo: Path) -> None:
    runner = _BuildRunner(repo, reports=["spend-estimate", "done"])
    _started(repo, runner)

    assert app_build.wait(_APP, repo, runner=runner) == 0
    assert not _is_finished(repo)
    assert app_build.go_real(_APP, repo, runner=runner) == 2

    assert app_build.wait(_APP, repo, runner=runner) == 0
    assert _is_finished(repo)


def test_a_done_handed_over_by_the_launchers_own_await_lets_the_app_go_real(
    repo: Path,
) -> None:
    """After a timed-out wait the lead may re-arm the launcher's ``await`` with a longer timeout, as
    lead-proxy's liveness guide says; the ``done`` it archives finishes the build all the same."""
    runner = _BuildRunner(repo, reports=["contract-change"])
    _built(repo, runner)
    assert app_build.go_real(_APP, repo, runner=runner) == 2

    consumed = repo / app_build._consumed_reports(_APP, 1)
    (consumed / "20260102T030405Z-status-done.md").write_text("done\n")

    assert app_build.go_real(_APP, repo, runner=runner) == 0


def test_an_earlier_app_of_the_same_names_finished_worker_does_not_finish_the_new_build(
    repo: Path,
) -> None:
    """A removed app's build left its worker's reports behind; the new build is not finished by them."""
    consumed = repo / app_build._consumed_reports(_APP, 1)
    consumed.mkdir(parents=True)
    (consumed / "20260102T030405Z-status-done.md").write_text("done\n")
    runner = _BuildRunner(repo, reports=["contract-change"])

    _built(repo, runner)

    assert not _is_finished(repo)


def test_a_launch_relaunched_before_start_is_not_given_an_earlier_apps_contract(
    repo: Path,
) -> None:
    """A removed app of the same name left its contract behind; until ``start`` there is no contract for the
    new worker to be sent."""
    earlier = repo / app_build.contract_path(_APP)
    earlier.parent.mkdir(parents=True)
    earlier.write_text("GET /api/old answers the removed app's records.\n")
    runner = _BuildRunner(repo, codes={(_CREATE_WORKER, "launch"): 2})
    _launched(repo, runner)
    assert app_build.wait(_APP, repo, runner=runner) == 2
    runner.codes.clear()

    assert app_build.relaunch(_APP, repo, runner=runner) == 0
    assert _record(repo).scaffold_commit is None
    assert app_build.wait(_APP, repo, runner=runner) == 2
    assert runner.messages() == []


def test_recovering_from_a_failed_scaffold_commit_keeps_what_start_was_given_and_nothing_of_an_earlier_app(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``start`` tells the lead to commit the app and ``relaunch``; that build is the one ``start`` was asked
    for, with its staged scripts and earlier work, and inherits nothing from a removed app of the same name."""
    assert (
        app_build.amend(_APP, "Items are shared.", repo, runner=_BuildRunner(repo)) == 0
    )
    staged = "data/.tasks/fetch-process-show/inbox"
    (repo / staged).mkdir(parents=True)
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    runner = _BuildRunner(repo)

    code = app_build.start(
        _APP,
        _contract(repo),
        [],
        repo,
        staged_scripts=staged,
        reference_branches=["mngr/crystallize-inbox"],
        runner=runner,
    )
    assert code == 1
    assert runner.commands(_ARM_WAIT) == []
    assert f"relaunch --app {_APP}`" in capsys.readouterr().err
    hook.unlink()
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "Scaffold the app")
    assert app_build.relaunch(_APP, repo, runner=runner) == 0

    record = _record(repo)
    task = _task_text(repo, generation=record.generation)
    assert f"source_artifacts_dir: {staged}\n" in task
    assert "`mngr/crystallize-inbox`" in task
    assert runner.commands(_ARM_WAIT) == [[_ARM_WAIT, _APP]]
    assert app_build.read_changed_requirements(_APP, repo) == []
    # The new worker is created from the commit the lead made, and is owed the contract start was given.
    assert record.scaffold_commit == _git(repo, "rev-parse", "HEAD")
    assert (record.is_contract_delivered, record.changes_delivered) == (False, 0)


def test_a_build_stopped_while_its_worker_was_being_created_leaves_no_worker_behind(
    repo: Path,
) -> None:
    """The user dropped the idea before the worker existed, so ``stop`` found nothing to destroy; the launch
    that was already under way must not leave its worker running for nobody."""

    class _StoppedDuringLaunch(_BuildRunner):
        def _stand_in_for(self, argv: list[str]) -> None:
            if "launch" in argv:
                assert app_build.stop(_APP, repo, runner=_BuildRunner(repo)) == 0
            super()._stand_in_for(argv)

    runner = _StoppedDuringLaunch(repo)
    _started(repo, runner)

    assert app_build.wait(_APP, repo, runner=runner) == 0

    assert runner.commands(_CREATE_WORKER, "await") == []
    (destroy,) = runner.commands(_CREATE_WORKER, "destroy")
    assert destroy[-4:] == [
        "--name",
        _WORKER,
        "--delete-branches",
        "--discard-unmerged",
    ]
    assert _branches(repo) == ["main"]
    assert not (repo / build_record.build_directory(_APP)).exists()


def test_relaunch_keeps_the_old_workers_branch_and_sends_the_new_worker_the_new_contract(
    repo: Path,
) -> None:
    runner = _BuildRunner(repo, reports=["contract-change"])
    _built(repo, runner)
    assert app_build.amend(_APP, "Add a done flag.", repo, runner=runner) == 0
    runner.calls.clear()
    new_contract = _contract(repo, "GET /api/boards answers every board.\n")

    code = app_build.relaunch(_APP, repo, contract=new_contract, runner=runner)

    assert code == 0
    (destroy,) = runner.commands(_CREATE_WORKER, "destroy")
    assert destroy[-2:] == ["--name", _WORKER]
    assert "mngr/build-inbox-status" in _branches(repo)
    record = _record(repo)
    assert (record.generation, record.reference_branches, record.worker_agent_id) == (
        2,
        ("mngr/build-inbox-status",),
        None,
    )
    assert "`mngr/build-inbox-status`" in _task_text(repo, generation=2)
    assert runner.commands(_ARM_WAIT) == [[_ARM_WAIT, _APP]]

    # The new worker is a new agent under a new name, sent the new contract and nothing it replaced.
    assert app_build.wait(_APP, repo, runner=runner) == 0
    (launch,) = runner.commands(_CREATE_WORKER, "launch")
    assert launch[launch.index("--name") + 1] == "build-inbox-status-2"
    (message,) = runner.messages()
    assert "GET /api/boards answers every board." in message
    assert "done flag" not in message


def test_a_worker_replaced_before_the_app_is_scaffolded_still_waits_for_start(
    repo: Path,
) -> None:
    """A launch that failed is relaunched before ``start`` has run: the new worker has no app to take yet, so
    it is told nothing until ``start`` scaffolds one, and a contract cannot be given to it another way."""
    runner = _BuildRunner(repo)
    _launched(repo, runner)

    assert app_build.relaunch(_APP, repo, contract=_contract(repo), runner=runner) == 2
    assert _record(repo).generation == 1
    assert app_build.relaunch(_APP, repo, runner=runner) == 0

    record = _record(repo)
    assert (record.generation, record.scaffold_commit) == (2, None)
    code = app_build.start(_APP, _contract(repo), [], repo, runner=runner)
    assert code == 0
    assert app_build.wait(_APP, repo, runner=runner) == 0
    (message,) = runner.messages()
    assert f"git merge --ff-only {_record(repo).scaffold_commit}" in message


def test_a_wait_whose_worker_was_replaced_ends_at_once_with_nothing_to_act_on(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The wait armed for the first worker is still running when the lead replaces that worker: it must not
    go on to time out, nor mark the new worker's build as finished."""

    class _ReplacedWhileAwaited(_BuildRunner):
        def _stand_in_for(self, argv: list[str]) -> None:
            if "await" in argv and _WORKER in argv:
                assert app_build.relaunch(_APP, repo, runner=_BuildRunner(repo)) == 0
            super()._stand_in_for(argv)

    runner = _ReplacedWhileAwaited(repo)
    _started(repo, runner)

    assert app_build.wait(_APP, repo, runner=runner) == 0

    assert "There is nothing to act on." in capsys.readouterr().out
    assert (_record(repo).generation, _is_finished(repo)) == (2, False)


def test_go_real_merges_the_build_removes_the_sketchs_scripts_and_swaps_the_window(
    repo: Path, tmp_path: Path
) -> None:
    runner = _BuildRunner(repo)
    _built(repo, runner)
    _worker_commits(
        repo,
        tmp_path,
        "mngr/build-inbox-status",
        _RUNNER_PY,
        "ROUTES = ['/', '/api/items']\n",
    )
    _lead_commits(repo, _ASSETS / "page.html", "<h1>Inbox</h1><ul id=items></ul>\n")
    # The sketch showed a sample of the user's own data, which git never holds.
    sample = repo / "data" / ".apps" / _APP / "sketch-data" / "sample.json"
    sample.parent.mkdir(parents=True)
    sample.write_text("{}")
    runner.calls.clear()

    code = app_build.go_real(_APP, repo, marker="Inbox", runner=runner)

    assert code == 0
    assert runner.calls == [
        [_MOCK_FRAME, "finalizing", _APP],
        [_RESTART_AND_CHECK, _APP, "--marker", "Inbox"],
        [_MOCK_FRAME, "down", _APP],
        [_OPEN_WINDOW, _APP],
        [_CREATE_WORKER, "destroy", "--name", _WORKER, "--delete-branches"],
    ]
    # The page is the lead's, the routes the worker's, and nothing of the sketch is left to answer for them.
    assert (repo / _RUNNER_PY).read_text() == "ROUTES = ['/', '/api/items']\n"
    assert (repo / _ASSETS / "page.html").read_text().startswith("<h1>Inbox</h1>")
    assert sorted(path.name for path in (repo / _ASSETS).iterdir()) == ["page.html"]
    assert not sample.parent.exists()
    assert _git(repo, "status", "--porcelain") == ""
    # Nothing of the build is left: no record, so a change from here on is only recorded, and no branch.
    assert build_record.read_record(_APP, repo) is None
    assert _branches(repo) == ["main"]


def test_a_worker_that_cannot_be_removed_after_the_swap_leaves_the_real_app_on_screen(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runner = _BuildRunner(repo, codes={(_CREATE_WORKER, "destroy"): 1})
    _built(repo, runner)

    assert app_build.go_real(_APP, repo, runner=runner) == 1

    assert runner.commands(_OPEN_WINDOW) == [[_OPEN_WINDOW, _APP]]
    assert build_record.read_record(_APP, repo) is None
    said = capsys.readouterr().err
    assert "the swap is done" in said and "Do not run `go-real` again" in said
    assert f"destroy --name {app_build.worker_name(_APP, 1)} --delete-branches" in said


def test_an_app_the_lead_built_itself_behind_its_sketch_goes_real_the_same_way(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A design-first build has no worker and no build record; its sketch still comes off through the same
    guarded swap, and an app that is no sketch has nothing to swap."""
    runner = _BuildRunner(repo)
    assert runner.scaffold(["--name", _APP]) == 0
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "scaffold and sketch")
    _lead_commits(repo, _RUNNER_PY, "ROUTES = ['/', '/api/items']\n")
    runner.calls.clear()

    assert app_build.go_real(_APP, repo, marker="inbox", runner=runner) == 0

    assert runner.calls == [
        [_MOCK_FRAME, "finalizing", _APP],
        [_RESTART_AND_CHECK, _APP, "--marker", "inbox"],
        [_MOCK_FRAME, "down", _APP],
        [_OPEN_WINDOW, _APP],
    ]
    assert sorted(path.name for path in (repo / _ASSETS).iterdir()) == ["page.html"]
    assert _git(repo, "status", "--porcelain") == ""

    assert app_build.go_real(_APP, repo, runner=runner) == 2
    assert "not a sketch" in capsys.readouterr().err


def test_go_real_refuses_before_the_worker_is_done_a_page_not_committed_and_a_control_still_not_built(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runner = _BuildRunner(repo, reports=["contract-change", "done"])
    _built(repo, runner)
    assert app_build.go_real(_APP, repo, runner=runner) == 2
    assert app_build.wait(_APP, repo, runner=runner) == 0

    (repo / _ASSETS / "page.html").write_text(
        "<button data-not-built>Export</button>\n"
    )
    assert app_build.go_real(_APP, repo, runner=runner) == 2
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "sketch")
    # The sketch's own scripts may say the words; only the page's files are held to them.
    _lead_commits(repo, _ASSETS / "sketch.js", "// data-not-built\n")
    head = _git(repo, "rev-parse", "HEAD")
    assert app_build.go_real(_APP, repo, runner=runner) == 2

    assert str(_ASSETS / "page.html") in capsys.readouterr().err
    assert runner.commands(_RESTART_AND_CHECK) == []
    assert _git(repo, "rev-parse", "HEAD") == head


def test_a_real_app_that_does_not_load_cleanly_gets_its_sketch_back_until_it_is_fixed(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runner = _BuildRunner(repo, codes={(_RESTART_AND_CHECK,): 1})
    _built(repo, runner)
    _worker_commits(
        repo,
        tmp_path,
        "mngr/build-inbox-status",
        _RUNNER_PY,
        "ROUTES = ['/api/items']\n",
    )
    runner.calls.clear()

    code = app_build.go_real(_APP, repo, marker="Inbox", runner=runner)

    assert code == 1
    # The app runs on the sketch's scripts again, so the user's sketch works; the window is left as it was.
    assert runner.calls == [
        [_MOCK_FRAME, "finalizing", _APP],
        [_RESTART_AND_CHECK, _APP, "--marker", "Inbox"],
        [_RESTART, _APP],
    ]
    assert (repo / _ASSETS / "sketch.js").is_file()
    assert (repo / _ASSETS / "sketch_routes.js").is_file()
    assert _git(repo, "status", "--porcelain") == ""
    assert _is_finished(repo)
    assert "run `go-real` again" in capsys.readouterr().err

    # The lead fixes it where the worker's routes now are, and the same command finishes the swap.
    _lead_commits(repo, _ASSETS / "page.html", "<h1>Inbox</h1>\n")
    runner.codes.clear()
    assert app_build.go_real(_APP, repo, marker="Inbox", runner=runner) == 0
    assert (repo / _RUNNER_PY).read_text() == "ROUTES = ['/api/items']\n"
    assert not (repo / _ASSETS / "sketch.js").exists()
    assert len(_git(repo, "log", "--merges", "--format=%H").splitlines()) == 1


def test_a_swap_that_cannot_remove_the_sketch_or_put_it_back_never_claims_the_sketch_works(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The running app loads the sketch's script only while the file is there, so a removal that cannot be
    committed must not leave it deleted, and a failed restore must not be reported as a working sketch."""
    runner = _BuildRunner(repo, codes={(_RESTART_AND_CHECK,): 1, (_RESTART,): 1})
    _built(repo, runner)
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    head = _git(repo, "rev-parse", "HEAD")
    runner.calls.clear()

    assert app_build.go_real(_APP, repo, runner=runner) == 1

    assert (repo / _ASSETS / "sketch.js").is_file()
    assert _git(repo, "status", "--porcelain") == ""
    assert _git(repo, "rev-parse", "HEAD") == head
    assert runner.commands(_RESTART_AND_CHECK) == []

    hook.unlink()
    capsys.readouterr()
    assert app_build.go_real(_APP, repo, runner=runner) == 1

    assert runner.commands(_RESTART) == [[_RESTART, _APP]]
    err = capsys.readouterr().err
    assert "the user's sketch may not work" in err
    assert "the sketch's scripts are back" not in err


def test_a_build_that_does_not_merge_cleanly_changes_nothing(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runner = _BuildRunner(repo)
    _built(repo, runner)
    _worker_commits(
        repo,
        tmp_path,
        "mngr/build-inbox-status",
        _RUNNER_PY,
        "ROUTES = ['/api/items']\n",
    )
    _lead_commits(repo, _RUNNER_PY, "ROUTES = ['/', '/fonts']\n")
    head = _git(repo, "rev-parse", "HEAD")

    code = app_build.go_real(_APP, repo, runner=runner)

    assert code != 0
    assert _git(repo, "rev-parse", "HEAD") == head
    assert _git(repo, "status", "--porcelain") == ""
    assert runner.commands(_RESTART_AND_CHECK) == []
    assert "Merge `mngr/build-inbox-status` yourself" in capsys.readouterr().err


def test_a_worker_that_cannot_finish_is_taken_over_in_the_live_checkout_behind_the_sketch(
    repo: Path, tmp_path: Path
) -> None:
    runner = _BuildRunner(repo, reports=["contract-change"])
    _built(repo, runner)
    _worker_commits(
        repo,
        tmp_path,
        "mngr/build-inbox-status",
        _RUNNER_PY,
        "ROUTES = ['/api/half']\n",
    )
    runner.calls.clear()

    assert app_build.take_over(_APP, repo, runner=runner) == 0

    (destroy,) = runner.commands(_CREATE_WORKER, "destroy")
    assert destroy[-2:] == ["--name", _WORKER]
    assert (repo / _RUNNER_PY).read_text() == "ROUTES = ['/api/half']\n"
    # The sketch's scripts still answer the page, so the half-built routes are never what the user sees.
    assert (repo / _ASSETS / "sketch.js").is_file()
    record = _record(repo)
    assert (record.is_taken_over, record.worker_agent_id) == (True, None)

    # From here the lead builds: a change is only recorded, and going real waits on no report.
    assert app_build.amend(_APP, "Add a done flag.", repo, runner=runner) == 0
    assert runner.messages() == []
    _lead_commits(repo, _RUNNER_PY, "ROUTES = ['/api/items']\n")
    assert app_build.go_real(_APP, repo, runner=runner) == 0
    assert _branches(repo) == ["main"]


def test_a_build_whose_worker_never_launched_can_be_taken_over_and_go_real(
    repo: Path,
) -> None:
    runner = _BuildRunner(repo, codes={(_CREATE_WORKER, "launch"): 2})
    _started(repo, runner)
    assert app_build.wait(_APP, repo, runner=runner) == 2
    runner.calls.clear()

    # A launch that fails partway leaves its agent behind, so the worker is destroyed all the same.
    assert app_build.take_over(_APP, repo, runner=runner) == 0
    assert len(runner.commands(_CREATE_WORKER, "destroy")) == 1
    _lead_commits(repo, _RUNNER_PY, "ROUTES = ['/api/items']\n")

    assert app_build.go_real(_APP, repo, runner=runner) == 0
    assert not (repo / _ASSETS / "sketch.js").exists()


def test_stop_leaves_no_worker_branch_or_record_behind(repo: Path) -> None:
    runner = _BuildRunner(repo, reports=["contract-change"])
    _built(repo, runner)
    assert app_build.amend(_APP, "Add a done flag.", repo, runner=runner) == 0
    new_contract = _contract(repo, "GET /api/boards answers every board.\n")
    assert app_build.relaunch(_APP, repo, contract=new_contract, runner=runner) == 0
    assert app_build.wait(_APP, repo, runner=runner) == 0
    runner.calls.clear()

    assert app_build.stop(_APP, repo, runner=runner) == 0

    (destroy,) = runner.commands(_CREATE_WORKER, "destroy")
    assert destroy[-4:] == [
        "--name",
        "build-inbox-status-2",
        "--delete-branches",
        "--discard-unmerged",
    ]
    # The first worker's branch was kept as a reference; a dropped build keeps nothing.
    assert _branches(repo) == ["main"]
    assert build_record.read_record(_APP, repo) is None
    assert not (repo / app_build.changed_requirements_path(_APP)).exists()
    assert not (repo / build_record.build_directory(_APP)).exists()
    assert app_build.stop(_APP, repo, runner=runner) == 2
