import json
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest
from mngr_cli_contract.contract import assert_mngr_argv_valid

from update_self_skill import update_agent_upgrade, update_runtime
from update_self_skill.update_chat_pause import (
    MNGR_LIST_ARGV,
    MNGR_LIST_FIELD_SEPARATOR,
    MNGR_LIST_FIELDS,
)


class _FakeMngr(update_runtime.Runner):
    """Answers ``mngr list`` and ``mngr upgrade`` with canned results, recording each call."""

    def __init__(self, listing: str, upgrade: object = None) -> None:
        self.answers: dict[str, object] = {
            "list": subprocess.CompletedProcess([], 0, listing, ""),
            "upgrade": upgrade
            if upgrade is not None
            else subprocess.CompletedProcess([], 0, "", ""),
        }
        self.calls: list[list[str]] = []
        self.kwargs: list[dict[str, object]] = []

    def run(self, argv: Sequence[str], **kwargs) -> subprocess.CompletedProcess:
        self.calls.append(list(argv))
        self.kwargs.append(kwargs)
        answer = self.answers[argv[1]]
        if isinstance(answer, BaseException):
            raise answer
        assert isinstance(answer, subprocess.CompletedProcess)
        return answer

    def upgrades(self) -> list[list[str]]:
        return [argv for argv in self.calls if argv[:2] == ["mngr", "upgrade"]]


def _row(
    agent_id: str,
    state: str,
    *,
    is_primary: bool = False,
    labels: Mapping[str, str] | None = None,
) -> str:
    """One row of the ``MNGR_LIST_ARGV`` listing: a chat's agent, unless ``labels`` are given."""
    values = {
        "id": agent_id,
        "name": agent_id.removeprefix("agent-"),
        "state": state,
        "labels.is_primary": "true" if is_primary else "",
        **{
            f"labels.{key}": value
            for key, value in (
                labels if labels is not None else {"user_created": "true"}
            ).items()
        },
    }
    return (
        MNGR_LIST_FIELD_SEPARATOR.join(
            values.get(field, "") for field in MNGR_LIST_FIELDS
        )
        + "\n"
    )


def _outcome(event: str, agent_id: str, **fields: object) -> str:
    return (
        json.dumps(
            {
                "event": event,
                "agent_id": agent_id,
                "agent_name": agent_id.removeprefix("agent-"),
                **fields,
            }
        )
        + "\n"
    )


def _upgraded(upgrade_stdout: str, returncode: int = 0, stderr: str = "") -> _FakeMngr:
    return _FakeMngr(
        _row("agent-a", "STOPPED"),
        subprocess.CompletedProcess([], returncode, upgrade_stdout, stderr),
    )


def _pass_output(mngr: _FakeMngr, tmp_path: Path, capsys) -> list[str]:
    update_agent_upgrade.upgrade_stopped_agents(mngr, tmp_path)
    return capsys.readouterr().err.splitlines()


def test_only_the_stopped_agents_are_upgraded_and_none_is_forced(
    tmp_path: Path, capsys
) -> None:
    mngr = _FakeMngr(
        _row("agent-services", "RUNNING", is_primary=True)
        + _row("agent-a", "STOPPED")
        + _row("agent-b", "WAITING")
        + _row("agent-c", "RUNNING")
        + _row("agent-d", "STOPPED")
    )

    _pass_output(mngr, tmp_path, capsys)

    assert mngr.calls[0] == list(MNGR_LIST_ARGV)
    assert mngr.upgrades() == [
        [
            "mngr",
            "upgrade",
            "agent-a",
            "agent-d",
            "--on-error",
            "continue",
            "--format",
            "jsonl",
        ]
    ]
    for argv in mngr.calls:
        assert_mngr_argv_valid(argv)
    assert all(kwargs["cwd"] == str(tmp_path) for kwargs in mngr.kwargs)
    assert [
        kwargs["timeout"]
        for argv, kwargs in zip(mngr.calls, mngr.kwargs)
        if argv[1] == "upgrade"
    ] == [90.0]


