from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from migrate_workspace_skill import migrate_workspace, source_git
from migrate_workspace_skill.testing import put_a_local_ssh_on_path


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _commit(repo: Path, relative: str, message: str) -> str:
    path = repo / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{message}\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", message)
    return _git(repo, "rev-parse", "HEAD")


def _baseline_diff(tmp_path: Path, repo_root: Path) -> int:
    return migrate_workspace.main(
        [
            "baseline-diff",
            "--ssh-host",
            "source-host",
            "--ssh-key",
            str(tmp_path / "key"),
            "--repo-root",
            str(repo_root),
            "--checkpoint-dir",
            str(tmp_path / "checkpoints"),
        ]
    )


def test_baseline_diff_measures_from_the_base_before_an_update_undone_on_a_merged_branch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    put_a_local_ssh_on_path(tmp_path, monkeypatch)
    repo = tmp_path / "source"
    repo.mkdir()
    _git(repo, "-c", "init.defaultBranch=main", "init", "-q")
    _git(repo, "config", "user.email", "t@t.t")
    _git(repo, "config", "user.name", "T")
    template = _commit(repo, "pyproject.toml", "Template release one")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "Initial workspace commit")
    initial = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "-b", "upstream", template)
    _commit(repo, "system/release_two.py", "Template release two")
    _git(repo, "checkout", "-q", "main")
    update = "update-self: merge upstream template (minds-v0.0.2)"
    _git(repo, "merge", "-q", "--no-ff", "upstream", "-m", update)
    merge = _git(repo, "rev-parse", "HEAD")
    _commit(repo, "system/apps/demo/main.py", "Build the app")
    _git(repo, "checkout", "-q", "-b", "rollback/release-two")
    _git(repo, "revert", "--no-edit", "-m", "1", merge)
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "--no-ff", "rollback/release-two", "-m", "Roll back")

    code = _baseline_diff(tmp_path, repo)

    captured = capfd.readouterr()
    assert code == 0, captured.err
    baseline = json.loads(captured.out)
    assert baseline["base"] == initial
    # Measured from the undone update's base, the diff would list the release's
    # own file as one the user deleted.
    assert baseline["entries"] == [{"status": "A", "path": "system/apps/demo/main.py"}]


def test_baseline_diff_fails_when_git_cannot_read_the_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    """An unreadable history is not a history without a template base."""
    put_a_local_ssh_on_path(tmp_path, monkeypatch)
    not_a_repo = tmp_path / "loose"
    not_a_repo.mkdir()

    code = _baseline_diff(tmp_path, not_a_repo)

    captured = capfd.readouterr()
    assert code == 1
    assert json.loads(captured.err)["error"] == "source_command_failed"
    assert not (tmp_path / "checkpoints" / "baseline.json").exists()


def test_parse_baseline_diff_reports_a_rename_at_its_new_path() -> None:
    lines = [
        "A\tdata/memories/a.md",
        "M\tCLAUDE.md",
        "",
        "R100\told.py\tsystem/apps/dash/new.py",
    ]
    entries = source_git.parse_baseline_diff(lines)
    assert [(entry.status, entry.path) for entry in entries] == [
        ("A", "data/memories/a.md"),
        ("M", "CLAUDE.md"),
        # That is where the content is.
        ("R100", "system/apps/dash/new.py"),
    ]


def test_classify_branches_splits_merged_from_unmerged() -> None:
    refs = [
        "aaa1111 mngr/add-dashboard",
        "bbb2222 mngr/fix-triage",
        "ccc3333 mngr/workspace-main",
    ]
    merged = ["  mngr/add-dashboard", "* mngr/workspace-main"]
    classification = source_git.classify_branches(refs, merged, "mngr/workspace-main")
    assert classification.merged == [{"branch": "mngr/add-dashboard", "tip": "aaa1111"}]
    # Unmerged branches carry work the migrated tree does not contain.
    assert classification.unmerged == [{"branch": "mngr/fix-triage", "tip": "bbb2222"}]


def test_classify_branches_excludes_the_checked_out_branch() -> None:
    classification = source_git.classify_branches(
        ["aaa1111 mngr/workspace-main"],
        ["* mngr/workspace-main"],
        "mngr/workspace-main",
    )
    assert classification.merged == []
    assert classification.unmerged == []


def test_classify_branches_tolerates_worktree_and_blank_ref_lines() -> None:
    # `git branch --merged` marks a branch checked out in another worktree with
    # `+`, and both listings can carry blank lines.
    classification = source_git.classify_branches(
        ["aaa1111 mngr/a", "", "bbb2222 mngr/b"], ["+ mngr/a", ""], "mngr/head"
    )
    assert classification.merged == [{"branch": "mngr/a", "tip": "aaa1111"}]
    assert classification.unmerged == [{"branch": "mngr/b", "tip": "bbb2222"}]
