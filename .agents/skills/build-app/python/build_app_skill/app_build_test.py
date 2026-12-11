"""Tests for ``app_build.py``.

The build runs in a real git checkout under ``tmp_path``, since what the commands do to
it (what is committed before the worker starts, what the side checkout holds, what a
dropped build leaves behind) is the behavior that matters. The workspace's own code the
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
from collections.abc import Sequence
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
_ARM_WAIT = "arm-wait"
_CREATE_WORKER = "create-worker"
_MOCK_FRAME = "mock-frame"
_RESTART = "restart-and-check"
_OPEN_WINDOW = "open-window"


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
    from ``codes`` (keyed by words the call contains, the longest match winning; 0 otherwise)."""

    repo: Path
    codes: dict[tuple[str, ...], int] = field(default_factory=dict)
    calls: list[list[str]] = field(default_factory=list)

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

    def arm_wait(self, app_name: str) -> int:
        return self._called([_ARM_WAIT, app_name])

    def launch_worker(self, name: str, task_file: Path) -> int:
        return self._called(
            [_CREATE_WORKER, "launch", "--name", name, "--task-file", str(task_file)]
        )

    def await_worker(self, name: str, task_file: Path) -> int:
        return self._called(
            [_CREATE_WORKER, "await", "--name", name, "--task-file", str(task_file)]
        )

    def reply_to_worker(self, task_file: Path, message: str) -> int:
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
            [_RESTART, app_name, *(["--marker", marker] if marker is not None else [])]
        )

    def open_window(self, app_name: str, repo_root: Path) -> int:
        return self._called([_OPEN_WINDOW, app_name])

    def _stand_in_for(self, argv: list[str]) -> None:
        if _SCAFFOLD in argv:
            app_dir = self.repo / "system" / "apps" / "inbox_status"
            app_dir.mkdir(parents=True)
            (app_dir / "runner.py").write_text("PAGE = 'placeholder'\n")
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
        elif _CREATE_WORKER in argv and "destroy" in argv:
            if "--delete-branches" in argv:
                _git(
                    self.repo, "branch", "-D", f"mngr/{argv[argv.index('--name') + 1]}"
                )

    def commands(self, *words: str) -> list[list[str]]:
        """The recorded commands containing every one of ``words``."""
        return [argv for argv in self.calls if all(word in argv for word in words)]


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
    path = repo / "data" / "contract.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def _started(repo: Path, runner: _BuildRunner) -> None:
    code = app_build.start(
        _APP, _contract(repo), ["--description", "inbox"], repo, runner=runner
    )
    assert code == 0


def _launched(repo: Path, runner: _BuildRunner) -> None:
    """A build whose worker is launched and waited on, as the background ``wait`` leaves it."""
    _started(repo, runner)
    assert app_build.wait(_APP, repo, runner=runner) == 0


def _record(repo: Path) -> build_record.BuildRecord:
    record = build_record.read_record(_APP, repo)
    assert record is not None
    return record


def _task_text(repo: Path, generation: int = 1) -> str:
    return (repo / app_build._task_file(_APP, generation)).read_text()


def _worker_commits(repo: Path, tmp_path: Path, branch: str, name: str) -> None:
    """A commit on the worker's branch adding ``name`` to the app, made in a checkout of its own."""
    worktree = tmp_path / f"worker-{name}"
    _git(repo, "worktree", "add", "-q", str(worktree), branch)
    (worktree / "system" / "apps" / "inbox_status" / name).write_text("ROUTES = 1\n")
    _git(worktree, "add", "-A")
    _git(worktree, "commit", "-q", "-m", f"add {name}")
    _git(repo, "worktree", "remove", str(worktree))


def _worker_reports_done(repo: Path) -> None:
    consumed = repo / app_build._consumed_reports(_APP, 1)
    consumed.mkdir(parents=True)
    (consumed / "20260102T030405Z-status-done.md").write_text("done\n")


def _branches(repo: Path) -> list[str]:
    return _git(repo, "branch", "--format=%(refname:short)").splitlines()


