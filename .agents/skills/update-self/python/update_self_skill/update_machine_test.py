"""Tests for the step of a workspace's update that asks its machine for the doorway the
release names: which machines are asked nothing, what is sent, how the wait for the run goes,
which answers let the update go on and which stop it, and how a stop is recorded and told.

The machine is the ``fake_machine_gateway`` fixture over loopback. The wait runs on a clock
that only the step's own sleeps move, so no test waits.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from update_self_skill import (
    update_apply_contract,
    update_machine,
    update_runtime,
    update_self,
    update_target,
)
from update_self_skill.machine_gateway_testing import (
    MACHINE_UPDATE_ROUTE,
    FakeMachineGateway,
    ScriptedAnswer,
    machine_run,
    machine_state,
)

_PACKAGE_DIR = Path(__file__).parent
_WORKSPACE_ROOT = _PACKAGE_DIR.parents[4]

_PASSWORD = "gateway-password-7c1f"
_VERSION = "0.3.0"
_RELEASE_TAG = "minds-v9.9.9"
_RELEASE_BRANCH = "mngr/update-self"
_LOG_TAIL = "Unpacking imbue-doorway (0.3.0) over (0.2.0) ...\ndoorway: not serving"

_ANOTHER_UPDATE_UNDER_WAY = "The machine is in the middle of an update to 0.2.5, which another does not replace."
_MALFORMED_REQUEST = "Invalid request body: 'channel' is required and must be one of stable, beta, alpha."

_BEFORE_START = "2026-11-29T08:00:00Z"
_AFTER_START = "2026-11-30T09:00:00Z"


class _SteppedClock:
    """A clock that only a sleep moves, so the length of a wait is what the step slept."""

    def __init__(self) -> None:
        self.seconds = 0.0
        self.sleeps: list[float] = []

    def now(self) -> float:
        return self.seconds

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.seconds += seconds


def _gateway(fake: FakeMachineGateway) -> update_machine.MachineGateway:
    return update_machine.MachineGateway(fake.url, _PASSWORD)


def _ask(
    fake: FakeMachineGateway,
    clock: _SteppedClock | None = None,
    channel: str = "stable",
) -> update_machine.MachineUpdateResult:
    clock = clock or _SteppedClock()
    return update_machine.update_machine_to(
        _VERSION, channel, _gateway(fake), now=clock.now, sleeper=clock.sleep
    )


def _under_way(started_at: str = _AFTER_START) -> dict[str, object]:
    return machine_run(_VERSION, started_at=started_at)


def _ended(
    outcome: str,
    reason: str | None = None,
    *,
    started_at: str = _AFTER_START,
    log_tail: str = "",
) -> dict[str, object]:
    return machine_run(
        _VERSION, outcome, reason, started_at=started_at, log_tail=log_tail
    )


@pytest.mark.parametrize(
    "doorway_config",
    ["", "# This release names none.\n", '# version = "0.3.0"\nother = "0.3.0"\n'],
)
def test_a_release_that_names_no_version_asks_nothing_of_its_machine(
    fake_machine_gateway: FakeMachineGateway, doorway_config: str
) -> None:
    result = update_machine.update_machine_for_release(
        doorway_config, "stable", _gateway(fake_machine_gateway)
    )

    assert not result.is_stopped
    assert fake_machine_gateway.requests == []


def test_the_templates_own_doorway_file_names_a_version_a_machine_takes_or_none() -> (
    None
):
    """What a release ships in the file is what every workspace updating to it sends its machine."""
    config = (_WORKSPACE_ROOT / update_machine.DOORWAY_CONFIG_PATH).read_text(
        encoding="utf-8"
    )

    version = update_machine.read_doorway_version(config)

    assert version is None or version[0].isdigit()


def test_a_workspace_whose_environment_names_no_gateway_asks_nothing() -> None:
    gateway = update_machine.MachineGateway.from_environ(
        {update_machine.ENV_GATEWAY_PASSWORD: _PASSWORD}
    )

    result = update_machine.update_machine_to(_VERSION, "stable", gateway)

    assert gateway is None
    assert not result.is_stopped
    assert update_machine.ENV_GATEWAY in result.summary


@pytest.mark.parametrize(
    "not_served",
    [
        pytest.param((404, {"error": "Not found."}), id="no-such-route"),
        pytest.param(
            (403, {"error": "Error: Request not permitted.", "latchkeyError": True}),
            id="not-permitted-by-the-callers-policy",
        ),
    ],
)
def test_a_gateway_that_does_not_serve_the_route_is_read_once_with_the_password_and_asked_nothing(
    fake_machine_gateway: FakeMachineGateway, not_served: tuple[int, object]
) -> None:
    fake_machine_gateway.reads = [not_served]
    gateway = update_machine.MachineGateway.from_environ(
        {
            update_machine.ENV_GATEWAY: f"{fake_machine_gateway.url}/",
            update_machine.ENV_GATEWAY_PASSWORD: _PASSWORD,
        }
    )
    assert gateway is not None
    clock = _SteppedClock()

    result = update_machine.update_machine_to(
        _VERSION, "stable", gateway, now=clock.now, sleeper=clock.sleep
    )

    assert not result.is_stopped
    assert [
        (request.method, request.path) for request in fake_machine_gateway.requests
    ] == [("GET", MACHINE_UPDATE_ROUTE)]
    assert (
        fake_machine_gateway.requests[0].headers["x-latchkey-gateway-password"]
        == _PASSWORD
    )
    assert clock.sleeps == []


def test_a_gateway_that_refuses_the_password_is_a_failure_to_ask_and_stops_the_update_at_once(
    fake_machine_gateway: FakeMachineGateway,
) -> None:
    fake_machine_gateway.reads = [(401, {"error": "Unauthorized."})]
    clock = _SteppedClock()

    result = _ask(fake_machine_gateway, clock)

    assert result.is_stopped
    assert "did not say which version it runs (HTTP 401: Unauthorized.)" in result.summary  # fmt: skip
    assert len(fake_machine_gateway.requests) == 1
    assert clock.sleeps == []


def test_the_permissions_override_is_sent_only_where_the_environment_holds_one(
    fake_machine_gateway: FakeMachineGateway,
) -> None:
    environ = {
        update_machine.ENV_GATEWAY: fake_machine_gateway.url,
        update_machine.ENV_GATEWAY_PASSWORD: _PASSWORD,
    }
    without = update_machine.MachineGateway.from_environ(environ)
    with_override = update_machine.MachineGateway.from_environ(
        {**environ, update_machine.ENV_GATEWAY_PERMISSIONS_OVERRIDE: "override-jwt"}
    )
    assert without is not None and with_override is not None

    without.read_update()
    with_override.read_update()

    header = "x-latchkey-gateway-permissions-override"
    assert [
        request.headers.get(header) for request in fake_machine_gateway.requests
    ] == [None, "override-jwt"]


def test_a_machine_that_runs_the_version_named_is_not_asked_to_update(
    fake_machine_gateway: FakeMachineGateway,
) -> None:
    fake_machine_gateway.reads = [machine_state(_VERSION)]

    result = _ask(fake_machine_gateway)

    assert not result.is_stopped
    assert fake_machine_gateway.requests_of("POST") == []


def test_a_run_that_ends_updated_lets_the_update_go_on(
    fake_machine_gateway: FakeMachineGateway,
) -> None:
    fake_machine_gateway.reads = [
        machine_state("0.2.0"),
        machine_state("0.2.0", "INSTALLING", _under_way()),
        machine_state(_VERSION, "VERIFYING", _under_way()),
        machine_state(_VERSION, "IDLE", _ended("UPDATED")),
    ]
    fake_machine_gateway.starts = [machine_state("0.2.0", "DOWNLOADING", _under_way())]
    clock = _SteppedClock()

    result = _ask(fake_machine_gateway, clock, channel="beta")

    assert not result.is_stopped
    assert f"updated its software to version {_VERSION}" in result.summary
    [start] = fake_machine_gateway.requests_of("POST")
    assert start.path == MACHINE_UPDATE_ROUTE
    assert start.body == {"channel": "beta", "version": _VERSION}
    assert start.headers["x-latchkey-gateway-password"] == _PASSWORD
    assert start.headers["content-type"] == "application/json"
    assert len(fake_machine_gateway.requests_of("GET")) == 4
    assert clock.sleeps == [update_machine.POLL_INTERVAL_SECONDS] * 3


def test_a_machine_that_runs_a_later_version_lets_the_update_go_on(
    fake_machine_gateway: FakeMachineGateway,
) -> None:
    fake_machine_gateway.reads = [
        machine_state("0.4.0"),
        machine_state("0.4.0", "IDLE", _ended("FAILED", "NOT_NEWER")),
    ]
    fake_machine_gateway.starts = [machine_state("0.4.0", "DOWNLOADING", _under_way())]

    result = _ask(fake_machine_gateway)

    assert not result.is_stopped
    assert "later version" in result.summary


def test_a_run_that_is_put_back_stops_the_update_and_says_what_the_machine_answered(
    fake_machine_gateway: FakeMachineGateway,
) -> None:
    fake_machine_gateway.reads = [
        machine_state("0.2.0"),
        machine_state(
            "0.2.0",
            "IDLE",
            _ended("ROLLED_BACK", "NOT_SERVING_AFTER_INSTALL", log_tail=_LOG_TAIL),
        ),
    ]
    fake_machine_gateway.starts = [machine_state("0.2.0", "DOWNLOADING", _under_way())]

    result = _ask(fake_machine_gateway)

    assert result.is_stopped
    assert f"version {_VERSION}" in result.summary
    assert "ROLLED_BACK (NOT_SERVING_AFTER_INSTALL)" in result.summary
    assert "put the version it had back" in result.summary
    assert result.log_tail == _LOG_TAIL


@pytest.mark.parametrize(
    ("outcome", "reason", "said"),
    [
        ("FAILED", "VERSION_NOT_FOUND", "FAILED (VERSION_NOT_FOUND). The machine's software was not changed"),
        ("FAILED", "REPOSITORY_NOT_REACHED", "The machine's software was not changed"),
        ("FAILED", "REPOSITORY_REFUSED", "The machine's software was not changed"),
        ("FAILED", "INSTALL_FAILED", "The machine's software was not changed"),
        ("FAILED", "NO_WAY_BACK", "could not put the version it had back"),
        ("FAILED", None, "its update to that version ended FAILED."),
        # Words of a newer machine: shown, and never taken for an update that took.
        ("FAILED", "A_REASON_OF_A_NEWER_MACHINE", "FAILED (A_REASON_OF_A_NEWER_MACHINE)."),
        ("AN_OUTCOME_OF_A_NEWER_MACHINE", None, "ended AN_OUTCOME_OF_A_NEWER_MACHINE."),
        ("AN_OUTCOME_OF_A_NEWER_MACHINE", "NOT_NEWER", "AN_OUTCOME_OF_A_NEWER_MACHINE (NOT_NEWER)."),
    ],
)  # fmt: skip
def test_a_run_that_ends_any_other_way_stops_the_update(
    fake_machine_gateway: FakeMachineGateway,
    outcome: str,
    reason: str | None,
    said: str,
) -> None:
    fake_machine_gateway.reads = [
        machine_state("0.2.0"),
        machine_state("0.2.0", "IDLE", _ended(outcome, reason, log_tail=_LOG_TAIL)),
    ]
    fake_machine_gateway.starts = [machine_state("0.2.0", "DOWNLOADING", _under_way())]

    result = _ask(fake_machine_gateway)

    assert result.is_stopped
    assert said in result.summary
    assert result.log_tail == _LOG_TAIL


@pytest.mark.parametrize(
    ("never_ending", "said", "log_tail"),
    [
        pytest.param(
            machine_state(
                "0.2.0", "INSTALLING", machine_run(_VERSION, log_tail=_LOG_TAIL)
            ),
            "its activity was INSTALLING",
            _LOG_TAIL,
            id="installing",
        ),
        pytest.param(
            machine_state(
                "0.2.0", "STALLED", machine_run(_VERSION, log_tail=_LOG_TAIL)
            ),
            "its activity was STALLED",
            _LOG_TAIL,
            id="stalled",
        ),
        pytest.param(
            machine_state(
                "0.2.0", "IDLE", machine_run("0.2.0", "UPDATED", log_tail=_LOG_TAIL)
            ),
            "its activity was IDLE",
            "",
            id="names-no-run-for-the-version",
        ),
    ],
)
def test_a_run_that_never_ends_stops_the_update_after_ten_minutes_of_reads_two_seconds_apart(
    fake_machine_gateway: FakeMachineGateway,
    never_ending: tuple[int, object],
    said: str,
    log_tail: str,
) -> None:
    fake_machine_gateway.reads = [machine_state("0.2.0"), never_ending]
    fake_machine_gateway.starts = [never_ending]
    clock = _SteppedClock()

    result = _ask(fake_machine_gateway, clock)

    assert result.is_stopped
    assert "no outcome for that version in 10 minutes" in result.summary
    assert said in result.summary
    assert result.log_tail == log_tail
    assert set(clock.sleeps) == {2.0}
    assert sum(clock.sleeps) == 600.0
    assert len(fake_machine_gateway.requests_of("GET")) == 1 + len(clock.sleeps)


def test_a_start_refused_because_another_version_is_being_installed_stops_the_update(
    fake_machine_gateway: FakeMachineGateway,
) -> None:
    fake_machine_gateway.reads = [
        machine_state("0.2.0", "INSTALLING", machine_run("0.2.5", log_tail=_LOG_TAIL))
    ]
    fake_machine_gateway.starts = [(409, {"error": _ANOTHER_UPDATE_UNDER_WAY})]
    clock = _SteppedClock()

    result = _ask(fake_machine_gateway, clock)

    assert result.is_stopped
    assert "it is installing version 0.2.5" in result.summary
    assert f"(HTTP 409: {_ANOTHER_UPDATE_UNDER_WAY})" in result.summary
    assert result.log_tail == _LOG_TAIL
    assert len(fake_machine_gateway.requests) == 2
    assert clock.sleeps == []


@pytest.mark.parametrize(
    ("status", "sentence"),
    [
        pytest.param(400, _MALFORMED_REQUEST, id="malformed"),
        pytest.param(500, "The updater's unit could not be started.", id="own-failure"),
    ],
)
def test_a_start_the_machine_does_not_take_stops_the_update(
    fake_machine_gateway: FakeMachineGateway, status: int, sentence: str
) -> None:
    fake_machine_gateway.reads = [
        machine_state(
            "0.2.0", last_run=machine_run("0.2.0", "UPDATED", log_tail=_LOG_TAIL)
        )
    ]
    fake_machine_gateway.starts = [(status, {"error": sentence})]
    clock = _SteppedClock()

    result = _ask(fake_machine_gateway, clock, channel="nightly")

    assert result.is_stopped
    assert f"it did not start that update (HTTP {status}: {sentence})" in result.summary
    # The log of the run the machine last made says nothing of a start it did not take.
    assert result.log_tail == ""
    assert len(fake_machine_gateway.requests) == 2
    assert clock.sleeps == []


def test_a_start_refused_for_a_run_that_began_after_the_machine_was_read_names_no_run_that_had_ended(
    fake_machine_gateway: FakeMachineGateway,
) -> None:
    fake_machine_gateway.reads = [
        machine_state(
            "0.2.0", last_run=machine_run("0.2.0", "UPDATED", log_tail=_LOG_TAIL)
        )
    ]
    fake_machine_gateway.starts = [(409, {"error": _ANOTHER_UPDATE_UNDER_WAY})]

    result = _ask(fake_machine_gateway)

    assert result.is_stopped
    assert "it is installing another version" in result.summary
    assert f"(HTTP 409: {_ANOTHER_UPDATE_UNDER_WAY})" in result.summary
    assert result.log_tail == ""


@pytest.mark.parametrize(
    "unanswered",
    [
        pytest.param(None, id="reaches-nothing"),
        pytest.param((500, {"error": "The updater's state cannot be read."}), id="fails"),
        pytest.param((403, {"error": "Error: Request not permitted."}), id="not-permitted"),
    ],
)  # fmt: skip
def test_reads_that_reach_nothing_in_the_middle_of_a_run_are_tried_again(
    fake_machine_gateway: FakeMachineGateway, unanswered: ScriptedAnswer
) -> None:
    fake_machine_gateway.reads = [
        machine_state("0.2.0"),
        unanswered,
        unanswered,
        machine_state(_VERSION, "IDLE", _ended("UPDATED")),
    ]
    fake_machine_gateway.starts = [machine_state("0.2.0", "DOWNLOADING", _under_way())]
    clock = _SteppedClock()

    result = _ask(fake_machine_gateway, clock)

    assert not result.is_stopped
    assert clock.sleeps == [2.0, 2.0, 2.0]


def test_a_first_read_that_reaches_nothing_is_tried_again(
    fake_machine_gateway: FakeMachineGateway,
) -> None:
    fake_machine_gateway.reads = [None, None, machine_state(_VERSION)]
    clock = _SteppedClock()

    result = _ask(fake_machine_gateway, clock)

    assert not result.is_stopped
    assert clock.sleeps == [2.0, 2.0]
    assert fake_machine_gateway.requests_of("POST") == []


def test_a_start_that_reaches_nothing_is_sent_again(
    fake_machine_gateway: FakeMachineGateway,
) -> None:
    fake_machine_gateway.reads = [machine_state("0.2.0")]
    fake_machine_gateway.starts = [
        None,
        machine_state(_VERSION, "IDLE", _ended("UPDATED")),
    ]

    result = _ask(fake_machine_gateway)

    assert not result.is_stopped
    assert [request.body for request in fake_machine_gateway.requests_of("POST")] == [
        {"channel": "stable", "version": _VERSION}
    ] * 2


def test_a_machines_gateway_that_never_answers_stops_the_update_after_a_minute() -> (
    None
):
    gateway = update_machine.MachineGateway(
        f"http://127.0.0.1:{update_runtime.find_free_port()}", _PASSWORD
    )
    clock = _SteppedClock()

    result = update_machine.update_machine_to(
        _VERSION, "stable", gateway, now=clock.now, sleeper=clock.sleep
    )

    assert result.is_stopped
    assert "it could not be reached in 1 minute" in result.summary
    assert "the request reached nothing" in result.summary
    assert sum(clock.sleeps) == 60.0


def test_the_apps_gateway_that_does_not_answer_is_asked_nothing_and_not_waited_for() -> (
    None
):
    """A workspace the app serves can be up while the app is not: one in a Modal sandbox once
    the app quit, or one on the user's own computer once the app crashed."""
    gateway = update_machine.MachineGateway(
        f"http://127.0.0.1:{update_runtime.find_free_port()}",
        _PASSWORD,
        permissions_override="an-override",
    )
    clock = _SteppedClock()

    result = update_machine.update_machine_to(
        _VERSION, "stable", gateway, now=clock.now, sleeper=clock.sleep
    )

    assert not result.is_stopped
    assert "has no machine that updates itself" in result.summary
    assert clock.sleeps == []


