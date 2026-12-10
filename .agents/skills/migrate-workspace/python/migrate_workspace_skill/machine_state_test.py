from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from migrate_workspace_skill import machine_state, migrate_workspace, source_layout
from migrate_workspace_skill.testing import put_a_local_ssh_on_path


def test_the_sources_state_entries_are_sorted_into_brought_left_and_to_decide() -> None:
    """Every top-level entry of the source's .state/ lands in one of three lists, so a kind of state no one
    has classified yet reaches the user as a decision rather than being copied or lost unnoticed."""
    entries = machine_state.classify_state_entries(
        [
            "apps.toml",
            ".apps.lock",
            "update-apply",
            "routines",
            "user_timezone",
            "share_gateway",
            "paseo-relay",
            "fast_mode_decision.json",
        ]
    )

    assert entries == machine_state.StateEntries(
        carried=(
            "user_timezone",
            "update-apply/settings.json",
            "update-apply/skipped-target.json",
            "update-apply/dismissals.json",
            "routines/",
        ),
        left_behind=(".apps.lock", "apps.toml", "share_gateway", "update-apply"),
        unclassified=("fast_mode_decision.json", "paseo-relay"),
    )


def test_every_entry_the_state_readme_names_is_sorted() -> None:
    """data/.state/README.md is the workspace's inventory of its machine state. An entry it names that the
    migration has not sorted would reach every migrating user as a question."""
    readme = Path(__file__).resolve().parents[5] / "data" / ".state" / "README.md"
    named = {
        match.group(1).split("/", 1)[0]
        for match in re.finditer(
            r"^- `([^`]+)`", readme.read_text(encoding="utf-8"), re.MULTILINE
        )
    }

    entries = machine_state.classify_state_entries(sorted(named))

    assert named
    assert entries.unclassified == ()


def test_state_entries_sorts_what_the_source_keeps_about_its_machine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    put_a_local_ssh_on_path(tmp_path, monkeypatch)
    source = tmp_path / "source" / "workspace"
    for relative in (
        "data/.state/user_timezone",
        "data/.state/apps.toml",
        "data/.state/garden log/visits.json",
    ):
        (source / relative).parent.mkdir(parents=True, exist_ok=True)
        (source / relative).write_text("x\n")

    code = migrate_workspace.main(
        [
            "state-entries",
            "--checkpoint-dir",
            str(tmp_path / "checkpoints"),
            "--ssh-host",
            "source-host",
            "--ssh-key",
            str(tmp_path / "key"),
            "--repo-root",
            str(source),
            "--layout",
            source_layout.LAYOUT_CURRENT,
        ]
    )

    captured = capfd.readouterr()
    assert code == 0, captured.err
    report = json.loads(captured.out)
    assert report["carried"] == ["user_timezone"]
    assert report["left_behind"] == ["apps.toml"]
    # A name with a space in it is one entry.
    assert report["unclassified"] == ["garden log"]