def test_the_upgrade_deadline_grows_with_the_stopped_agents(
    tmp_path: Path, capsys
) -> None:
    mngr = _FakeMngr("".join(_row(f"agent-{index}", "STOPPED") for index in range(20)))

    _pass_output(mngr, tmp_path, capsys)

    assert [
        kwargs["timeout"]
        for argv, kwargs in zip(mngr.calls, mngr.kwargs)
        if argv[1] == "upgrade"
    ] == [360.0]


def test_a_recurrences_archived_agent_is_not_upgraded_and_an_archived_worker_is(
    tmp_path: Path, capsys
) -> None:
    """A recurrence's archived agent never runs again and keeps its files as they were, and a chat that recurs
    hourly archives 24 a day, which would crowd the ordinary stopped chats out of the upgrade's time limit. A
    worker its lead stopped with ``mngr stop --archive`` is archived too, but a reply revives it, so it is
    upgraded like any stopped agent."""
    mngr = _FakeMngr(
        _row(
            "agent-earlier-run",
            "STOPPED",
            labels={
                "user_created": "true",
                "chat_id": "agent-routine",
                "chat_seq": "1",
                "recurrence_id": "recurrence-agent-earlier-run",
                "recurrence_seq": "3",
                "archived_at": "2026-12-04T10:00:00+00:00",
            },
        )
        + _row(
            "agent-stopped-worker",
            "STOPPED",
            labels={
                "agent_created": "true",
                "lead_agent": "agent-lead",
                "archived_at": "2026-12-04T09:00:00+00:00",
            },
        )
        + _row("agent-a", "STOPPED")
    )

    _pass_output(mngr, tmp_path, capsys)

    assert mngr.upgrades() == [
        [
            "mngr",
            "upgrade",
            "agent-stopped-worker",
            "agent-a",
            "--on-error",
            "continue",
            "--format",
            "jsonl",
        ]
    ]


def test_no_stopped_agent_means_no_upgrade(tmp_path: Path, capsys) -> None:
    mngr = _FakeMngr(_row("agent-a", "WAITING") + _row("agent-b", "RUNNING"))

    assert _pass_output(mngr, tmp_path, capsys) == ["agent upgrade: no stopped agents"]
    assert mngr.upgrades() == []


@pytest.mark.parametrize(
    "listing",
    [
        subprocess.CompletedProcess([], 1, "", "Traceback: boom"),
        subprocess.CompletedProcess([], 0, "not an agent row\n", ""),
        FileNotFoundError("mngr: not found"),
        subprocess.TimeoutExpired(list(MNGR_LIST_ARGV), 60.0),
    ],
    ids=["exit-1", "no-row", "missing-mngr", "timed-out"],
)
def test_a_listing_that_names_no_agent_upgrades_nothing_and_warns(
    tmp_path: Path, capsys, listing: object
) -> None:
    mngr = _FakeMngr("")
    mngr.answers["list"] = listing

    output = _pass_output(mngr, tmp_path, capsys)

    assert mngr.upgrades() == []
    assert len(output) == 1
    assert output[0].startswith("warning: agent upgrade: could not list the agents: ")


def test_each_outcome_is_one_line_and_only_a_failure_is_a_warning(
    tmp_path: Path, capsys
) -> None:
    mngr = _upgraded(
        _outcome("agent_upgraded", "agent-a", plan="LEAVE_STOPPED")
        + _outcome("agent_upgraded", "agent-b", plan="RESTART_IDLE")
        + _outcome("agent_current", "agent-c")
        + _outcome(
            "agent_skipped",
            "agent-d",
            kind="UNSUPPORTED",
            detail="agent type 'pi' has no upgrade support; re-create it with "
            "`mngr create d --reuse --update`",
        )
        + _outcome(
            "agent_skipped",
            "agent-e",
            kind="NOT_IDLE",
            detail="it is mid-turn (--force interrupts it)",
        )
        + _outcome("agent_failed", "agent-f", step="SWAP", error_message="disk full")
        + json.dumps({"event": "upgrade_result", "upgraded_count": 2}),
        returncode=1,
    )

    assert _pass_output(mngr, tmp_path, capsys) == [
        "agent upgrade: upgraded a (stopped)",
        "agent upgrade: upgraded b (restarted: it started after the listing)",
        "agent upgrade: current c",
        "agent upgrade: skipped d: agent type 'pi' has no upgrade support",
        "agent upgrade: skipped e: it is mid-turn",
        "warning: agent upgrade: failed f: swap (disk full)",
    ]