def test_the_outcome_of_a_run_that_ended_before_the_start_is_not_taken_for_the_new_runs(
    fake_machine_gateway: FakeMachineGateway,
) -> None:
    """A start is answered before its run has recorded anything, so the machine first names the
    earlier attempt at the same version again."""
    earlier_attempt = machine_state(
        "0.2.0",
        "IDLE",
        _ended("ROLLED_BACK", "NOT_SERVING_AFTER_INSTALL", started_at=_BEFORE_START),
    )
    fake_machine_gateway.reads = [
        earlier_attempt,
        earlier_attempt,
        machine_state("0.2.0", "DOWNLOADING", _under_way()),
        machine_state(_VERSION, "IDLE", _ended("UPDATED")),
    ]
    fake_machine_gateway.starts = [earlier_attempt]

    result = _ask(fake_machine_gateway)

    assert not result.is_stopped
    assert len(fake_machine_gateway.requests_of("GET")) == 4


@pytest.mark.parametrize(
    ("outcome", "reason", "is_stopped"),
    [("UPDATED", None, False), ("ROLLED_BACK", "NOT_SERVING_AFTER_INSTALL", True)],
)
def test_a_run_already_under_way_for_the_version_is_waited_for(
    fake_machine_gateway: FakeMachineGateway,
    outcome: str,
    reason: str | None,
    is_stopped: bool,
) -> None:
    under_way = machine_state("0.2.0", "INSTALLING", _under_way(_BEFORE_START))
    fake_machine_gateway.reads = [
        under_way,
        machine_state("0.2.0", "IDLE", _ended(outcome, reason, started_at=_BEFORE_START)),
    ]  # fmt: skip
    fake_machine_gateway.starts = [under_way]

    result = _ask(fake_machine_gateway)

    assert result.is_stopped is is_stopped