def test_start_commits_the_scaffold_before_it_arms_the_wait_for_the_worker(
    repo: Path,
) -> None:
    runner = _BuildRunner(repo)

    _started(repo, runner)

    # The worker is created from the committed tip, so the app must be in it before anything is armed.
    assert _git(repo, "status", "--porcelain") == ""
    assert "system/apps/inbox_status/runner.py" in _git(
        repo, "show", "--name-only", "--format=", "HEAD"
    )
    assert runner.calls == [
        [_SCAFFOLD, "--name", _APP, "--description", "inbox", "--start"],
        [_ARM_WAIT, _APP],
    ]
    assert _CONTRACT.strip() in _task_text(repo)
    assert _record(repo).worker_agent_id is None


def test_a_failed_scaffold_starts_no_build(repo: Path) -> None:
    runner = _BuildRunner(repo, codes={(_SCAFFOLD,): 1})
    head = _git(repo, "rev-parse", "HEAD")

    code = app_build.start(_APP, _contract(repo), [], repo, runner=runner)

    assert code == 1
    assert len(runner.calls) == 1
    assert build_record.read_record(_APP, repo) is None
    assert _git(repo, "rev-parse", "HEAD") == head


def test_start_refuses_without_a_contract_before_anything_is_scaffolded(
    repo: Path,
) -> None:
    runner = _BuildRunner(repo)

    code = app_build.start(_APP, repo / "data" / "missing.md", [], repo, runner=runner)

    assert code == 2
    assert runner.calls == []


def test_wait_launches_the_worker_once_from_the_committed_tip_and_then_awaits_each_report(
    repo: Path,
) -> None:
    runner = _BuildRunner(repo)
    _started(repo, runner)
    runner.calls.clear()
    task_file = str(app_build._task_file(_APP, 1))

    assert app_build.wait(_APP, repo, runner=runner) == 0
    assert app_build.wait(_APP, repo, runner=runner) == 0

    launch, first_await, second_await = runner.calls
    assert launch == [
        _CREATE_WORKER,
        "launch",
        "--name",
        _WORKER,
        "--task-file",
        task_file,
    ]
    assert (
        first_await
        == second_await
        == [_CREATE_WORKER, "await", "--name", _WORKER, "--task-file", task_file]
    )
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
    runner = _BuildRunner(repo)
    _launched(repo, runner)

    code = app_build.amend(
        _APP, "Each item also stores a due date.", repo, runner=runner
    )

    assert code == 0
    (reply,) = runner.commands(_CREATE_WORKER, "reply")
    assert reply[reply.index("--task-file") + 1] == str(app_build._task_file(_APP, 1))
    assert "Each item also stores a due date." in reply[reply.index("-m") + 1]
    assert app_build.read_changed_requirements(_APP, repo) == [
        "Each item also stores a due date."
    ]
    # The written contract the page is wired against carries the change too.
    assert (
        "- Each item also stores a due date."
        in (repo / app_build.contract_path(_APP)).read_text()
    )


def test_amend_only_records_when_no_worker_is_building_the_app(repo: Path) -> None:
    """After the real app replaced its sketch there is no worker, and the harden pass still has to learn of it."""
    runner = _BuildRunner(repo)

    code = app_build.amend(_APP, "Items are shared with the team.", repo, runner=runner)

    assert code == 0
    assert runner.calls == []
    recorded = json.loads(
        (repo / app_build.changed_requirements_path(_APP)).read_text()
    )
    assert [entry["change"] for entry in recorded["changes"]] == [
        "Items are shared with the team."
    ]
    assert recorded["app"] == _APP


def test_a_change_made_while_the_worker_is_being_created_is_sent_once_it_exists(
    repo: Path,
) -> None:
    runner = _BuildRunner(repo)
    _started(repo, runner)

    assert app_build.amend(_APP, "Add a done flag.", repo, runner=runner) == 0
    assert runner.commands(_CREATE_WORKER, "reply") == []

    assert app_build.wait(_APP, repo, runner=runner) == 0
    kinds = [
        next(word for word in ("launch", "reply", "await") if word in argv)
        for argv in runner.commands(_CREATE_WORKER)
    ]
    assert kinds == ["launch", "reply", "await"]
    (reply,) = runner.commands(_CREATE_WORKER, "reply")
    assert "Add a done flag." in reply[reply.index("-m") + 1]

    # Once sent, a change is not sent again by the next wait.
    assert app_build.wait(_APP, repo, runner=runner) == 0
    assert len(runner.commands(_CREATE_WORKER, "reply")) == 1


