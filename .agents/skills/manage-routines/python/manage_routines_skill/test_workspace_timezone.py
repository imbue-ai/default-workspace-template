"""End to end through ``main``: the agent shows the zones, sets one, and shows them again."""

from __future__ import annotations

import os

import pytest

from manage_routines_skill import workspace_timezone
from manage_routines_skill.testing import (
    COMPUTER_TIMEZONE_PATH,
    OTHER_ZONE,
    ZONE,
    FakeGateway,
    FixedPrimaryAgentFinder,
    workspace_path,
)
from manage_routines_skill.workspace_timezone import TimezonePaths

_PRIMARY_ID = "agent-primary-31e8f0"


def test_show_set_locally_then_show_again(
    gateway: FakeGateway, paths: TimezonePaths, capsys: pytest.CaptureFixture[str]
) -> None:
    gateway.answer("GET", COMPUTER_TIMEZONE_PATH, 200, {"timezone": ZONE})
    gateway.answer(
        "PATCH",
        workspace_path(_PRIMARY_ID),
        200,
        {"agent_id": _PRIMARY_ID},
    )
    finder = FixedPrimaryAgentFinder(_PRIMARY_ID)

    def run(*argv: str) -> int:
        return workspace_timezone.main(
            list(argv),
            paths=paths,
            primary_agent_finder=finder,
            environ=gateway.environ(),
        )

    assert run("show") == 0
    assert f"Verdict: Differ: routines run in {OTHER_ZONE}" in capsys.readouterr().out

    assert run("set", ZONE) == 0
    assert f"Set the workspace's timezone to {ZONE} locally" in capsys.readouterr().out
    assert os.readlink(paths.localtime) == str(paths.zoneinfo_dir / ZONE)

    assert run("show") == 0
    assert capsys.readouterr().out.splitlines() == [
        f"Workspace (container) zone: {ZONE}",
        f"Recorded zone: {ZONE} (chosen by the user)",
        f"Computer's zone: {ZONE}",
        "Verdict: Same: the workspace runs in the computer's timezone.",
    ]


def test_set_without_a_zone_is_a_usage_error(
    gateway: FakeGateway, paths: TimezonePaths
) -> None:
    with pytest.raises(SystemExit) as exit_info:
        workspace_timezone.main(
            ["set"],
            paths=paths,
            primary_agent_finder=FixedPrimaryAgentFinder(_PRIMARY_ID),
            environ=gateway.environ(),
        )

    assert exit_info.value.code == 2
    assert gateway.requests == []