def test_what_a_newer_machine_adds_to_its_answer_is_ignored(
    fake_machine_gateway: FakeMachineGateway,
) -> None:
    fake_machine_gateway.reads = [
        (200, {"installed_version": "0.2.0", "activity": "IDLE", "last_run": None, "uptime": 12}),
        (200, {"installed_version": "0.2.0", "activity": "AN_ACTIVITY_OF_A_NEWER_MACHINE",
               "last_run": {**_under_way(), "attempt": 2}}),
        (200, {"installed_version": _VERSION, "activity": "IDLE",
               "last_run": {**_ended("UPDATED"), "attempt": 2}}),
    ]  # fmt: skip
    fake_machine_gateway.starts = [machine_state("0.2.0", "DOWNLOADING", _under_way())]

    result = _ask(fake_machine_gateway)

    assert not result.is_stopped


@pytest.mark.parametrize("version", ["0.3.0", "0.3.0~dev.20261130.3f2a9c1d0b7e"])
def test_the_version_a_release_names_is_read_as_written(version: str) -> None:
    assert update_machine.read_doorway_version(f'version = "{version}"\n') == version


@pytest.mark.parametrize(
    "doorway_config",
    ["version = 3\n", 'version = ""\n', 'version = "v0.3.0"\n', "version = \n"],
)
def test_a_release_whose_file_is_neither_a_version_nor_none_stops_the_update_unasked(
    fake_machine_gateway: FakeMachineGateway, doorway_config: str
) -> None:
    result = update_machine.update_machine_for_release(
        doorway_config, "stable", _gateway(fake_machine_gateway)
    )

    assert result.is_stopped
    assert update_machine.DOORWAY_CONFIG_PATH in result.summary
    assert fake_machine_gateway.requests == []


