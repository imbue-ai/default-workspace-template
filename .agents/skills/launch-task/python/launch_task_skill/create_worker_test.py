"""Tests for ``create_worker.py``.

Run via: ``uv run --no-sync pytest .agents/skills/launch-task/python/launch_task_skill/create_worker_test.py``

The ``launch`` tests inject a recording ``Runner`` so no real ``mngr``
processes are spawned. We assert on (a) the exact argv lists launch hands to
subprocess (so the lifecycle contract with ``mngr`` cannot drift silently)
and (b) pre-flight validation. The ``await`` tests inject a fake clock and
sleeper so the poll loop runs without real time.
"""

from __future__ import annotations

import argparse
import functools
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence
from uuid import uuid4

import pytest
from chat_background_tasks import markers
from chat_background_tasks.markers import TaskSource
from chat_background_tasks.testing import runner_task, stand_in_runner
from imbue.mngr.errors import DuplicateAgentNameError
from mngr_cli_contract.contract import assert_mngr_argv_valid
from oom_priority.ledger import append_shed_record

from launch_task_skill import create_worker as create_worker_mod

# How the recording runner files a message send among the commands it records:
# ``[_SEND, chat_id, text]``, answered from the same canned results.
_SEND = "send-message"
_WORKER_ID = "agent-00000000000000000000000000abcdef"
_CREATED_EVENT = (
    json.dumps({"event": "created", "agent_id": _WORKER_ID, "host_id": "host-1"}) + "\n"
)
_UNARCHIVE_ARGV = ["mngr", "label", _WORKER_ID, "-l", "archived_at="]


@dataclass
class _RecordedCall:
    argv: list[str]
    kwargs: dict[str, Any]


@dataclass
class _StubResult:
    """Minimal stand-in for ``subprocess.CompletedProcess``."""

    returncode: int = 0
    stdout: str = ""
    stderr: str = ""


@dataclass
class _RecordingRunner(create_worker_mod.Runner):
    """Records every ``run`` call; returns canned results keyed by argv prefix."""

    calls: list[_RecordedCall] = field(default_factory=list)
    _responses: dict[tuple[str, ...], Any] = field(default_factory=dict)
    # What the chat app's own agent list holds; None for a chat app that cannot say.
    chat_app_agents: tuple[Mapping[str, object], ...] | None = None

    def respond(self, prefix: tuple[str, ...], result: Any) -> None:
        self._responses[prefix] = result

    def send_message(self, chat_id: str, text: str) -> int:
        return int(self.run([_SEND, chat_id, text]).returncode)

    def tracked_agents(self) -> tuple[Mapping[str, object], ...] | None:
        return self.chat_app_agents

    def run(self, argv: Sequence[str], **kwargs):
        argv_list = list(argv)
        self.calls.append(_RecordedCall(argv=argv_list, kwargs=kwargs))
        # A create answers with its ``created`` event by default, as the live CLI does.
        default = (
            _StubResult(stdout=_CREATED_EVENT)
            if tuple(argv_list[:2]) == ("mngr", "create")
            else _StubResult()
        )
        canned = next(
            (
                self._responses[prefix]
                for prefix in sorted(self._responses, key=len, reverse=True)
                if tuple(argv_list[: len(prefix)]) == prefix
            ),
            default,
        )
        if isinstance(canned, BaseException):
            raise canned
        return canned


# The two git commands launch's clean-tree check runs, in order.
_CLEAN_CHECK_ARGVS = (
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
)

# A fixed archive stamp for tests that pin the ``consumed/`` filename, so the
# assertions do not depend on the wall clock. Deliberately far from any real run.
_PINNED_STAMP = "20260102T030405Z"


def _unique(prefix: str) -> str:
    """A globally unique agent name, so no two tests can collide on one."""
    return f"{prefix}-{uuid4().hex[:12]}"


def _agent_id(name: str) -> str:
    """The agent id a record for ``name`` carries, so a test can name an agent
    once and have both its id and the label pointing at it stay consistent."""
    return f"agent-{name}"


def _agent_record(
    name: str,
    state: str,
    lead_agent: str | None = None,
    work_dir: str | None = None,
    runtime_dir: str | None = None,
    archived: bool = False,
) -> dict[str, object]:
    """One ``mngr list --format jsonl`` agent record, in mngr's own shape.

    Mirrors ``AgentDetails``: ``resource_type``/``id``/``name``/``state``, the
    optional ``labels`` map, and ``work_dir``. ``lead_agent`` is given as the
    lead's *name* for readability and stored as the id the launcher labels with,
    which is what the dispatch tree is keyed on.
    """
    record: dict[str, object] = {
        "resource_type": "agent",
        "id": _agent_id(name),
        "name": name,
        "state": state,
    }
    labels: dict[str, str] = {}
    if lead_agent is not None:
        labels["lead_agent"] = _agent_id(lead_agent)
    if runtime_dir is not None:
        labels["runtime_dir"] = runtime_dir
    if archived:
        labels["archived_at"] = "2026-01-02T03:04:05Z"
    if labels:
        record["labels"] = labels
    if work_dir is not None:
        record["work_dir"] = work_dir
    return record


def _labels(create_argv: Sequence[str]) -> dict[str, str]:
    """The ``--label key=value`` pairs of a ``mngr create`` argv, as a map."""
    return dict(
        create_argv[i + 1].split("=", 1)
        for i in range(len(create_argv) - 1)
        if create_argv[i] == "--label"
    )


def _listing(*records: Mapping[str, object]) -> _StubResult:
    """What ``mngr list --format jsonl`` prints for ``records``."""
    return _StubResult(stdout="".join(json.dumps(r) + "\n" for r in records))


def _make_layout(tmp_path: Path) -> tuple[Path, Path, Path]:
    """Create runtime_dir / task_file / artifacts_dir under tmp_path.

    The task file has plain frontmatter (no ``source_artifacts_dir``); tests
    that exercise the artifacts sync overwrite it via ``_write_task``.
    """
    runtime = tmp_path / "data" / ".tasks" / "launch-task" / "demo"
    runtime.mkdir(parents=True)
    task = runtime / "task.md"
    task.write_text("---\nlead_agent: lead\n---\n\nbody\n")
    artifacts = tmp_path / "data" / ".tasks" / "fetch-process-show" / "demo"
    artifacts.mkdir(parents=True)
    (artifacts / "sample.json").write_text("{}")
    return runtime, task, artifacts


def _write_task(task: Path, source_artifacts_dir: str | None) -> None:
    """Overwrite ``task`` with frontmatter optionally declaring artifacts."""
    fm = "lead_agent: lead\n"
    if source_artifacts_dir is not None:
        fm += f"source_artifacts_dir: {source_artifacts_dir}\n"
    task.write_text(f"---\n{fm}---\n\nbody\n")


def _task_message_argv(task: Path) -> list[str]:
    """The task message launch sent: the task file as it stood before the stamp that
    records the send."""
    sent = "".join(
        line
        for line in task.read_text().splitlines(keepends=True)
        if not line.startswith(f"{create_worker_mod._TASK_SENT_TO_FIELD}:")
    )
    return [_SEND, _WORKER_ID, sent]


def _copy_in(source: Path, destination: str | None = None) -> str:
    """The provisioning command that copies ``source`` into the worker's worktree, landing
    at the repo-relative ``destination`` (``source`` as given when no repo root resolved)."""
    landing = str(source) if destination is None else destination
    return f"mkdir -p {landing}/ && cp -a {source}/. {landing}/"


def _copied_in(create_argv: Sequence[str]) -> list[str]:
    """The provisioning commands of a ``mngr create`` argv, in order."""
    return [
        create_argv[i + 1]
        for i in range(len(create_argv) - 1)
        if create_argv[i] == "--extra-provision-command"
    ]


def _create_argv(
    runtime: Path, lead: str = "lead", launching_agent_id: str | None = None
) -> list[str]:
    """The `mngr create` argv launch builds: the OOM band, the lead edge (and,
    run inside an agent, the agent that launched it) and the runtime dir as
    labels, the jsonl format that names the worker's id, and the command that
    copies the runtime dir in."""
    return [
        "mngr",
        "create",
        "demo-worker",
        "-t",
        "worker",
        "--label",
        "agent_created=true",
        "--format",
        "jsonl",
        "--exclude-unclean",
        "--label",
        f"lead_agent={lead}",
        *(
            ()
            if launching_agent_id is None
            else ("--label", f"lead_agent_id={launching_agent_id}")
        ),
        "--label",
        f"runtime_dir={runtime}",
        "--extra-provision-command",
        _copy_in(runtime),
    ]


def test_happy_path_no_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime, task, _ = _make_layout(tmp_path)
    # Outside an mngr agent the file's own `lead_agent: lead` is the resolved
    # lead, and that is what the label must carry.
    monkeypatch.delenv("MNGR_AGENT_ID", raising=False)
    runner = _RecordingRunner()

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=runner,
    )

    assert rc == 0
    argvs = [c.argv for c in runner.calls]
    assert argvs == [
        ["git", "rev-parse", "--show-toplevel"],
        *_CLEAN_CHECK_ARGVS,
        _create_argv(runtime),
        _task_message_argv(task),
    ]
    # The worker's id is read back from the create and stamped for ``reply``, and
    # once the task reached it, stamped again as the agent ``await`` may read idle.
    assert f"worker_chat_id: {_WORKER_ID}" in task.read_text()
    assert f"task_sent_to: {_WORKER_ID}" in task.read_text()


def test_launch_sends_no_task_when_the_create_reports_no_id(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without an id the task could only go by name, and ``reply`` could never
    reach the worker, so the launch stops at the create and says so."""
    runtime, task, _ = _make_layout(tmp_path)
    runner = _RecordingRunner()
    runner.respond(("mngr", "create"), _StubResult(stdout="not an event\n"))

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=runner,
    )

    assert rc == 2
    assert runner.calls[-1].argv == _create_argv(runtime)
    assert "worker_chat_id" not in task.read_text()
    assert "destroy --name demo-worker" in capsys.readouterr().err


def test_branch_passthrough_checks_out_existing_branch(tmp_path: Path) -> None:
    """A ``branch`` arg appends ``--branch <spec>`` to ``mngr create`` so the
    worker checks out that existing branch instead of branching from HEAD. The
    emitted argv must also stay valid against the live mngr CLI."""
    runtime, task, _ = _make_layout(tmp_path)
    runner = _RecordingRunner()

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=runner,
        branch="mngr/update-my-slug",
    )

    assert rc == 0
    create_argv = next(c.argv for c in runner.calls if c.argv[:2] == ["mngr", "create"])
    assert create_argv[create_argv.index("--branch") + 1] == "mngr/update-my-slug"
    assert_mngr_argv_valid(create_argv)


def test_no_branch_omits_the_flag(tmp_path: Path) -> None:
    """The default (no ``branch``) leaves ``mngr create`` untouched -- no
    ``--branch`` flag, so mngr applies its own default (mngr/<name> from HEAD)."""
    runtime, task, _ = _make_layout(tmp_path)
    runner = _RecordingRunner()

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=runner,
    )

    assert rc == 0
    create_argv = next(c.argv for c in runner.calls if c.argv[:2] == ["mngr", "create"])
    assert "--branch" not in create_argv


def _mngr_ls_result(branch: object, name: str = "demo-worker") -> _StubResult:
    """A canned ``mngr ls --format json`` payload naming the agent's branch."""
    return _StubResult(
        stdout=json.dumps({"agents": [{"name": name, "initial_branch": branch}]})
    )


def test_read_worker_branch_reports_what_mngr_says() -> None:
    """The branch is read off the created agent, not derived from the spec.

    This is the value ``launch-sync`` publishes for callers to merge from, and the
    ``--branch <existing>`` form its callers actually use is precisely the case a
    branch derived from the spec used to get wrong.
    """
    runner = _RecordingRunner()
    runner.respond(("mngr", "ls"), _mngr_ls_result("mngr/update-my-slug"))

    assert (
        create_worker_mod.read_worker_branch("demo-worker", runner)
        == "mngr/update-my-slug"
    )
    ls_call = next(c for c in runner.calls if c.argv[:2] == ["mngr", "ls"])
    assert ls_call.argv[-2:] == ["--format", "json"]


def test_read_worker_branch_survives_an_unrelated_provider_being_down() -> None:
    """A non-zero `mngr ls` is not the same as an unanswerable lookup.

    Listing runs under ErrorBehavior.CONTINUE: the payload is written in full and
    *then* the exit code is set from the errors channel, so one unauthenticated or
    unreachable provider anywhere in the config makes `mngr ls` exit non-zero with
    the worker sitting right there in what it printed. Treating that as unknowable
    destroys a healthy worker and throws the whole launch away.
    """
    runner = _RecordingRunner()
    runner.respond(
        ("mngr", "ls"),
        _StubResult(
            returncode=8,
            stdout=json.dumps(
                {
                    "agents": [
                        {"name": "demo-worker", "initial_branch": "mngr/update-my-slug"}
                    ],
                    "errors": [
                        {"provider_name": "modal", "message": "not authenticated"}
                    ],
                }
            ),
            stderr="modal: not authenticated",
        ),
    )

    assert (
        create_worker_mod.read_worker_branch("demo-worker", runner)
        == "mngr/update-my-slug"
    )


def test_read_worker_branch_says_when_a_provider_error_emptied_the_listing() -> None:
    """An empty listing still destroys the worker, so it must say which emptiness.

    "The agent is gone" and "the provider holding it could not be reached" lead
    somewhere different, and only the errors channel distinguishes them.
    """
    runner = _RecordingRunner()
    runner.respond(
        ("mngr", "ls"),
        _StubResult(
            returncode=8,
            stdout=json.dumps(
                {
                    "agents": [],
                    "errors": [
                        {"provider_name": "docker", "message": "daemon unreachable"}
                    ],
                }
            ),
        ),
    )

    with pytest.raises(
        create_worker_mod.WorkerBranchUnknownError, match="daemon unreachable"
    ):
        create_worker_mod.read_worker_branch("demo-worker", runner)


@pytest.mark.parametrize(
    "canned",
    [
        # mngr could not list the agent at all: no payload to read an answer from.
        _StubResult(returncode=1, stderr="boom"),
        # Listed, but no such agent.
        _StubResult(stdout='{"agents": []}'),
        # Listed, but mngr knows no branch for it (no git work_dir).
        _StubResult(
            stdout='{"agents": [{"name": "demo-worker", "initial_branch": null}]}'
        ),
        # Output that is not the expected shape at all.
        _StubResult(stdout="not json"),
    ],
)
def test_read_worker_branch_raises_rather_than_guessing(canned: _StubResult) -> None:
    """A wrong branch sends a caller to merge a ref the worker never committed to.

    Each of these used to be papered over by deriving ``mngr/<name>`` -- a
    plausible-looking answer that can be flatly wrong.
    """
    runner = _RecordingRunner()
    runner.respond(("mngr", "ls"), canned)

    with pytest.raises(create_worker_mod.WorkerBranchUnknownError):
        create_worker_mod.read_worker_branch("demo-worker", runner)


def test_launch_sync_destroys_the_worker_when_its_branch_cannot_be_read(
    tmp_path: Path,
) -> None:
    """An unreadable branch must not leave a live worker behind.

    The read happens after creation, so raising alone would orphan the agent -- and
    an orphan wedges retries, since launch refuses a stale report and `mngr create`
    refuses the duplicate name.
    """
    runtime, task, _ = _make_layout(tmp_path)
    report = runtime / "reports" / "report.md"
    report.parent.mkdir(parents=True)
    _write_launch_sync_task(task, report)
    runner = _RecordingRunner()
    runner.respond(("mngr", "ls"), _StubResult(returncode=1, stderr="boom"))

    with pytest.raises(create_worker_mod.WorkerBranchUnknownError):
        create_worker_mod.launch_sync(
            name="demo-worker",
            template="worker",
            runtime_dir=runtime,
            task_file=task,
            timeout_seconds=30,
            poll_interval_seconds=5,
            runner=runner,
            sleeper=lambda _seconds: None,
            clock=lambda: 0.0,
            out=io.StringIO(),
        )

    destroys = [c.argv for c in runner.calls if c.argv[:2] == ["mngr", "destroy"]]
    assert destroys == [["mngr", "destroy", "demo-worker", "--force"]]


@pytest.mark.parametrize(
    "name", ['demo" || name != "x', "demo\\", "-demo", "de mo", ""]
)
def test_read_worker_branch_refuses_a_name_mngr_could_not_have_given(name: str) -> None:
    """The name is interpolated into a quoted CEL filter, which cannot fail loudly.

    A quote reshapes the expression instead of erroring, and the empty listing that
    comes back is indistinguishable from "no such agent" -- which is the branch
    that destroys the worker. So a name mngr could never have assigned is rejected
    before it reaches the filter.
    """
    runner = _RecordingRunner()
    runner.respond(("mngr", "ls"), _mngr_ls_result("mngr/whatever"))

    with pytest.raises(create_worker_mod.WorkerBranchUnknownError):
        create_worker_mod.read_worker_branch(name, runner)

    assert not [c for c in runner.calls if c.argv[:2] == ["mngr", "ls"]]


def test_launch_sync_reports_both_failures_when_the_cleanup_destroy_also_fails(
    tmp_path: Path,
) -> None:
    """A failed destroy must not replace the error that caused it.

    Both facts are needed: why the branch could not be read, and that the worker
    this path promises to clean up is actually still there.
    """
    runtime, task, _ = _make_layout(tmp_path)
    report = runtime / "reports" / "report.md"
    report.parent.mkdir(parents=True)
    _write_launch_sync_task(task, report)
    runner = _RecordingRunner()
    runner.respond(("mngr", "ls"), _StubResult(returncode=1, stderr="boom"))
    runner.respond(
        ("mngr", "destroy"), _StubResult(returncode=1, stderr="host unreachable")
    )

    with pytest.raises(create_worker_mod.WorkerBranchUnknownError) as exc_info:
        create_worker_mod.launch_sync(
            name="demo-worker",
            template="worker",
            runtime_dir=runtime,
            task_file=task,
            timeout_seconds=30,
            poll_interval_seconds=5,
            runner=runner,
            sleeper=lambda _seconds: None,
            clock=lambda: 0.0,
            out=io.StringIO(),
        )

    message = str(exc_info.value)
    assert "boom" in message, "the original cause must survive"
    assert "orphaned" in message, "and the failed cleanup must be stated too"


def test_main_launch_sync_exits_2_on_an_unreadable_branch(tmp_path: Path) -> None:
    """mngr answering "I cannot name the branch" is a run-time failure, not a crash.

    Escaping ``main`` as a traceback makes the caller read it as a bug in this
    script rather than as the reportable outcome every other failure here has.
    """
    runtime, task, _ = _make_layout(tmp_path)
    report = runtime / "reports" / "report.md"
    report.parent.mkdir(parents=True)
    _write_launch_sync_task(task, report)
    runner = _RecordingRunner()
    runner.respond(("mngr", "ls"), _StubResult(returncode=1, stderr="boom"))

    rc = create_worker_mod.main(
        [
            "launch-sync",
            "--name",
            "demo-worker",
            "--template",
            "worker",
            "--runtime-dir",
            str(runtime),
            "--task-file",
            str(task),
        ],
        runner=runner,
    )

    assert rc == 2


def test_launch_sync_publishes_the_branch_mngr_reports(tmp_path: Path) -> None:
    # End to end: the published result names whatever mngr says the worker is on,
    # even when that differs from the conventional mngr/<name>.
    runtime, task, _ = _make_layout(tmp_path)
    report = runtime / "reports" / "report.md"
    report.parent.mkdir(parents=True)
    _write_launch_sync_task(task, report)
    result_json = tmp_path / "result.json"
    runner = _RecordingRunner()
    runner.respond(("mngr", "ls"), _mngr_ls_result("mngr/harden-my-slug"))

    rc = create_worker_mod.launch_sync(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        timeout_seconds=30,
        poll_interval_seconds=5,
        runner=runner,
        sleeper=_write_report_on_sleep(
            report, "---\ntype: status\nname: done\n---\n\nok\n"
        ),
        clock=lambda: 0.0,
        out=io.StringIO(),
        result_path=result_json,
        branch="mngr/update-my-slug:mngr/harden-my-slug",
    )

    assert rc == 0
    assert json.loads(result_json.read_text())["branch"] == "mngr/harden-my-slug"


def test_source_artifacts_dir_copied_in_after_runtime(tmp_path: Path) -> None:
    """A frontmatter ``source_artifacts_dir`` is copied in right after the runtime dir."""
    runtime, task, artifacts = _make_layout(tmp_path)
    _write_task(task, str(artifacts))
    runner = _RecordingRunner()

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=runner,
    )

    assert rc == 0
    create_argv = next(c.argv for c in runner.calls if c.argv[:2] == ["mngr", "create"])
    assert _copied_in(create_argv) == [_copy_in(runtime), _copy_in(artifacts)]
    assert not any(c.argv[:2] == ["mngr", "rsync"] for c in runner.calls)