def test_a_change_after_the_worker_finished_is_recorded_for_the_lead_to_build(
    repo: Path,
) -> None:
    """A finished worker that was sent a change would start again with nobody waiting on it."""
    runner = _BuildRunner(repo)
    _launched(repo, runner)
    _worker_reports_done(repo)

    assert app_build.amend(_APP, "Add a done flag.", repo, runner=runner) == 0

    assert runner.commands(_CREATE_WORKER, "reply") == []
    assert app_build.read_changed_requirements(_APP, repo) == ["Add a done flag."]


def test_an_earlier_app_of_the_same_names_finished_worker_does_not_finish_the_new_build(
    repo: Path,
) -> None:
    """A removed app's build left its worker's reports behind; the new worker must still be sent changes."""
    _worker_reports_done(repo)
    runner = _BuildRunner(repo)
    _launched(repo, runner)

    assert app_build.amend(_APP, "Add a done flag.", repo, runner=runner) == 0

    assert len(runner.commands(_CREATE_WORKER, "reply")) == 1


def test_recovering_from_a_failed_scaffold_commit_keeps_what_start_was_given_and_nothing_of_an_earlier_app(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``start`` tells the lead to commit the app and ``relaunch``; that build is the one ``start`` was asked
    for, with its staged scripts and earlier work, and inherits nothing from a removed app of the same name."""
    _worker_reports_done(repo)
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
    assert _CONTRACT.strip() in task
    assert runner.commands(_ARM_WAIT) == [[_ARM_WAIT, _APP]]
    assert not (repo / app_build._consumed_reports(_APP, 1)).exists()
    assert app_build.read_changed_requirements(_APP, repo) == []
    assert record.changes_delivered == 0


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
    assert build_record.read_record(_APP, repo) is None


def test_what_the_lead_records_while_the_worker_is_being_created_survives_the_launch(
    repo: Path,
) -> None:
    class _CheckedDuringLaunch(_BuildRunner):
        def _stand_in_for(self, argv: list[str]) -> None:
            if "launch" in argv:
                build_record.write_record(
                    _APP, repo, _record(repo)._replace(checked_commit="abc123")
                )
            super()._stand_in_for(argv)

    runner = _CheckedDuringLaunch(repo)
    _started(repo, runner)

    assert app_build.wait(_APP, repo, runner=runner) == 0

    record = _record(repo)
    assert (record.worker_agent_id, record.checked_commit) == (_WORKER_ID, "abc123")


def test_relaunch_keeps_the_old_workers_branch_and_names_it_in_the_new_task(
    repo: Path,
) -> None:
    runner = _BuildRunner(repo)
    _launched(repo, runner)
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
    new_task = _task_text(repo, generation=2)
    assert "`mngr/build-inbox-status`" in new_task
    assert "GET /api/boards answers every board." in new_task
    assert runner.commands(_ARM_WAIT) == [[_ARM_WAIT, _APP]]

    # The new worker is a new agent under a new name, told nothing the new contract replaced.
    assert app_build.wait(_APP, repo, runner=runner) == 0
    (launch,) = runner.commands(_CREATE_WORKER, "launch")
    assert launch[launch.index("--name") + 1] == "build-inbox-status-2"
    assert runner.commands(_CREATE_WORKER, "reply") == []


def test_the_side_checkout_joins_the_workers_build_only_once_it_is_finished(
    repo: Path, tmp_path: Path
) -> None:
    runner = _BuildRunner(repo)
    _launched(repo, runner)
    _worker_commits(repo, tmp_path, "mngr/build-inbox-status", "api.py")
    side = repo / app_build.side_checkout_path(_APP)
    worker_file = side / "system" / "apps" / "inbox_status" / "api.py"

    assert app_build.side(_APP, repo, runner=runner) == 0
    assert (side / "system" / "apps" / "inbox_status" / "runner.py").is_file()
    assert not worker_file.exists()

    _worker_reports_done(repo)
    assert app_build.side(_APP, repo, runner=runner) == 0
    assert worker_file.is_file()
    # The running app keeps serving the sketch: nothing of the worker's reached the live checkout.
    assert not (repo / "system" / "apps" / "inbox_status" / "api.py").exists()


def test_the_side_checkout_refuses_a_sketch_that_is_not_committed(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runner = _BuildRunner(repo)
    _launched(repo, runner)
    (repo / "system" / "apps" / "inbox_status" / "runner.py").write_text(
        "PAGE = 'sketch'\n"
    )

    assert app_build.side(_APP, repo, runner=runner) == 2
    assert not (repo / app_build.side_checkout_path(_APP)).exists()
    assert "commit them first" in capsys.readouterr().err


def _joined_and_checked(repo: Path, tmp_path: Path, runner: _BuildRunner) -> None:
    _launched(repo, runner)
    _worker_commits(repo, tmp_path, "mngr/build-inbox-status", "api.py")
    _worker_reports_done(repo)
    assert app_build.side(_APP, repo, runner=runner) == 0
    assert app_build.mark_side_checked(_APP, repo, runner=runner) == 0


def test_go_real_refuses_a_side_checkout_that_was_not_checked_as_it_stands(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runner = _BuildRunner(repo)
    _launched(repo, runner)
    _worker_commits(repo, tmp_path, "mngr/build-inbox-status", "api.py")
    _worker_reports_done(repo)
    assert app_build.side(_APP, repo, runner=runner) == 0
    live_head = _git(repo, "rev-parse", "HEAD")
    runner.calls.clear()

    assert app_build.go_real(_APP, repo, runner=runner) == 2

    # Checked, then changed: the check no longer covers what would go live.
    assert app_build.mark_side_checked(_APP, repo, runner=runner) == 0
    side = repo / app_build.side_checkout_path(_APP)
    (side / "system" / "apps" / "inbox_status" / "runner.py").write_text("PAGE = 2\n")
    assert app_build.go_real(_APP, repo, runner=runner) == 2
    _git(side, "commit", "-q", "-am", "wire the page")
    assert app_build.go_real(_APP, repo, runner=runner) == 2

    assert runner.calls == []
    assert _git(repo, "rev-parse", "HEAD") == live_head
    assert "side --checked" in capsys.readouterr().err


def test_go_real_refuses_a_sketch_commit_the_checked_side_checkout_lacks(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A round committed to the sketch after the check would reach the real app unchecked."""
    runner = _BuildRunner(repo)
    _joined_and_checked(repo, tmp_path, runner)
    (repo / "system" / "apps" / "inbox_status" / "runner.py").write_text(
        "PAGE = 'sketch, round 2'\n"
    )
    _git(repo, "commit", "-q", "-am", "sketch round 2")
    live_head = _git(repo, "rev-parse", "HEAD")
    runner.calls.clear()

    assert app_build.go_real(_APP, repo, runner=runner) == 2
    assert runner.calls == []
    assert _git(repo, "rev-parse", "HEAD") == live_head
    assert "run `side`" in capsys.readouterr().err

    # Another chat's commit elsewhere in the workspace does not hold the swap back.
    (repo / "notes.md").write_text("unrelated\n")
    _git(repo, "add", "notes.md")
    _git(repo, "commit", "-q", "-m", "unrelated")
    assert app_build.side(_APP, repo, runner=runner) == 0
    assert app_build.mark_side_checked(_APP, repo, runner=runner) == 0
    (repo / "README.md").write_text("another chat\n")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-q", "-m", "another chat")

    assert app_build.go_real(_APP, repo, runner=runner) == 0
    assert (repo / "system" / "apps" / "inbox_status" / "api.py").is_file()


def test_a_side_checkout_cannot_be_recorded_as_checked_before_the_workers_build_is_in_it(
    repo: Path, tmp_path: Path
) -> None:
    runner = _BuildRunner(repo)
    _launched(repo, runner)
    _worker_commits(repo, tmp_path, "mngr/build-inbox-status", "api.py")
    assert app_build.side(_APP, repo, runner=runner) == 0

    assert app_build.mark_side_checked(_APP, repo, runner=runner) == 2
    assert _record(repo).checked_commit is None


def test_a_build_whose_worker_never_launched_can_be_finished_by_the_lead_and_go_real(
    repo: Path, tmp_path: Path
) -> None:
    """A failed launch leaves no worker branch; the lead's own build must still reach the user."""
    runner = _BuildRunner(repo, codes={(_CREATE_WORKER, "launch"): 1})
    _started(repo, runner)
    assert app_build.wait(_APP, repo, runner=runner) == 1

    assert app_build.side(_APP, repo, with_worker=True, runner=runner) == 0
    side = repo / app_build.side_checkout_path(_APP)
    (side / "system" / "apps" / "inbox_status" / "api.py").write_text("ROUTES = 1\n")
    _git(side, "add", "-A")
    _git(side, "commit", "-q", "-m", "the lead builds the routes")
    assert app_build.mark_side_checked(_APP, repo, runner=runner) == 0

    assert app_build.go_real(_APP, repo, runner=runner) == 0
    assert (repo / "system" / "apps" / "inbox_status" / "api.py").is_file()
    assert runner.commands(_CREATE_WORKER, "destroy") == []
    assert build_record.read_record(_APP, repo) is None


def test_go_real_applies_the_checked_app_swaps_the_window_and_leaves_no_build_behind(
    repo: Path, tmp_path: Path
) -> None:
    runner = _BuildRunner(repo)
    _joined_and_checked(repo, tmp_path, runner)
    assert app_build.amend(_APP, "Add a done flag.", repo, runner=runner) == 0
    runner.calls.clear()

    code = app_build.go_real(_APP, repo, marker="Inbox", runner=runner)

    assert code == 0
    assert (repo / "system" / "apps" / "inbox_status" / "api.py").is_file()
    assert runner.calls == [
        [_MOCK_FRAME, "finalizing", _APP],
        [_RESTART, _APP, "--marker", "Inbox"],
        [_MOCK_FRAME, "down", _APP],
        [_OPEN_WINDOW, _APP],
        [_CREATE_WORKER, "destroy", "--name", _WORKER, "--delete-branches"],
    ]
    assert not (repo / app_build.side_checkout_path(_APP)).exists()
    assert _branches(repo) == ["main"]
    assert build_record.read_record(_APP, repo) is None
    # The harden pass still learns what changed after the build started.
    assert app_build.read_changed_requirements(_APP, repo) == ["Add a done flag."]


def test_a_real_app_that_does_not_come_up_keeps_the_sketchs_window_and_the_build_until_it_is_fixed(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runner = _BuildRunner(repo, codes={(_RESTART,): 1})
    _joined_and_checked(repo, tmp_path, runner)

    code = app_build.go_real(_APP, repo, runner=runner)

    assert code == 1
    assert runner.commands(_MOCK_FRAME, "down") == []
    assert runner.commands(_CREATE_WORKER, "destroy") == []
    assert build_record.read_record(_APP, repo) is not None
    assert "side --checked" in capsys.readouterr().err

    # The fix the message asks for goes live on the next go-real.
    runner.codes.clear()
    side = repo / app_build.side_checkout_path(_APP)
    (side / "system" / "apps" / "inbox_status" / "fix.py").write_text("FIXED = 1\n")
    _git(side, "add", "-A")
    _git(side, "commit", "-q", "-m", "fix the start")
    assert app_build.mark_side_checked(_APP, repo, runner=runner) == 0

    assert app_build.go_real(_APP, repo, runner=runner) == 0
    assert (repo / "system" / "apps" / "inbox_status" / "fix.py").is_file()
    assert build_record.read_record(_APP, repo) is None


def test_stop_leaves_no_worker_branch_or_side_checkout_behind(
    repo: Path, tmp_path: Path
) -> None:
    runner = _BuildRunner(repo)
    _launched(repo, runner)
    _worker_commits(repo, tmp_path, "mngr/build-inbox-status", "api.py")
    assert app_build.amend(_APP, "Add a done flag.", repo, runner=runner) == 0
    # A second worker, so the first one's branch is kept as its reference.
    assert app_build.relaunch(_APP, repo, runner=runner) == 0
    assert app_build.wait(_APP, repo, runner=runner) == 0
    assert app_build.side(_APP, repo, with_worker=True, runner=runner) == 0
    runner.calls.clear()

    code = app_build.stop(_APP, repo, runner=runner)

    assert code == 0
    assert runner.calls == [
        [
            _CREATE_WORKER,
            "destroy",
            "--name",
            "build-inbox-status-2",
            "--delete-branches",
            "--discard-unmerged",
        ]
    ]
    assert _branches(repo) == ["main"]
    assert not (repo / app_build.side_checkout_path(_APP)).exists()
    assert _git(repo, "worktree", "list", "--porcelain").count("worktree ") == 1
    assert build_record.read_record(_APP, repo) is None
    assert app_build.read_changed_requirements(_APP, repo) == []
    # The sketch app itself is the lead's to remove, with the user.
    assert (repo / "system" / "apps" / "inbox_status" / "runner.py").is_file()