def _write_update_settings(repo_root: Path, settings: dict[str, object]) -> None:
    path = repo_root / "data/.state/update-apply/settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(settings))


def test_the_channel_is_the_one_the_workspaces_update_settings_name(
    tmp_path: Path,
) -> None:
    _write_update_settings(tmp_path, {"channel": "beta", "feed_base_url": ""})

    assert update_target.read_release_channel(tmp_path) == "beta"


@pytest.mark.parametrize("settings", [None, {}, {"channel": ""}, {"channel": 3}])
def test_a_workspace_that_holds_no_channel_is_on_stable(
    tmp_path: Path, settings: dict[str, object] | None
) -> None:
    if settings is not None:
        _write_update_settings(tmp_path, settings)

    assert update_target.read_release_channel(tmp_path) == "stable"


def test_the_recorded_reason_carries_the_end_of_the_machines_log() -> None:
    log_tail = "the start of the log\n" + "x" * 2000 + "\nthe end of the log\n"

    detail = update_machine.stop_detail("The machine did not take it.", log_tail)

    kept = detail.removeprefix(
        "The machine did not take it. The end of the machine's log: "
    )
    assert kept.endswith("the end of the log")
    assert len(kept) == update_machine.RECORDED_LOG_TAIL_MAX_CHARS
    assert (
        update_machine.stop_detail("The machine did not take it.", " \n")
        == "The machine did not take it."
    )


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()