def test_emitted_mngr_argv_accepted_by_live_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every ``mngr ...`` argv launch actually emits must be accepted by the
    live mngr CLI surface.

    Rather than re-asserting a hand-written expected argv (which mirrors the
    production assumption and so can never catch a divergence when a new mngr
    changes its CLI), we take exactly what ``launch`` hands the runner and
    confront it with ``imbue.mngr.main.cli``. It exercises the broadest argv (a
    create that copies two directories in) by declaring a ``source_artifacts_dir``.
    """
    runtime, task, artifacts = _make_layout(tmp_path)
    _write_task(task, str(artifacts))
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-real0000000000000000000000000lead")
    runner = _RecordingRunner()

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=runner,
    )

    assert rc == 0
    mngr_calls = [c.argv for c in runner.calls if c.argv[:1] == ["mngr"]]
    # Vacuity guard: the mngr half of the lifecycle is the one create (the task
    # message goes through the chat messenger, not mngr), so we know the loop
    # below actually validates a real invocation rather than passing on an
    # empty list. This counts steps; it deliberately does NOT pin the
    # subcommand names (that would re-introduce the hand-mirrored expectation
    # this test exists to replace) -- assert_mngr_argv_valid is what confronts
    # each argv with the live CLI.
    assert len(mngr_calls) == 1
    # Vacuity guard for the argv details this launch depends on: the lead label,
    # the flag that keeps uncommitted files out of the worker and both copy
    # commands have to be *in* what we validate, or the loop below would prove
    # nothing about them.
    flat = [word for argv in mngr_calls for word in argv]
    assert "lead_agent=agent-real0000000000000000000000000lead" in flat
    assert "--exclude-unclean" in flat
    assert flat.count("--extra-provision-command") == 2
    for argv in mngr_calls:
        assert_mngr_argv_valid(argv)


def test_the_copy_commands_land_each_directory_in_the_worker_worktree(
    tmp_path: Path,
) -> None:
    """The commands launch hands ``mngr create`` are run the way mngr runs them, from the
    worker's new worktree: each directory arrives at its repo-relative path, whatever
    characters its name holds, and nothing lands outside the worktree."""
    lead = tmp_path / "lead checkout"
    worker = tmp_path / "worker"
    worker.mkdir()
    runtime = lead / "data" / ".tasks" / "launch-task" / "it's a demo"
    (runtime / "reports").mkdir(parents=True)
    task = runtime / "task.md"
    artifacts = lead / "data" / ".tasks" / "fetch-process-show" / "demo"
    (artifacts / "samples").mkdir(parents=True)
    (artifacts / "samples" / ".hidden.json").write_text("{}")
    _write_task(task, str(artifacts))
    runner = _RecordingRunner()
    runner.respond(("git", "rev-parse"), _toplevel_result(lead))

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=runner,
    )

    assert rc == 0
    create_argv = next(c.argv for c in runner.calls if c.argv[:2] == ["mngr", "create"])
    for command in _copied_in(create_argv):
        subprocess.run(["sh", "-c", command], cwd=worker, check=True)
    copied = sorted(
        str(path.relative_to(worker)) for path in worker.rglob("*") if path.is_file()
    )
    assert copied == [
        "data/.tasks/fetch-process-show/demo/samples/.hidden.json",
        "data/.tasks/launch-task/it's a demo/task.md",
    ]
    assert (worker / "data/.tasks/launch-task/it's a demo/reports").is_dir()
    assert (
        worker / "data/.tasks/launch-task/it's a demo/task.md"
    ).read_text() == task.read_text()


def test_relative_runtime_dir_is_copied_from_its_absolute_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A repo-relative runtime dir is copied from its absolute path in the lead's checkout.

    This is the real launch contract (the skill passes repo-relative paths from
    the repo root). mngr runs the copy from the worker's worktree, where a
    relative source would name the worker's own, still empty, copy of the
    directory -- while the destination stays repo-relative so it lands in that
    worktree rather than back in the lead's.
    """
    runtime, task, _ = _make_layout(tmp_path)
    monkeypatch.chdir(tmp_path)
    rel_runtime = runtime.relative_to(tmp_path)
    rel_task = task.relative_to(tmp_path)
    runner = _RecordingRunner()

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=rel_runtime,
        task_file=rel_task,
        runner=runner,
    )

    assert rc == 0
    create_argv = next(c.argv for c in runner.calls if c.argv[:2] == ["mngr", "create"])
    assert _copied_in(create_argv) == [_copy_in(runtime, str(rel_runtime))]


def test_source_artifacts_dir_missing_is_fatal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A declared but nonexistent ``source_artifacts_dir`` aborts before launch."""
    runtime, task, _ = _make_layout(tmp_path)
    _write_task(task, str(tmp_path / "no-such-dir"))
    runner = _RecordingRunner()

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=runner,
    )

    assert rc == 2
    assert runner.calls == []
    assert "source_artifacts_dir" in capsys.readouterr().err


def test_source_artifacts_dir_non_string_raises(tmp_path: Path) -> None:
    """A non-string ``source_artifacts_dir`` value raises (full traceback) before
    any mngr call -- a malformed task file is an authoring bug, not a bad CLI arg."""
    runtime, task, _ = _make_layout(tmp_path)
    task.write_text(
        "---\nlead_agent: lead\nsource_artifacts_dir: [a, b]\n---\n\nbody\n"
    )
    runner = _RecordingRunner()

    with pytest.raises(ValueError, match="source_artifacts_dir"):
        create_worker_mod.launch(
            name="demo-worker",
            template="worker",
            runtime_dir=runtime,
            task_file=task,
            runner=runner,
        )

    assert runner.calls == []


def test_launch_refuses_when_stale_report_exists(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A leftover file at ``finish_report_path`` aborts before any mngr call.

    ``await`` returns as soon as the report file exists, so launching over a
    stale report would hand the caller the previous run's report instead of the
    new worker's -- launch must force the caller to deal with it first.
    """
    runtime, task, _ = _make_layout(tmp_path)
    report = runtime / "reports" / "report.md"
    report.parent.mkdir(parents=True)
    report.write_text("---\ntype: status\nname: done\n---\n\nold run\n")
    task.write_text(
        f"---\nlead_agent: lead\nfinish_report_path: {report}\n---\n\nbody\n"
    )
    runner = _RecordingRunner()

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=runner,
    )

    assert rc == 2
    assert runner.calls == []
    err = capsys.readouterr().err
    assert "report path" in err
    assert str(report) in err


def test_launch_proceeds_when_report_path_is_clear(tmp_path: Path) -> None:
    """A declared ``finish_report_path`` with nothing at it launches normally."""
    runtime, task, _ = _make_layout(tmp_path)
    task.write_text(
        f"---\nlead_agent: lead\nfinish_report_path: {runtime / 'reports' / 'report.md'}\n---\n\nbody\n"
    )
    runner = _RecordingRunner()

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=runner,
    )

    assert rc == 0
    assert [c.argv[:2] for c in runner.calls] == [
        ["git", "rev-parse"],
        ["git", "status"],
        ["git", "ls-files"],
        ["mngr", "create"],
        [_SEND, _WORKER_ID],
    ]


def test_launch_refuses_dirty_worktree(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A dirty working tree aborts before any mngr call, with a commit-first
    message that names stashing as the wrong move.

    The worker branches from committed HEAD and is given nothing uncommitted,
    so a lead that meant it to build on such a change has to hear so before the
    worker starts without it.
    """
    runtime, task, _ = _make_layout(tmp_path)
    runner = _RecordingRunner()
    runner.respond(("git", "status"), _StubResult(stdout=" M some_file.py\n"))

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=runner,
    )

    assert rc == 2
    # The clean check ran, and nothing was handed to mngr.
    assert _CLEAN_CHECK_ARGVS[0] in [c.argv for c in runner.calls]
    assert not any(c.argv[:1] == ["mngr"] for c in runner.calls)
    err = capsys.readouterr().err
    assert "uncommitted changes" in err
    assert "Commit" in err
    assert "stash" in err
    assert "Files the user left unsaved are committed too" in err
    assert "Never hide a change from git" in err


def test_launch_refuses_an_untracked_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An untracked path the repository does not ignore is a dirty tree, even
    when ``git status`` without untracked files reports nothing."""
    runtime, task, _ = _make_layout(tmp_path)
    runner = _RecordingRunner()
    runner.respond(("git", "ls-files"), _StubResult(stdout="notes/\n"))

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=runner,
    )

    assert rc == 2
    assert [c.argv for c in runner.calls][1:] == list(_CLEAN_CHECK_ARGVS)
    assert "uncommitted changes" in capsys.readouterr().err


def _repo_with_an_untracked_note(tmp_path: Path) -> Path:
    """A repo with one commit, a committed ``.gitignore`` that ignores
    ``build/``, an ignored ``build/out.txt`` and an untracked
    ``notes/draft.md``."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "--quiet", "--initial-branch=main")
    (repo / ".gitignore").write_text("build/\n")
    _git(repo, "add", ".gitignore")
    _git(repo, "commit", "--quiet", "-m", "base")
    (repo / "build").mkdir()
    (repo / "build" / "out.txt").write_text("generated\n")
    (repo / "notes").mkdir()
    (repo / "notes" / "draft.md").write_text("the user's draft\n")
    return repo


def test_clean_check_sees_a_file_hidden_by_excludes_outside_the_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An untracked file stays dirty when ``core.excludesFile`` (set through
    the environment for one command) or ``.git/info/exclude`` lists it, or when
    ``status.showUntrackedFiles`` is off: none of these is the repository's own
    ignore rules."""
    repo = _repo_with_an_untracked_note(tmp_path)
    excludes = tmp_path / "excludes"
    excludes.write_text("/notes/\n")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "2")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "core.excludesFile")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", str(excludes))
    monkeypatch.setenv("GIT_CONFIG_KEY_1", "status.showUntrackedFiles")
    monkeypatch.setenv("GIT_CONFIG_VALUE_1", "no")
    (repo / ".git" / "info" / "exclude").write_text("/notes/\n")

    assert _git(repo, "status", "--porcelain") == ""
    assert not create_worker_mod._worktree_is_clean(_RealGitRunner(repo=repo))


def test_clean_check_honours_the_repositorys_gitignore(tmp_path: Path) -> None:
    """A path the committed ``.gitignore`` ignores does not make the tree dirty."""
    repo = _repo_with_an_untracked_note(tmp_path)
    shutil.rmtree(repo / "notes")

    assert create_worker_mod._worktree_is_clean(_RealGitRunner(repo=repo))


def test_clean_check_sees_an_untracked_file_outside_the_working_directory(
    tmp_path: Path,
) -> None:
    """Run from a subdirectory, the check still covers the whole repository."""
    repo = _repo_with_an_untracked_note(tmp_path)
    (repo / "sub").mkdir()
    (repo / "sub" / "kept.txt").write_text("tracked\n")
    _git(repo, "add", "sub/kept.txt")
    _git(repo, "commit", "--quiet", "-m", "sub")

    assert not create_worker_mod._worktree_is_clean(_RealGitRunner(repo=repo / "sub"))


def test_launch_proceeds_when_not_a_git_repo(tmp_path: Path) -> None:
    """A non-zero ``git status`` (not a git repo / git unavailable) is treated as
    'nothing to gate on' and launch proceeds -- mngr surfaces its own error later
    if it needs a repo."""
    runtime, task, _ = _make_layout(tmp_path)
    runner = _RecordingRunner()
    runner.respond(
        ("git", "status"),
        _StubResult(returncode=128, stderr="fatal: not a git repository"),
    )

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=runner,
    )

    assert rc == 0
    assert any(c.argv[:2] == ["mngr", "create"] for c in runner.calls)


def test_invalid_frontmatter_yaml_raises(tmp_path: Path) -> None:
    """A present frontmatter block with invalid YAML raises rather than being
    silently treated as 'no frontmatter' -- it would otherwise mask an
    authoring bug and launch the worker with the wrong inputs."""
    runtime, task, _ = _make_layout(tmp_path)
    # A ``---`` block whose body is not valid YAML (unclosed bracket).
    task.write_text("---\nsource_artifacts_dir: [a, b\n---\n\nbody\n")
    runner = _RecordingRunner()

    with pytest.raises(ValueError, match="invalid YAML"):
        create_worker_mod.launch(
            name="demo-worker",
            template="worker",
            runtime_dir=runtime,
            task_file=task,
            runner=runner,
        )

    assert runner.calls == []


def test_malformed_frontmatter_does_not_abort_launch(tmp_path: Path) -> None:
    """A task file with no/broken frontmatter launches normally with no artifacts
    copy -- frontmatter schema validation is the worker's job, not launch's."""
    runtime, task, _ = _make_layout(tmp_path)
    task.write_text("no frontmatter here, just a body\n")
    runner = _RecordingRunner()

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=runner,
    )

    assert rc == 0
    create_argv = next(c.argv for c in runner.calls if c.argv[:2] == ["mngr", "create"])
    assert _copied_in(create_argv) == [_copy_in(runtime)]


def test_lead_agent_stamped_from_env_over_literal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A literal, unexpanded ``$MNGR_AGENT_ID`` is replaced with the launching
    agent's real id so the worker has a valid address to send its report to."""
    runtime, task, _ = _make_layout(tmp_path)
    task.write_text("---\nlead_agent: $MNGR_AGENT_ID\n---\n\nbody\n")
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-real0000000000000000000000000lead")
    runner = _RecordingRunner()

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=runner,
    )

    assert rc == 0
    body = task.read_text()
    assert "lead_agent: agent-real0000000000000000000000000lead" in body
    assert "$MNGR_AGENT_ID" not in body
    assert _create_argv(
        runtime,
        "agent-real0000000000000000000000000lead",
        "agent-real0000000000000000000000000lead",
    ) in [c.argv for c in runner.calls]


def test_lead_work_dir_stamped_from_env_beside_the_lead_agent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The lead's work dir is stamped with its id, so the worker can write its report
    straight into the lead's checkout; without it in the environment the field is left
    alone (a manual launch outside an agent)."""
    runtime, task, _ = _make_layout(tmp_path)
    task.write_text("---\nfinish_report_path: reports/report.md\n---\n\nbody\n")
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-real0000000000000000000000000lead")
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", "/home/user/.mngr/worktrees/lead")

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=_RecordingRunner(),
    )

    assert rc == 0
    body = task.read_text()
    assert "lead_agent: agent-real0000000000000000000000000lead" in body
    assert "lead_work_dir: /home/user/.mngr/worktrees/lead" in body
    assert "finish_report_path: reports/report.md" in body

    monkeypatch.delenv("MNGR_AGENT_WORK_DIR")
    task.write_text("---\nfinish_report_path: reports/report.md\n---\n\nbody\n")
    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=_RecordingRunner(),
    )
    assert rc == 0
    # Anchored on the frontmatter key: the stamped `task_file` path carries the
    # test's own name, which contains this string.
    assert "\nlead_work_dir:" not in task.read_text()


def test_lead_agent_env_overrides_resolved_file_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The launcher's own identity is authoritative: even a plain, resolved
    file value is overwritten with MNGR_AGENT_ID (the agent that polls for the
    report). The file value is never trusted when the env names the launcher, and
    the id is what is stamped -- never the launcher's name, which a rename changes."""
    runtime, task, _ = _make_layout(tmp_path)  # lead_agent: lead
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-real0000000000000000000000000lead")
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-real0000000000000000000000000lead")
    runner = _RecordingRunner()

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=runner,
    )

    assert rc == 0
    assert "lead_agent: agent-real0000000000000000000000000lead" in task.read_text()
    assert "real-lead" not in task.read_text()


def test_lead_agent_injected_when_field_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A task file that omits lead_agent entirely still gets it filled in from
    the environment -- authors no longer need to set it."""
    runtime, task, _ = _make_layout(tmp_path)
    task.write_text("---\nfinish_report_path: r/report.md\n---\n\nbody\n")
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-real0000000000000000000000000lead")
    runner = _RecordingRunner()

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=runner,
    )

    assert rc == 0
    body = task.read_text()
    assert "lead_agent: agent-real0000000000000000000000000lead" in body
    assert "finish_report_path: r/report.md" in body  # sibling field preserved


def test_unresolved_lead_agent_without_env_is_fatal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """If the launcher cannot name itself (no MNGR_AGENT_ID) and the file value
    is unresolved, fail before provisioning rather than launch an unaddressable
    worker."""
    runtime, task, _ = _make_layout(tmp_path)
    task.write_text("---\nlead_agent: $MNGR_AGENT_ID\n---\n\nbody\n")
    monkeypatch.delenv("MNGR_AGENT_ID", raising=False)
    runner = _RecordingRunner()

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=runner,
    )

    assert rc == 2
    # Only the preflight probes ran (the repo root, cleanliness) -- no worker
    # was provisioned.
    assert [c.argv[:2] for c in runner.calls] == [
        ["git", "rev-parse"],
        ["git", "status"],
        ["git", "ls-files"],
    ]
    assert "lead_agent is unresolved" in capsys.readouterr().err


def test_resolved_lead_agent_used_as_fallback_without_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Outside an mngr agent (no MNGR_AGENT_ID), a plain author-set value is
    accepted as a fallback so manual/test invocations still work."""
    runtime, task, _ = _make_layout(tmp_path)  # lead_agent: lead
    monkeypatch.delenv("MNGR_AGENT_ID", raising=False)
    runner = _RecordingRunner()

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=runner,
    )

    assert rc == 0
    assert "lead_agent: lead" in task.read_text()


def _toplevel_result(path: Path) -> _StubResult:
    """What ``git rev-parse --show-toplevel`` prints for a repo at ``path``."""
    return _StubResult(stdout=f"{path}\n")


def test_repo_relative_task_path_resolves_against_the_real_git_toplevel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Against a real git repo and the real ``Runner``: the stamped path is
    relative to the repo root even when launch runs from a subdirectory.

    A lead may launch from anywhere in its checkout, and the worker resolves the
    stamped path against *its own* worktree root -- so anything cwd-relative
    would point at nothing on the other side.
    """
    subprocess.run(["git", "init", "--quiet", str(tmp_path)], check=True)
    task = tmp_path / "data" / ".tasks" / "launch-task" / "demo" / "task.md"
    task.parent.mkdir(parents=True)
    task.write_text("---\nlead_agent: lead\n---\n\nbody\n")
    monkeypatch.chdir(tmp_path / "data" / ".tasks")

    relative = create_worker_mod._repo_relative_path(
        Path("launch-task/demo/task.md"),
        create_worker_mod._repo_toplevel(create_worker_mod.Runner()),
    )

    assert relative == "data/.tasks/launch-task/demo/task.md"


def test_repo_relative_task_path_falls_back_for_a_file_outside_the_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A task file that is not under the repo root has no repo-relative form, so
    the path is stamped as given rather than mangled into a wrong one."""
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "--quiet", str(repo)], check=True)
    outside = tmp_path / "elsewhere" / "task.md"
    outside.parent.mkdir()
    outside.write_text("---\nlead_agent: lead\n---\n\nbody\n")
    monkeypatch.chdir(repo)

    relative = create_worker_mod._repo_relative_path(
        outside, create_worker_mod._repo_toplevel(create_worker_mod.Runner())
    )

    assert relative == outside.as_posix()


def test_launch_stamps_the_task_file_path_relative_to_the_repo_root(
    tmp_path: Path,
) -> None:
    """launch writes the task file's own repo-relative path into its
    frontmatter, so the worker reads where its task file is instead of
    searching for it."""
    runtime, task, _ = _make_layout(tmp_path)
    runner = _RecordingRunner()
    runner.respond(("git", "rev-parse"), _toplevel_result(tmp_path))

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=runner,
    )

    assert rc == 0
    assert "task_file: data/.tasks/launch-task/demo/task.md" in task.read_text(), (
        task.read_text()
    )
    # The stamp lands before the worker is created, so the file the worker is
    # messaged already names itself.
    stamp_position = next(
        i for i, c in enumerate(runner.calls) if c.argv[:2] == ["git", "rev-parse"]
    )
    create_position = next(
        i for i, c in enumerate(runner.calls) if c.argv[:2] == ["mngr", "create"]
    )
    assert stamp_position < create_position


def test_launch_from_a_subdirectory_stamps_the_same_repo_relative_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stamped path does not depend on where the lead ran launch from: a
    relative --task-file resolved from a subdirectory yields the same
    repo-relative path as an absolute one from the root."""
    runtime, task, _ = _make_layout(tmp_path)
    monkeypatch.chdir(runtime.parent)
    runner = _RecordingRunner()
    runner.respond(("git", "rev-parse"), _toplevel_result(tmp_path))

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=Path("demo"),
        task_file=Path("demo/task.md"),
        runner=runner,
    )

    assert rc == 0
    assert "task_file: data/.tasks/launch-task/demo/task.md" in task.read_text()


def test_launch_leaves_a_task_file_without_frontmatter_unstamped(
    tmp_path: Path,
) -> None:
    """No frontmatter block means nowhere to stamp: the file is passed through
    byte for byte (schema validation is the worker's job, not launch's)."""
    runtime, task, _ = _make_layout(tmp_path)
    body = "no frontmatter here, just a body\n"
    task.write_text(body)
    runner = _RecordingRunner()
    runner.respond(("git", "rev-parse"), _toplevel_result(tmp_path))

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=runner,
    )

    assert rc == 0
    assert task.read_text() == body


def test_launch_stamps_the_path_as_given_when_git_cannot_answer(
    tmp_path: Path,
) -> None:
    """Outside a git repo (or with git unavailable) there is no root to
    relativize against, so the path is stamped exactly as the caller gave it
    rather than launch guessing."""
    runtime, task, _ = _make_layout(tmp_path)
    runner = _RecordingRunner()
    runner.respond(
        ("git", "rev-parse"),
        _StubResult(returncode=128, stderr="fatal: not a git repository"),
    )

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=runner,
    )

    assert rc == 0
    assert f"task_file: {task.as_posix()}" in task.read_text()


def test_lead_agent_label_carries_the_resolved_lead_not_the_file_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The label names the agent that will actually poll for the report: when
    the launcher can identify itself, its id beats whatever the task file said
    -- the same precedence the stamped `lead_agent` follows, resolved once and
    used for both."""
    runtime, task, _ = _make_layout(tmp_path)  # lead_agent: lead
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-outer000000000000000000000worker")
    runner = _RecordingRunner()

    rc = create_worker_mod.launch(
        name="inner-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=runner,
    )

    assert rc == 0
    create_argv = next(c.argv for c in runner.calls if c.argv[:2] == ["mngr", "create"])
    assert (
        _labels(create_argv)["lead_agent"] == "agent-outer000000000000000000000worker"
    )
    # The label and the stamp agree, so a worker's own record and its task file
    # never name different leads.
    assert "lead_agent: agent-outer000000000000000000000worker" in task.read_text()