@pytest.mark.parametrize(
    ("returncode", "stdout", "stderr", "expected"),
    [
        (
            1,
            "",
            "Error: host lock held (`mngr start a` starts it)\n",
            ["warning: agent upgrade: mngr upgrade exited 1: Error: host lock held"],
        ),
        (2, "", "", ["warning: agent upgrade: mngr upgrade exited 2"]),
        (
            1,
            json.dumps({"event": "error", "message": "agent-a vanished"}) + "\n",
            "Error: agent-a vanished\n",
            ["warning: agent upgrade: agent-a vanished"],
        ),
        (
            0,
            "Traceback (most recent call last):\n",
            "",
            ["warning: agent upgrade: Traceback (most recent call last):"],
        ),
        (
            9,
            _outcome("agent_skipped", "agent-a", kind="NOT_IDLE", detail="busy"),
            "",
            ["agent upgrade: skipped a: busy"],
        ),
    ],
    ids=["exit-1", "exit-2-silent", "error-event", "not-json", "exit-9-skip"],
)
def test_a_run_that_fails_without_an_agent_failure_warns_once(
    tmp_path: Path,
    capsys,
    returncode: int,
    stdout: str,
    stderr: str,
    expected: list[str],
) -> None:
    assert (
        _pass_output(_upgraded(stdout, returncode, stderr), tmp_path, capsys)
        == expected
    )


def test_a_timed_out_upgrade_relays_what_it_printed_and_warns(
    tmp_path: Path, capsys
) -> None:
    timed_out = subprocess.TimeoutExpired(
        [],
        update_agent_upgrade.MNGR_UPGRADE_TIMEOUT_SECONDS,
        output=_outcome("agent_upgraded", "agent-a", plan="LEAVE_STOPPED").encode(),
    )
    mngr = _FakeMngr(_row("agent-a", "STOPPED"), timed_out)

    assert _pass_output(mngr, tmp_path, capsys) == [
        "agent upgrade: upgraded a (stopped)",
        "warning: agent upgrade: mngr upgrade did not finish within 75 s",
    ]


def test_an_upgrade_that_cannot_run_warns(tmp_path: Path, capsys) -> None:
    mngr = _FakeMngr(_row("agent-a", "STOPPED"), FileNotFoundError("mngr"))

    assert _pass_output(mngr, tmp_path, capsys) == [
        "warning: agent upgrade: mngr upgrade could not run (mngr)"
    ]


def _dry_run(mngr: _FakeMngr, tmp_path: Path, agent_ids: list[str]) -> set[str]:
    return update_agent_upgrade.out_of_date_agent_ids(
        mngr,
        tmp_path,
        agent_ids,
        {"MNGR_AGENT_ID": "agent-lead", "PATH": "/fake/bin"},
    )


def test_the_dry_run_names_the_agents_whose_files_would_change_whatever_they_are_doing(
    tmp_path: Path, capsys
) -> None:
    mngr = _FakeMngr(
        "",
        subprocess.CompletedProcess(
            [],
            1,
            _outcome(
                "agent_upgraded",
                "agent-lead",
                plan="RESTART_IDLE",
                prior_state="WAITING",
                dry_run=True,
            )
            + _outcome(
                "agent_upgraded",
                "agent-busy",
                plan="RESTART_INTERRUPTING",
                prior_state="RUNNING",
                dry_run=True,
            )
            + _outcome("agent_current", "agent-current", dry_run=True)
            + _outcome(
                "agent_skipped",
                "agent-pi",
                kind="UNSUPPORTED",
                detail="agent type 'pi' has no upgrade support; re-create it with "
                "`mngr create pi --reuse --update`",
                dry_run=True,
            )
            + _outcome(
                "agent_failed",
                "agent-broken",
                step="START_CHECK",
                error_message="its work dir is gone",
            ),
            "",
        ),
    )

    out_of_date = _dry_run(
        mngr,
        tmp_path,
        ["agent-lead", "agent-busy", "agent-current", "agent-pi", "agent-broken"],
    )

    assert out_of_date == {"agent-lead", "agent-busy"}
    assert mngr.upgrades() == [
        [
            "mngr",
            "upgrade",
            "agent-lead",
            "agent-busy",
            "agent-current",
            "agent-pi",
            "agent-broken",
            "--dry-run",
            "--force",
            "--on-error",
            "continue",
            "--format",
            "jsonl",
        ]
    ]
    [argv] = mngr.upgrades()
    assert_mngr_argv_valid(argv)
    [kwargs] = mngr.kwargs
    assert kwargs["env"] == {"PATH": "/fake/bin"}
    assert kwargs["cwd"] == str(tmp_path)
    assert capsys.readouterr().err.splitlines() == [
        "agent upgrade: skipped pi: agent type 'pi' has no upgrade support",
        "warning: agent upgrade: could not check broken: start_check (its work dir is gone)",
    ]