def _commit_doorway_config(repo: Path, config: str | None, message: str) -> None:
    path = repo / update_machine.DOORWAY_CONFIG_PATH
    if config is None:
        path.unlink(missing_ok=True)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(config)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "--allow-empty", "-m", message)


def _workspace_updating_to_a_release(
    tmp_path: Path, *, checkout_config: str | None, release_config: str | None
) -> Path:
    """A workspace whose checkout holds ``checkout_config`` as its doorway file, with the release
    ``_RELEASE_TAG`` holding ``release_config`` fetched beside it and the update's merge of that
    release prepared on ``_RELEASE_BRANCH``."""
    repo = tmp_path / "workspace"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "workspace")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "test")
    (repo / ".gitignore").write_text("data/\n")
    _commit_doorway_config(repo, checkout_config, "the workspace as it runs")
    _git(repo, "checkout", "-q", "-b", _RELEASE_BRANCH)
    (repo / "README.md").write_text("what the release changes\n")
    _commit_doorway_config(repo, release_config, "the release")
    _git(repo, "tag", _RELEASE_TAG)
    _git(repo, "checkout", "-q", "workspace")
    return repo


def _point_at(
    monkeypatch: pytest.MonkeyPatch, fake: FakeMachineGateway, lead: str
) -> None:
    monkeypatch.setenv(update_machine.ENV_GATEWAY, fake.url)
    monkeypatch.setenv(update_machine.ENV_GATEWAY_PASSWORD, _PASSWORD)
    monkeypatch.delenv(update_machine.ENV_GATEWAY_PERMISSIONS_OVERRIDE, raising=False)
    monkeypatch.setenv("MNGR_AGENT_NAME", lead)