def test_no_lead_label_when_the_task_file_has_no_frontmatter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no frontmatter there is no lead to resolve and nothing was stamped,
    so the create carries no lead label rather than an invented one."""
    runtime, task, _ = _make_layout(tmp_path)
    task.write_text("no frontmatter here, just a body\n")
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-real0000000000000000000000000lead")
    runner = _RecordingRunner()

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=runner,
    )

    assert rc == 0
    create_argv = next(c.argv for c in runner.calls if c.argv[:2] == ["mngr", "create"])
    assert not any(arg.startswith("lead_agent=") for arg in create_argv)
    assert "--label" in create_argv  # the agent_created label still rides along


def test_set_frontmatter_field_replaces_inserts_and_ignores_bodyless() -> None:
    replaced = create_worker_mod._set_frontmatter_field(
        "---\nlead_agent: old\nx: 1\n---\nbody\n", "lead_agent", "new"
    )
    assert "lead_agent: new" in replaced
    assert "lead_agent: old" not in replaced
    assert "x: 1" in replaced  # sibling fields preserved
    inserted = create_worker_mod._set_frontmatter_field(
        "---\nx: 1\n---\nbody\n", "lead_agent", "new"
    )
    assert "lead_agent: new" in inserted
    assert "x: 1" in inserted
    assert (
        create_worker_mod._set_frontmatter_field("just body", "lead_agent", "new")
        == "just body"
    )


def test_runtime_dir_must_exist(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _, task, _ = _make_layout(tmp_path)
    runner = _RecordingRunner()
    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=tmp_path / "missing",
        task_file=task,
        runner=runner,
    )
    assert rc == 2
    assert runner.calls == []
    assert "runtime-dir" in capsys.readouterr().err


def test_task_file_must_exist(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runtime, _, _ = _make_layout(tmp_path)
    runner = _RecordingRunner()
    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=runtime / "missing.md",
        runner=runner,
    )
    assert rc == 2
    assert runner.calls == []
    assert "task-file" in capsys.readouterr().err


def test_mngr_failure_is_fatal(tmp_path: Path) -> None:
    runtime, task, _ = _make_layout(tmp_path)
    runner = _RecordingRunner()
    runner.respond(
        ("mngr", "create"),
        subprocess.CalledProcessError(returncode=1, cmd=["mngr"]),
    )
    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=runner,
    )
    assert rc == 2
    # Nothing past the create runs but the listing that looks for a record the
    # failed create left behind: no task message.
    assert [c.argv[:2] for c in runner.calls] == [
        ["git", "rev-parse"],
        ["git", "status"],
        ["git", "ls-files"],
        ["mngr", "create"],
        ["mngr", "list"],
    ]


def _launch_argv(runtime: Path, task: Path) -> list[str]:
    return [
        "launch",
        "--name",
        "x",
        "--template",
        "worker",
        "--runtime-dir",
        str(runtime),
        "--task-file",
        str(task),
    ]


def test_main_create_carries_no_workspace_label(
    tmp_path: Path,
) -> None:
    # Workers belong to their workspace by sharing the host; they carry no
    # workspace label (the label was removed from the naming model).
    runtime, task, _ = _make_layout(tmp_path)
    runner = _RecordingRunner()

    rc = create_worker_mod.main(_launch_argv(runtime, task), runner=runner)

    assert rc == 0
    create_calls = [c.argv for c in runner.calls if c.argv[:2] == ["mngr", "create"]]
    assert create_calls, runner.calls
    assert not any(arg.startswith("workspace=") for arg in create_calls[0])


def _make_state_dir_with_converter(tmp_path: Path) -> Path:
    """Create a state_dir containing a stub common_transcript.sh."""
    state_dir = tmp_path / "state"
    (state_dir / "commands").mkdir(parents=True)
    script = state_dir / "commands" / "common_transcript.sh"
    script.write_text("#!/usr/bin/env bash\n:\n")
    return state_dir


def test_common_transcript_flushed_before_message_send(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When state_dir has the converter, launch flushes it right before the message."""
    runtime, task, _ = _make_layout(tmp_path)
    state_dir = _make_state_dir_with_converter(tmp_path)
    monkeypatch.delenv("MNGR_AGENT_ID", raising=False)
    runner = _RecordingRunner()

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        state_dir=state_dir,
        runner=runner,
    )

    assert rc == 0
    argvs = [c.argv for c in runner.calls]
    expected_script = str(state_dir / "commands" / "common_transcript.sh")
    assert argvs == [
        ["git", "rev-parse", "--show-toplevel"],
        *_CLEAN_CHECK_ARGVS,
        _create_argv(runtime),
        [expected_script, "--single-pass"],
        _task_message_argv(task),
    ]


def test_common_transcript_skipped_when_state_dir_is_none(tmp_path: Path) -> None:
    """No converter call when state_dir is None (tests / non-mngr envs)."""
    runtime, task, _ = _make_layout(tmp_path)
    runner = _RecordingRunner()

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        state_dir=None,
        runner=runner,
    )

    assert rc == 0
    assert not any(
        "common_transcript.sh" in arg for call in runner.calls for arg in call.argv
    )


def test_common_transcript_skipped_when_script_missing(tmp_path: Path) -> None:
    """No converter call when the script isn't installed (non-claude agents)."""
    runtime, task, _ = _make_layout(tmp_path)
    state_dir = tmp_path / "state-without-converter"
    state_dir.mkdir()
    runner = _RecordingRunner()

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        state_dir=state_dir,
        runner=runner,
    )

    assert rc == 0
    assert not any(
        "common_transcript.sh" in arg for call in runner.calls for arg in call.argv
    )


