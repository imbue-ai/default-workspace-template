"""Tests for setting and showing the workspace's timezone against a real local server playing the gateway and
Imbue Studio, with every file under a temporary root."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from manage_routines_skill import workspace_timezone
from manage_routines_skill.testing import (
    COMPUTER_TIMEZONE_PATH,
    GATEWAY_PASSWORD,
    OTHER_ZONE,
    ZONE,
    FakeGateway,
    FixedPrimaryAgentFinder,
    install_fake_mngr,
    unreachable_gateway_environ,
    workspace_path,
)
from manage_routines_skill.workspace_timezone import (
    Gateway,
    MngrPrimaryAgentFinder,
    TimezonePaths,
)

_PRIMARY_ID = "agent-primary-7d41c2"
_PATCH_PATH = workspace_path(_PRIMARY_ID)


def _set(
    zone: str,
    paths: TimezonePaths,
    environ: dict[str, str],
    primary_id: str | None = _PRIMARY_ID,
) -> int:
    return workspace_timezone.set_timezone(
        zone,
        paths=paths,
        gateway=Gateway.from_environ(environ),
        primary_agent_finder=FixedPrimaryAgentFinder(primary_id),
        environ=environ,
    )


def _show_facts(
    paths: TimezonePaths, gateway: FakeGateway
) -> workspace_timezone.TimezoneFacts:
    return workspace_timezone.read_timezone_facts(
        paths, Gateway.from_environ(gateway.environ())
    )


def _snapshot(paths: TimezonePaths) -> dict[str, str]:
    """Everything a set may change: the localtime link's target and each file's text."""
    return {
        "localtime": os.readlink(paths.localtime),
        "timezone_name": _text_or_absent(paths.timezone_name),
        "user_timezone": _text_or_absent(paths.user_timezone),
        "user_timezone_source": _text_or_absent(paths.user_timezone_source),
    }


def _text_or_absent(path: Path) -> str:
    return path.read_text() if path.exists() else "<absent>"


def _assert_applied_locally(paths: TimezonePaths, zone: str) -> None:
    assert paths.localtime.is_symlink()
    assert os.readlink(paths.localtime) == str(paths.zoneinfo_dir / zone)
    assert paths.timezone_name.read_text() == zone + "\n"
    assert paths.user_timezone.read_text() == zone + "\n"
    assert paths.user_timezone_source.read_text() == "user\n"
    scratch_left = [
        path.name
        for directory in (paths.localtime.parent, paths.user_timezone.parent)
        for path in directory.iterdir()
        if "tmp" in path.name
    ]
    assert scratch_left == []


def test_studio_applying_the_zone_is_the_whole_set(
    gateway: FakeGateway, paths: TimezonePaths, capsys: pytest.CaptureFixture[str]
) -> None:
    gateway.answer(
        "PATCH",
        _PATCH_PATH,
        200,
        {"agent_id": _PRIMARY_ID, "timezone": ZONE, "is_timezone_chosen_by_user": True},
    )
    before = _snapshot(paths)

    exit_code = _set(ZONE, paths, gateway.environ())

    assert exit_code == workspace_timezone.EXIT_OK
    assert "by Imbue Studio" in capsys.readouterr().out
    (request,) = gateway.requests
    assert (request.method, request.path, request.body) == (
        "PATCH",
        _PATCH_PATH,
        {"timezone": ZONE},
    )
    assert request.headers["x-latchkey-gateway-password"] == GATEWAY_PASSWORD
    assert _snapshot(paths) == before


def test_an_older_studio_that_ignores_the_field_leaves_the_set_to_the_script(
    gateway: FakeGateway, paths: TimezonePaths, capsys: pytest.CaptureFixture[str]
) -> None:
    gateway.answer("PATCH", _PATCH_PATH, 200, {"agent_id": _PRIMARY_ID})

    exit_code = _set(ZONE, paths, gateway.environ())

    assert exit_code == workspace_timezone.EXIT_OK
    assert "locally" in capsys.readouterr().out
    _assert_applied_locally(paths, ZONE)


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (
            502,
            {
                "error": "Minds API proxy upstream error: connect ECONNREFUSED 127.0.0.1:8421"
            },
        ),
        (
            503,
            {
                "error": "Minds API proxy is not configured: LATCHKEY_EXTENSION_MINDS_API_URL is unset."
            },
        ),
        (
            409,
            {
                "error": "Could not reach the workspace to set its timezone: timed out. "
                "Start the workspace, then try again."
            },
        ),
    ],
)
def test_a_studio_that_cannot_be_reached_or_cannot_reach_the_workspace_leaves_the_set_to_the_script(
    status: int, body: dict[str, str], gateway: FakeGateway, paths: TimezonePaths
) -> None:
    gateway.answer("PATCH", _PATCH_PATH, status, body)

    assert _set(ZONE, paths, gateway.environ()) == workspace_timezone.EXIT_OK

    _assert_applied_locally(paths, ZONE)


def test_an_unreachable_gateway_leaves_the_set_to_the_script(
    paths: TimezonePaths, capsys: pytest.CaptureFixture[str]
) -> None:
    exit_code = _set(ZONE, paths, unreachable_gateway_environ())

    assert exit_code == workspace_timezone.EXIT_OK
    assert "locally" in capsys.readouterr().out
    _assert_applied_locally(paths, ZONE)


def test_without_a_gateway_environment_the_set_is_applied_locally(
    paths: TimezonePaths, capsys: pytest.CaptureFixture[str]
) -> None:
    exit_code = _set(ZONE, paths, {})

    assert exit_code == workspace_timezone.EXIT_OK
    assert "the latchkey gateway environment is not set" in capsys.readouterr().out
    _assert_applied_locally(paths, ZONE)


def test_without_any_workspace_id_nothing_is_sent_or_changed(
    gateway: FakeGateway, paths: TimezonePaths, capsys: pytest.CaptureFixture[str]
) -> None:
    before = _snapshot(paths)

    exit_code = _set(ZONE, paths, gateway.environ(), primary_id=None)

    assert exit_code == workspace_timezone.EXIT_REFUSED
    assert "Could not find this workspace's id" in capsys.readouterr().out
    assert gateway.requests == []
    assert _snapshot(paths) == before


def test_a_missing_grant_names_the_workspace_and_changes_nothing(
    gateway: FakeGateway, paths: TimezonePaths, capsys: pytest.CaptureFixture[str]
) -> None:
    gateway.answer("PATCH", _PATCH_PATH, 403, {"error": "Request not permitted"})
    before = _snapshot(paths)

    exit_code = _set(ZONE, paths, gateway.environ())

    assert exit_code == workspace_timezone.EXIT_NEEDS_GRANT
    out = capsys.readouterr().out
    assert f"minds-workspaces-update permission on workspace {_PRIMARY_ID}" in out
    assert _snapshot(paths) == before


def test_a_refusal_is_relayed_and_changes_nothing(
    gateway: FakeGateway, paths: TimezonePaths, capsys: pytest.CaptureFixture[str]
) -> None:
    gateway.answer(
        "PATCH", _PATCH_PATH, 400, {"error": "'Mars/Olympus' is not an IANA timezone"}
    )
    before = _snapshot(paths)

    exit_code = _set(ZONE, paths, gateway.environ())

    assert exit_code == workspace_timezone.EXIT_REFUSED
    assert "'Mars/Olympus' is not an IANA timezone" in capsys.readouterr().out
    assert _snapshot(paths) == before


@pytest.mark.parametrize("zone", ["Mars/Olympus_Mons", "America", "../etc/passwd", ""])
def test_an_unknown_zone_is_refused_before_studio_is_asked(
    zone: str, gateway: FakeGateway, paths: TimezonePaths
) -> None:
    before = _snapshot(paths)

    assert _set(zone, paths, gateway.environ()) == workspace_timezone.EXIT_USAGE

    assert gateway.requests == []
    assert _snapshot(paths) == before


def test_without_a_listed_primary_agent_the_workspace_is_this_agent(
    gateway: FakeGateway, paths: TimezonePaths
) -> None:
    own_id = "agent-self-90b3"
    gateway.answer("PATCH", workspace_path(own_id), 200, {"timezone": ZONE})

    exit_code = _set(
        ZONE, paths, {**gateway.environ(), "MNGR_AGENT_ID": own_id}, primary_id=None
    )

    assert exit_code == workspace_timezone.EXIT_OK
    assert [request.path for request in gateway.requests] == [workspace_path(own_id)]


def test_a_failed_container_write_leaves_the_recorded_zone_as_it_was(
    paths: TimezonePaths, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("")
    failing = TimezonePaths(
        localtime=paths.localtime,
        timezone_name=blocker / "timezone",
        zoneinfo_dir=paths.zoneinfo_dir,
        user_timezone=paths.user_timezone,
        user_timezone_source=paths.user_timezone_source,
    )

    exit_code = _set(ZONE, failing, unreachable_gateway_environ())

    assert exit_code == workspace_timezone.EXIT_APPLY_FAILED
    out = capsys.readouterr().out
    assert f"pointed {paths.localtime} at {ZONE!r}" in out
    assert "The recorded zone was not changed" in out
    assert os.readlink(paths.localtime) == str(paths.zoneinfo_dir / ZONE)
    assert paths.user_timezone.read_text() == OTHER_ZONE + "\n"
    assert not paths.user_timezone_source.exists()


def test_a_failed_localtime_swap_changes_nothing(
    paths: TimezonePaths, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("")
    failing = TimezonePaths(
        localtime=blocker / "localtime",
        timezone_name=paths.timezone_name,
        zoneinfo_dir=paths.zoneinfo_dir,
        user_timezone=paths.user_timezone,
        user_timezone_source=paths.user_timezone_source,
    )
    before = _snapshot(paths)

    exit_code = _set(ZONE, failing, unreachable_gateway_environ())

    assert exit_code == workspace_timezone.EXIT_APPLY_FAILED
    assert "Nothing was changed" in capsys.readouterr().out
    assert _snapshot(paths) == before


def test_a_failed_record_write_says_the_container_was_changed(
    paths: TimezonePaths, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("")
    failing = TimezonePaths(
        localtime=paths.localtime,
        timezone_name=paths.timezone_name,
        zoneinfo_dir=paths.zoneinfo_dir,
        user_timezone=paths.user_timezone,
        user_timezone_source=blocker / "user_timezone_source",
    )

    exit_code = _set(ZONE, failing, unreachable_gateway_environ())

    assert exit_code == workspace_timezone.EXIT_APPLY_FAILED
    out = capsys.readouterr().out
    assert f"applied {ZONE!r} to the container, but could not record it" in out
    assert "The recorded zone was not changed" not in out
    assert paths.timezone_name.read_text() == ZONE + "\n"


def test_a_local_apply_replaces_a_localtime_that_is_a_plain_file(
    paths: TimezonePaths,
) -> None:
    paths.localtime.unlink()
    paths.localtime.write_bytes(b"TZif-copied")

    workspace_timezone.apply_timezone_locally(ZONE, paths)

    _assert_applied_locally(paths, ZONE)


def test_show_reports_differing_zones_and_who_chose_the_recorded_one(
    gateway: FakeGateway, paths: TimezonePaths
) -> None:
    gateway.answer("GET", COMPUTER_TIMEZONE_PATH, 200, {"timezone": ZONE})

    facts = _show_facts(paths, gateway)
    text = workspace_timezone.describe_timezone_facts(facts)

    assert facts.comparison == workspace_timezone.ZoneComparison.DIFFERENT
    assert text.splitlines() == [
        f"Workspace (container) zone: {OTHER_ZONE}",
        f"Recorded zone: {OTHER_ZONE} (from the computer that created the workspace, not chosen by the user)",
        f"Computer's zone: {ZONE}",
        f"Verdict: Differ: routines run in {OTHER_ZONE}, not in the computer's {ZONE}.",
    ]


def test_show_reports_the_same_zone_chosen_by_the_user(
    gateway: FakeGateway, paths: TimezonePaths
) -> None:
    gateway.answer("GET", COMPUTER_TIMEZONE_PATH, 200, {"timezone": OTHER_ZONE})
    paths.user_timezone_source.write_text("user\n")

    facts = _show_facts(paths, gateway)

    assert facts.comparison == workspace_timezone.ZoneComparison.SAME
    assert facts.is_chosen_by_user


def test_show_reads_two_names_for_one_clock_as_the_same_zone(
    gateway: FakeGateway, paths: TimezonePaths
) -> None:
    gateway.answer("GET", COMPUTER_TIMEZONE_PATH, 200, {"timezone": "Asia/Kolkata"})
    paths.timezone_name.write_text("Asia/Calcutta\n")

    facts = _show_facts(paths, gateway)

    assert facts.comparison == workspace_timezone.ZoneComparison.SAME


@pytest.mark.parametrize(
    ("status", "body", "expected_reason"),
    [
        (200, {"timezone": ""}, "could not determine the computer's timezone"),
        (502, {"error": "Minds API proxy upstream error"}, "answered 502"),
        (200, "<html></html>", "not a JSON object"),
    ],
)
def test_show_says_when_the_computers_zone_is_unknown(
    status: int,
    body: object,
    expected_reason: str,
    gateway: FakeGateway,
    paths: TimezonePaths,
) -> None:
    gateway.answer("GET", COMPUTER_TIMEZONE_PATH, status, body)

    facts = _show_facts(paths, gateway)

    assert facts.comparison == workspace_timezone.ZoneComparison.COMPUTER_UNKNOWN
    assert expected_reason in facts.computer_timezone_error


def test_show_without_a_reachable_gateway_still_reports_the_workspace(
    paths: TimezonePaths,
) -> None:
    facts = workspace_timezone.read_timezone_facts(
        paths, Gateway.from_environ(unreachable_gateway_environ())
    )

    assert facts.container_timezone == OTHER_ZONE
    assert facts.comparison == workspace_timezone.ZoneComparison.COMPUTER_UNKNOWN
    assert "could not be reached" in facts.computer_timezone_error


def test_the_override_jwt_is_forwarded_when_the_gateway_needs_one(
    gateway: FakeGateway, paths: TimezonePaths
) -> None:
    gateway.answer("PATCH", _PATCH_PATH, 200, {"timezone": ZONE})

    _set(
        ZONE,
        paths,
        {**gateway.environ(), "LATCHKEY_GATEWAY_PERMISSIONS_OVERRIDE": "jwt-40517"},
    )

    (request,) = gateway.requests
    assert request.headers["x-latchkey-gateway-permissions-override"] == "jwt-40517"


def test_a_missing_grant_on_this_agents_own_id_says_no_primary_agent_was_listed(
    gateway: FakeGateway, paths: TimezonePaths, capsys: pytest.CaptureFixture[str]
) -> None:
    own_id = "agent-self-2c77"
    gateway.answer(
        "PATCH",
        workspace_path(own_id),
        403,
        {"error": "Request not permitted"},
    )

    exit_code = _set(
        ZONE, paths, {**gateway.environ(), "MNGR_AGENT_ID": own_id}, primary_id=None
    )

    assert exit_code == workspace_timezone.EXIT_NEEDS_GRANT
    assert (
        f"on workspace {own_id} (this agent's own id: no primary agent was listed)"
        in capsys.readouterr().out
    )


def test_show_notes_a_recorded_zone_the_container_has_not_switched_to_yet(
    gateway: FakeGateway, paths: TimezonePaths
) -> None:
    gateway.answer("GET", COMPUTER_TIMEZONE_PATH, 200, {"timezone": ZONE})
    paths.user_timezone.write_text(ZONE + "\n")

    text = workspace_timezone.describe_timezone_facts(_show_facts(paths, gateway))

    assert "; the workspace switches to it at its next boot" in text


def test_show_with_neither_zone_known_says_the_workspaces_is_unknown(
    paths: TimezonePaths,
) -> None:
    paths.timezone_name.unlink()

    facts = workspace_timezone.read_timezone_facts(paths, None)

    assert facts.comparison == workspace_timezone.ZoneComparison.WORKSPACE_UNKNOWN


@pytest.mark.parametrize(
    ("stdout", "exit_code", "expected_id"),
    [
        (f"{_PRIMARY_ID}\nagent-other-11aa\n", 0, _PRIMARY_ID),
        # ``mngr ls`` exits non-zero when a provider errored, after listing every agent it found.
        (f"{_PRIMARY_ID}\n", 1, _PRIMARY_ID),
        ("", 1, None),
    ],
)
def test_the_mngr_finder_reads_the_first_listed_primary_agent(
    stdout: str,
    exit_code: int,
    expected_id: str | None,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bin_dir = tmp_path / "fake-mngr-bin"
    install_fake_mngr(bin_dir, stdout, exit_code)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")

    assert MngrPrimaryAgentFinder().find_primary_agent_id() == expected_id