def _update_machine(repo: Path) -> int:
    return update_self.main(
        ["update-machine", "--ref", _RELEASE_TAG, "--repo-root", str(repo)]
    )


def test_the_version_is_read_from_the_release_being_updated_to(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    fake_machine_gateway: FakeMachineGateway,
) -> None:
    repo = _workspace_updating_to_a_release(
        tmp_path,
        checkout_config='version = "0.1.0"\n',
        release_config=f'version = "{_VERSION}"\n',
    )
    _write_update_settings(repo, {"channel": "beta", "feed_base_url": ""})
    _point_at(monkeypatch, fake_machine_gateway, "update-lead")
    fake_machine_gateway.reads = [machine_state("0.2.0")]
    fake_machine_gateway.starts = [machine_state(_VERSION, "IDLE", _ended("UPDATED"))]

    code = _update_machine(repo)

    assert code == 0
    assert [request.body for request in fake_machine_gateway.requests_of("POST")] == [
        {"channel": "beta", "version": _VERSION}
    ]
    assert f"updated its software to version {_VERSION}" in capsys.readouterr().out


def test_a_checkout_that_names_a_version_asks_nothing_when_the_release_names_none(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_machine_gateway: FakeMachineGateway,
) -> None:
    repo = _workspace_updating_to_a_release(
        tmp_path, checkout_config=f'version = "{_VERSION}"\n', release_config=None
    )
    _point_at(monkeypatch, fake_machine_gateway, "update-lead")
    fake_machine_gateway.reads = [machine_state("0.2.0")]

    code = _update_machine(repo)

    assert code == 0
    assert fake_machine_gateway.requests == []


