"""Tests for run_in_background.py: the detached run, and the report it delivers to the caller's chat.

The end-to-end tests start the real script as a subprocess, the way an agent's tool call does,
and watch the ``fake_chat_app`` fixture for the report; the script's messenger is the real
``message_chat.py`` beside it, which reads the fixture's registry. Its ``mngr message`` backoff
reaches the ``fake_mngr`` fixture, never the real ``mngr``.
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from chat_background_tasks import markers
from chat_background_tasks.markers import BackgroundTask, TaskSource
from mngr_cli_contract.contract import assert_mngr_argv_valid
from oom_priority import bands
from oom_priority.background_runners import BackgroundRunner, read_runner

from workspace_bare_scripts import run_in_background

_CHAT_ID = "agent-0123456789abcdef0123456789abcdef"
_SCRIPT = Path(__file__).resolve().parent / "run_in_background.py"
_DELIVERY_DEADLINE_SECONDS = 8.0


def _runner_argv(
    description: str,
    *command: str,
    options: tuple[str, ...] = (),
    python: str = sys.executable,
) -> list[str]:
    return [
        python,
        str(_SCRIPT),
        "--description",
        description,
        *options,
        "--",
        *command,
    ]


def _start_runner(
    cwd: Path,
    env: dict[str, str],
    description: str,
    *command: str,
    options: tuple[str, ...] = (),
    python: str = sys.executable,
) -> subprocess.CompletedProcess[str]:
    """Run the script as an agent's tool call does; it returns once the command is detached."""
    return subprocess.run(
        _runner_argv(description, *command, options=options, python=python),
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _python_command(source: str) -> list[str]:
    return [sys.executable, "-c", source]


def _agent_env(**extra: str) -> dict[str, str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in ("MINDS_CHAT_ID", "MNGR_AGENT_ID")
    }
    env.update(extra)
    return env


def _wait_for_posts(
    fake_chat_app: Any,
    count: int,
    deadline_seconds: float = _DELIVERY_DEADLINE_SECONDS,
) -> list[tuple[str, dict[str, Any]]]:
    deadline = time.monotonic() + deadline_seconds
    while len(fake_chat_app.posted) < count:
        assert time.monotonic() < deadline, "the report never reached the chat app"
        time.sleep(0.1)
    return list(fake_chat_app.posted)


def _task_dir_from(stdout: str, cwd: Path) -> Path:
    """The task directory the script announced, from its ``Output:`` line."""
    [output_line] = [
        line for line in stdout.splitlines() if line.startswith("Output: ")
    ]
    return (cwd / output_line.removeprefix("Output: ")).parent


@pytest.mark.usefixtures("fake_mngr")
def test_the_command_runs_detached_and_its_result_is_posted_to_the_callers_chat(
    fake_chat_app: Any, tmp_path: Path
) -> None:
    command = _python_command(
        "import sys, time; time.sleep(1); print('the report'); "
        "print('a note', file=sys.stderr); sys.exit(3)"
    )

    started = _start_runner(
        tmp_path, _agent_env(MNGR_AGENT_ID=_CHAT_ID), "Wait for the worker", *command
    )

    # The caller gets its turn back while the command is still running.
    assert started.returncode == 0, started.stderr
    task_dir = _task_dir_from(started.stdout, tmp_path)
    assert not (task_dir / "exit_code").exists()

    [(path, body)] = _wait_for_posts(fake_chat_app, 1)
    assert path == f"/api/chats/{_CHAT_ID}/message"
    report = body["message"]
    assert report.startswith(f"<{run_in_background.BACKGROUND_TASK_REPORT_TAG}>")
    assert "<summary>Wait for the worker (exit code 3)</summary>" in report
    assert "Exit code: 3" in report
    assert "the report" in report
    assert "a note" in report
    assert (task_dir / "exit_code").read_text().strip() == "3"
    assert "the report" in (task_dir / "output.log").read_text()


@pytest.mark.usefixtures("fake_mngr")
def test_the_report_arrives_after_the_command_deletes_the_venv_the_runner_runs_from(
    fake_chat_app: Any, tmp_path: Path
) -> None:
    """An update apply gives the workspace a new venv and deletes the old one, which a runner
    started by the old venv's ``python3`` (first on the agent's PATH) is still running on."""
    real_python = os.path.realpath(sys.executable)
    old_venv_bin = tmp_path / "old-venv" / "bin"
    old_venv_bin.mkdir(parents=True)
    (old_venv_bin / "python3").symlink_to(real_python)
    other_bin = tmp_path / "other-bin"
    other_bin.mkdir()
    (other_bin / "python3").symlink_to(real_python)
    env = _agent_env(
        MNGR_AGENT_ID=_CHAT_ID,
        PATH=os.pathsep.join([str(old_venv_bin), str(other_bin), os.environ["PATH"]]),
    )
    replace_the_venv = _python_command(
        f"import shutil; shutil.rmtree({str(old_venv_bin.parent)!r})"
    )

    started = _start_runner(
        tmp_path,
        env,
        "Apply the update",
        *replace_the_venv,
        python=str(old_venv_bin / "python3"),
    )

    assert started.returncode == 0, started.stderr
    [(path, body)] = _wait_for_posts(fake_chat_app, 1)
    assert not old_venv_bin.exists()
    assert path == f"/api/chats/{_CHAT_ID}/message"
    assert "<summary>Apply the update (finished)</summary>" in body["message"]


@pytest.mark.usefixtures("fake_mngr")
def test_the_chat_app_stamped_chat_id_wins_over_the_agent_id(
    fake_chat_app: Any, tmp_path: Path
) -> None:
    chat_id = "agent-fedcba9876543210fedcba9876543210"

    started = _start_runner(
        tmp_path,
        _agent_env(MINDS_CHAT_ID=chat_id, MNGR_AGENT_ID=_CHAT_ID),
        "Say hello",
        *_python_command("print('hello')"),
    )

    assert started.returncode == 0, started.stderr
    [(path, body)] = _wait_for_posts(fake_chat_app, 1)
    assert path == f"/api/chats/{chat_id}/message"
    assert "<summary>Say hello (finished)</summary>" in body["message"]


@pytest.mark.usefixtures("fake_mngr")
def test_the_report_still_arrives_after_the_callers_whole_process_group_is_killed(
    fake_chat_app: Any, tmp_path: Path
) -> None:
    """A harness may kill everything a tool call started once the call is over; the run must
    not be part of that group."""
    command = _python_command("import time; time.sleep(1); print('survived')")
    caller = subprocess.Popen(
        [
            "sh",
            "-c",
            f"{shlex.join(_runner_argv('Outlive the caller', *command))}; sleep 60",
        ],
        cwd=tmp_path,
        env=_agent_env(MNGR_AGENT_ID=_CHAT_ID),
        stdout=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    assert caller.stdout is not None
    assert caller.stdout.readline().startswith("Started ")

    os.killpg(caller.pid, signal.SIGKILL)
    caller.wait(timeout=10)
    caller.stdout.close()

    [(_, body)] = _wait_for_posts(fake_chat_app, 1)
    assert "survived" in body["message"]


def _kill_processes_tagged_with_agent_id(agent_id: str) -> None:
    """What ``mngr stop`` does to an agent's processes: kill every one whose environment
    carries ``MNGR_AGENT_ID=<agent_id>``, wherever it was reparented to."""
    marker = f"MNGR_AGENT_ID={agent_id}".encode()
    for environ_path in Path("/proc").glob("[0-9]*/environ"):
        pid = int(environ_path.parent.name)
        if pid == os.getpid():
            continue
        try:
            records = environ_path.read_bytes().split(b"\0")
        except OSError:
            # A process that exited mid-scan, or one of another user's.
            continue
        if marker in records:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)


def _start_until_running(
    tmp_path: Path, env: dict[str, str], description: str
) -> Path:
    """Start a command that prints the agent id it was given and then waits; answer its task directory once it
    runs."""
    command = _python_command(
        "import os, time; print('agent', os.environ.get('MNGR_AGENT_ID'), flush=True); time.sleep(60)"
    )
    started = _start_runner(tmp_path, env, description, *command)
    assert started.returncode == 0, started.stderr
    task_dir = _task_dir_from(started.stdout, tmp_path)
    output_log = task_dir / "output.log"
    _wait_until(
        lambda: "agent" in (output_log.read_text() if output_log.exists() else ""),
        "the command never started",
    )
    return task_dir


@contextlib.contextmanager
def _running_agent(env: dict[str, str]) -> Any:
    """A process standing in for a chat's running agent: one of its own, carrying ``env``'s ids."""
    agent = subprocess.Popen(["sleep", "60"], env=env, start_new_session=True)
    try:
        yield agent
    finally:
        agent.kill()
        agent.wait()


_HELD_DELIVERY_DEADLINE_SECONDS = (
    run_in_background.WAITER_REARM_SETTLE_SECONDS
    + run_in_background.HELD_REPORT_POLL_SECONDS
    + _DELIVERY_DEADLINE_SECONDS
)


@pytest.mark.skipif(
    not Path("/proc/self/environ").exists(),
    reason="needs Linux's /proc/<pid>/environ, which mngr's stop scans",
)
@pytest.mark.usefixtures("fake_mngr")
def test_a_stop_of_the_callers_agent_holds_its_report_until_the_chat_runs_again(
    fake_chat_app: Any, tmp_path: Path
) -> None:
    """A Stop of the chat, or a stop to free memory, ends the agent with mngr, which kills every process tagged
    with the agent's id: the command is the agent's work and ends with it. Sending the report then would start
    the stopped chat again, so the runner survives to hold it, and delivers it once the chat runs again."""
    # An id of its own, so the kill below reaches no other run's processes.
    agent_id = f"agent-{secrets.token_hex(16)}"
    task_dir = _start_until_running(
        tmp_path, _agent_env(MNGR_AGENT_ID=agent_id), "Outlive a stop"
    )

    _kill_processes_tagged_with_agent_id(agent_id)

    runner_log = task_dir / "runner.log"
    deadline = time.monotonic() + _HELD_DELIVERY_DEADLINE_SECONDS
    while "Holding the report" not in runner_log.read_text():
        assert time.monotonic() < deadline, "the runner never held the report"
        time.sleep(0.1)
    assert fake_chat_app.posted == []

    with _running_agent(_agent_env(MNGR_AGENT_ID=agent_id)):
        [(_, body)] = _wait_for_posts(
            fake_chat_app, 1, _HELD_DELIVERY_DEADLINE_SECONDS
        )
    assert "<summary>Outlive a stop (killed by signal 9)</summary>" in body["message"]
    assert f"agent {agent_id}" in body["message"]


@pytest.mark.skipif(
    not Path("/proc/self/environ").exists(),
    reason="needs Linux's /proc/<pid>/environ, which mngr's stop scans",
)
@pytest.mark.usefixtures("fake_mngr")
def test_a_report_whose_chat_moved_to_another_agent_is_delivered_without_waiting(
    fake_chat_app: Any, tmp_path: Path
) -> None:
    """A handoff retires the caller's agent with a stop while the chat runs on in its next agent: the chat is
    running, so the report goes to it at once."""
    chat_id = f"chat-{secrets.token_hex(8)}"
    retired_id = f"agent-{secrets.token_hex(16)}"
    task_dir = _start_until_running(
        tmp_path,
        _agent_env(MNGR_AGENT_ID=retired_id, MINDS_CHAT_ID=chat_id),
        "Outlive a handoff",
    )

    with _running_agent(
        _agent_env(MNGR_AGENT_ID=f"agent-{secrets.token_hex(16)}", MINDS_CHAT_ID=chat_id)
    ):
        _kill_processes_tagged_with_agent_id(retired_id)
        [(path, body)] = _wait_for_posts(
            fake_chat_app,
            1,
            run_in_background.WAITER_REARM_SETTLE_SECONDS + _DELIVERY_DEADLINE_SECONDS,
        )

    assert path == f"/api/chats/{chat_id}/message"
    assert "<summary>Outlive a handoff (killed by signal 9)</summary>" in body["message"]
    assert "Holding the report" not in (task_dir / "runner.log").read_text()


@pytest.mark.skipif(
    not Path("/proc/self/environ").exists(),
    reason="needs Linux's /proc/<pid>/environ, which tells a running chat from a stopped one",
)
@pytest.mark.usefixtures("fake_mngr")
def test_a_report_for_a_chat_the_chat_app_lists_as_stopped_waits_until_it_is_not(
    fake_chat_app: Any, tmp_path: Path
) -> None:
    listing_path = "/api/agents?tracked=true"
    fake_chat_app.get_answers[listing_path] = (
        200,
        {"agents": [{"chat_id": _CHAT_ID, "state": "STOPPED"}]},
    )

    started = _start_runner(
        tmp_path,
        _agent_env(MNGR_AGENT_ID=_CHAT_ID),
        "Say hello",
        *_python_command("print('hello')"),
    )

    assert started.returncode == 0, started.stderr
    runner_log = _task_dir_from(started.stdout, tmp_path) / "runner.log"
    _wait_until(
        lambda: "Holding the report" in runner_log.read_text(),
        "the runner never held the report",
    )
    assert fake_chat_app.posted == []
    fake_chat_app.get_answers[listing_path] = (
        200,
        {"agents": [{"chat_id": _CHAT_ID, "state": "RUNNING"}]},
    )
    [(_, body)] = _wait_for_posts(
        fake_chat_app, 1, _HELD_DELIVERY_DEADLINE_SECONDS
    )
    assert "<summary>Say hello (finished)</summary>" in body["message"]


@pytest.mark.usefixtures("fake_mngr")
def test_a_reused_task_dir_shows_no_exit_code_until_the_new_command_exits(
    fake_chat_app: Any, tmp_path: Path
) -> None:
    task_dir = tmp_path / "reused-task"
    task_dir.mkdir()
    (task_dir / "exit_code").write_text("0\n")

    started = _start_runner(
        tmp_path,
        _agent_env(MNGR_AGENT_ID=_CHAT_ID),
        "Run again",
        *_python_command("import sys, time; time.sleep(1); sys.exit(5)"),
        options=("--task-dir", str(task_dir)),
    )

    assert started.returncode == 0, started.stderr
    assert not (task_dir / "exit_code").exists()
    _wait_for_posts(fake_chat_app, 1)
    assert (task_dir / "exit_code").read_text().strip() == "5"


def test_a_caller_that_is_not_an_agent_is_refused_before_anything_starts(
    tmp_path: Path,
) -> None:
    started = _start_runner(
        tmp_path, _agent_env(), "Say hello", *_python_command("print('hello')")
    )

    assert started.returncode == run_in_background.EXIT_USAGE
    assert "MNGR_AGENT_ID" in started.stderr
    # No task directory: the refusal comes before anything is started.
    assert not (tmp_path / "data").exists()


def test_help_is_shown_without_a_command_while_a_missing_command_is_named(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as help_exit:
        run_in_background.main(_SCRIPT, ["--help"])
    assert help_exit.value.code == 0
    assert "--description" in capsys.readouterr().out

    with pytest.raises(SystemExit) as usage_exit:
        run_in_background.main(_SCRIPT, ["--description", "Say hello", "echo", "hello"])
    assert usage_exit.value.code == 2
    assert "put the command after a `--`" in capsys.readouterr().err


def test_a_tree_without_the_chat_messenger_delivers_through_mngr_message(
    tmp_path: Path,
) -> None:
    """A workspace older than message_chat.py (an update-self run stages this script into one)."""
    message_file = tmp_path / "message.md"

    argv = run_in_background.messenger_argv(tmp_path, _CHAT_ID, message_file)

    assert argv == [
        "mngr",
        "message",
        _CHAT_ID,
        "--start",
        "--message-file",
        str(message_file),
    ]
    assert_mngr_argv_valid(argv)


class _SleepClock:
    """A clock that moves only when the code under test sleeps."""

    def __init__(self) -> None:
        self.now = 0.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def _deliver(exit_codes: list[int]) -> tuple[bool, int, _SleepClock]:
    """Run ``deliver_report`` against a messenger answering ``exit_codes`` in turn (the last one
    repeating); whether it delivered, how many sends it made, and the clock it slept on."""
    clock = _SleepClock()
    attempts: list[list[str]] = []

    def run(argv: list[str]) -> int:
        attempts.append(argv)
        return exit_codes[min(len(attempts), len(exit_codes)) - 1]

    is_delivered = run_in_background.deliver_report(
        lambda: ["messenger"], run=run, sleep=clock.sleep, clock=clock
    )
    return is_delivered, len(attempts), clock


def test_each_send_names_the_messenger_afresh() -> None:
    """A report can wait hours to land, and an update applied meanwhile deletes the interpreter
    an earlier send named."""
    clock = _SleepClock()
    messengers = iter([["the-old-venvs-python3"], ["python3"]])
    sent: list[list[str]] = []

    def run(argv: list[str]) -> int:
        sent.append(argv)
        return run_in_background.EXIT_DELIVERED if argv == ["python3"] else 1

    is_delivered = run_in_background.deliver_report(
        lambda: next(messengers), run=run, sleep=clock.sleep, clock=clock
    )

    assert is_delivered
    assert sent == [["the-old-venvs-python3"], ["python3"]]


@pytest.mark.parametrize(
    "exit_code",
    [
        run_in_background.EXIT_DELIVERED,
        # Delivered, but the agent's input is blocked on a dialog: the text is in, so no resend.
        run_in_background.EXIT_DELIVERED_BUT_BLOCKED,
    ],
)
def test_a_landed_send_is_never_repeated(exit_code: int) -> None:
    is_delivered, attempts, clock = _deliver([exit_code])

    assert is_delivered
    assert attempts == 1
    assert clock.slept == []


def test_a_failed_send_is_retried_with_a_growing_wait_until_it_lands() -> None:
    initial = run_in_background.DELIVERY_RETRY_INITIAL_SECONDS

    is_delivered, attempts, clock = _deliver(
        [1, 1, 1, run_in_background.EXIT_DELIVERED]
    )

    assert is_delivered
    assert attempts == 4
    assert clock.slept == [initial, initial * 2, initial * 4]


def test_a_gone_chat_ends_the_retries_at_once() -> None:
    is_delivered, attempts, clock = _deliver([1, run_in_background.EXIT_CHAT_GONE])

    assert not is_delivered
    assert attempts == 2
    assert clock.slept == [run_in_background.DELIVERY_RETRY_INITIAL_SECONDS]


def test_a_send_that_keeps_failing_is_retried_for_hours_at_a_capped_interval_then_given_up() -> (
    None
):
    """A worker shed for memory refuses its reports until its lead restarts it, which can take
    far longer than a mid-handoff refusal."""
    is_delivered, attempts, clock = _deliver([1])

    assert not is_delivered
    assert max(clock.slept) == run_in_background.DELIVERY_RETRY_MAX_INTERVAL_SECONDS
    # It gave up because one more wait would cross the budget, not before.
    assert clock.now <= run_in_background.DELIVERY_GIVE_UP_AFTER_SECONDS
    assert (
        clock.now + run_in_background.DELIVERY_RETRY_MAX_INTERVAL_SECONDS
        > run_in_background.DELIVERY_GIVE_UP_AFTER_SECONDS
    )
    assert attempts == len(clock.slept) + 1


@pytest.mark.usefixtures("fake_mngr")
def test_a_report_for_a_chat_that_no_longer_exists_is_given_up_on_the_first_send(
    fake_chat_app: Any, tmp_path: Path
) -> None:
    """The chat app does not know the chat and mngr has no agent by its id (the fake mngr sends
    nothing and exits 0), so the real messenger answers "gone" and the runner stops."""
    fake_chat_app.answers = [(404, {"detail": "Chat not found"})]

    started = _start_runner(
        tmp_path,
        _agent_env(MNGR_AGENT_ID=_CHAT_ID),
        "Report to nobody",
        *_python_command("print('done')"),
    )

    assert started.returncode == 0, started.stderr
    runner_log = _task_dir_from(started.stdout, tmp_path) / "runner.log"
    # The messenger's own 404 window runs first, in real time.
    deadline = time.monotonic() + _DELIVERY_DEADLINE_SECONDS + 10
    while "Gave up delivering" not in (
        runner_log.read_text() if runner_log.exists() else ""
    ):
        assert time.monotonic() < deadline, "the runner never gave up"
        time.sleep(0.2)
    log = runner_log.read_text()
    assert "Delivery attempt 1: the chat no longer exists" in log
    assert "retrying" not in log


def test_the_runners_band_is_oom_prioritys_user_service_band() -> None:
    assert run_in_background.RUNNER_OOM_SCORE_ADJ == bands.USER_SERVICE


@pytest.mark.parametrize(
    ("inherited", "expected"),
    [
        (bands.AGENT_SUBPROCESS, run_in_background.RUNNER_OOM_SCORE_ADJ),
        # Started from something more protected than a user service (a built-in service, say),
        # the runner keeps that protection rather than giving it up.
        (25, 25),
    ],
)
def test_the_runner_only_ever_lowers_its_own_band(
    tmp_path: Path, inherited: int, expected: int
) -> None:
    oom_score_adj = tmp_path / "oom_score_adj"
    oom_score_adj.write_text(f"{inherited}\n")

    run_in_background.move_to_runner_oom_band(oom_score_adj)

    assert int(oom_score_adj.read_text()) == expected


_NEEDS_OOM_SCORE_ADJ = pytest.mark.skipif(
    not run_in_background.OWN_OOM_SCORE_ADJ_PATH.exists(),
    reason="needs Linux's /proc/<pid>/oom_score_adj",
)


def _start_runner_from_the_agent_subprocess_band(
    cwd: Path, description: str, *command: str, options: tuple[str, ...] = ()
) -> subprocess.CompletedProcess[str]:
    """Run the script as an agent's Bash tool call does, from the most-expendable band."""
    runner = shlex.join(_runner_argv(description, *command, options=options))
    return subprocess.run(
        [
            "sh",
            "-c",
            f"echo {bands.AGENT_SUBPROCESS} > /proc/self/oom_score_adj && exec {runner}",
        ],
        cwd=cwd,
        env=_agent_env(MNGR_AGENT_ID=_CHAT_ID),
        capture_output=True,
        text=True,
        check=False,
    )


@_NEEDS_OOM_SCORE_ADJ
@pytest.mark.usefixtures("fake_mngr")
def test_the_runner_moves_below_the_agents_while_its_command_keeps_the_callers_band(
    fake_chat_app: Any, tmp_path: Path
) -> None:
    """The caller is an agent's Bash tool call, tagged most-expendable; the command it started
    stays there, and only the runner, which the report depends on, moves down."""
    # Reads its own band and, once the runner has moved, its parent's (the runner's).
    command = _python_command(
        "import os, time\n"
        "parent = f'/proc/{os.getppid()}/oom_score_adj'\n"
        "deadline = time.monotonic() + 5\n"
        f"while int(open(parent).read()) == {bands.AGENT_SUBPROCESS} and time.monotonic() < deadline:\n"
        "    time.sleep(0.05)\n"
        "print('command', open('/proc/self/oom_score_adj').read().strip())\n"
        "print('runner', open(parent).read().strip())\n"
    )

    started = _start_runner_from_the_agent_subprocess_band(
        tmp_path, "Check the bands", *command
    )

    assert started.returncode == 0, started.stderr
    [(_, body)] = _wait_for_posts(fake_chat_app, 1)
    assert f"command {bands.AGENT_SUBPROCESS}" in body["message"]
    assert f"runner {run_in_background.RUNNER_OOM_SCORE_ADJ}" in body["message"]


@_NEEDS_OOM_SCORE_ADJ
@pytest.mark.usefixtures("fake_mngr")
def test_a_waiter_runs_in_the_runners_band_not_the_callers(
    fake_chat_app: Any, tmp_path: Path
) -> None:
    """A lead's wait on its worker holds next to no memory; in the caller's most-expendable band
    a shed would lose the lead's only signal that the worker is done."""
    command = _python_command(
        "print('command', open('/proc/self/oom_score_adj').read().strip())"
    )

    started = _start_runner_from_the_agent_subprocess_band(
        tmp_path, "Wait for the worker", *command, options=("--waiter",)
    )

    assert started.returncode == 0, started.stderr
    [(_, body)] = _wait_for_posts(fake_chat_app, 1)
    assert f"command {run_in_background.RUNNER_OOM_SCORE_ADJ}" in body["message"]


# Ends itself with SIGTERM, as a shed does, the first time it runs, and finishes the next.
_SHED_ONCE_SOURCE = (
    "import os, pathlib, signal\n"
    "runs = pathlib.Path('runs')\n"
    "runs.write_text(runs.read_text() + 'x' if runs.exists() else 'x')\n"
    "if len(runs.read_text()) == 1:\n"
    "    os.kill(os.getpid(), signal.SIGTERM)\n"
    "print('the worker reported')\n"
)
_REARM_DEADLINE_SECONDS = run_in_background.WAITER_REARM_SETTLE_SECONDS + 10
_NEEDS_PROC_ENVIRON = pytest.mark.skipif(
    not Path("/proc/self/environ").exists(),
    reason="needs Linux's /proc/<pid>/environ, which tells a running agent from a stopped one",
)


@_NEEDS_PROC_ENVIRON
@pytest.mark.usefixtures("fake_mngr")
def test_a_shed_waiter_is_started_again_while_its_agent_still_runs(
    fake_chat_app: Any, tmp_path: Path
) -> None:
    agent_id = f"agent-{secrets.token_hex(16)}"
    # Stands in for the agent: a process of its own carrying the agent's id.
    agent = subprocess.Popen(
        ["sleep", "60"], env=_agent_env(MNGR_AGENT_ID=agent_id), start_new_session=True
    )
    try:
        started = _start_runner(
            tmp_path,
            _agent_env(MNGR_AGENT_ID=agent_id),
            "Wait for the worker",
            *_python_command(_SHED_ONCE_SOURCE),
            options=("--waiter",),
        )
        assert started.returncode == 0, started.stderr

        [(_, body)] = _wait_for_posts(fake_chat_app, 1, _REARM_DEADLINE_SECONDS)
    finally:
        agent.kill()
        agent.wait()

    assert "<summary>Wait for the worker (finished)</summary>" in body["message"]
    assert "started it again (1 of 3)" in body["message"]
    assert "the worker reported" in body["message"]


@_NEEDS_PROC_ENVIRON
@pytest.mark.usefixtures("fake_mngr")
def test_a_waiter_ended_with_its_stopped_agent_is_not_restarted_and_reported_once_it_runs(
    fake_chat_app: Any, tmp_path: Path
) -> None:
    # No process outside the run carries this id: the agent is stopped.
    agent_id = f"agent-{secrets.token_hex(16)}"
    started = _start_runner(
        tmp_path,
        _agent_env(MNGR_AGENT_ID=agent_id),
        "Wait for the worker",
        *_python_command(_SHED_ONCE_SOURCE),
        options=("--waiter",),
    )
    assert started.returncode == 0, started.stderr
    runner_log = _task_dir_from(started.stdout, tmp_path) / "runner.log"
    deadline = time.monotonic() + _HELD_DELIVERY_DEADLINE_SECONDS
    while "Holding the report" not in runner_log.read_text():
        assert time.monotonic() < deadline, "the runner never held the report"
        time.sleep(0.1)
    assert fake_chat_app.posted == []

    with _running_agent(_agent_env(MNGR_AGENT_ID=agent_id)):
        [(_, body)] = _wait_for_posts(
            fake_chat_app, 1, _HELD_DELIVERY_DEADLINE_SECONDS
        )
    assert (
        "<summary>Wait for the worker (killed by signal 15)</summary>"
        in body["message"]
    )
    assert "started it again" not in body["message"]


def _fake_process(
    proc_dir: Path,
    pid: int,
    session: int,
    environ: dict[str, str],
    argv: list[str],
    comm: str,
) -> None:
    entry = proc_dir / str(pid)
    entry.mkdir()
    (entry / "environ").write_bytes(
        b"".join(f"{key}={value}\0".encode() for key, value in environ.items())
    )
    (entry / "cmdline").write_bytes(b"".join(f"{word}\0".encode() for word in argv))
    (entry / "comm").write_text(f"{comm}\n")
    (entry / "stat").write_text(f"{pid} ({comm}) S 1 {session} {session} 0 -1\n")


_CHAT = "chat-7a1c"
_RUNNER_ARGV = [sys.executable, str(_SCRIPT), "--foreground", "--chat-id", _CHAT, "--", "sleep", "60"]


_AGENT_IDS = {"MINDS_CHAT_ID": _CHAT, "MNGR_AGENT_ID": "agent-a"}


@pytest.mark.parametrize(
    ("environ", "session_argv", "comm", "is_running"),
    [
        (_AGENT_IDS, ["claude"], "claude", True),
        # An agent that is its own chat, as a worker is.
        ({"MNGR_AGENT_ID": _CHAT}, ["claude"], "claude", True),
        ({"MINDS_CHAT_ID": "chat-other", "MNGR_AGENT_ID": "agent-b"}, ["claude"], "claude", False),
        # A runner keeps the chat's id but drops the agent's: it is not the agent.
        ({"MINDS_CHAT_ID": _CHAT}, ["claude"], "python3", False),
        # A command a runner runs carries both, in the runner's session: it is not the agent either.
        (_AGENT_IDS, _RUNNER_ARGV, "python3", False),
        (_AGENT_IDS, ["claude"], run_in_background.TMUX_SERVER_COMM, False),
    ],
    ids=["chat-agent", "own-chat-agent", "other-chat", "runner", "runners-command", "tmux-server"],
)
def test_only_a_process_of_the_chats_agent_counts_as_the_chat_running(
    tmp_path: Path,
    environ: dict[str, str],
    session_argv: list[str],
    comm: str,
    is_running: bool,
) -> None:
    session_leader, process = 700, 701
    _fake_process(tmp_path, session_leader, session_leader, {}, session_argv, "leader")
    _fake_process(tmp_path, process, session_leader, environ, ["child"], comm)

    assert run_in_background.is_chat_running(_CHAT, tmp_path) is is_running


def test_a_held_report_is_looked_at_again_until_its_chat_runs() -> None:
    answers = iter([True, True, True, False])
    slept: list[float] = []

    assert run_in_background.hold_while_chat_is_stopped(
        lambda: next(answers), sleep=slept.append, clock=lambda: sum(slept)
    )
    assert slept == [run_in_background.HELD_REPORT_POLL_SECONDS] * 3


def test_a_report_held_past_the_delivery_budget_is_given_up() -> None:
    slept: list[float] = []

    assert not run_in_background.hold_while_chat_is_stopped(
        lambda: True, sleep=slept.append, clock=lambda: sum(slept)
    )
    assert sum(slept) <= run_in_background.DELIVERY_GIVE_UP_AFTER_SECONDS
    assert (
        sum(slept) + run_in_background.HELD_REPORT_POLL_SECONDS
        > run_in_background.DELIVERY_GIVE_UP_AFTER_SECONDS
    )


@pytest.mark.parametrize(
    ("comm", "is_running"),
    [("claude\n", True), (f"{run_in_background.TMUX_SERVER_COMM}\n", False)],
    ids=["agent-process", "tmux-server"],
)
def test_only_a_process_mngr_stop_would_kill_counts_as_the_running_agent(
    tmp_path: Path, comm: str, is_running: bool
) -> None:
    """``mngr stop`` leaves the shared tmux server running even when it carries the agent's id,
    so a server carrying it does not make a stopped agent read as running."""
    agent_id = f"agent-{secrets.token_hex(16)}"
    # A real process outside this test's process group, whose /proc entry the fake one stands in for.
    other_group = subprocess.Popen(["sleep", "60"], start_new_session=True)
    try:
        entry = tmp_path / str(other_group.pid)
        entry.mkdir()
        (entry / "environ").write_bytes(
            f"HOME=/home/user\0{run_in_background.AGENT_ID_ENV}={agent_id}\0".encode()
        )
        (entry / "comm").write_text(comm)

        assert run_in_background.is_agent_running(agent_id, tmp_path) is is_running
    finally:
        other_group.kill()
        other_group.wait()


class _ScriptedRuns:
    """Stands in for running the command: returns the scripted exit statuses in turn."""

    def __init__(self, returncodes: list[int]) -> None:
        self.returncodes = returncodes
        self.calls: list[dict[str, bool]] = []

    def __call__(
        self,
        command: list[str],
        output_path: Path,
        environ: dict[str, str],
        is_waiter: bool = False,
        is_appending: bool = False,
    ) -> int:
        self.calls.append({"is_waiter": is_waiter, "is_appending": is_appending})
        return self.returncodes[len(self.calls) - 1]


def _run_scripted(
    tmp_path: Path, returncodes: list[int], is_waiter: bool, is_caller_running: bool
) -> tuple[int, _ScriptedRuns]:
    runs = _ScriptedRuns(returncodes)
    returncode = run_in_background.run_command_rearming_a_waiter(
        ["wait"],
        tmp_path / "output.log",
        {"MNGR_AGENT_ID": _CHAT_ID},
        is_waiter,
        run=runs,
        is_caller_running=lambda _agent_id: is_caller_running,
        sleep=lambda _seconds: None,
    )
    return returncode, runs


@pytest.mark.parametrize("signal_exit", [-15, -9, 143, 137])
def test_a_waiter_a_signal_ends_is_rerun_until_it_finishes(
    tmp_path: Path, signal_exit: int
) -> None:
    returncode, runs = _run_scripted(
        tmp_path, [signal_exit, signal_exit, 0], is_waiter=True, is_caller_running=True
    )

    assert returncode == 0
    assert [call["is_appending"] for call in runs.calls] == [False, True, True]
    assert (tmp_path / "output.log").read_text().count("started it again") == 2


def test_a_waiter_is_rerun_a_bounded_number_of_times(tmp_path: Path) -> None:
    returncode, runs = _run_scripted(
        tmp_path, [143] * 10, is_waiter=True, is_caller_running=True
    )

    assert returncode == 143
    assert len(runs.calls) == run_in_background.WAITER_MAX_REARMS + 1


@pytest.mark.parametrize(
    ("returncode_run", "is_waiter", "is_caller_running"),
    [
        # Not a waiter: a shed is reported like any other exit.
        (143, False, True),
        # The agent is stopped: its stop ended the waiter.
        (143, True, False),
        # It failed on its own, not from a signal.
        (1, True, True),
    ],
    ids=["not-a-waiter", "agent-stopped", "not-a-signal"],
)
def test_a_command_is_not_rerun_unless_a_signal_ended_a_waiter_whose_agent_runs(
    tmp_path: Path, returncode_run: int, is_waiter: bool, is_caller_running: bool
) -> None:
    returncode, runs = _run_scripted(
        tmp_path, [returncode_run, 0], is_waiter, is_caller_running
    )

    assert returncode == returncode_run
    assert len(runs.calls) == 1


@pytest.mark.parametrize(
    ("returncode", "status"),
    [(0, "finished"), (76, "exit code 76"), (-9, "killed by signal 9")],
)
def test_the_summary_says_how_the_command_ended(returncode: int, status: str) -> None:
    report = run_in_background.compose_report(
        description="Wait for the worker",
        command=["uv", "run", "thing"],
        returncode=returncode,
        output="",
        output_path=Path("data/.tasks/run-in-background/x/output.log"),
    )

    assert f"<summary>Wait for the worker ({status})</summary>" in report
    assert f"Exit code: {returncode}" in report


def test_long_output_keeps_its_start_and_end_and_points_at_the_full_file() -> None:
    """A worker report's frontmatter is at the start of ``await``'s output, and its result at the end."""
    output = (
        "---\ntype: status\nname: done\n---\n"
        + "x" * run_in_background.MAX_INLINE_HEAD_CHARS
        + "middle line\n"
        + "x" * run_in_background.MAX_INLINE_OUTPUT_CHARS
        + "\nlast line\n"
    )
    output_path = Path("data/.tasks/run-in-background/x/output.log")

    report = run_in_background.compose_report(
        description="Build",
        command=["make"],
        returncode=0,
        output=output,
        output_path=output_path,
    )

    assert "<output>\n---\ntype: status\nname: done\n---\n" in report
    assert "last line" in report
    assert "middle line" not in report
    assert f"omitted; the whole output is in {output_path}" in report
    assert len(report) < run_in_background.MAX_INLINE_OUTPUT_CHARS + 2000


def _wait_until(condition: Any, what: str) -> None:
    deadline = time.monotonic() + _DELIVERY_DEADLINE_SECONDS
    while not condition():
        assert time.monotonic() < deadline, what
        time.sleep(0.1)


def _marker_gone(root: Path, chat_id: str) -> bool:
    chat_dir = markers.chat_dir(root, chat_id)
    return not chat_dir.is_dir() or not any(chat_dir.iterdir())


@pytest.mark.usefixtures("fake_mngr")
def test_the_chat_is_busy_from_before_the_caller_returns_until_the_report_lands(
    fake_chat_app: Any, background_task_markers: Path, tmp_path: Path
) -> None:
    command = _python_command("import time; time.sleep(2)")

    started = _start_runner(
        tmp_path, _agent_env(MNGR_AGENT_ID=_CHAT_ID), "Build  the\nsite", *command
    )

    assert started.returncode == 0, started.stderr
    [task] = markers.list_live_tasks(background_task_markers, _CHAT_ID)
    assert task.source == TaskSource.RUN_IN_BACKGROUND
    assert task.id == f"{_task_dir_from(started.stdout, tmp_path).name}-{task.pid}"
    assert task.description == "Build the site"
    _wait_for_posts(fake_chat_app, 1)
    _wait_until(
        lambda: _marker_gone(background_task_markers, _CHAT_ID),
        "the marker outlived the delivered report",
    )


@pytest.mark.usefixtures("fake_mngr")
def test_a_named_chat_carries_the_wait_and_gets_the_report(
    fake_chat_app: Any, background_task_markers: Path, tmp_path: Path
) -> None:
    worker_chat_id = "agent-fedcba9876543210fedcba9876543210"

    started = _start_runner(
        tmp_path,
        _agent_env(MNGR_AGENT_ID=_CHAT_ID),
        "Wait for the worker",
        *_python_command("import time; time.sleep(2)"),
        options=("--chat-id", worker_chat_id),
    )

    assert started.returncode == 0, started.stderr
    assert markers.is_busy(background_task_markers, worker_chat_id)
    assert not markers.is_busy(background_task_markers, _CHAT_ID)
    [(path, _)] = _wait_for_posts(fake_chat_app, 1)
    assert path == f"/api/chats/{worker_chat_id}/message"


@pytest.mark.usefixtures("fake_mngr")
def test_a_report_given_up_on_takes_its_marker_with_it(
    fake_chat_app: Any, background_task_markers: Path, tmp_path: Path
) -> None:
    # The chat app does not know the chat and mngr has no agent by its id, so it is gone and the
    # runner gives up on the first send.
    fake_chat_app.answers = [(404, {"detail": "no such chat"})]

    started = _start_runner(
        tmp_path,
        _agent_env(MNGR_AGENT_ID=_CHAT_ID),
        "Say hello",
        *_python_command("print('hello')"),
    )

    assert started.returncode == 0, started.stderr
    runner_log = _task_dir_from(started.stdout, tmp_path) / "runner.log"
    _wait_until(lambda: "Gave up" in runner_log.read_text(), "the runner never gave up")
    _wait_until(
        lambda: _marker_gone(background_task_markers, _CHAT_ID),
        "the marker outlived the given-up report",
    )


def test_a_killed_runner_leaves_a_marker_no_reader_counts(
    background_task_markers: Path, tmp_path: Path
) -> None:
    """What the memory shedder does: the runner dies with no chance to remove its marker."""
    started = _start_runner(
        tmp_path, _agent_env(MNGR_AGENT_ID=_CHAT_ID), "Wait a while", "sleep", "60"
    )
    assert started.returncode == 0, started.stderr
    [task] = markers.list_live_tasks(background_task_markers, _CHAT_ID)

    # The runner leads a session of its own, with its command in it.
    os.killpg(task.pid, signal.SIGKILL)

    _wait_until(
        lambda: not markers.is_busy(background_task_markers, _CHAT_ID),
        "a dead runner's marker still counts",
    )


@pytest.mark.usefixtures("fake_mngr")
def test_keeping_the_host_awake_touches_the_callers_activity_file_while_the_command_runs(
    fake_chat_app: Any, tmp_path: Path
) -> None:
    state_dir = tmp_path / "agent-state"
    activity_file = state_dir / "activity" / "agent"

    started = _start_runner(
        tmp_path,
        _agent_env(MNGR_AGENT_ID=_CHAT_ID, MNGR_AGENT_STATE_DIR=str(state_dir)),
        "Stay up",
        *_python_command("import time; time.sleep(2)"),
        options=("--keep-host-awake",),
    )

    assert started.returncode == 0, started.stderr
    # The runner creates the file before it writes it, so its existence alone can be read empty.
    _wait_until(
        lambda: activity_file.exists() and activity_file.read_text() != "",
        "the activity file was never touched",
    )
    assert json.loads(activity_file.read_text())["source"] == "run_in_background"
    _wait_for_posts(fake_chat_app, 1)


@pytest.mark.usefixtures("fake_mngr")
def test_without_the_flag_the_activity_file_is_left_alone(
    fake_chat_app: Any, tmp_path: Path
) -> None:
    state_dir = tmp_path / "agent-state"

    started = _start_runner(
        tmp_path,
        _agent_env(MNGR_AGENT_ID=_CHAT_ID, MNGR_AGENT_STATE_DIR=str(state_dir)),
        "Stay up",
        *_python_command("print('done')"),
    )

    assert started.returncode == 0, started.stderr
    _wait_for_posts(fake_chat_app, 1)
    assert not (state_dir / "activity" / "agent").exists()


def test_the_runners_marker_is_where_and_what_the_reader_expects(
    background_task_markers: Path,
) -> None:
    """The runner keeps its own copy of the marker layout; the reader must find what it writes."""
    chat_id = "agent-with/odd chars"
    task_id = "20261008T100000Z-abc123"
    path = run_in_background.marker_path(os.environ, chat_id, task_id)
    run_in_background.write_marker(
        path, task_id, "Build the site", ["npm", "run", "build -- --watch"], os.getpid()
    )

    [task] = markers.list_live_tasks(background_task_markers, chat_id)
    assert path == markers.chat_dir(background_task_markers, chat_id) / task.file_name
    assert (task.source, task.id, task.description, task.command, task.pid) == (
        TaskSource.RUN_IN_BACKGROUND,
        task_id,
        "Build the site",
        "npm run 'build -- --watch'",
        os.getpid(),
    )
    assert run_in_background.MARKER_ROOT_ENV == markers.MARKER_ROOT_ENV
    assert run_in_background.DEFAULT_MARKER_ROOT == markers.DEFAULT_MARKER_ROOT


@pytest.mark.usefixtures("fake_mngr")
def test_two_runs_sharing_a_task_dir_each_keep_the_chat_busy_until_their_own_report(
    fake_chat_app: Any, background_task_markers: Path, tmp_path: Path
) -> None:
    task_dir = tmp_path / "shared-task"
    options = ("--task-dir", str(task_dir))
    environ = _agent_env(MNGR_AGENT_ID=_CHAT_ID)
    quick = _start_runner(
        tmp_path,
        environ,
        "Quick one",
        *_python_command("import time; time.sleep(1)"),
        options=options,
    )
    slow = _start_runner(
        tmp_path,
        environ,
        "Slow one",
        *_python_command("import time; time.sleep(6)"),
        options=options,
    )
    assert quick.returncode == 0, quick.stderr
    assert slow.returncode == 0, slow.stderr

    _wait_for_posts(fake_chat_app, 1)
    _wait_until(
        lambda: len(markers.list_live_tasks(background_task_markers, _CHAT_ID)) == 1,
        "the quick run's marker outlived its report",
    )
    [pending] = markers.list_live_tasks(background_task_markers, _CHAT_ID)
    assert pending.description == "Slow one"


@pytest.mark.usefixtures("fake_mngr")
def test_a_new_run_clears_its_chats_markers_from_runners_that_died(
    fake_chat_app: Any, background_task_markers: Path, tmp_path: Path, exited_pid: int
) -> None:
    chat_dir = markers.chat_dir(background_task_markers, _CHAT_ID)
    markers.write_marker(
        background_task_markers,
        _CHAT_ID,
        BackgroundTask(
            source=TaskSource.RUN_IN_BACKGROUND,
            id="killed-earlier",
            description="Killed for memory",
            started_at="2026-10-08T09:00:00+00:00",
            pid=exited_pid,
        ),
    )

    started = _start_runner(
        tmp_path,
        _agent_env(MNGR_AGENT_ID=_CHAT_ID),
        "Wait a while",
        *_python_command("import time; time.sleep(2)"),
    )

    assert started.returncode == 0, started.stderr
    [task] = markers.read_markers(chat_dir)
    assert [path.name for path in chat_dir.iterdir()] == [
        f"run_in_background-{_task_dir_from(started.stdout, tmp_path).name}-{task.pid}.json"
    ]
    _wait_for_posts(fake_chat_app, 1)


def test_the_runner_finds_the_main_checkout_as_the_reader_does(
    tmp_path: Path, main_checkout_and_worktree: tuple[Path, Path]
) -> None:
    main, worktree = main_checkout_and_worktree

    for checkout in (worktree, main, tmp_path):
        assert run_in_background.main_checkout(checkout) == markers.main_checkout(
            checkout
        )
    assert run_in_background.main_checkout(worktree) == main.resolve()


@pytest.mark.skipif(
    not Path("/proc/self/stat").exists(),
    reason="needs Linux's /proc/<pid>/stat for a process's start time",
)
def test_a_process_whose_name_is_not_utf8_still_has_a_start_time(
    tmp_path: Path,
) -> None:
    """The kernel names a process after the file it ran, byte for byte, so a recycled pid can
    belong to a process whose ``/proc/<pid>/stat`` is not UTF-8."""
    oddly_named = os.fsencode(tmp_path) + b"/py\xffthon"
    os.symlink(os.path.realpath(sys.executable), oddly_named)
    process = subprocess.Popen([oddly_named, "-c", "import time; time.sleep(30)"])
    try:
        comm = Path(f"/proc/{process.pid}/comm")
        deadline = time.monotonic() + 10
        while not comm.read_bytes().startswith(b"py\xff"):
            assert time.monotonic() < deadline, "the process never took its name"
            time.sleep(0.05)
        assert markers.process_start_time(process.pid) != ""
        assert run_in_background.process_start_time(
            process.pid
        ) == markers.process_start_time(process.pid)
    finally:
        process.kill()
        process.wait()


@pytest.mark.parametrize("agent_id", ["agent-5d1e", ""], ids=["an-agents", "no-agent"])
def test_oom_priority_reads_the_agent_chat_and_description_back_from_the_runners_command_line(
    agent_id: str,
) -> None:
    argv = run_in_background.detached_runner_argv(
        _SCRIPT,
        Path("data/.tasks/run-in-background/t1"),
        "Run   the tests",
        "chat-9f",
        agent_id,
        ["uv", "run", "--no-sync", "pytest", "--chat-id", "not-the-runners"],
        is_keeping_host_awake=True,
        is_waiter=True,
    )

    assert read_runner(argv) == BackgroundRunner(agent_id or None, "chat-9f", "Run the tests")
