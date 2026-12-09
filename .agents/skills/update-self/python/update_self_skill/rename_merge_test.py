"""scripts/rename_merge.py, run on a real repository mid-merge."""

import shutil
import subprocess
import sys
from pathlib import Path

_SKILL_DIRECTORY = Path(__file__).resolve().parents[2]
_SCRIPT = _SKILL_DIRECTORY / "scripts" / "rename_merge.py"
_REPO_ROOT = _SKILL_DIRECTORY.parents[2]
_RENAME_TABLE = _REPO_ROOT / "system/libs/workspace_themes/src/workspace_themes/token_renames.py"


def _git(repo: Path, *args: str, is_failure_expected: bool = False) -> str:
    result = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=False)
    if not is_failure_expected:
        assert result.returncode == 0, f"git {' '.join(args)} failed: {result.stderr}"
    return result.stdout


def _merge(repo: Path, branch: str) -> None:
    """Start a merge that is expected to stop on a conflict."""
    result = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "merge", "--no-commit", "--no-ff", branch],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1, f"git merge did not stop on a conflict: {result.stdout}{result.stderr}"


def _commit(repo: Path, path: str, text: str, message: str) -> None:
    (repo / path).parent.mkdir(parents=True, exist_ok=True)
    (repo / path).write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", message)


def test_an_edit_on_a_renamed_line_merges_clean_once_both_sides_are_renamed(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "symbolic-ref", "HEAD", "refs/heads/main")
    _commit(repo, "app/view.ts", 'const a = "text-primary p-2";\nconst keep = 1;\nconst b = "bg-surface";\n', "base")
    _git(repo, "checkout", "-qb", "release")
    table = repo / "system/libs/workspace_themes/src/workspace_themes/token_renames.py"
    table.parent.mkdir(parents=True)
    shutil.copy(_RENAME_TABLE, table)
    _commit(
        repo, "app/view.ts", 'const a = "text-content p-2";\nconst keep = 1;\nconst b = "bg-surface-raised gap-1";\n', "release"
    )
    _git(repo, "checkout", "-q", "main")
    _commit(repo, "app/view.ts", 'const a = "text-primary p-3";\nconst keep = 1;\nconst b = "bg-surface";\n', "workspace edit")
    _merge(repo, "release")
    assert _git(repo, "diff", "--name-only", "--diff-filter=U").split() == ["app/view.ts"]

    subprocess.run([sys.executable, str(_SCRIPT), "--target", "release"], cwd=repo, check=True)

    assert (repo / "app/view.ts").read_text(encoding="utf-8") == (
        'const a = "text-content p-3";\nconst keep = 1;\nconst b = "bg-surface-raised gap-1";\n'
    )
    assert _git(repo, "diff", "--name-only", "--diff-filter=U").split() == []


def test_a_workspace_already_on_the_renamed_tokens_is_left_alone(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "symbolic-ref", "HEAD", "refs/heads/main")
    table = repo / "system/libs/workspace_themes/src/workspace_themes/token_renames.py"
    table.parent.mkdir(parents=True)
    shutil.copy(_RENAME_TABLE, table)
    _commit(repo, "app/view.ts", 'const a = "bg-surface p-2";\n', "base, already renamed")
    _git(repo, "checkout", "-qb", "release")
    _commit(repo, "app/view.ts", 'const a = "bg-surface p-2 gap-1";\n', "release")
    _git(repo, "checkout", "-q", "main")
    _commit(repo, "app/view.ts", 'const a = "bg-surface p-3";\n', "workspace edit")
    _merge(repo, "release")
    conflicted = (repo / "app/view.ts").read_text(encoding="utf-8")
    assert "<<<<<<<" in conflicted

    subprocess.run([sys.executable, str(_SCRIPT), "--target", "release"], cwd=repo, check=True)

    assert (repo / "app/view.ts").read_text(encoding="utf-8") == conflicted
    assert _git(repo, "diff", "--name-only", "--diff-filter=U").split() == ["app/view.ts"]