def _machine_that_puts_the_release_back(fake: FakeMachineGateway) -> None:
    fake.reads = [machine_state("0.2.0")]
    fake.starts = [
        machine_state(
            "0.2.0",
            "IDLE",
            _ended("ROLLED_BACK", "NOT_SERVING_AFTER_INSTALL", log_tail=_LOG_TAIL),
        )
    ]


def _assert_stopped_with_nothing_changed(repo: Path, head_before: str) -> None:
    """The run's record says why it ended, and the checkout is as it was."""
    status = update_apply_contract.read_run_status(repo)
    assert status is not None
    assert status.chat_agent_name == "update-lead"
    assert status.verdict == update_apply_contract.RUN_VERDICT_STUCK
    assert f"version {_VERSION}" in status.detail
    assert "ROLLED_BACK (NOT_SERVING_AFTER_INSTALL)" in status.detail
    assert "Nothing in this workspace was changed." in status.detail
    assert status.detail.endswith(f"The end of the machine's log: {_LOG_TAIL}")
    assert _git(repo, "rev-parse", "HEAD") == head_before
    assert _git(repo, "symbolic-ref", "--short", "HEAD") == "workspace"
    assert _git(repo, "status", "--porcelain") == ""
    assert not update_apply_contract.marker_path(repo).exists()