def test_common_transcript_failure_does_not_abort_launch(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A non-zero converter exit must NOT abort launch (worker is mid-launch)."""
    runtime, task, _ = _make_layout(tmp_path)
    state_dir = _make_state_dir_with_converter(tmp_path)
    runner = _RecordingRunner()
    expected_script = str(state_dir / "commands" / "common_transcript.sh")
    runner.respond((expected_script, "--single-pass"), _StubResult(returncode=2))

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        state_dir=state_dir,
        runner=runner,
    )

    assert rc == 0
    # The subsequent message send must still run.
    assert [c.argv for c in runner.calls][-1] == _task_message_argv(task)
    err = capsys.readouterr().err
    assert "common_transcript.sh" in err
    assert "exited 2" in err


def test_main_picks_up_state_dir_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """main() reads MNGR_AGENT_STATE_DIR and threads it into launch."""
    runtime, task, _ = _make_layout(tmp_path)
    state_dir = _make_state_dir_with_converter(tmp_path)
    runner = _RecordingRunner()
    monkeypatch.setenv("MNGR_AGENT_STATE_DIR", str(state_dir))

    rc = create_worker_mod.main(_launch_argv(runtime, task), runner=runner)

    assert rc == 0
    expected_script = str(state_dir / "commands" / "common_transcript.sh")
    flush_calls = [
        c.argv for c in runner.calls if c.argv == [expected_script, "--single-pass"]
    ]
    assert len(flush_calls) == 1


class _FakeClock:
    """Monotonic clock that advances by a fixed step on every read.

    Lets ``await_report`` reach its deadline deterministically without real
    sleeping: each ``clock()`` read inside the poll loop moves time forward.
    """

    def __init__(self, step: float) -> None:
        self._now = 0.0
        self._step = step

    def __call__(self) -> float:
        now = self._now
        self._now += self._step
        return now


def _no_sleep(_seconds: float) -> None:
    return None


def _write_report_on_sleep(report: Path, text: str):
    """A sleeper that plays the worker: the report appears during the first
    poll sleep (launch refuses a report that pre-exists the worker)."""

    def _sleeper(_seconds: float) -> None:
        report.write_text(text)

    return _sleeper


def _write_await_task(task_file: Path, report_path: Path) -> None:
    """Write a task file whose frontmatter points await at ``report_path``."""
    task_file.write_text(
        f"---\nlead_agent: lead\nfinish_report_path: {report_path}\n---\n\nbody\n"
    )


def _task_file_sent_to(tmp_path: Path, worker: str) -> Path:
    """A task file as ``launch`` leaves it once the task reached ``worker``'s agent."""
    task_file = tmp_path / "task.md"
    task_file.write_text(f"---\ntask_sent_to: {_agent_id(worker)}\n---\n\nbody\n")
    return task_file


def test_await_returns_report_immediately_when_present(tmp_path: Path) -> None:
    """A report already on disk is printed at once, before any sleep."""
    report = (
        tmp_path / "data" / ".tasks" / "launch-task" / "demo" / "reports" / "report.md"
    )
    report.parent.mkdir(parents=True)
    report.write_text("---\ntype: status\nname: done\n---\n\nall good\n")
    out = io.StringIO()

    def _boom(_seconds: float) -> None:
        raise AssertionError("await must not sleep when the report already exists")

    rc = create_worker_mod.await_report(
        report_path=report,
        timeout_seconds=1800,
        poll_interval_seconds=5,
        sleeper=_boom,
        clock=lambda: 0.0,
        out=out,
    )

    assert rc == 0
    assert "name: done" in out.getvalue()
    assert "all good" in out.getvalue()


def test_await_polls_until_report_appears(tmp_path: Path) -> None:
    """await loops, sleeping, until the report shows up, then prints it."""
    report = (
        tmp_path / "data" / ".tasks" / "launch-task" / "demo" / "reports" / "report.md"
    )
    report.parent.mkdir(parents=True)
    out = io.StringIO()

    sleeps: list[float] = []

    def _sleeper_that_creates_report(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) == 3:
            report.write_text("---\ntype: gate\nname: question\n---\n\nwhich one?\n")

    rc = create_worker_mod.await_report(
        report_path=report,
        timeout_seconds=1800,
        poll_interval_seconds=5,
        sleeper=_sleeper_that_creates_report,
        clock=lambda: 0.0,
        out=out,
    )

    assert rc == 0
    assert sleeps == [5, 5, 5]
    assert "name: question" in out.getvalue()


def test_await_looks_for_the_report_between_polls_without_checking_the_worker_more_often(
    tmp_path: Path,
) -> None:
    """A report that lands just after a poll is handed over at the next look for it, not a whole poll later,
    while the worker's own state (an ``mngr list`` each time) is still read once a poll."""
    report = (
        tmp_path / "data" / ".tasks" / "launch-task" / "demo" / "reports" / "report.md"
    )
    report.parent.mkdir(parents=True)
    sleeps: list[float] = []
    idle_checks: list[str] = []

    def _sleeper_that_creates_report(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) == 7:
            report.write_text("---\ntype: status\nname: done\n---\n\nbuilt\n")

    def _never_idle(worker_name: str) -> bool:
        idle_checks.append(worker_name)
        return False

    rc = create_worker_mod.await_report(
        report_path=report,
        timeout_seconds=1800,
        poll_interval_seconds=5,
        report_check_interval_seconds=1,
        sleeper=_sleeper_that_creates_report,
        clock=lambda: 0.0,
        out=io.StringIO(),
        worker_name="demo",
        idle_check=_never_idle,
    )

    assert rc == 0
    # Five looks fill the first poll's wait; the report is seen at the second look of the next.
    assert sleeps == [1] * 7
    assert idle_checks == ["demo", "demo"]


def test_await_ends_quietly_once_its_caller_says_to_stop_and_leaves_a_report_on_hand_unread(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    report = (
        tmp_path / "data" / ".tasks" / "launch-task" / "demo" / "reports" / "report.md"
    )
    report.parent.mkdir(parents=True)
    asked: list[int] = []

    def _stop_at_the_third_poll() -> bool:
        asked.append(len(asked))
        return len(asked) == 3

    rc = create_worker_mod.await_report(
        report_path=report,
        timeout_seconds=1800,
        poll_interval_seconds=5,
        sleeper=lambda seconds: None,
        clock=lambda: 0.0,
        out=io.StringIO(),
        should_stop=_stop_at_the_third_poll,
    )

    assert rc == create_worker_mod.AWAIT_STOPPED_RC
    assert len(asked) == 3
    assert capsys.readouterr().err == ""

    report.write_text("---\ntype: status\nname: done\n---\n\nbuilt\n")
    out = io.StringIO()
    rc = create_worker_mod.await_report(
        report_path=report,
        timeout_seconds=1800,
        poll_interval_seconds=5,
        sleeper=lambda seconds: None,
        clock=lambda: 0.0,
        out=out,
        should_stop=lambda: True,
    )

    assert rc == create_worker_mod.AWAIT_STOPPED_RC
    assert out.getvalue() == ""
    assert report.is_file()


def test_a_report_an_await_handed_over_is_found_by_its_type_and_name(
    tmp_path: Path,
) -> None:
    task_file = tmp_path / "task.md"
    task_file.write_text(
        "---\nfinish_report_path: reports/report.md\n---\n\nBuild it.\n"
    )
    report = tmp_path / "reports" / "report.md"
    report.parent.mkdir()
    report.write_text("---\ntype: status\nname: done\n---\n\nbuilt\n")

    def handed_over(name: str) -> bool:
        return create_worker_mod.consumed_report_exists(
            task_file, "status", name, tmp_path
        )

    assert not handed_over("done")
    rc = create_worker_mod.await_report(
        report_path=report,
        timeout_seconds=5,
        poll_interval_seconds=1,
        out=io.StringIO(),
    )
    assert rc == 0
    assert handed_over("done")
    # A name that only ends or begins the same way is another report.
    assert not handed_over("done-after-change-1")
    assert not handed_over("one")


def test_await_times_out_when_report_never_appears(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """When the deadline passes with no report, await returns the timeout code."""
    report = (
        tmp_path / "data" / ".tasks" / "launch-task" / "demo" / "reports" / "report.md"
    )
    report.parent.mkdir(parents=True)
    out = io.StringIO()

    rc = create_worker_mod.await_report(
        report_path=report,
        timeout_seconds=30,
        poll_interval_seconds=5,
        sleeper=_no_sleep,
        clock=_FakeClock(step=20),
        out=out,
    )

    assert rc == create_worker_mod.AWAIT_TIMEOUT_RC
    assert out.getvalue() == ""
    assert "timed out" in capsys.readouterr().err


def test_await_returns_shed_code_when_worker_shed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A worker shed for memory pressure ends the poll early with the shed code
    and an actionable revive message -- not the silent full-length timeout."""
    report = (
        tmp_path / "data" / ".tasks" / "launch-task" / "demo" / "reports" / "report.md"
    )
    report.parent.mkdir(parents=True)
    out = io.StringIO()

    rc = create_worker_mod.await_report(
        report_path=report,
        timeout_seconds=1800,
        poll_interval_seconds=5,
        sleeper=_no_sleep,
        clock=lambda: 0.0,
        out=out,
        worker_name="demo",
        pending_shed_check=lambda name: name == "demo",
    )

    assert rc == create_worker_mod._AWAIT_SHED_RC
    assert out.getvalue() == ""
    err = capsys.readouterr().err
    assert "demo" in err and "create_worker.py reply" in err


def test_await_returns_idle_code_when_worker_idle_without_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A worker observed idle for the consecutive-poll threshold with no report
    ends the poll early with the idle code and a message pointing at the
    worker's own worktree -- not the silent full-length timeout."""
    report = (
        tmp_path / "data" / ".tasks" / "launch-task" / "demo" / "reports" / "report.md"
    )
    report.parent.mkdir(parents=True)
    out = io.StringIO()
    idle_polls: list[str] = []

    def _always_idle(name: str) -> bool:
        idle_polls.append(name)
        return True

    rc = create_worker_mod.await_report(
        report_path=report,
        timeout_seconds=1800,
        poll_interval_seconds=5,
        sleeper=_no_sleep,
        clock=lambda: 0.0,
        out=out,
        worker_name="demo",
        pending_shed_check=lambda _name: False,
        idle_check=_always_idle,
    )

    assert rc == create_worker_mod._AWAIT_IDLE_RC
    assert len(idle_polls) == create_worker_mod._IDLE_POLLS_BEFORE_GIVING_UP
    assert out.getvalue() == ""
    err = capsys.readouterr().err
    assert "no longer busy" in err and "worktree" in err


def test_await_transient_idle_does_not_end_the_poll(tmp_path: Path) -> None:
    """Idle observations must be consecutive: a worker seen active again resets
    the counter, and a report that then appears wins normally."""
    report = (
        tmp_path / "data" / ".tasks" / "launch-task" / "demo" / "reports" / "report.md"
    )
    report.parent.mkdir(parents=True)
    out = io.StringIO()

    # Idle twice, then active (counter resets), then idle again while the
    # report lands via the sleeper -- await must return the report, not the
    # idle code.
    idle_answers = iter([True, True, False, True, True, True])
    sleeps: list[float] = []

    def _sleeper_that_creates_report(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) == 4:
            report.write_text("---\ntype: status\nname: done\n---\n\nmade it\n")

    rc = create_worker_mod.await_report(
        report_path=report,
        timeout_seconds=1800,
        poll_interval_seconds=5,
        sleeper=_sleeper_that_creates_report,
        clock=lambda: 0.0,
        out=out,
        worker_name="demo",
        pending_shed_check=lambda _name: False,
        idle_check=lambda _name: next(idle_answers),
    )

    assert rc == 0
    assert "made it" in out.getvalue()


def test_await_report_wins_over_pending_shed(tmp_path: Path) -> None:
    """The report file is checked before the shed ledger, so a worker that
    reported and was then shed still yields its report (rc 0)."""
    report = (
        tmp_path / "data" / ".tasks" / "launch-task" / "demo" / "reports" / "report.md"
    )
    report.parent.mkdir(parents=True)
    report.write_text("---\ntype: status\nname: done\n---\n\nfinished first\n")
    out = io.StringIO()

    rc = create_worker_mod.await_report(
        report_path=report,
        timeout_seconds=1800,
        poll_interval_seconds=5,
        sleeper=_no_sleep,
        clock=lambda: 0.0,
        out=out,
        worker_name="demo",
        pending_shed_check=lambda _name: True,
    )

    assert rc == 0
    assert "finished first" in out.getvalue()


def _report_in(tmp_path: Path) -> Path:
    """An empty reports dir with the report path await polls for inside it."""
    report = (
        tmp_path / "data" / ".tasks" / "launch-task" / "demo" / "reports" / "report.md"
    )
    report.parent.mkdir(parents=True)
    return report


def _await_once(report: Path, text: str, stamp: str = _PINNED_STAMP) -> str:
    """Run one await whose worker writes ``text`` during the first poll sleep,
    and return what await printed."""
    out = io.StringIO()
    rc = create_worker_mod.await_report(
        report_path=report,
        timeout_seconds=1800,
        poll_interval_seconds=5,
        sleeper=_write_report_on_sleep(report, text),
        clock=lambda: 0.0,
        out=out,
        archive_timestamp=lambda: stamp,
    )
    assert rc == 0
    return out.getvalue()


def test_await_archives_the_report_it_printed_under_its_kind(tmp_path: Path) -> None:
    """await consumes the report: it prints the contents verbatim and moves the
    file into consumed/ under a timestamped name carrying the report's own
    type and name, so a lead reading the archive sees what each report was."""
    report = _report_in(tmp_path)
    text = "---\ntype: gate\nname: question\n---\n\nwhich database?\n"

    printed = _await_once(report, text)

    assert printed == text
    assert not report.exists()
    consumed = report.parent / "consumed"
    archived = consumed / f"{_PINNED_STAMP}-gate-question.md"
    assert [p.name for p in consumed.iterdir()] == [archived.name]
    assert archived.read_text() == text


def test_await_archives_an_unparseable_report_without_losing_it(
    tmp_path: Path,
) -> None:
    """A report with no frontmatter still archives (nothing is discarded); the
    missing type/name read as `unparsed` rather than crashing the consume."""
    report = _report_in(tmp_path)

    printed = _await_once(report, "the worker just wrote prose\n")

    assert "just wrote prose" in printed
    consumed = report.parent / "consumed"
    archived = consumed / f"{_PINNED_STAMP}-unparsed-unparsed.md"
    assert archived.read_text() == "the worker just wrote prose\n"


def test_two_reports_in_the_same_second_are_both_kept(tmp_path: Path) -> None:
    """A gate cycle can archive two reports inside one timestamp tick; the
    second is disambiguated rather than overwriting the first."""
    report = _report_in(tmp_path)
    first_text = "---\ntype: gate\nname: question\n---\n\nfirst\n"
    second_text = "---\ntype: gate\nname: question\n---\n\nsecond\n"

    assert _await_once(report, first_text) == first_text
    assert _await_once(report, second_text) == second_text

    consumed = report.parent / "consumed"
    assert sorted(p.name for p in consumed.iterdir()) == [
        f"{_PINNED_STAMP}-gate-question.1.md",
        f"{_PINNED_STAMP}-gate-question.md",
    ]
    archived = {p.read_text() for p in consumed.iterdir()}
    assert archived == {first_text, second_text}


def test_a_relaunch_after_an_awaited_gate_is_not_blocked_by_that_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The point of the archive: after a gate report is awaited, relaunching the
    worker on the same task file succeeds instead of tripping launch's
    stale-report guard (which would exit 2 without creating anything)."""
    monkeypatch.delenv("MNGR_AGENT_ID", raising=False)
    runtime, task, _ = _make_layout(tmp_path)
    report = runtime / "reports" / "report.md"
    report.parent.mkdir(parents=True)
    _write_await_task(task, report)

    _await_once(report, "---\ntype: gate\nname: question\n---\n\nwhich one?\n")

    runner = _RecordingRunner()
    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=runner,
    )

    assert rc == 0
    assert any(c.argv[:2] == ["mngr", "create"] for c in runner.calls)


@pytest.mark.parametrize(
    "child_state,expected_idle",
    [("RUNNING", False), ("WAITING", False), ("STOPPED", True), ("DONE", True)],
)
def test_a_worker_is_idle_only_once_its_own_children_are_finished(
    child_state: str, expected_idle: bool, tmp_path: Path
) -> None:
    """A worker that has ended its turn is idle only if no agent labelled with
    it as lead is still live. RUNNING is obviously live; WAITING is too -- a
    sub-worker sitting on its own gate report is exactly what an intermediate
    lead is waiting to answer -- while STOPPED and DONE are finished."""
    worker = _unique("worker")
    child = _unique("child")
    runner = _RecordingRunner()
    runner.respond(
        ("mngr", "list"),
        _listing(
            _agent_record(worker, "WAITING"),
            _agent_record(child, child_state, lead_agent=worker),
        ),
    )

    is_idle = create_worker_mod._worker_is_idle(
        worker,
        _task_file_sent_to(tmp_path, worker),
        runner,
        pending_shed_check=lambda _name: False,
    )

    assert is_idle is expected_idle


def test_a_shed_child_does_not_hold_its_parent_open(tmp_path: Path) -> None:
    """A child shed by the OOM daemon keeps a live-looking state forever without
    doing any work, so it must not keep its parent counted as busy -- otherwise
    the lead waits out the full timeout on a dispatch that will never move."""
    worker = _unique("worker")
    child = _unique("child")
    runner = _RecordingRunner()
    runner.respond(
        ("mngr", "list"),
        _listing(
            _agent_record(worker, "WAITING"),
            _agent_record(child, "RUNNING", lead_agent=worker),
        ),
    )

    shed_checks: list[str] = []

    def _child_was_shed(name: str) -> bool:
        shed_checks.append(name)
        return True

    assert (
        create_worker_mod._worker_is_idle(
            worker,
            _task_file_sent_to(tmp_path, worker),
            runner,
            pending_shed_check=_child_was_shed,
        )
        is True
    )
    # The shed question is asked about the *child*, not the worker being polled.
    assert shed_checks == [child]


def test_the_default_shed_check_reads_the_real_ledger(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without an injected check, the child scan consults the real OOM ledger --
    so the shed tolerance is wired to the same records the kill hook writes, not
    only to what a test hands it."""
    monkeypatch.setenv("OOM_PRIORITY_RUNTIME_DIR", str(tmp_path))
    worker = _unique("worker")
    child = _unique("child")
    runner = _RecordingRunner()
    runner.respond(
        ("mngr", "list"),
        _listing(
            _agent_record(worker, "WAITING"),
            _agent_record(child, "RUNNING", lead_agent=worker),
        ),
    )

    # Nothing in the ledger yet: the live child keeps its parent busy.
    assert (
        create_worker_mod._worker_is_idle(
            worker, _task_file_sent_to(tmp_path, worker), runner
        )
        is False
    )

    append_shed_record(pid=8271, comm="claude", agent_name=child, is_worker=True)

    assert (
        create_worker_mod._worker_is_idle(
            worker, _task_file_sent_to(tmp_path, worker), runner
        )
        is True
    )


def test_a_child_of_another_lead_does_not_keep_this_worker_busy(tmp_path: Path) -> None:
    """Only agents labelled with *this* worker as their lead count: a sibling
    dispatch running under someone else is irrelevant to this poll."""
    worker = _unique("worker")
    runner = _RecordingRunner()
    runner.respond(
        ("mngr", "list"),
        _listing(
            _agent_record(worker, "WAITING"),
            _agent_record(
                _unique("stranger"), "RUNNING", lead_agent=_unique("other-lead")
            ),
        ),
    )

    assert (
        create_worker_mod._worker_is_idle(
            worker,
            _task_file_sent_to(tmp_path, worker),
            runner,
            pending_shed_check=lambda _name: False,
        )
        is True
    )


def test_a_running_worker_is_never_idle_even_with_no_children(tmp_path: Path) -> None:
    """The worker's own state is still the first question: mid-turn is not idle."""
    worker = _unique("worker")
    runner = _RecordingRunner()
    runner.respond(("mngr", "list"), _listing(_agent_record(worker, "RUNNING")))

    assert (
        create_worker_mod._worker_is_idle(
            worker,
            _task_file_sent_to(tmp_path, worker),
            runner,
            pending_shed_check=lambda _name: False,
        )
        is False
    )


@pytest.mark.parametrize(
    "task_frontmatter",
    ["lead_agent: lead", "task_sent_to: agent-an-earlier-launch"],
    ids=["task not sent yet", "task sent to an earlier agent of the same name"],
)
@pytest.mark.parametrize("state", ["STOPPED", "WAITING"])
def test_a_worker_its_launch_has_not_sent_the_task_to_is_not_idle(
    task_frontmatter: str, state: str, tmp_path: Path
) -> None:
    """``mngr create`` lists the agent while it is still provisioning (STOPPED), and
    it waits for its first message once started (WAITING): neither has done any
    work, so neither is a worker that went idle without reporting."""
    worker = _unique("worker")
    task_file = tmp_path / "task.md"
    task_file.write_text(f"---\n{task_frontmatter}\n---\n\nbody\n")
    runner = _RecordingRunner()
    runner.respond(("mngr", "list"), _listing(_agent_record(worker, state)))

    assert (
        create_worker_mod._worker_is_idle(
            worker,
            task_file,
            runner,
            pending_shed_check=lambda _name: False,
            chat_busy_check=lambda _chat_id: False,
        )
        is False
    )


@pytest.mark.parametrize("task_file_state", ["removed", "broken frontmatter"])
def test_a_task_file_the_poll_cannot_read_answers_not_idle(
    task_file_state: str, tmp_path: Path
) -> None:
    """A task file moved away or broken by hand mid-wait is no evidence that the
    worker went idle: the poll answers not idle and the timeout stays the backstop,
    rather than the ``await`` dying with a traceback."""
    worker = _unique("worker")
    task_file = _task_file_sent_to(tmp_path, worker)
    if task_file_state == "removed":
        task_file.unlink()
    else:
        task_file.write_text("---\ntask_sent_to: [unclosed\n---\n\nbody\n")
    runner = _RecordingRunner()
    runner.respond(("mngr", "list"), _listing(_agent_record(worker, "WAITING")))

    assert (
        create_worker_mod._worker_is_idle(
            worker,
            task_file,
            runner,
            pending_shed_check=lambda _name: False,
            chat_busy_check=lambda _chat_id: False,
        )
        is False
    )


def test_an_await_armed_while_the_launch_still_runs_waits_for_the_report(
    tmp_path: Path,
) -> None:
    """A lead whose harness returns from a long ``launch`` before it ends can arm
    ``await`` at once. The worker is listed, and reads STOPPED, for the whole of its
    provisioning, longer than the idle threshold's polls; ``await`` keeps waiting
    and returns the report the worker sends once ``launch`` has sent it its task."""
    worker = _unique("worker")
    report = tmp_path / "reports" / "report.md"
    report.parent.mkdir(parents=True)
    task_file = tmp_path / "task.md"
    _write_await_task(task_file, report)
    runner = _RecordingRunner()
    runner.respond(("mngr", "list"), _listing(_agent_record(worker, "STOPPED")))
    polls_while_provisioning = create_worker_mod._IDLE_POLLS_BEFORE_GIVING_UP + 2
    sleeps: list[float] = []

    def _launch_finishes_then_the_worker_reports(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) == polls_while_provisioning:
            create_worker_mod._stamp_frontmatter_field(
                task_file, create_worker_mod._TASK_SENT_TO_FIELD, _agent_id(worker)
            )
            runner.respond(("mngr", "list"), _listing(_agent_record(worker, "RUNNING")))
        if len(sleeps) == polls_while_provisioning + 2:
            report.write_text(
                "---\ntype: gate\nname: outline-approval\n---\n\noutline\n"
            )

    out = io.StringIO()
    rc = create_worker_mod.await_report(
        report_path=report,
        timeout_seconds=1800,
        poll_interval_seconds=5,
        sleeper=_launch_finishes_then_the_worker_reports,
        clock=lambda: 0.0,
        out=out,
        worker_name=worker,
        pending_shed_check=lambda _name: False,
        idle_check=functools.partial(
            create_worker_mod._worker_is_idle,
            task_file=task_file,
            runner=runner,
            chat_busy_check=lambda _chat_id: False,
        ),
    )

    assert rc == 0
    assert "outline" in out.getvalue()


def test_the_idle_check_costs_exactly_one_mngr_list(tmp_path: Path) -> None:
    """Both questions -- the worker's own state and its children's -- are
    answered from a single listing, so poll cost does not grow with depth."""
    worker = _unique("worker")
    runner = _RecordingRunner()
    runner.respond(
        ("mngr", "list"),
        _listing(
            _agent_record(worker, "WAITING"),
            _agent_record(_unique("child"), "STOPPED", lead_agent=worker),
        ),
    )

    create_worker_mod._worker_is_idle(
        worker,
        _task_file_sent_to(tmp_path, worker),
        runner,
        pending_shed_check=lambda _name: False,
    )

    assert [c.argv for c in runner.calls] == [
        ["mngr", "list", "--format", "jsonl", "--on-error", "continue"]
    ]


def test_an_unreadable_listing_answers_not_idle(tmp_path: Path) -> None:
    """A failed ``mngr list`` must never end a healthy await: a non-zero exit is
    no evidence at all, even when partial output happens to look conclusive, so
    the worker stays counted as busy and the timeout remains the backstop."""
    worker = _unique("worker")
    runner = _RecordingRunner()
    # Partial output that *would* read as idle if the exit code were ignored.
    failed = _listing(_agent_record(worker, "STOPPED"))
    runner.respond(
        ("mngr", "list"),
        _StubResult(returncode=1, stdout=failed.stdout, stderr="mngr exploded"),
    )

    assert (
        create_worker_mod._worker_is_idle(
            worker,
            _task_file_sent_to(tmp_path, worker),
            runner,
            pending_shed_check=lambda _name: False,
        )
        is False
    )


def test_a_worker_whose_own_chat_is_busy_is_not_idle(tmp_path: Path) -> None:
    """A worker that ended its turn to wait on a background command of its own
    reads WAITING, but the command's completion starts its next turn. A worker
    is its own chat, so the busy question is asked about its own agent id."""
    worker = _unique("worker")
    runner = _RecordingRunner()
    runner.respond(("mngr", "list"), _listing(_agent_record(worker, "WAITING")))
    asked: list[str] = []

    def _busy(chat_id: str) -> bool:
        asked.append(chat_id)
        return True

    assert (
        create_worker_mod._worker_is_idle(
            worker,
            _task_file_sent_to(tmp_path, worker),
            runner,
            pending_shed_check=lambda _name: False,
            chat_busy_check=_busy,
        )
        is False
    )
    assert asked == [_agent_id(worker)]


def _write_marker(root: Path, chat_id: str, task_id: str, pid: int) -> None:
    markers.write_marker(
        root, chat_id, runner_task(task_id, "2026-10-08T09:00:00+00:00", pid=pid)
    )


def test_the_default_busy_check_reads_the_worker_markers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without an injected check, the idle check reads the same marker files the
    background runner writes: a live marker keeps the worker busy, and once it
    is gone -- or its runner has died -- the worker is idle."""
    root = tmp_path / "background_tasks"
    monkeypatch.setenv(markers.MARKER_ROOT_ENV, str(root))
    worker = _unique("worker")
    runner = _RecordingRunner()
    runner.respond(("mngr", "list"), _listing(_agent_record(worker, "WAITING")))

    def _is_idle() -> bool:
        return create_worker_mod._worker_is_idle(
            worker,
            _task_file_sent_to(tmp_path, worker),
            runner,
            pending_shed_check=lambda _name: False,
        )

    _write_marker(root, _agent_id(worker), "tests", os.getpid())
    assert _is_idle() is False
    markers.remove_marker(
        root, _agent_id(worker), TaskSource.RUN_IN_BACKGROUND, "tests"
    )
    assert _is_idle() is True
    exited = subprocess.Popen([sys.executable, "-c", "pass"])
    exited.wait()
    _write_marker(root, _agent_id(worker), "killed", exited.pid)
    assert _is_idle() is True


def test_a_non_agent_row_with_the_same_name_is_not_mistaken_for_the_worker(
    tmp_path: Path,
) -> None:
    """``mngr list`` emits more than agents (hosts, and whatever it grows next);
    only ``resource_type: agent`` rows are agent state, so a same-named row of
    another kind must not answer the poll's question."""
    worker = _unique("worker")
    runner = _RecordingRunner()
    runner.respond(
        ("mngr", "list"),
        _StubResult(
            stdout=json.dumps(
                {"resource_type": "host", "name": worker, "state": "STOPPED"}
            )
            + "\n"
            + json.dumps({"resource_type": "agent", "name": worker, "state": "RUNNING"})
            + "\n"
        ),
    )

    assert (
        create_worker_mod._worker_is_idle(
            worker,
            _task_file_sent_to(tmp_path, worker),
            runner,
            pending_shed_check=lambda _name: False,
        )
        is False
    )


def test_read_finish_report_path_returns_field(tmp_path: Path) -> None:
    """_read_finish_report_path pulls the path out of the task frontmatter."""
    task = tmp_path / "task.md"
    _write_await_task(
        task, Path("data/.tasks/harden/crystallize-demo/reports/report.md")
    )

    result = create_worker_mod._read_finish_report_path(task)

    assert result == Path("data/.tasks/harden/crystallize-demo/reports/report.md")


def test_read_finish_report_path_missing_raises(tmp_path: Path) -> None:
    """A task file without finish_report_path is a hard error for await."""
    task = tmp_path / "task.md"
    task.write_text("---\nlead_agent: lead\n---\n\nbody\n")

    with pytest.raises(ValueError, match="finish_report_path"):
        create_worker_mod._read_finish_report_path(task)


def _await_argv(task_file: Path, extra: Sequence[str] = ()) -> list[str]:
    return ["await", "--task-file", str(task_file), "--name", "demo", *extra]


def test_main_await_prints_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """await parses the task file, finds finish_report_path, and prints the report.

    The report exists up front, so main()'s real ``time.sleep`` is never
    reached and the loop returns immediately.
    """
    report = (
        tmp_path / "data" / ".tasks" / "launch-task" / "demo" / "reports" / "report.md"
    )
    report.parent.mkdir(parents=True)
    report.write_text("hello from worker\n")
    task = tmp_path / "task.md"
    _write_await_task(task, report)

    rc = create_worker_mod.main(_await_argv(task))

    assert rc == 0
    assert capsys.readouterr().out == "hello from worker\n"


@pytest.mark.parametrize(
    ("frontmatter", "is_final"),
    [
        ("type: status\nname: done", True),
        ("type: status\nname: stuck", True),
        ("type: gate\nname: question", False),
    ],
)
def test_main_await_points_only_a_final_report_at_its_handling(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    frontmatter: str,
    is_final: bool,
) -> None:
    """A final report names where a lead reads how to handle it; a gate, which
    the lead answers and polls past, does not."""
    report = tmp_path / "reports" / "report.md"
    report.parent.mkdir(parents=True)
    text = f"---\n{frontmatter}\n---\n\nbody\n"
    report.write_text(text)
    task = tmp_path / "task.md"
    _write_await_task(task, report)

    rc = create_worker_mod.main(_await_argv(task))

    captured = capsys.readouterr()
    assert rc == 0
    assert captured.out == text
    assert ("Terminal status: act and stop polling" in captured.err) is is_final


def test_main_await_prints_a_report_it_cannot_archive(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A report whose archive step fails still reaches stdout, which is the
    only place the lead is shown it."""
    report = tmp_path / "reports" / "report.md"
    report.parent.mkdir(parents=True)
    text = "---\ntype: status\nname: done\n---\n\nbody\n"
    report.write_text(text)
    (report.parent / "consumed").write_text("a file where the archive goes")
    task = tmp_path / "task.md"
    _write_await_task(task, report)

    with pytest.raises(FileExistsError):
        create_worker_mod.main(_await_argv(task))

    assert capsys.readouterr().out == text


def test_main_await_missing_finish_report_path_raises(tmp_path: Path) -> None:
    """await raises (full traceback) when the required field is absent, rather
    than swallowing it into a terse exit-2 message."""
    task = tmp_path / "task.md"
    task.write_text("---\nlead_agent: lead\n---\n\nbody\n")

    with pytest.raises(ValueError, match="finish_report_path"):
        create_worker_mod.main(_await_argv(task))


def test_main_await_requires_name(tmp_path: Path) -> None:
    """await refuses to run without --name: the shed-ledger watch needs the
    worker name, and it is the same name the caller already passed to launch."""
    report = tmp_path / "reports" / "report.md"
    report.parent.mkdir(parents=True)
    report.write_text("hi\n")
    task = tmp_path / "task.md"
    _write_await_task(task, report)

    with pytest.raises(SystemExit):
        create_worker_mod.main(["await", "--task-file", str(task)])


def test_worker_has_pending_shed_reflects_real_ledger(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """_worker_has_pending_shed imports oom_priority for real (no swallowed
    ImportError) and reflects a shed recorded in the ledger -- True only for the
    worker whose own agent was shed."""
    monkeypatch.setenv("OOM_PRIORITY_RUNTIME_DIR", str(tmp_path))
    # No ledger yet: nothing is pending.
    assert create_worker_mod._worker_has_pending_shed("demo-worker") is False

    # Record a shed of this worker's own agent via oom_priority's own writer
    # (the same module the kill hook uses -- no schema duplicated here).
    append_shed_record(
        pid=4321, comm="claude", agent_name="demo-worker", is_worker=True
    )

    assert create_worker_mod._worker_has_pending_shed("demo-worker") is True
    assert create_worker_mod._worker_has_pending_shed("other-worker") is False


@pytest.mark.parametrize(
    "text,expected",
    [
        ("30m", 1800.0),
        ("90s", 90.0),
        ("1h", 3600.0),
        ("45", 45.0),
        ("2.5m", 150.0),
    ],
)
def test_parse_duration_accepts_suffixes(text: str, expected: float) -> None:
    assert create_worker_mod._parse_duration(text) == expected


@pytest.mark.parametrize("bad", ["", "abc", "-5m", "0s", "m"])
def test_parse_duration_rejects_invalid(bad: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError):
        create_worker_mod._parse_duration(bad)


def _write_launch_sync_task(task_file: Path, report_path: Path) -> None:
    """Write a task file whose frontmatter points the wait at ``report_path``."""
    task_file.write_text(
        f"---\nlead_agent: lead\nfinish_report_path: {report_path}\n---\n\nbody\n"
    )


def test_parse_report_extracts_type_name_and_body() -> None:
    result = create_worker_mod.parse_report(
        "---\ntype: status\nname: done\n---\n\nall finished\n"
    )
    assert result.report_type == "status"
    assert result.name == "done"
    assert result.body == "all finished"
    assert result.raw == "---\ntype: status\nname: done\n---\n\nall finished\n"


def test_parse_report_tolerates_missing_frontmatter() -> None:
    # An agent-authored report without frontmatter must not crash collection: the
    # whole text is preserved so the caller can still surface the worker's output.
    result = create_worker_mod.parse_report("just prose, no fences\n")
    assert result.report_type is None
    assert result.name is None
    assert "just prose" in result.body
    assert "just prose" in result.raw


def test_parse_report_tolerates_malformed_yaml() -> None:
    text = "---\ntype: : : bad yaml\n---\nbody\n"
    result = create_worker_mod.parse_report(text)
    assert result.report_type is None
    assert result.name is None
    assert result.raw == text


def _mngr_argvs(runner: _RecordingRunner, *subcommands: str) -> list[list[str]]:
    """Every recorded ``mngr <subcommand>`` argv, in call order."""
    wanted = [["mngr", sub] for sub in subcommands]
    return [c.argv for c in runner.calls if c.argv[:2] in wanted]


def _destroy_argvs(runner: _RecordingRunner) -> list[list[str]]:
    return _mngr_argvs(runner, "destroy")


def _stop_argvs(runner: _RecordingRunner) -> list[list[str]]:
    return _mngr_argvs(runner, "stop")


def _rsync_argvs(runner: _RecordingRunner) -> list[list[str]]:
    return _mngr_argvs(runner, "rsync")


def _lifecycle_argvs(runner: _RecordingRunner) -> list[list[str]]:
    """The mngr calls that move or remove agents, in order."""
    return _mngr_argvs(runner, "rsync", "destroy", "stop")


def _pull_argv(agent: str, own_runtime_dir: str | None) -> list[str]:
    """The relocation pull ``destroy`` runs before destroying ``agent``: its
    workers' runtime dirs (all of ``data/.tasks/``), minus its own."""
    argv = [
        "mngr",
        "rsync",
        f"{agent}:data/.tasks/",
        "./data/.tasks/",
        "--uncommitted-changes=clobber",
        "--",
        "--update",
    ]
    if own_runtime_dir is not None:
        argv.append(f"--exclude=/{own_runtime_dir.removeprefix('data/.tasks/')}")
    return argv


def _three_level_tree(root: str) -> tuple[list[dict[str, object]], str, str, str]:
    """``root`` -> ``child`` -> ``grandchild``, plus a stopped second child, each
    labelled with its lead and runtime dir. Returns the listing and the names."""
    child = f"{root}-child"
    stuck = f"{root}-stuck"
    grandchild = f"{child}-inner"
    records = [
        _agent_record(
            root,
            "WAITING",
            work_dir=f"/wt/{root}",
            runtime_dir=f"data/.tasks/harden/{root}",
        ),
        _agent_record(
            child,
            "WAITING",
            lead_agent=root,
            work_dir=f"/wt/{child}",
            runtime_dir=f"data/.tasks/launch-task/{child}",
        ),
        _agent_record(
            stuck,
            "STOPPED",
            lead_agent=root,
            work_dir=f"/wt/{stuck}",
            runtime_dir=f"data/.tasks/launch-task/{stuck}",
            archived=True,
        ),
        _agent_record(
            grandchild,
            "RUNNING",
            lead_agent=child,
            work_dir=f"/wt/{grandchild}",
            runtime_dir=f"data/.tasks/launch-task/{grandchild}",
        ),
    ]
    return records, child, stuck, grandchild


def test_dispatch_subtree_is_post_order_and_excludes_the_root() -> None:
    root = _unique("root")
    records, child, stuck, grandchild = _three_level_tree(root)
    unrelated = _agent_record(f"{root}-lookalike", "RUNNING", lead_agent="someone-else")

    names = [
        r["name"]
        for r in create_worker_mod._dispatch_subtree(
            _agent_id(root), [*records, unrelated]
        )
    ]

    # A shared name prefix without the lead chain does not make an agent kin.
    assert names == [grandchild, child, stuck]


def test_dispatch_subtree_survives_a_cycle_and_a_nameless_record() -> None:
    root = _unique("root")
    a = f"{root}-a"
    b = f"{root}-b"
    records = [
        _agent_record(a, "RUNNING", lead_agent=root),
        _agent_record(b, "RUNNING", lead_agent=a),
        # A mislabelled listing that points back up the chain must not loop.
        _agent_record(root, "RUNNING", lead_agent=b),
        {"resource_type": "agent", "state": "RUNNING", "labels": {"lead_agent": a}},
    ]

    names = [
        r["name"] for r in create_worker_mod._dispatch_subtree(_agent_id(root), records)
    ]

    assert names == [b, a]


def test_destroy_pulls_each_descendant_out_of_its_lead_then_destroys_deepest_first(
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _unique("root")
    records, child, stuck, grandchild = _three_level_tree(root)
    runner = _RecordingRunner()
    runner.respond(("mngr", "list"), _listing(*records))

    rc = create_worker_mod.destroy(root, runner)

    assert rc == 0
    assert _lifecycle_argvs(runner) == [
        # Deepest first, so each lead's worktree still exists when its workers'
        # dirs are pulled; the stopped, archived sibling is part of the subtree
        # too.
        _pull_argv(grandchild, f"data/.tasks/launch-task/{grandchild}"),
        ["mngr", "destroy", grandchild, "--force"],
        _pull_argv(child, f"data/.tasks/launch-task/{child}"),
        ["mngr", "destroy", child, "--force"],
        _pull_argv(stuck, f"data/.tasks/launch-task/{stuck}"),
        ["mngr", "destroy", stuck, "--force"],
        _pull_argv(root, f"data/.tasks/harden/{root}"),
        ["mngr", "destroy", root, "--force"],
    ]
    for call in runner.calls:
        if call.argv[0] == "mngr":
            assert_mngr_argv_valid(call.argv)
    err = capsys.readouterr().err
    for name in (grandchild, child, stuck, root):
        assert f"create_worker: {name}: destroyed" in err


def test_destroy_delete_branches_adds_b_to_every_destroy() -> None:
    root = _unique("root")
    records, child, stuck, grandchild = _three_level_tree(root)
    runner = _RecordingRunner()
    runner.respond(("mngr", "list"), _listing(*records))

    rc = create_worker_mod.destroy(root, runner, delete_branches=True)

    assert rc == 0
    assert _destroy_argvs(runner) == [
        ["mngr", "destroy", name, "--force", "-b"]
        for name in (grandchild, child, stuck, root)
    ]
    for argv in _destroy_argvs(runner):
        assert_mngr_argv_valid(argv)


def test_destroy_no_recursive_destroys_one_agent_and_names_the_orphans(
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _unique("root")
    records, child, stuck, grandchild = _three_level_tree(root)
    runner = _RecordingRunner()
    runner.respond(("mngr", "list"), _listing(*records))

    rc = create_worker_mod.destroy(root, runner, recursive=False)

    assert rc == 0
    assert _lifecycle_argvs(runner) == [
        _pull_argv(root, f"data/.tasks/harden/{root}"),
        ["mngr", "destroy", root, "--force"],
    ]
    err = capsys.readouterr().err
    assert f"{grandchild} (RUNNING)" in err
    assert f"{child} (WAITING)" in err
    assert f"{stuck} (STOPPED)" in err


def test_destroy_continues_past_a_failed_relocation(
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _unique("root")
    child = f"{root}-child"
    runner = _RecordingRunner()
    runner.respond(
        ("mngr", "list"),
        _listing(
            _agent_record(root, "WAITING"),
            _agent_record(
                child, "WAITING", lead_agent=root, runtime_dir=f"data/.tasks/x/{child}"
            ),
        ),
    )
    runner.respond(("mngr", "rsync"), _StubResult(returncode=23))

    rc = create_worker_mod.destroy(root, runner)

    assert rc == 0
    assert _destroy_argvs(runner) == [
        ["mngr", "destroy", child, "--force"],
        ["mngr", "destroy", root, "--force"],
    ]
    assert (
        f"could not relocate the runtime dirs of {child}'s workers"
        in capsys.readouterr().err
    )


def test_destroy_skips_the_pull_for_an_agent_without_a_runtime_dir_label(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Without the label the agent's own runtime dir cannot be excluded from
    the pull,
    so an agent launched by an older launcher is destroyed without one; the
    reason is named."""
    root = _unique("root")
    child = f"{root}-child"
    runner = _RecordingRunner()
    runner.respond(
        ("mngr", "list"),
        _listing(
            _agent_record(root, "WAITING", runtime_dir=f"data/.tasks/harden/{root}"),
            _agent_record(child, "STOPPED", lead_agent=root),
        ),
    )

    rc = create_worker_mod.destroy(root, runner)

    assert rc == 0
    assert _rsync_argvs(runner) == [_pull_argv(root, f"data/.tasks/harden/{root}")]
    assert [argv[2] for argv in _destroy_argvs(runner)] == [child, root]
    assert "no `runtime_dir` label" in capsys.readouterr().err


def test_destroy_pulls_without_an_exclude_when_the_runtime_dir_is_elsewhere() -> None:
    """A runtime dir outside ``data/.tasks/`` is not in the pulled tree, so
    there is nothing to exclude."""
    root = _unique("root")
    runner = _RecordingRunner()
    runner.respond(
        ("mngr", "list"),
        _listing(_agent_record(root, "WAITING", runtime_dir=f"data/.apps/x/{root}")),
    )

    rc = create_worker_mod.destroy(root, runner)

    assert rc == 0
    assert _rsync_argvs(runner) == [_pull_argv(root, None)]
    for argv in _rsync_argvs(runner):
        assert_mngr_argv_valid(argv)


def test_destroy_reports_a_failed_agent_and_still_destroys_the_rest(
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _unique("root")
    records, child, stuck, grandchild = _three_level_tree(root)

    runner = _RecordingRunner()
    runner.respond(("mngr", "list"), _listing(*records))
    runner.respond(("mngr", "destroy", child), _StubResult(returncode=1))

    rc = create_worker_mod.destroy(root, runner)

    assert rc == 1
    assert [argv[2] for argv in _destroy_argvs(runner)] == [
        grandchild,
        child,
        stuck,
        root,
    ]
    err = capsys.readouterr().err
    assert f"create_worker: {child}: NOT destroyed" in err
    assert f"create_worker: {root}: destroyed" in err


def test_destroy_prints_unmerged_commits_and_a_dirty_worktree(
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _unique("root")
    runner = _RecordingRunner()
    runner.respond(
        ("mngr", "list"),
        _listing(_agent_record(root, "STOPPED", work_dir=f"/wt/{root}")),
    )
    runner.respond(("git", "-C"), _StubResult(stdout=" M file.py\n"))
    runner.respond(("git", "rev-list"), _StubResult(stdout="3\n"))

    rc = create_worker_mod.destroy(root, runner)

    assert rc == 0
    assert ["git", "-C", f"/wt/{root}", "status", "--porcelain"] in [
        c.argv for c in runner.calls
    ]
    assert ["git", "rev-list", "--count", f"HEAD..mngr/{root}"] in [
        c.argv for c in runner.calls
    ]
    err = capsys.readouterr().err
    assert "UNCOMMITTED changes" in err
    assert f"3 commit(s) on mngr/{root} not in HEAD" in err
    # The warning never blocks.
    assert _destroy_argvs(runner) == [["mngr", "destroy", root, "--force"]]


@dataclass
class _RealGitRunner(_RecordingRunner):
    """Runs ``git`` for real in ``repo`` under ``_hermetic_git_env``; records
    and stubs everything else."""

    repo: Path = Path(".")

    def run(self, argv: Sequence[str], **kwargs):
        if argv[0] != "git":
            return super().run(argv, **kwargs)
        self.calls.append(_RecordedCall(argv=list(argv), kwargs=kwargs))
        return subprocess.run(argv, cwd=self.repo, env=_hermetic_git_env(), **kwargs)


def _repo_with_a_pass(tmp_path: Path, root: str) -> tuple[Path, str]:
    """A repo on ``main`` whose pass branch ``mngr/<root>`` holds two commits
    ``main`` lacks, one of them from a sub-worker branch merged into it."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "--quiet", "--initial-branch=main")
    _git(repo, "commit", "--allow-empty", "-m", "base")
    child = f"{root}-child"
    _git(repo, "branch", f"mngr/{root}")
    _git(repo, "checkout", "--quiet", "-b", f"mngr/{child}")
    _git(repo, "commit", "--allow-empty", "-m", "sub-worker fix")
    _git(repo, "checkout", "--quiet", f"mngr/{root}")
    _git(repo, "merge", "--quiet", "--no-ff", f"mngr/{child}", "-m", "merge sub-worker")
    _git(repo, "checkout", "--quiet", "main")
    return repo, child


def _real_git_runner(repo: Path, listing: _StubResult) -> _RealGitRunner:
    """A ``_RealGitRunner`` in ``repo`` whose ``mngr list`` prints ``listing``."""
    runner = _RealGitRunner(repo=repo)
    runner.respond(("mngr", "list"), listing)
    return runner


def test_delete_branches_refuses_to_drop_work_until_it_is_kept_elsewhere(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _unique("root")
    repo, child = _repo_with_a_pass(tmp_path, root)
    listing = _listing(
        _agent_record(root, "STOPPED"),
        _agent_record(child, "STOPPED", lead_agent=root),
    )
    # An earlier supersede of the same creation already holds the plain name.
    _git(repo, "branch", f"superseded/{root}")
    runner = _real_git_runner(repo, listing)

    rc = create_worker_mod.destroy(root, runner, delete_branches=True)

    assert rc == 2
    assert _lifecycle_argvs(runner) == []
    err = capsys.readouterr().err
    assert f"mngr/{root}: 2 commit(s)" in err
    # The sub-worker's commit is merged into the pass's branch, so keeping that
    # one alone keeps it and lets the destroy through.
    assert f"mngr/{child}" not in err
    keep = f"git branch superseded/{root}-2 mngr/{root}"
    assert keep in err
    _git(repo, *keep.split()[1:])
    runner = _real_git_runner(repo, listing)

    rc = create_worker_mod.destroy(root, runner, delete_branches=True)

    assert rc == 0
    assert _destroy_argvs(runner) == [
        ["mngr", "destroy", child, "--force", "-b"],
        ["mngr", "destroy", root, "--force", "-b"],
    ]


def test_delete_branches_names_a_distinct_keep_branch_for_each_doomed_branch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _unique("root")
    repo, _ = _repo_with_a_pass(tmp_path, root)
    # A sub-worker launched on the pre-existing branch ``<root>`` shares the
    # pass's keep-name stem.
    sibling = f"{root}-sibling"
    _git(repo, "checkout", "--quiet", "-b", root)
    _git(repo, "commit", "--allow-empty", "-m", "sibling fix")
    _git(repo, "checkout", "--quiet", "main")
    runner = _real_git_runner(
        repo,
        _listing(
            _agent_record(root, "STOPPED"),
            {
                **_agent_record(sibling, "STOPPED", lead_agent=root),
                "initial_branch": root,
            },
        ),
    )

    rc = create_worker_mod.destroy(root, runner, delete_branches=True)

    assert rc == 2
    err = capsys.readouterr().err
    assert f"git branch superseded/{root} mngr/{root}\n" in err
    assert f"git branch superseded/{root}-2 {root}\n" in err


def test_delete_branches_goes_ahead_once_the_pass_is_merged(tmp_path: Path) -> None:
    root = _unique("root")
    repo, child = _repo_with_a_pass(tmp_path, root)
    _git(repo, "merge", "--quiet", "--no-ff", f"mngr/{root}", "-m", "merge the pass")
    runner = _real_git_runner(
        repo,
        _listing(
            _agent_record(root, "WAITING"),
            _agent_record(child, "STOPPED", lead_agent=root),
        ),
    )

    rc = create_worker_mod.destroy(root, runner, delete_branches=True)

    assert rc == 0
    assert [argv[2] for argv in _destroy_argvs(runner)] == [child, root]


@pytest.mark.parametrize(
    ("failing_probe", "reason"),
    [
        (("git", "for-each-ref"), "could not list the local branches"),
        (("git", "rev-list", "--count"), "could not count the commits"),
    ],
)
def test_delete_branches_refuses_when_git_cannot_prove_the_work_is_safe(
    failing_probe: tuple[str, ...], reason: str, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _unique("root")
    runner = _RecordingRunner()
    runner.respond(("mngr", "list"), _listing(_agent_record(root, "STOPPED")))
    runner.respond(
        ("git", "for-each-ref"), _StubResult(stdout=f"refs/heads/mngr/{root}\n")
    )
    runner.respond(failing_probe, _StubResult(returncode=128))

    rc = create_worker_mod.destroy(root, runner, delete_branches=True)

    assert rc == 2
    assert _lifecycle_argvs(runner) == []
    assert reason in capsys.readouterr().err


def test_discard_unmerged_deletes_branches_holding_work(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _unique("root")
    repo, child = _repo_with_a_pass(tmp_path, root)
    listing = _listing(
        _agent_record(root, "STOPPED"),
        _agent_record(child, "STOPPED", lead_agent=root),
    )
    argv = ["destroy", "--name", root, "--no-recursive", "--delete-branches"]
    runner = _real_git_runner(repo, listing)

    rc = create_worker_mod.main(argv, runner=runner)

    assert rc == 2
    assert _lifecycle_argvs(runner) == []
    assert "without its 1 descendant" not in capsys.readouterr().err
    runner = _real_git_runner(repo, listing)

    rc = create_worker_mod.main([*argv, "--discard-unmerged"], runner=runner)

    assert rc == 0
    assert _destroy_argvs(runner) == [["mngr", "destroy", root, "--force", "-b"]]
    assert f"{root} destroyed without its 1 descendant" in capsys.readouterr().err


def test_destroy_with_no_listing_still_destroys_the_named_agent() -> None:
    """A listing that cannot be read is no reason to leave the worker running:
    the root is destroyed on its own and the exit code says so."""
    runner = _RecordingRunner()
    runner.respond(("mngr", "list"), _StubResult(returncode=1))

    rc = create_worker_mod.destroy("demo-worker", runner)

    assert rc == 0
    assert _lifecycle_argvs(runner) == [["mngr", "destroy", "demo-worker", "--force"]]


def test_destroy_pulls_into_the_repo_root_from_a_subdirectory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The pull's destination is the repo's ``data/.tasks/``, not the cwd's,
    so a destroy run from a subdirectory lands the runtime dirs where every
    lead's own runtime dirs are."""
    root = _unique("root")
    monkeypatch.chdir(tmp_path)
    runner = _RecordingRunner()
    runner.respond(("git", "rev-parse"), _toplevel_result(tmp_path.parent))
    runner.respond(
        ("mngr", "list"),
        _listing(
            _agent_record(root, "WAITING", runtime_dir=f"data/.tasks/harden/{root}")
        ),
    )

    rc = create_worker_mod.destroy(root, runner)

    assert rc == 0
    assert _rsync_argvs(runner) == [
        [
            "mngr",
            "rsync",
            f"{root}:data/.tasks/",
            f"{tmp_path.parent}/data/.tasks/",
            "--uncommitted-changes=clobber",
            "--",
            "--update",
            f"--exclude=/harden/{root}",
        ]
    ]


def test_a_timed_out_teardown_command_is_a_reported_failure(
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _unique("root")
    runner = _RecordingRunner()
    runner.respond(
        ("mngr", "destroy"), subprocess.TimeoutExpired(cmd=["mngr"], timeout=1)
    )

    rc = create_worker_mod.destroy(root, runner)

    assert rc == 1
    assert f"create_worker: {root}: NOT destroyed" in capsys.readouterr().err
    assert runner.calls[-1].kwargs["timeout"] > 0


def test_stop_with_no_listing_still_stops_the_named_agent() -> None:
    runner = _RecordingRunner()
    runner.respond(("mngr", "list"), _StubResult(returncode=1))

    rc = create_worker_mod.stop("demo-worker", runner)

    assert rc == 0
    assert _lifecycle_argvs(runner) == [["mngr", "stop", "demo-worker", "--archive"]]


def test_stop_archives_children_first_then_the_root() -> None:
    root = _unique("root")
    records, child, stuck, grandchild = _three_level_tree(root)
    runner = _RecordingRunner()
    runner.respond(("mngr", "list"), _listing(*records))

    rc = create_worker_mod.stop(root, runner)

    assert rc == 0
    assert _lifecycle_argvs(runner) == [
        ["mngr", "stop", name, "--archive"] for name in (grandchild, child, stuck, root)
    ]
    for argv in _stop_argvs(runner):
        assert_mngr_argv_valid(argv)


def test_stop_ends_each_workers_background_commands_and_keeps_them_to_be_told_of(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _unique("root")
    records, child, stuck, grandchild = _three_level_tree(root)
    marker_root = tmp_path / "background_tasks"
    monkeypatch.setenv(markers.MARKER_ROOT_ENV, str(marker_root))
    root_chat = next(
        create_worker_mod._record_chat_id(record)
        for record in records
        if record.get("name") == root
    )
    assert root_chat is not None
    runner = _RecordingRunner()
    runner.respond(("mngr", "list"), _listing(*records))

    with stand_in_runner() as background:
        task = runner_task(
            "tests", "2026-12-16T19:30:00+00:00", pid=background.process.pid
        )
        markers.write_marker(marker_root, root_chat, task)

        rc = create_worker_mod.stop(root, runner)

        assert background.process.wait(timeout=10) == -signal.SIGTERM
        assert background.has_command_exited(10)
    assert rc == 0
    assert [
        marker.id
        for marker in markers.read_markers(markers.chat_dir(marker_root, root_chat))
    ] == ["tests"]


def test_stop_no_recursive_stops_one_agent_and_names_the_orphans(
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _unique("root")
    records, child, stuck, grandchild = _three_level_tree(root)
    runner = _RecordingRunner()
    runner.respond(("mngr", "list"), _listing(*records))

    rc = create_worker_mod.stop(root, runner, recursive=False)

    assert rc == 0
    assert _lifecycle_argvs(runner) == [["mngr", "stop", root, "--archive"]]
    assert f"{grandchild} (RUNNING)" in capsys.readouterr().err


def test_stop_reports_a_failed_agent_and_still_stops_the_rest(
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _unique("root")
    records, child, stuck, grandchild = _three_level_tree(root)

    runner = _RecordingRunner()
    runner.respond(("mngr", "list"), _listing(*records))
    runner.respond(("mngr", "stop", grandchild), _StubResult(returncode=1))

    rc = create_worker_mod.stop(root, runner)

    assert rc == 1
    assert [argv[2] for argv in _stop_argvs(runner)] == [grandchild, child, stuck, root]
    assert f"create_worker: {grandchild}: NOT stopped" in capsys.readouterr().err


def test_main_destroy_and_stop_flags_reach_the_functions() -> None:
    runner = _RecordingRunner()
    assert (
        create_worker_mod.main(
            ["destroy", "--name", "x", "--no-recursive", "--delete-branches"],
            runner=runner,
        )
        == 0
    )
    assert _destroy_argvs(runner) == [["mngr", "destroy", "x", "--force", "-b"]]
    runner = _RecordingRunner()
    assert create_worker_mod.main(["stop", "--name", "x"], runner=runner) == 0
    assert _stop_argvs(runner) == [["mngr", "stop", "x", "--archive"]]
    runner = _RecordingRunner()
    runner.respond(("mngr", "destroy"), _StubResult(returncode=1))
    assert create_worker_mod.main(["destroy", "--name", "x"], runner=runner) == 1


def test_an_archived_stopped_child_does_not_hold_its_parent_busy(
    tmp_path: Path,
) -> None:
    """A lead that stopped its stuck sibling (``stop`` leaves it STOPPED with
    ``archived_at``) reads as idle once its own turn ends -- exactly like a
    child that crashed -- so its own lead's await ends promptly."""
    worker = _unique("worker")
    runner = _RecordingRunner()
    runner.respond(
        ("mngr", "list"),
        _listing(
            _agent_record(worker, "WAITING"),
            _agent_record(
                _unique("stuck"), "STOPPED", lead_agent=worker, archived=True
            ),
        ),
    )

    assert create_worker_mod._worker_is_idle(
        worker,
        _task_file_sent_to(tmp_path, worker),
        runner,
        pending_shed_check=lambda _name: False,
    )


def test_launch_labels_the_runtime_dir_relative_to_the_repo_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The label is repo-relative like the stamped task path, whether launch
    runs from the root or a subdirectory, so ``destroy`` running from any
    lead's root pulls the same path."""
    runtime, task, _ = _make_layout(tmp_path)
    monkeypatch.delenv("MNGR_AGENT_ID", raising=False)
    for cwd, given in (
        (tmp_path, Path("data/.tasks/launch-task/demo")),
        (tmp_path / "data", Path(".tasks/launch-task/demo")),
    ):
        monkeypatch.chdir(cwd)
        runner = _RecordingRunner()
        runner.respond(("git", "rev-parse"), _toplevel_result(tmp_path))

        rc = create_worker_mod.launch(
            name="demo-worker",
            template="worker",
            runtime_dir=given,
            task_file=task,
            runner=runner,
        )

        assert rc == 0
        create_argv = next(
            c.argv for c in runner.calls if c.argv[:2] == ["mngr", "create"]
        )
        assert _labels(create_argv)["runtime_dir"] == "data/.tasks/launch-task/demo"
        assert_mngr_argv_valid(create_argv)
        # The copy agrees with the label: the worker gets the dir at the same
        # repo-relative path, from the lead's checkout rather than the cwd.
        assert _copied_in(create_argv) == [
            _copy_in(runtime, "data/.tasks/launch-task/demo")
        ]
        assert [c.argv for c in runner.calls].count(
            ["git", "rev-parse", "--show-toplevel"]
        ) == 1


def _launch_from_repo_root(
    tmp_path: Path, runtime_dir: Path, task: Path
) -> tuple[int, _RecordingRunner]:
    """Launch with the repo root resolved, so the ``data/`` check can judge."""
    runner = _RecordingRunner()
    runner.respond(("git", "rev-parse"), _toplevel_result(tmp_path))
    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime_dir,
        task_file=task,
        runner=runner,
    )
    return rc, runner


@pytest.mark.parametrize(
    "given, expected_in_message",
    [
        # Tracked source: the sync would overwrite the worker's own checkout of
        # it with the lead's copy, which is exactly what `clobber` assumes can
        # never happen.
        (Path("system/apps/demo"), "must be under data/"),
        # Just outside, and named confusingly close to the real thing.
        (Path("database/.tasks/launch-task/demo"), "must be under data/"),
        # The repo root itself.
        (Path("."), "must be under data/"),
    ],
)
def test_launch_refuses_a_runtime_dir_outside_the_data_tree(
    given: Path,
    expected_in_message: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`clobber` is only safe because every sync destination is gitignored
    runtime state, so a source that resolves anywhere else is refused before the
    launch touches the task file or mngr -- not silently synced over the
    worker's own tracked files."""
    _runtime, task, _ = _make_layout(tmp_path)
    monkeypatch.delenv("MNGR_AGENT_ID", raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / given).mkdir(parents=True, exist_ok=True)

    rc, runner = _launch_from_repo_root(tmp_path, given, task)

    assert rc == 2
    assert expected_in_message in capsys.readouterr().err
    # Nothing was created and nothing was stamped: the refusal is a pre-flight.
    assert not any(c.argv[:2] == ["mngr", "create"] for c in runner.calls)
    assert not any(c.argv[:2] == ["mngr", "rsync"] for c in runner.calls)
    assert "task_file:" not in task.read_text()


def test_launch_refuses_a_source_artifacts_dir_outside_the_data_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The artifacts sync is checked too: it comes from task frontmatter rather
    than a CLI flag, so it is the easier one to get wrong."""
    runtime, task, _ = _make_layout(tmp_path)
    monkeypatch.delenv("MNGR_AGENT_ID", raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "system" / "scripts").mkdir(parents=True, exist_ok=True)
    _write_task(task, "system/scripts")

    rc, runner = _launch_from_repo_root(tmp_path, runtime, task)

    assert rc == 2
    err = capsys.readouterr().err
    assert "source_artifacts_dir must be under data/" in err
    assert not any(c.argv[:2] == ["mngr", "create"] for c in runner.calls)


def test_launch_refuses_a_sync_source_outside_the_repo_entirely(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A path with no repo-relative form would go to the worker as an absolute
    path, which mngr uses verbatim -- landing outside the worker's worktree, so
    the worker would never find its own task file."""
    _runtime, task, _ = _make_layout(tmp_path)
    outside = tmp_path.parent / f"outside-{uuid4().hex[:8]}" / "data" / "runtime"
    outside.mkdir(parents=True)
    monkeypatch.delenv("MNGR_AGENT_ID", raising=False)
    monkeypatch.chdir(tmp_path)

    rc, runner = _launch_from_repo_root(tmp_path, outside, task)

    assert rc == 2
    assert "is outside the repo" in capsys.readouterr().err
    assert not any(c.argv[:2] == ["mngr", "create"] for c in runner.calls)


def test_launch_accepts_a_data_dir_named_absolutely(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The check is on where the path lands *inside the repo*, not on how the
    caller spelled it: an absolute path under the root passes, and the worker
    still receives it repo-relative."""
    runtime, task, _ = _make_layout(tmp_path)
    monkeypatch.delenv("MNGR_AGENT_ID", raising=False)
    monkeypatch.chdir(tmp_path)

    rc, runner = _launch_from_repo_root(tmp_path, runtime, task)

    assert rc == 0
    create_argv = next(c.argv for c in runner.calls if c.argv[:2] == ["mngr", "create"])
    assert _copied_in(create_argv) == [
        _copy_in(runtime, "data/.tasks/launch-task/demo")
    ]


def _refused_create(error_class: str) -> subprocess.CalledProcessError:
    """A ``mngr create --format jsonl`` that failed with mngr's ``error_class``, as the
    live CLI reports it: exit 1 and an ``error`` event on stdout."""
    event = {"event": "error", "error_class": error_class, "message": "refused"}
    return subprocess.CalledProcessError(
        returncode=1, cmd=["mngr"], output=json.dumps(event) + "\n"
    )


def test_a_taken_name_is_refused_with_its_holder_and_the_remedy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A stopped failure keeps its name, so a relaunch of that name is an
    expected event: mngr's own refusal of the name is reported with the
    holder's state and lead and the remedy, and no task is sent."""
    runtime, task, _ = _make_layout(tmp_path)
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-real0000000000000000000000000lead")
    runner = _RecordingRunner()
    runner.respond(("mngr", "create"), _refused_create("DuplicateAgentNameError"))
    runner.respond(
        ("mngr", "list"),
        _listing(
            _agent_record("demo-worker", "STOPPED", lead_agent="lead", archived=True),
            # The lead's own record: the holder is labelled with its id, and the
            # refusal resolves that back to a name the reader can act on.
            _agent_record("lead", "WAITING"),
        ),
    )

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=runner,
    )

    assert rc == 2
    assert [c.argv[:2] for c in runner.calls] == [
        ["git", "rev-parse"],
        ["git", "status"],
        ["git", "ls-files"],
        ["mngr", "create"],
        ["mngr", "list"],
    ]
    assert "worker_chat_id" not in task.read_text()
    err = capsys.readouterr().err
    assert "refusing to launch demo-worker" in err
    assert "STOPPED" in err
    assert "a worker of lead" in err
    assert "no worker was created" not in err
    assert "create_worker.py destroy --name demo-worker" in err


def test_a_taken_name_is_refused_even_when_the_listing_cannot_describe_its_holder(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runtime, task, _ = _make_layout(tmp_path)
    runner = _RecordingRunner()
    runner.respond(("mngr", "create"), _refused_create("DuplicateAgentNameError"))
    runner.respond(("mngr", "list"), _StubResult(returncode=1))

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=runner,
    )

    assert rc == 2
    err = capsys.readouterr().err
    assert "an agent named 'demo-worker' already exists" in err
    assert "create_worker.py destroy --name demo-worker" in err


def test_the_name_refusal_is_keyed_on_an_error_class_the_pinned_mngr_raises() -> None:
    assert (
        DuplicateAgentNameError.__name__
        == create_worker_mod._DUPLICATE_NAME_ERROR_CLASS
    )


def test_a_create_that_leaves_a_record_behind_names_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """mngr registers the agent before provisioning it, so a create that fails
    in a provisioning command leaves a STOPPED record the next launch would
    trip on; the failure names that leftover and the destroy that clears it,
    without calling it a pre-existing worker."""
    runtime, task, _ = _make_layout(tmp_path)
    runner = _RecordingRunner()
    runner.respond(("mngr", "create"), _refused_create("MngrError"))
    runner.respond(
        ("mngr", "list"),
        _listing(_agent_record("demo-worker", "STOPPED", lead_agent="lead")),
    )

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=runner,
    )

    assert rc == 2
    err = capsys.readouterr().err
    assert "no worker was created" in err
    assert "already exists" not in err
    assert "STOPPED" in err
    assert "create_worker.py destroy --name demo-worker" in err


def test_an_unrelated_create_failure_gets_no_leftover_hint(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runtime, task, _ = _make_layout(tmp_path)
    runner = _RecordingRunner()
    runner.respond(
        ("mngr", "create"), subprocess.CalledProcessError(returncode=1, cmd=["mngr"])
    )
    runner.respond(("mngr", "list"), _listing(_agent_record("other", "RUNNING")))

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=runner,
    )

    assert rc == 2
    err = capsys.readouterr().err
    assert "no worker was created" in err
    assert "already exists" not in err
    assert "left an agent" not in err


def test_launch_sync_collects_report_and_destroys(tmp_path: Path) -> None:
    runtime, task, _ = _make_layout(tmp_path)
    report = runtime / "reports" / "report.md"
    report.parent.mkdir(parents=True)
    _write_launch_sync_task(task, report)
    result_json = tmp_path / "result.json"
    runner = _RecordingRunner()
    runner.respond(("mngr", "ls"), _mngr_ls_result("mngr/demo-worker"))
    out = io.StringIO()

    rc = create_worker_mod.launch_sync(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        timeout_seconds=1800,
        poll_interval_seconds=5,
        runner=runner,
        # The report lands only after launch (launch refuses a pre-existing
        # one), so the "worker" writes it during the first await sleep.
        sleeper=_write_report_on_sleep(
            report, "---\ntype: status\nname: done\n---\n\nshipped it\n"
        ),
        clock=lambda: 0.0,
        out=out,
        result_path=result_json,
    )

    assert rc == 0
    # The worker is destroyed once its report is collected.
    assert _destroy_argvs(runner) == [["mngr", "destroy", "demo-worker", "--force"]]
    expected = {
        "timed_out": False,
        "type": "status",
        "name": "done",
        "body": "shipped it",
        "branch": "mngr/demo-worker",
        "raw_report": "---\ntype: status\nname: done\n---\n\nshipped it\n",
        "destroy_failed": False,
    }
    assert json.loads(result_json.read_text()) == expected
    # Stdout carries the same JSON object for shell/human callers.
    assert json.loads(out.getvalue()) == expected


def test_launch_sync_consumes_report_so_a_repeated_call_is_not_blocked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Regression: launch_sync calls launch(), whose stale-report guard refuses to
    # launch when anything sits at finish_report_path. destroy() removes the
    # worker's agent/worktree but NOT the report (it lives in the caller's runtime
    # dir), so without cleanup the report launch_sync just collected would trap the
    # next call. A non-interactive caller (a service) that calls launch_sync
    # repeatedly with the same task file -- hence the same report path -- must not
    # be blocked by its own previous report. So launch_sync moves the collected
    # report aside into consumed/ (archived, not deleted) once it is collected.
    monkeypatch.delenv("MNGR_AGENT_ID", raising=False)
    runtime, task, _ = _make_layout(tmp_path)
    report = runtime / "reports" / "report.md"
    report.parent.mkdir(parents=True)
    _write_launch_sync_task(task, report)
    consumed = report.parent / "consumed"

    def _run_once(runner: _RecordingRunner) -> int:
        # launch_sync asks mngr which branch the worker landed on.
        runner.respond(("mngr", "ls"), _mngr_ls_result("mngr/demo-worker"))
        return create_worker_mod.launch_sync(
            name="demo-worker",
            template="worker",
            runtime_dir=runtime,
            task_file=task,
            timeout_seconds=1800,
            poll_interval_seconds=5,
            runner=runner,
            sleeper=_write_report_on_sleep(
                report, "---\ntype: status\nname: done\n---\n\nround\n"
            ),
            clock=lambda: 0.0,
            out=io.StringIO(),
            archive_timestamp=lambda: _PINNED_STAMP,
        )

    first = _RecordingRunner()
    assert _run_once(first) == 0
    # The collected report is cleared from the report path but preserved in
    # consumed/, not deleted -- under the timestamped, kind-naming archive name
    # every collected report now gets.
    assert not report.exists()
    assert (consumed / f"{_PINNED_STAMP}-status-done.md").read_text() == (
        "---\ntype: status\nname: done\n---\n\nround\n"
    )

    # A second identical call re-creates the worker and returns 0 instead of
    # aborting on the guard (exit 2, which would emit no `mngr create`).
    second = _RecordingRunner()
    assert _run_once(second) == 0
    create_calls = [c.argv for c in second.calls if c.argv[:2] == ["mngr", "create"]]
    assert create_calls == [_create_argv(runtime)]
    # The second run's report is archived under a disambiguated name -- the first
    # archive is not overwritten, so both are retained.
    assert not report.exists()
    assert sorted(p.name for p in consumed.iterdir()) == [
        f"{_PINNED_STAMP}-status-done.1.md",
        f"{_PINNED_STAMP}-status-done.md",
    ]


def test_launch_sync_keep_agent_skips_destroy(tmp_path: Path) -> None:
    runtime, task, _ = _make_layout(tmp_path)
    report = runtime / "reports" / "report.md"
    report.parent.mkdir(parents=True)
    _write_launch_sync_task(task, report)
    runner = _RecordingRunner()
    runner.respond(("mngr", "ls"), _mngr_ls_result("mngr/demo-worker"))

    rc = create_worker_mod.launch_sync(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        timeout_seconds=1800,
        poll_interval_seconds=5,
        destroy_on_finish=False,
        runner=runner,
        sleeper=_write_report_on_sleep(
            report, "---\ntype: status\nname: done\n---\n\nok\n"
        ),
        clock=lambda: 0.0,
        out=io.StringIO(),
    )

    assert rc == 0
    assert _destroy_argvs(runner) == []
    assert _stop_argvs(runner) == []


def test_launch_sync_reports_a_destroy_that_left_something_behind(
    tmp_path: Path,
) -> None:
    """The report is still emitted -- the caller has the result either way --
    but the JSON and the exit code both say the worker is still there."""
    runtime, task, _ = _make_layout(tmp_path)
    report = runtime / "reports" / "report.md"
    report.parent.mkdir(parents=True)
    _write_launch_sync_task(task, report)
    runner = _RecordingRunner()
    runner.respond(("mngr", "ls"), _mngr_ls_result("mngr/demo-worker"))
    runner.respond(("mngr", "destroy"), _StubResult(returncode=1))
    out = io.StringIO()

    rc = create_worker_mod.launch_sync(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        timeout_seconds=1800,
        poll_interval_seconds=5,
        runner=runner,
        sleeper=_write_report_on_sleep(
            report, "---\ntype: status\nname: done\n---\n\nok\n"
        ),
        clock=lambda: 0.0,
        out=out,
    )

    assert rc == 1
    assert _destroy_argvs(runner) == [["mngr", "destroy", "demo-worker", "--force"]]
    result = json.loads(out.getvalue())
    assert result["destroy_failed"] is True
    assert result["name"] == "done"


def test_launch_sync_timeout_keeps_worker_alive(tmp_path: Path) -> None:
    # No report ever appears: launch_sync returns the timeout code, marks the
    # result timed_out, and must NOT destroy the worker (the report may still come).
    runtime, task, _ = _make_layout(tmp_path)
    report = runtime / "reports" / "report.md"
    report.parent.mkdir(parents=True)  # dir exists; the report file never appears
    _write_launch_sync_task(task, report)
    result_json = tmp_path / "result.json"
    runner = _RecordingRunner()
    runner.respond(("mngr", "ls"), _mngr_ls_result("mngr/demo-worker"))

    rc = create_worker_mod.launch_sync(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        timeout_seconds=30,
        poll_interval_seconds=5,
        runner=runner,
        sleeper=_no_sleep,
        clock=_FakeClock(step=20),
        out=io.StringIO(),
        result_path=result_json,
    )

    assert rc == create_worker_mod.AWAIT_TIMEOUT_RC
    assert _destroy_argvs(runner) == []
    # The idle poll goes through the injected runner, not a real `mngr list`.
    assert any(c.argv[:2] == ["mngr", "list"] for c in runner.calls)
    payload = json.loads(result_json.read_text())
    assert payload["timed_out"] is True
    assert payload["branch"] == "mngr/demo-worker"
    # The timeout arm carries the same key set as the success arm, so a consumer
    # can read any field (e.g. raw_report) without a KeyError on the timeout path.
    assert set(payload) == {
        "timed_out",
        "type",
        "name",
        "body",
        "branch",
        "raw_report",
    }


def test_launch_sync_surfaces_launch_failure(tmp_path: Path) -> None:
    # A failed preflight (missing runtime dir) is returned verbatim; launch_sync
    # never waits, never destroys, and never reaches mngr.
    runtime, task, _ = _make_layout(tmp_path)
    report = runtime / "reports" / "report.md"
    _write_launch_sync_task(task, report)
    runner = _RecordingRunner()

    rc = create_worker_mod.launch_sync(
        name="demo-worker",
        template="worker",
        runtime_dir=tmp_path / "missing",
        task_file=task,
        timeout_seconds=30,
        poll_interval_seconds=5,
        runner=runner,
        sleeper=_no_sleep,
        clock=lambda: 0.0,
        out=io.StringIO(),
    )

    assert rc == 2
    assert runner.calls == []


def test_launch_sync_missing_finish_report_path_raises_before_launch(
    tmp_path: Path,
) -> None:
    # A task file lacking finish_report_path must fail BEFORE any worker is
    # created, so a malformed task file can't orphan a half-launched worker.
    runtime, task, _ = _make_layout(tmp_path)
    task.write_text("---\nlead_agent: lead\n---\n\nbody\n")
    runner = _RecordingRunner()

    with pytest.raises(ValueError, match="finish_report_path"):
        create_worker_mod.launch_sync(
            name="demo-worker",
            template="worker",
            runtime_dir=runtime,
            task_file=task,
            timeout_seconds=30,
            poll_interval_seconds=5,
            runner=runner,
            sleeper=_no_sleep,
            clock=lambda: 0.0,
            out=io.StringIO(),
        )

    assert runner.calls == []


def test_main_launch_sync_emits_result_json(tmp_path: Path) -> None:
    runtime, task, _ = _make_layout(tmp_path)
    report = runtime / "reports" / "report.md"
    report.parent.mkdir(parents=True)
    _write_launch_sync_task(task, report)
    result_json = tmp_path / "result.json"

    # main() wires the real sleeper, so the "worker" writes its report as a
    # side effect of receiving the task message -- await then finds it on its
    # first existence check. (It cannot pre-exist: launch refuses that.)
    class _WorkerRespondsRunner(_RecordingRunner):
        def run(self, argv: Sequence[str], **kwargs):
            result = super().run(argv, **kwargs)
            if list(argv)[:1] == [_SEND]:
                report.write_text("---\ntype: status\nname: done\n---\n\ndone\n")
            return result

    runner = _WorkerRespondsRunner()
    runner.respond(("mngr", "ls"), _mngr_ls_result("mngr/demo-worker"))

    rc = create_worker_mod.main(
        [
            "launch-sync",
            "--name",
            "demo-worker",
            "--template",
            "worker",
            "--runtime-dir",
            str(runtime),
            "--task-file",
            str(task),
            "--result-json",
            str(result_json),
        ],
        runner=runner,
    )

    assert rc == 0
    payload = json.loads(result_json.read_text())
    assert payload["name"] == "done"
    assert payload["branch"] == "mngr/demo-worker"
    assert _destroy_argvs(runner) == [["mngr", "destroy", "demo-worker", "--force"]]


def test_main_destroy_invokes_mngr(tmp_path: Path) -> None:
    runner = _RecordingRunner()
    rc = create_worker_mod.main(["destroy", "--name", "demo-worker"], runner=runner)
    assert rc == 0
    assert _destroy_argvs(runner) == [["mngr", "destroy", "demo-worker", "--force"]]


def test_a_refused_mngr_create_is_reported_not_raised(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # mngr's own refusal (a duplicate name, a dirty tree) has to come back as
    # an exit code and a message, not a traceback.
    runtime, task, _ = _make_layout(tmp_path)
    runner = _RecordingRunner()
    runner.respond(
        ("mngr", "create"),
        subprocess.CalledProcessError(returncode=1, cmd=["mngr", "create"]),
    )

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=runner,
    )

    assert rc == 2
    argvs = [c.argv for c in runner.calls]
    assert not any(argv[:2] == ["mngr", "rsync"] for argv in argvs)
    assert not any(argv[:1] == [_SEND] for argv in argvs)
    assert "`mngr create demo-worker` failed" in capsys.readouterr().err


def test_a_failed_task_send_is_reported_not_raised(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The worker already exists by then, so the lead is told to destroy it rather
    # than handed a traceback.
    runtime, task, _ = _make_layout(tmp_path)
    runner = _RecordingRunner()
    runner.respond((_SEND,), _StubResult(returncode=1))

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=runner,
    )

    assert rc == 2
    err = capsys.readouterr().err
    assert "the task message to demo-worker failed (messenger exit code 1)" in err
    assert "create_worker.py destroy --name demo-worker" in err
    assert "task_sent_to" not in task.read_text()


def _write_worker_task(task: Path, report_path: str, lead_work_dir: str | None) -> None:
    """Write the task file a worker holds: where its report goes, and (usually)
    which checkout to put it in."""
    dir_line = "" if lead_work_dir is None else f"lead_work_dir: {lead_work_dir}\n"
    task.write_text(
        f"---\n{dir_line}finish_report_path: {report_path}\n"
        f"task_file: {task.name}\n---\n\ndo the thing\n"
    )


def _worker_tree(tmp_path: Path) -> tuple[Path, str, Path]:
    """A worker's checkout: its task file, the repo-relative report path its
    frontmatter names, and a body file to report with."""
    runtime = tmp_path / "data" / ".tasks" / "launch-task" / "demo"
    runtime.mkdir(parents=True)
    task = runtime / "task.md"
    body = tmp_path / "body.md"
    body.write_text("Committed on branch `mngr/demo`. Ready to merge.\n")
    return task, "data/.tasks/launch-task/demo/reports/report.md", body


def _report_argv(task: Path, body: Path, extra: Sequence[str] = ()) -> list[str]:
    return [
        "report",
        "--task-file",
        str(task),
        "--type",
        "status",
        "--name",
        "done",
        "--body-file",
        str(body),
        *extra,
    ]


def test_report_writes_the_report_and_copies_it_into_the_leads_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The happy path: the report lands at the task file's own
    finish_report_path inside the worker's tree, in the frontmatter shape the
    lead parses, and the same relative path under ``lead_work_dir`` -- which is
    the exact file the lead's await polls for. No agent command is involved:
    both checkouts hang off one repo on one host."""
    monkeypatch.chdir(tmp_path)
    task, report_rel, body = _worker_tree(tmp_path)
    lead_work_dir = tmp_path / "leads" / _unique("lead")
    _write_worker_task(task, report_rel, str(lead_work_dir))
    runner = _RecordingRunner()

    rc = create_worker_mod.main(_report_argv(task, body), runner=runner)

    assert rc == 0
    assert Path(report_rel).read_text() == (
        "---\ntype: status\nname: done\n---\n\n"
        "Committed on branch `mngr/demo`. Ready to merge.\n"
    )
    delivered = lead_work_dir / report_rel
    assert delivered.read_text() == Path(report_rel).read_text()
    assert runner.calls == []
    # The destination actually used is printed, so a worker's transcript records
    # where its report went.
    assert capsys.readouterr().out == f"{delivered}\n"


def test_the_written_report_is_what_the_lead_parses_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The two halves of the contract meet: what ``report`` writes is exactly
    what ``parse_report`` (the lead's collection path) reads back."""
    monkeypatch.chdir(tmp_path)
    task, report_rel, body = _worker_tree(tmp_path)
    body.write_text("I could not build it because: the venv is broken.\n")
    _write_worker_task(task, report_rel, str(tmp_path / "leads" / _unique("lead")))

    rc = create_worker_mod.report_to_lead(
        task_file=task,
        report_type="gate",
        name="question",
        body_file=body,
        runner=_RecordingRunner(),
        worker_name=_unique("worker"),
    )

    assert rc == 0
    parsed = create_worker_mod.parse_report(Path(report_rel).read_text())
    assert parsed.report_type == "gate"
    assert parsed.name == "question"
    assert parsed.body == "I could not build it because: the venv is broken."


def test_report_fallback_argv_is_accepted_by_the_live_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The one mngr invocation the worker can emit -- the fallback's listing --
    must stay valid against the real mngr CLI, the same guard the launch-side
    argvs carry."""
    monkeypatch.chdir(tmp_path)
    task, report_rel, body = _worker_tree(tmp_path)
    _write_worker_task(task, report_rel, None)
    worker = _unique("worker")
    lead = _unique("lead")
    runner = _RecordingRunner()
    runner.respond(
        ("mngr", "list"),
        _listing(
            _agent_record(worker, "RUNNING", lead_agent=lead),
            _agent_record(lead, "WAITING", work_dir=str(tmp_path / "leads" / lead)),
        ),
    )

    assert (
        create_worker_mod.main(
            _report_argv(task, body, ["--worker-name", worker]), runner=runner
        )
        == 0
    )

    mngr_calls = [c.argv for c in runner.calls if c.argv[:1] == ["mngr"]]
    assert len(mngr_calls) == 1  # vacuity guard: there is an argv to validate
    for argv in mngr_calls:
        assert_mngr_argv_valid(argv)


def test_report_falls_back_to_the_listing_when_the_task_file_names_no_work_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A task file from a launcher that predates the ``lead_work_dir`` stamp has
    no destination in it, so the worker resolves its own ``lead_agent`` label out
    of ``mngr list``, then the record with that id, then its ``work_dir`` -- and
    writes the report there at the same relative path, with a note saying why."""
    monkeypatch.chdir(tmp_path)
    task, report_rel, body = _worker_tree(tmp_path)
    worker = _unique("worker")
    lead = _unique("lead")
    _write_worker_task(task, report_rel, None)
    lead_work_dir = tmp_path / "leads" / lead
    monkeypatch.setenv("MNGR_AGENT_NAME", worker)
    runner = _RecordingRunner()
    runner.respond(
        ("mngr", "list"),
        _listing(
            _agent_record(worker, "RUNNING", lead_agent=lead),
            _agent_record(lead, "WAITING", work_dir=str(lead_work_dir)),
        ),
    )

    rc = create_worker_mod.main(_report_argv(task, body), runner=runner)

    assert rc == 0
    delivered = lead_work_dir / report_rel
    assert delivered.read_text() == Path(report_rel).read_text()
    captured = capsys.readouterr()
    assert captured.out == f"{delivered}\n"
    assert "no `lead_work_dir`" in captured.err


def _fallback_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    listing: _StubResult,
    worker_name: str | None,
) -> tuple[int, Path]:
    """Run ``report`` with no lead in the task file (so delivery goes straight
    to the listing fallback) against ``listing``, and return the exit code and
    the local report path."""
    monkeypatch.chdir(tmp_path)
    task, report_rel, body = _worker_tree(tmp_path)
    _write_worker_task(task, report_rel, None)
    monkeypatch.delenv("MNGR_AGENT_NAME", raising=False)
    runner = _RecordingRunner()
    runner.respond(("mngr", "list"), listing)
    extra = () if worker_name is None else ("--worker-name", worker_name)
    rc = create_worker_mod.main(_report_argv(task, body, extra), runner=runner)
    return rc, Path(report_rel)


def test_report_fails_loudly_when_the_worker_cannot_name_itself(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """No MNGR_AGENT_NAME and no --worker-name: there is nothing to look the
    lead up by, so the run fails instead of leaving the report where only the
    worker can see it."""
    rc, report = _fallback_failure(tmp_path, monkeypatch, _listing(), None)

    assert rc == 2
    err = capsys.readouterr().err
    assert "MNGR_AGENT_NAME is unset" in err
    # The local copy is still named, so the report is recoverable by hand.
    assert str(report) in err
    assert report.is_file()


def test_report_fails_loudly_when_the_listing_has_no_record_for_this_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    worker = _unique("worker")

    rc, _report = _fallback_failure(tmp_path, monkeypatch, _listing(), worker)

    assert rc == 2
    err = capsys.readouterr().err
    assert "no agent record named" in err
    assert worker in err


def test_report_fails_loudly_when_this_worker_carries_no_lead_label(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    worker = _unique("worker")

    rc, _report = _fallback_failure(
        tmp_path, monkeypatch, _listing(_agent_record(worker, "RUNNING")), worker
    )

    assert rc == 2
    err = capsys.readouterr().err
    assert "no `lead_agent` label" in err
    assert worker in err


def test_report_fails_loudly_when_the_labelled_lead_has_no_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    worker = _unique("worker")
    lead = _unique("lead")

    rc, _report = _fallback_failure(
        tmp_path,
        monkeypatch,
        _listing(_agent_record(worker, "RUNNING", lead_agent=lead)),
        worker,
    )

    assert rc == 2
    err = capsys.readouterr().err
    assert "no agent record with id" in err
    assert _agent_id(lead) in err


def test_report_fails_loudly_when_the_lead_record_has_no_work_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    worker = _unique("worker")
    lead = _unique("lead")

    rc, _report = _fallback_failure(
        tmp_path,
        monkeypatch,
        _listing(
            _agent_record(worker, "RUNNING", lead_agent=lead),
            _agent_record(lead, "WAITING"),
        ),
        worker,
    )

    assert rc == 2
    err = capsys.readouterr().err
    assert "no `work_dir`" in err
    assert lead in err


def test_report_missing_body_file_is_fatal_before_anything_is_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A --body-file that isn't there is a caller mistake: fail with a clean
    message rather than delivering an empty report."""
    monkeypatch.chdir(tmp_path)
    task, report_rel, _ = _worker_tree(tmp_path)
    _write_worker_task(task, report_rel, _unique("lead"))
    runner = _RecordingRunner()

    rc = create_worker_mod.main(
        _report_argv(task, tmp_path / "no-such-body.md"), runner=runner
    )

    assert rc == 2
    assert runner.calls == []
    assert not Path(report_rel).exists()
    assert "body-file" in capsys.readouterr().err


def test_report_missing_finish_report_path_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A task file with no finish_report_path is an authoring bug on the lead's
    side; it raises with a full traceback rather than a terse exit code."""
    monkeypatch.chdir(tmp_path)
    task, _, body = _worker_tree(tmp_path)
    task.write_text(f"---\nlead_agent: {_unique('lead')}\n---\n\ndo the thing\n")

    with pytest.raises(ValueError, match="finish_report_path"):
        create_worker_mod.main(_report_argv(task, body), runner=_RecordingRunner())


def test_report_fails_loudly_when_the_report_path_cannot_be_relativized(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An absolute ``finish_report_path`` joins onto the lead's work dir as
    itself, so the fallback would rewrite the worker's own copy and claim
    success. That is the one outcome delivery must never produce, so it is a
    loud failure instead."""
    monkeypatch.chdir(tmp_path)
    task, _, body = _worker_tree(tmp_path)
    absolute_report = (
        tmp_path / "data" / ".tasks" / "launch-task" / "demo" / "report.md"
    )
    worker = _unique("worker")
    lead = _unique("lead")
    _write_worker_task(task, str(absolute_report), None)
    runner = _RecordingRunner()
    runner.respond(
        ("mngr", "list"),
        _listing(
            _agent_record(worker, "RUNNING", lead_agent=lead),
            _agent_record(lead, "WAITING", work_dir=str(tmp_path / "leads" / lead)),
        ),
    )

    rc = create_worker_mod.main(
        _report_argv(task, body, ["--worker-name", worker]), runner=runner
    )

    assert rc == 2
    assert "absolute" in capsys.readouterr().err
    # The worker's own copy is intact and named in the message, so the report is
    # still recoverable by hand.
    assert "type: status" in absolute_report.read_text()


# A worker drops non-blocking milestone reports under ``milestones/`` beside
# ``report.md``. ``await`` returns one like a report, and archives it under its
# *own* name: the worker keeps its copy and re-delivers it with every later
# push, and the basename in ``consumed/`` is what makes a re-delivered copy
# inert while the same name at a new commit stays a new event.


def _write_milestone(report_path: Path, filename: str, body: str) -> Path:
    """Drop a milestone file into ``milestones/`` beside the report path.

    The layout is spelled out rather than taken from the module under test so
    the on-disk contract is asserted independently.
    """
    milestones_dir = report_path.parent / "milestones"
    milestones_dir.mkdir(parents=True, exist_ok=True)
    path = milestones_dir / filename
    path.write_text(f"---\ntype: milestone\nname: usable\n---\n\n{body}\n")
    return path


def _mark_consumed(report_path: Path, filename: str) -> Path:
    """Record a milestone basename as already handled by the lead."""
    consumed_dir = report_path.parent / "consumed"
    consumed_dir.mkdir(parents=True, exist_ok=True)
    path = consumed_dir / filename
    path.write_text("handled\n")
    return path


def test_await_returns_a_milestone_when_no_report_exists(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unconsumed milestone ends the poll like a report: contents out, path on
    stderr, and the file archived under its own name."""
    report = (
        tmp_path / "data" / ".tasks" / "launch-task" / "demo" / "reports" / "report.md"
    )
    report.parent.mkdir(parents=True)
    milestone = _write_milestone(report, "abc1234-skill-runs.md", "invoke it now")
    out = io.StringIO()

    rc = create_worker_mod.await_report(
        report_path=report,
        timeout_seconds=30,
        poll_interval_seconds=5,
        sleeper=_no_sleep,
        clock=_FakeClock(step=20),
        out=out,
    )

    assert rc == 0
    assert "type: milestone" in out.getvalue()
    assert "invoke it now" in out.getvalue()
    err = capsys.readouterr().err
    assert str(milestone) in err
    archived = report.parent / "consumed" / milestone.name
    assert str(archived) in err
    # Archived, not deleted, and under the basename that keys the dedupe -- the
    # sha stays in the name so a deferred merge can still find its commit.
    assert not milestone.exists()
    assert "invoke it now" in archived.read_text()
    assert not report.exists()


def test_main_await_prints_a_milestone_without_the_final_report_note(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Through the CLI a milestone reaches stdout like a report, and is not
    pointed at the handling of a final one: its worker is still running."""
    report = tmp_path / "reports" / "report.md"
    report.parent.mkdir(parents=True)
    text = _write_milestone(report, "abc1234-skill-runs.md", "usable").read_text()
    task = tmp_path / "task.md"
    _write_await_task(task, report)

    rc = create_worker_mod.main(_await_argv(task))

    captured = capsys.readouterr()
    assert rc == 0
    assert captured.out == text
    assert "Terminal status: act and stop polling" not in captured.err


def test_await_archived_milestone_makes_its_redelivery_inert(tmp_path: Path) -> None:
    """The worker re-pushes every milestone it declared; once one has been
    returned and archived, the same file arriving again does not end a poll."""
    report = (
        tmp_path / "data" / ".tasks" / "launch-task" / "demo" / "reports" / "report.md"
    )
    report.parent.mkdir(parents=True)
    _write_milestone(report, "abc1234-skill-runs.md", "usable")
    assert (
        create_worker_mod.await_report(
            report_path=report,
            timeout_seconds=30,
            poll_interval_seconds=5,
            sleeper=_no_sleep,
            clock=_FakeClock(step=20),
            out=io.StringIO(),
        )
        == 0
    )

    # The worker's next push lands the same milestone file again.
    _write_milestone(report, "abc1234-skill-runs.md", "usable")
    out = io.StringIO()
    rc = create_worker_mod.await_report(
        report_path=report,
        timeout_seconds=30,
        poll_interval_seconds=5,
        sleeper=_no_sleep,
        clock=_FakeClock(step=20),
        out=out,
    )

    assert rc == create_worker_mod.AWAIT_TIMEOUT_RC
    assert out.getvalue() == ""
    # The archive is untouched by the re-delivery.
    assert sorted(p.name for p in (report.parent / "consumed").iterdir()) == [
        "abc1234-skill-runs.md"
    ]


def test_await_prefers_the_report_over_an_unconsumed_milestone(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """report.md wins when both are present; the milestone waits for the next poll."""
    report = (
        tmp_path / "data" / ".tasks" / "launch-task" / "demo" / "reports" / "report.md"
    )
    report.parent.mkdir(parents=True)
    report.write_text("---\ntype: status\nname: done\n---\n\nterminal\n")
    milestone = _write_milestone(report, "abc1234-skill-runs.md", "in flight")
    out = io.StringIO()

    rc = create_worker_mod.await_report(
        report_path=report,
        timeout_seconds=30,
        poll_interval_seconds=5,
        sleeper=_no_sleep,
        clock=_FakeClock(step=20),
        out=out,
    )

    assert rc == 0
    assert "terminal" in out.getvalue()
    assert "in flight" not in out.getvalue()
    # The milestone was neither emitted nor announced, and survives on disk for
    # the next poll.
    assert str(milestone) not in capsys.readouterr().err
    assert milestone.is_file()


def test_await_skips_a_milestone_whose_basename_is_already_consumed(
    tmp_path: Path,
) -> None:
    """A re-delivered milestone whose basename is in consumed/ is inert."""
    report = (
        tmp_path / "data" / ".tasks" / "launch-task" / "demo" / "reports" / "report.md"
    )
    report.parent.mkdir(parents=True)
    _write_milestone(report, "abc1234-skill-runs.md", "already handled")
    _mark_consumed(report, "abc1234-skill-runs.md")
    out = io.StringIO()

    rc = create_worker_mod.await_report(
        report_path=report,
        timeout_seconds=30,
        poll_interval_seconds=5,
        sleeper=_no_sleep,
        clock=_FakeClock(step=20),
        out=out,
    )

    assert rc == create_worker_mod.AWAIT_TIMEOUT_RC
    assert out.getvalue() == ""


def test_await_returns_the_oldest_unconsumed_milestone_first(tmp_path: Path) -> None:
    """Oldest mtime first; the filenames are chosen so name order would disagree.
    Archiving the returned one is what advances the next poll to the newer."""
    report = (
        tmp_path / "data" / ".tasks" / "launch-task" / "demo" / "reports" / "report.md"
    )
    report.parent.mkdir(parents=True)
    older = _write_milestone(report, "zzz9999-scenarios-pass.md", "declared first")
    newer = _write_milestone(report, "aaa1111-skill-runs.md", "declared second")
    os.utime(older, (1_700_000_000, 1_700_000_000))
    os.utime(newer, (1_700_000_600, 1_700_000_600))

    def _await_once() -> str:
        out = io.StringIO()
        rc = create_worker_mod.await_report(
            report_path=report,
            timeout_seconds=30,
            poll_interval_seconds=5,
            sleeper=_no_sleep,
            clock=_FakeClock(step=20),
            out=out,
        )
        assert rc == 0
        return out.getvalue()

    first = _await_once()
    assert "declared first" in first
    assert "declared second" not in first
    assert "declared second" in _await_once()


def test_await_ignores_milestones_when_the_watch_is_disabled(tmp_path: Path) -> None:
    """watch_milestones=False (the launch_sync contract) lets the wait run to timeout."""
    report = (
        tmp_path / "data" / ".tasks" / "launch-task" / "demo" / "reports" / "report.md"
    )
    report.parent.mkdir(parents=True)
    milestone = _write_milestone(report, "abc1234-skill-runs.md", "in flight")
    out = io.StringIO()

    rc = create_worker_mod.await_report(
        report_path=report,
        timeout_seconds=30,
        poll_interval_seconds=5,
        sleeper=_no_sleep,
        clock=_FakeClock(step=20),
        out=out,
        watch_milestones=False,
    )

    assert rc == create_worker_mod.AWAIT_TIMEOUT_RC
    assert out.getvalue() == ""
    assert milestone.is_file()


def test_launch_refuses_on_an_unconsumed_milestone_until_it_is_moved_aside(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A leftover milestone blocks a relaunch like a leftover report; consuming it clears the guard."""
    runtime, task, _ = _make_layout(tmp_path)
    report = runtime / "reports" / "report.md"
    report.parent.mkdir(parents=True)
    milestone = _write_milestone(report, "abc1234-skill-runs.md", "from the last run")
    task.write_text(
        f"---\nlead_agent: lead\nfinish_report_path: {report}\n---\n\nbody\n"
    )
    blocked_runner = _RecordingRunner()

    blocked_rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=blocked_runner,
    )

    assert blocked_rc == 2
    assert blocked_runner.calls == []
    err = capsys.readouterr().err
    assert "milestone" in err
    assert str(milestone) in err

    # Consume it the way the message tells the caller to, and the same launch
    # goes through.
    consumed_dir = report.parent / "consumed"
    consumed_dir.mkdir(parents=True, exist_ok=True)
    milestone.replace(consumed_dir / milestone.name)
    cleared_runner = _RecordingRunner()

    cleared_rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=cleared_runner,
    )

    assert cleared_rc == 0
    assert any(c.argv[:2] == ["mngr", "create"] for c in cleared_runner.calls)


def test_launch_sync_collects_the_terminal_report_despite_a_milestone(
    tmp_path: Path,
) -> None:
    """A mid-run milestone neither ends the wait nor blocks the next launch_sync.

    The milestone lands on the first poll sleep (a pre-existing one would be
    refused at launch) and the terminal report on the second.
    """
    runtime, task, _ = _make_layout(tmp_path)
    report = runtime / "reports" / "report.md"
    report.parent.mkdir(parents=True)
    _write_launch_sync_task(task, report)
    result_json = tmp_path / "result.json"
    runner = _RecordingRunner()
    runner.respond(("mngr", "ls"), _mngr_ls_result("mngr/demo-worker"))
    sleeps: list[float] = []
    milestone_path = report.parent / "milestones" / "abc1234-skill-runs.md"

    def _worker_declares_then_finishes(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) == 1:
            _write_milestone(report, milestone_path.name, "usable already")
        elif len(sleeps) == 2:
            report.write_text("---\ntype: status\nname: done\n---\n\nhardened\n")

    rc = create_worker_mod.launch_sync(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        timeout_seconds=1800,
        poll_interval_seconds=5,
        runner=runner,
        sleeper=_worker_declares_then_finishes,
        clock=lambda: 0.0,
        out=io.StringIO(),
        result_path=result_json,
        archive_timestamp=lambda: _PINNED_STAMP,
    )

    assert rc == 0
    payload = json.loads(result_json.read_text())
    assert payload["type"] == "status"
    assert payload["name"] == "done"
    assert payload["body"] == "hardened"
    # The milestone did not end the wait, and is archived (not deleted) under
    # its own name once the terminal report is collected -- beside the report's
    # own timestamped archive.
    assert not milestone_path.exists()
    consumed = report.parent / "consumed"
    assert "usable already" in (consumed / milestone_path.name).read_text()
    assert sorted(p.name for p in consumed.iterdir()) == [
        f"{_PINNED_STAMP}-status-done.md",
        milestone_path.name,
    ]

    # A second identical call is not refused by launch's milestone guard.
    second_rc = create_worker_mod.launch_sync(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        timeout_seconds=1800,
        poll_interval_seconds=5,
        runner=runner,
        sleeper=_write_report_on_sleep(
            report, "---\ntype: status\nname: done\n---\n\nagain\n"
        ),
        clock=lambda: 0.0,
        out=io.StringIO(),
    )
    assert second_rc == 0


def _stamped_task_file(tmp_path: Path) -> Path:
    """A task file carrying the worker id ``launch`` stamps, which ``reply`` addresses."""
    task = tmp_path / "task.md"
    task.write_text(f"---\nworker_agent_id: {_WORKER_ID}\n---\n\nbody\n")
    return task


def _worker_listing(state: str, archived: bool) -> _StubResult:
    """``mngr list`` showing the stamped worker, with or without the label ``stop`` sets."""
    return _listing(
        {**_agent_record("demo-worker", state, archived=archived), "id": _WORKER_ID}
    )


def test_reply_goes_through_the_chat_messenger_by_the_stamped_worker_id(
    tmp_path: Path,
) -> None:
    task = _stamped_task_file(tmp_path)
    runner = _RecordingRunner()
    runner.respond((_SEND,), _StubResult(returncode=7))
    runner.respond(("mngr", "list"), _worker_listing("STOPPED", archived=True))

    rc = create_worker_mod.reply(
        task_file=task, message="-continue", message_file=None, runner=runner
    )

    # The messenger's exit status (mngr message's codes) is passed through, and
    # "delivered but blocked" still counts as delivered for the label.
    assert rc == 7
    assert [c.argv for c in runner.calls if c.argv[:2] != ["mngr", "list"]] == [
        [_SEND, _WORKER_ID, "-continue"],
        _UNARCHIVE_ARGV,
    ]
    assert_mngr_argv_valid(_UNARCHIVE_ARGV)


def test_reply_writes_no_label_on_a_worker_that_was_never_archived(
    tmp_path: Path,
) -> None:
    """mngr reads a present ``archived_at`` as archived even when it is empty, so
    a gate answer to a live worker must not add one."""
    task = _stamped_task_file(tmp_path)
    runner = _RecordingRunner()
    runner.respond(("mngr", "list"), _worker_listing("WAITING", archived=False))

    rc = create_worker_mod.reply(
        task_file=task, message="yes", message_file=None, runner=runner
    )

    assert rc == 0
    assert _mngr_argvs(runner, "label") == []


def test_reply_to_a_worker_the_chat_app_shows_running_lists_nothing(
    tmp_path: Path,
) -> None:
    task = _stamped_task_file(tmp_path)
    runner = _RecordingRunner(
        chat_app_agents=({"id": _WORKER_ID, "state": "WAITING", "is_archived": False},)
    )

    rc = create_worker_mod.reply(
        task_file=task, message="go", message_file=None, runner=runner
    )

    assert rc == 0
    assert _mngr_argvs(runner, "list", "label") == []


@pytest.mark.parametrize(
    "tracked",
    [
        # The app hears of a stop before it hears of the label the stop set.
        {"id": _WORKER_ID, "state": "STOPPED", "is_archived": False},
        {"id": _WORKER_ID, "state": "WAITING", "is_archived": True},
        {"id": "agent-another", "state": "WAITING", "is_archived": False},
    ],
)
def test_reply_lists_unless_the_chat_app_shows_the_worker_running_and_unarchived(
    tmp_path: Path, tracked: dict[str, object]
) -> None:
    task = _stamped_task_file(tmp_path)
    runner = _RecordingRunner(chat_app_agents=(tracked,))
    runner.respond(("mngr", "list"), _worker_listing("STOPPED", archived=True))

    rc = create_worker_mod.reply(
        task_file=task, message="go", message_file=None, runner=runner
    )

    assert rc == 0
    assert _mngr_argvs(runner, "label") == [_UNARCHIVE_ARGV]


def test_reply_blanks_the_label_when_the_listing_cannot_say(tmp_path: Path) -> None:
    """A failed listing is no evidence the worker was never stopped, and leaving
    a revived worker marked as stopped on purpose is the costlier mistake."""
    task = _stamped_task_file(tmp_path)
    runner = _RecordingRunner()
    runner.respond(("mngr", "list"), _StubResult(returncode=1))

    rc = create_worker_mod.reply(
        task_file=task, message="go", message_file=None, runner=runner
    )

    assert rc == 0
    assert _mngr_argvs(runner, "label") == [_UNARCHIVE_ARGV]


def test_reply_leaves_the_label_when_the_send_fails(tmp_path: Path) -> None:
    """A worker the reply did not reach stays marked as stopped on purpose, so
    nobody restarts it as a crash."""
    task = _stamped_task_file(tmp_path)
    runner = _RecordingRunner()
    runner.respond((_SEND,), _StubResult(returncode=1))

    rc = create_worker_mod.reply(
        task_file=task, message="go", message_file=None, runner=runner
    )

    assert rc == 1
    assert _mngr_argvs(runner, "label") == []


def test_reply_still_succeeds_when_the_label_cannot_be_blanked(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The message already landed, so a failed label write must not read as a
    failed reply: the lead would send it again."""
    task = _stamped_task_file(tmp_path)
    runner = _RecordingRunner()
    runner.respond(("mngr", "list"), _worker_listing("STOPPED", archived=True))
    runner.respond(("mngr", "label"), _StubResult(returncode=1))

    rc = create_worker_mod.reply(
        task_file=task, message="go", message_file=None, runner=runner
    )

    assert rc == 0
    assert "archived_at" in capsys.readouterr().err


def test_reply_takes_a_message_file(tmp_path: Path) -> None:
    task = _stamped_task_file(tmp_path)
    answer = tmp_path / "answer.md"
    answer.write_text("yes, do that")
    runner = _RecordingRunner()

    rc = create_worker_mod.reply(
        task_file=task, message=None, message_file=answer, runner=runner
    )

    assert rc == 0
    assert runner.calls[0].argv == [_SEND, _WORKER_ID, "yes, do that"]


def test_reply_refuses_a_missing_message_file(tmp_path: Path) -> None:
    task = _stamped_task_file(tmp_path)
    runner = _RecordingRunner()

    rc = create_worker_mod.reply(
        task_file=task,
        message=None,
        message_file=tmp_path / "no-such-answer.md",
        runner=runner,
    )

    assert rc == 2
    assert runner.calls == []


def test_reply_refuses_a_task_file_without_the_stamp(tmp_path: Path) -> None:
    task = tmp_path / "task.md"
    task.write_text("---\nlead_agent: lead\n---\n\nbody\n")
    runner = _RecordingRunner()

    rc = create_worker_mod.reply(
        task_file=task, message="hi", message_file=None, runner=runner
    )

    assert rc == 2
    assert runner.calls == []


def test_main_reply_requires_exactly_one_message_source(tmp_path: Path) -> None:
    task = _stamped_task_file(tmp_path)

    with pytest.raises(SystemExit):
        create_worker_mod.main(
            ["reply", "--task-file", str(task)], runner=_RecordingRunner()
        )

    runner = _RecordingRunner()
    rc = create_worker_mod.main(
        ["reply", "--task-file", str(task), "-m", "go"], runner=runner
    )
    assert rc == 0
    assert runner.calls[0].argv == [_SEND, _WORKER_ID, "go"]


@pytest.mark.parametrize(
    "stdout, expected",
    [
        (_CREATED_EVENT, _WORKER_ID),
        ('{"event": "progress", "x": 1}\n' + _CREATED_EVENT, _WORKER_ID),
        ("Done.\n", None),
        ("", None),
        ('{"event": "created"}\n', None),
    ],
)
def test_created_agent_id_reads_the_created_event(
    stdout: str, expected: str | None
) -> None:
    assert create_worker_mod._created_agent_id(stdout) == expected


# create_worker.py only delivers a milestone; the lead merges the pinned commit.
# These two tests run real git to prove the spec's two claims about what follows:
# a provisional merge advances the merge-base so `done` brings only the
# remainder, and reverting one leaves its commits as ancestors, so the change
# stays out of `done` until the worker reverts the revert on its branch.

_CREATION_FILENAME = "skill.md"
_WORKER_REPORTING = (
    Path(__file__).resolve().parents[5]
    / ".agents"
    / "shared"
    / "references"
    / "worker-reporting.md"
)

# The worker's two commits touch lines 2 and 8: far enough apart that the merges
# exercise bookkeeping, not conflict resolution.
_CREATION_BASE_TEXT = "".join(f"line{i}\n" for i in range(1, 10))


def _hermetic_git_env() -> dict[str, str]:
    """The environment for a test's git: identity pinned and the user's git
    config disabled, so a developer's gpgsign or hooks cannot make it flaky."""
    return {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_AUTHOR_NAME": "Test Lead",
        "GIT_AUTHOR_EMAIL": "lead@example.invalid",
        "GIT_COMMITTER_NAME": "Test Lead",
        "GIT_COMMITTER_EMAIL": "lead@example.invalid",
    }


def _git(repo: Path, *args: str) -> str:
    """Run one git command in ``repo`` under ``_hermetic_git_env`` and return
    its trimmed stdout."""
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
        env=_hermetic_git_env(),
    )
    return result.stdout.strip()


def _make_lead_repo_and_worker_worktree(tmp_path: Path) -> tuple[Path, Path]:
    """A lead repo on ``main`` holding a committed creation file, plus a linked
    worktree on ``mngr/demo`` standing in for the worker's own checkout."""
    lead = tmp_path / "lead"
    lead.mkdir()
    _git(lead, "init", "--initial-branch=main")
    (lead / _CREATION_FILENAME).write_text(_CREATION_BASE_TEXT)
    _git(lead, "add", _CREATION_FILENAME)
    _git(lead, "commit", "-m", "Add the creation")
    worker = tmp_path / "worker"
    _git(lead, "worktree", "add", "-b", "mngr/demo", str(worker))
    return lead, worker


def _commit_creation_line(
    worktree: Path, line_index: int, text: str, subject: str
) -> str:
    """Rewrite one line of the creation file in ``worktree`` and commit it."""
    path = worktree / _CREATION_FILENAME
    lines = path.read_text().splitlines()
    lines[line_index] = text
    path.write_text("\n".join(lines) + "\n")
    _git(worktree, "commit", "-am", subject)
    return _git(worktree, "rev-parse", "HEAD")


def test_provisional_merge_advances_the_merge_base_so_done_brings_the_rest(
    tmp_path: Path,
) -> None:
    """The merge-base advances to the milestone, so ``done`` brings only the rest.

    The milestone commit lands once, and the lead's freshness check covers
    exactly the window since the provisional merge.
    """
    if shutil.which("git") is None:
        pytest.skip("git is not on PATH")
    lead, worker = _make_lead_repo_and_worker_worktree(tmp_path)

    # The worker reaches its milestone and the lead merges that exact sha --
    # never the branch tip, which keeps moving.
    milestone_sha = _commit_creation_line(
        worker, 1, "line2-usable", "Worker commit A (milestone)"
    )
    _git(
        lead,
        "merge",
        "--no-ff",
        milestone_sha,
        "-m",
        "Provisional merge of demo at milestone skill-runs",
    )

    # Before the worker's next commit, the merge-base is the milestone commit
    # and the lead has made no foreground edit of its own: the creation is
    # fresh, so the pass would not need a catch-up.
    assert _git(lead, "merge-base", "HEAD", "mngr/demo") == milestone_sha
    assert (
        _git(
            lead,
            "diff",
            "--name-only",
            milestone_sha,
            "HEAD",
            "--",
            _CREATION_FILENAME,
        )
        == ""
    )

    # The worker keeps hardening, then reports done and the lead merges the
    # branch exactly as it does today.
    _commit_creation_line(worker, 7, "line8-hardened", "Worker commit B")
    _git(lead, "merge", "--no-ff", "mngr/demo", "-m", "Merge demo (done)")

    creation_text = (lead / _CREATION_FILENAME).read_text()
    assert "line8-hardened" in creation_text
    assert "line2-usable" in creation_text
    subjects = _git(lead, "log", "--format=%s", "main").splitlines()
    assert subjects.count("Worker commit A (milestone)") == 1
    merge_base = _git(lead, "merge-base", "HEAD", "mngr/demo")
    assert (
        _git(lead, "diff", "--name-only", merge_base, "HEAD", "--", _CREATION_FILENAME)
        == ""
    )


def _worker_restore_block(revert_commit: str) -> str:
    """worker-reporting.md's block for bringing back a milestone the lead reverted."""
    blocks = [
        block
        for block in re.findall(
            r"```bash\n(.*?)```", _WORKER_REPORTING.read_text(), re.DOTALL
        )
        if "git revert --no-edit HEAD" in block
    ]
    assert len(blocks) == 1, f"expected one restore block in {_WORKER_REPORTING}"
    return (
        blocks[0]
        .replace("<the revert commit's short sha>", revert_commit[:7])
        .replace("<the revert commit>", revert_commit)
    )


def test_a_worker_restores_a_reverted_milestone_so_done_brings_it_back_with_its_later_edits(
    tmp_path: Path,
) -> None:
    """``git revert -m 1`` leaves the milestone's commits as ancestors of the lead's branch,
    so a ``done`` merge alone would omit them. The worker's documented restore, a revert of
    the lead's revert merged into its branch, brings them back with that merge, keeping
    the worker's own later edit to the milestone."""
    if shutil.which("git") is None:
        pytest.skip("git is not on PATH")
    lead, worker = _make_lead_repo_and_worker_worktree(tmp_path)

    milestone_sha = _commit_creation_line(
        worker, 1, "line2-usable", "Worker commit A (milestone)"
    )
    _git(
        lead,
        "merge",
        "--no-ff",
        milestone_sha,
        "-m",
        "Provisional merge of demo at milestone skill-runs",
    )
    provisional_merge = _git(lead, "rev-parse", "HEAD")

    # The lead rejects the milestone and rolls it back against the first parent.
    _git(lead, "revert", "-m", "1", "--no-edit", provisional_merge)
    revert_commit = _git(lead, "rev-parse", "HEAD")
    assert "line2-usable" not in (lead / _CREATION_FILENAME).read_text()
    _git(lead, "merge-base", "--is-ancestor", milestone_sha, "HEAD")

    # The worker fixes the milestone, keeps hardening, then restores it as documented.
    _commit_creation_line(
        worker, 1, "line2-fixed", "Worker commit B (fix the milestone)"
    )
    _commit_creation_line(worker, 7, "line8-hardened", "Worker commit C")
    subprocess.run(
        ["bash", "-c", _worker_restore_block(revert_commit)],
        cwd=worker,
        env=_hermetic_git_env(),
        capture_output=True,
        text=True,
        check=True,
    )
    assert _git(worker, "branch", "--show-current") == "mngr/demo"

    _git(lead, "merge", "--no-ff", "mngr/demo", "-m", "Merge demo (done)")
    after_done_merge = (lead / _CREATION_FILENAME).read_text().splitlines()
    assert after_done_merge[1] == "line2-fixed"
    assert after_done_merge[7] == "line8-hardened"


# A worker chat a switch to another lane handed to a second agent: the retired first agent, whose id is the chat's,
# and its successor, which took the worker's name.
_WORKER_SUCCESSOR_ID = "agent-00000000000000000000000000fedcba"
_LEAD_CHAT_ID = "agent-0000000000000000000000000000lead"


def _switched_worker_records(
    successor_state: str = "WAITING",
    is_successor_archived: bool = False,
    successor_account: str = "acct-new",
    lead_chat_id: str = _LEAD_CHAT_ID,
) -> list[dict[str, object]]:
    worker_labels = {
        "agent_created": "true",
        "lead_agent": lead_chat_id,
        "runtime_dir": "data/.tasks/launch-task/demo",
    }
    successor_labels = {
        **worker_labels,
        "chat_id": _WORKER_ID,
        "chat_seq": "2",
        "account": successor_account,
    }
    if is_successor_archived:
        successor_labels["archived_at"] = "2026-12-11T21:00:00Z"
    return [
        {
            "resource_type": "agent",
            "id": _WORKER_ID,
            "name": f"archived-1-demo-worker-{_WORKER_ID}",
            "state": "STOPPED",
            "labels": {
                **worker_labels,
                "chat_id": _WORKER_ID,
                "chat_seq": "1",
                "account": "acct-old",
                "archived_at": "2026-12-11T20:31:00Z",
            },
        },
        {
            "resource_type": "agent",
            "id": _WORKER_SUCCESSOR_ID,
            "name": "demo-worker",
            "state": successor_state,
            "labels": successor_labels,
        },
    ]


def _task_naming_the_worker_chat(tmp_path: Path) -> Path:
    task = tmp_path / "task.md"
    task.write_text(
        f"---\nfinish_report_path: r/report.md\nworker_chat_id: {_WORKER_ID}\ntask_sent_to: {_WORKER_ID}\n---\n\nbody\n"
    )
    return task


def test_launch_names_the_lead_by_its_chat_when_a_switch_gave_the_chat_a_new_agent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A lead whose chat moved to a new agent runs as that agent: its workers name the chat, which outlives it, and
    the agent that launched them beside it."""
    runtime, task, _ = _make_layout(tmp_path)
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-0000000000000000000000successor")
    monkeypatch.setenv("MINDS_CHAT_ID", _LEAD_CHAT_ID)
    runner = _RecordingRunner()

    rc = create_worker_mod.launch(
        name="demo-worker",
        template="worker",
        runtime_dir=runtime,
        task_file=task,
        runner=runner,
    )

    assert rc == 0
    assert f"lead_agent: {_LEAD_CHAT_ID}" in task.read_text()
    assert "lead_agent_id: agent-0000000000000000000000successor" in task.read_text()
    (create,) = [c.argv for c in runner.calls if c.argv[:2] == ["mngr", "create"]]
    assert f"lead_agent={_LEAD_CHAT_ID}" in create
    assert "lead_agent_id=agent-0000000000000000000000successor" in create
    assert_mngr_argv_valid(create)


def test_reply_to_a_switched_worker_unarchives_its_current_agent_not_the_retired_one(
    tmp_path: Path,
) -> None:
    task = _task_naming_the_worker_chat(tmp_path)
    runner = _RecordingRunner()
    runner.respond(
        ("mngr", "list"),
        _listing(*_switched_worker_records("STOPPED", is_successor_archived=True)),
    )

    rc = create_worker_mod.reply(
        task_file=task, message="go on", message_file=None, runner=runner
    )

    assert rc == 0
    assert [c.argv for c in runner.calls if c.argv[:2] != ["mngr", "list"]] == [
        [_SEND, _WORKER_ID, "go on"],
        ["mngr", "label", _WORKER_SUCCESSOR_ID, "-l", "archived_at="],
    ]


def test_a_switched_worker_reads_as_idle_by_its_chat_and_stays_busy_while_a_child_names_its_chat(
    tmp_path: Path,
) -> None:
    task = _task_naming_the_worker_chat(tmp_path)
    records = _switched_worker_records("WAITING")
    busy_checked: list[str] = []

    def chat_is_busy(chat_id: str) -> bool:
        busy_checked.append(chat_id)
        return False

    def is_idle(listed: list[dict[str, object]]) -> bool:
        runner = _RecordingRunner()
        runner.respond(("mngr", "list"), _listing(*listed))
        return create_worker_mod._worker_is_idle(
            "demo-worker",
            task,
            runner,
            pending_shed_check=lambda name: False,
            chat_busy_check=chat_is_busy,
        )

    child = _agent_record("demo-child", "RUNNING")
    child["labels"] = {"agent_created": "true", "lead_agent": _WORKER_ID}

    assert is_idle(records) is True
    assert is_idle([*records, child]) is False
    assert busy_checked == [_WORKER_ID, _WORKER_ID]


def test_destroying_a_switched_worker_destroys_the_agent_it_retired_after_its_current_one() -> (
    None
):
    runner = _RecordingRunner()
    runner.respond(("mngr", "list"), _listing(*_switched_worker_records()))

    rc = create_worker_mod.destroy("demo-worker", runner)

    assert rc == 0
    assert [argv for argv in _lifecycle_argvs(runner) if argv[1] == "destroy"] == [
        ["mngr", "destroy", "demo-worker", "--force"],
        ["mngr", "destroy", f"archived-1-demo-worker-{_WORKER_ID}", "--force"],
    ]


@dataclass
class _SwitchingRunner(_RecordingRunner):
    """A recording runner whose chat app takes a switch and then lists the chat's switch as each poll finds it."""

    switch_answer: Any = None
    switches_seen: list[object] = field(default_factory=list)
    switch_requests: list[tuple[str, str]] = field(default_factory=list)

    def switch_chat_account(self, chat_id: str, account_id: str) -> Any:
        self.switch_requests.append((chat_id, account_id))
        return self.switch_answer

    def chat_snapshots(self) -> tuple[Mapping[str, object], ...] | None:
        switch = (
            self.switches_seen.pop(0)
            if len(self.switches_seen) > 1
            else self.switches_seen[0]
        )
        return ({"chat_id": _WORKER_ID, "handoff": switch},)


def _switch_runner(
    answer_status: int, *switches: object, returned_block: str = ""
) -> _SwitchingRunner:
    lead = {
        "resource_type": "agent",
        "id": "agent-lead",
        "name": "lead",
        "state": "RUNNING",
        "labels": {"account": "acct-lead"},
    }
    runner = _SwitchingRunner(
        switch_answer=create_worker_mod.message_chat.ChatAppAnswer(
            answer_status,
            {"status": "converging", "kind": "rebind", "returned_block": returned_block}
            if answer_status == 202
            else {"detail": "no such account"},
        ),
        switches_seen=list(switches),
    )
    runner.respond(
        ("mngr", "list"),
        _listing(*_switched_worker_records(successor_account="acct-old"), lead),
    )
    return runner


def test_switch_account_moves_the_worker_chat_to_the_leads_account_and_waits_until_it_lands(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-lead")
    runner = _switch_runner(202, {"phase": "restarting"}, None)
    slept: list[float] = []

    rc = create_worker_mod.switch_account(
        "demo-worker", None, runner, clock=lambda: 0.0, sleep=slept.append
    )

    assert rc == 0
    assert runner.switch_requests == [(_WORKER_ID, "acct-lead")]
    assert len(slept) == 1
    assert "demo-worker now runs on account acct-lead" in capsys.readouterr().err


def test_switch_account_reports_a_switch_that_failed_and_one_the_chat_app_refused(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-lead")
    failed = _switch_runner(202, {"phase": "failed", "error": "mngr start exited 1"})
    refused = _switch_runner(400)

    assert (
        create_worker_mod.switch_account(
            "demo-worker", None, failed, clock=lambda: 0.0, sleep=lambda s: None
        )
        == 1
    )
    assert "failed: mngr start exited 1" in capsys.readouterr().err
    assert (
        create_worker_mod.switch_account(
            "demo-worker", "acct-x", refused, clock=lambda: 0.0, sleep=lambda s: None
        )
        == 1
    )
    assert (
        "refused to move demo-worker to account acct-x (HTTP 400): no such account"
        in capsys.readouterr().err
    )


def test_switch_account_leaves_a_worker_already_on_the_account_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-lead")
    runner = _switch_runner(202, None)

    assert (
        create_worker_mod.switch_account(
            "demo-worker", "acct-old", runner, clock=lambda: 0.0, sleep=lambda s: None
        )
        == 0
    )
    assert runner.switch_requests == []


def test_switch_account_sends_the_worker_again_what_the_switch_took_off_its_queue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A switch drains what was queued for the worker and hands it back; it is not lost with the old agent."""
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-lead")
    runner = _switch_runner(202, None, returned_block="Also rerun the gate")

    rc = create_worker_mod.switch_account(
        "demo-worker", None, runner, clock=lambda: 0.0, sleep=lambda s: None
    )

    assert rc == 0
    assert [c.argv for c in runner.calls if c.argv[0] == _SEND] == [
        [_SEND, _WORKER_ID, "Also rerun the gate"]
    ]


def test_switch_account_gives_up_on_a_move_still_under_way_at_its_deadline(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A switch the chat app keeps listing is waited on until the deadline, then reported as not landed, with nothing
    sent to the worker on the strength of a move that may never land."""
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-lead")
    runner = _switch_runner(
        202, {"phase": "summarizing"}, returned_block="Also rerun the gate"
    )
    now = [0.0]
    slept: list[float] = []

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        now[0] += seconds

    rc = create_worker_mod.switch_account(
        "demo-worker", None, runner, clock=lambda: now[0], sleep=sleep
    )

    assert rc == 1
    assert sum(slept) == create_worker_mod._SWITCH_TIMEOUT_SECONDS
    assert "had not landed after 600s" in capsys.readouterr().err
    assert [c.argv for c in runner.calls if c.argv[0] == _SEND] == []


def test_destroying_a_lead_takes_a_switched_descendant_current_agent_first_and_pulls_its_dirs_once() -> (
    None
):
    """A descendant a switch moved to a new agent goes as one: its current agent first, then the retired one that owns
    the worktree, and its workers' runtime dirs are pulled from it once."""
    lead_records = [_agent_record("demo-lead", "WAITING")]
    switched = _switched_worker_records(lead_chat_id=_agent_id("demo-lead"))
    runner = _RecordingRunner()
    runner.respond(("mngr", "list"), _listing(*lead_records, *reversed(switched)))

    rc = create_worker_mod.destroy("demo-lead", runner)

    assert rc == 0
    argvs = _lifecycle_argvs(runner)
    assert [argv for argv in argvs if argv[1] == "destroy"] == [
        ["mngr", "destroy", "demo-worker", "--force"],
        ["mngr", "destroy", f"archived-1-demo-worker-{_WORKER_ID}", "--force"],
        ["mngr", "destroy", "demo-lead", "--force"],
    ]
    assert [argv[2] for argv in argvs if argv[1] == "rsync"] == [
        "demo-worker:data/.tasks/"
    ]