def test_a_dry_run_asked_about_no_agent_runs_nothing(tmp_path: Path) -> None:
    mngr = _FakeMngr("")

    assert _dry_run(mngr, tmp_path, []) == set()
    assert mngr.calls == []


@pytest.mark.parametrize(
    ("answer", "expected", "warning"),
    [
        (
            subprocess.TimeoutExpired(
                [],
                update_agent_upgrade.MNGR_UPGRADE_TIMEOUT_SECONDS,
                output=_outcome("agent_upgraded", "agent-a", dry_run=True).encode(),
            ),
            {"agent-a"},
            "warning: agent upgrade: mngr upgrade did not finish within 90 s",
        ),
        (
            FileNotFoundError("mngr"),
            set(),
            "warning: agent upgrade: mngr upgrade could not run (mngr)",
        ),
        (
            subprocess.CompletedProcess([], 2, "", "Error: No such command 'upgrade'."),
            set(),
            "warning: agent upgrade: mngr upgrade exited 2: Error: No such command 'upgrade'.",
        ),
    ],
    ids=["timed-out", "missing-mngr", "no-upgrade-command"],
)
def test_a_dry_run_that_does_not_finish_counts_only_what_it_reported_and_warns(
    tmp_path: Path, capsys, answer: object, expected: set[str], warning: str
) -> None:
    mngr = _FakeMngr("", answer)

    assert _dry_run(mngr, tmp_path, ["agent-a", "agent-b"]) == expected
    assert capsys.readouterr().err.splitlines() == [warning]


def _write_updates_config(repo_root: Path, content: str) -> None:
    path = repo_root / update_agent_upgrade.UPDATES_CONFIG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)


@pytest.mark.parametrize(
    ("content", "is_on"),
    [
        (None, True),
        ("upgrade_agents = true\n", True),
        ("# nothing set here\n", True),
        ("upgrade_agents = false\n", False),
    ],
    ids=["no-file", "true", "unset", "false"],
)
def test_the_agent_upgrade_is_on_unless_the_template_turns_it_off(
    tmp_path: Path, capsys, content: str | None, is_on: bool
) -> None:
    if content is not None:
        _write_updates_config(tmp_path, content)

    assert update_agent_upgrade.is_agent_upgrade_on(tmp_path) is is_on
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize(
    "content",
    ['upgrade_agents = "false"\n', "upgrade_agents =\n"],
    ids=["not-a-bool", "not-toml"],
)
def test_a_switch_that_cannot_be_read_leaves_the_agent_upgrade_on_and_warns(
    tmp_path: Path, capsys, content: str
) -> None:
    _write_updates_config(tmp_path, content)

    assert update_agent_upgrade.is_agent_upgrade_on(tmp_path) is True
    assert capsys.readouterr().err.startswith("warning: agent upgrade: ")


def test_the_template_ships_the_agent_upgrade_on() -> None:
    repo_root = Path(__file__).resolve().parents[5]

    assert (repo_root / update_agent_upgrade.UPDATES_CONFIG_PATH).is_file()
    assert update_agent_upgrade.is_agent_upgrade_on(repo_root) is True