def test_an_update_whose_machine_does_not_take_the_doorway_stops_with_nothing_changed_and_says_why(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    fake_machine_gateway: FakeMachineGateway,
) -> None:
    repo = _workspace_updating_to_a_release(
        tmp_path, checkout_config=None, release_config=f'version = "{_VERSION}"\n'
    )
    _point_at(monkeypatch, fake_machine_gateway, "update-lead")
    assert update_self.main(["run-status", "start", "--repo-root", str(repo)]) == 0
    _machine_that_puts_the_release_back(fake_machine_gateway)
    head_before = _git(repo, "rev-parse", "HEAD")

    code = _update_machine(repo)

    assert code == 1
    told = capsys.readouterr().err
    assert f"error: This workspace's machine has to run version {_VERSION} of its software" in told  # fmt: skip
    assert "ROLLED_BACK (NOT_SERVING_AFTER_INSTALL)" in told
    assert "STUCK verdict is recorded" in told
    assert told.rstrip().endswith(_LOG_TAIL)
    _assert_stopped_with_nothing_changed(repo, head_before)


def test_an_updates_landing_asks_the_machine_first_and_lands_nothing_it_did_not_take(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    fake_machine_gateway: FakeMachineGateway,
) -> None:
    """The apply is the one command every landing goes through, so a pass that skipped the step
    still cannot land a release on a machine that did not take its doorway."""
    repo = _workspace_updating_to_a_release(
        tmp_path, checkout_config=None, release_config=f'version = "{_VERSION}"\n'
    )
    _point_at(monkeypatch, fake_machine_gateway, "update-lead")
    assert update_self.main(["run-status", "start", "--repo-root", str(repo)]) == 0
    _machine_that_puts_the_release_back(fake_machine_gateway)
    head_before = _git(repo, "rev-parse", "HEAD")

    code = update_self.main(
        [
            "apply",
            "--merge-ref",
            _RELEASE_BRANCH,
            "--ff-only",
            "--target-ref",
            _RELEASE_TAG,
            "--repo-root",
            str(repo),
        ]
    )

    assert code == 1
    assert "ROLLED_BACK (NOT_SERVING_AFTER_INSTALL)" in capsys.readouterr().err
    _assert_stopped_with_nothing_changed(repo, head_before)


def test_update_machine_refuses_a_ref_that_names_no_commit_and_records_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    fake_machine_gateway: FakeMachineGateway,
) -> None:
    repo = _workspace_updating_to_a_release(
        tmp_path, checkout_config=None, release_config=f'version = "{_VERSION}"\n'
    )
    _point_at(monkeypatch, fake_machine_gateway, "update-lead")

    code = update_self.main(
        ["update-machine", "--ref", "minds-v0.0.0-absent", "--repo-root", str(repo)]
    )

    assert code == 1
    assert "does not name a commit" in capsys.readouterr().err
    assert fake_machine_gateway.requests == []
    assert update_apply_contract.read_run_status(repo) is None
