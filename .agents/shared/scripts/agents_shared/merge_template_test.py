"""What ``merge_template.py`` lands, and what it refuses to land.

Each test builds a real workspace repo and a real template repo and runs the script the
way an adopting agent does, from the workspace's root, because the point of the script
is what reaches the live tree and what never does.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from agents_shared.supervisord_boot_check import boot_check_interpreter

_BOOTABLE_FILES = {
    "pyproject.toml": '[project]\nname = "workspace"\n',
    "system/supervisord.conf": "[supervisord]\n\n[include]\nfiles = supervisord.conf.d/*.conf\n",
    "system/supervisord.conf.d/shell.conf": "[program:shell]\ncommand=true\n",
}

_can_check_boot = pytest.mark.skipif(
    subprocess.run(
        [boot_check_interpreter(), "-c", "import supervisor"], capture_output=True
    ).returncode
    != 0,
    reason="needs the supervisor library the workspace image's supervisord runs on",
)


def _env() -> dict[str, str]:
    return {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "t@example.invalid",
    }


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env=_env(),
    ).stdout.strip()


def _commit(repo: Path, files: dict[str, str], message: str) -> str:
    for relative, text in files.items():
        path = repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", message)
    return _git(repo, "rev-parse", "HEAD")


def _new_repo(path: Path, files: dict[str, str], message: str) -> Path:
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    _commit(path, files, message)
    return path


def _workspace(root: Path) -> Path:
    return _new_repo(
        root / "workspace",
        {
            **_BOOTABLE_FILES,
            "docs/VERSION_HISTORY.md": "# Version history\n\n- this workspace's own line\n",
            "README.md": "# My workspace\n",
        },
        "Initial workspace commit",
    )


def _template(root: Path, extra: dict[str, str] | None = None) -> Path:
    """A published template: its own history, an empty ledger, and one app."""
    return _new_repo(
        root / "template",
        {
            **_BOOTABLE_FILES,
            "docs/VERSION_HISTORY.md": "# Version history\n",
            "system/apps/demo/main.py": "demo = 1\n",
            "template.md": "# Demo\n",
            **(extra or {}),
        },
        "template: demo",
    )


def _fetch(workspace: Path, template: Path) -> str:
    _git(workspace, "fetch", "-q", str(template), "main")
    return _git(workspace, "rev-parse", "FETCH_HEAD")


def _run(workspace: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "agents_shared.merge_template", *args],
        cwd=workspace,
        capture_output=True,
        text=True,
        env=_env(),
    )


def _worktrees(workspace: Path) -> list[str]:
    return [
        line
        for line in _git(workspace, "worktree", "list", "--porcelain").splitlines()
        if line.startswith("worktree ")
    ]


def test_an_adopted_template_lands_after_its_trial_and_keeps_the_workspace_ledger(
    tmp_path: Path,
) -> None:
    workspace = _workspace(tmp_path)
    fetched = _fetch(workspace, _template(tmp_path))
    before = _git(workspace, "rev-parse", "HEAD")

    trial = _run(
        workspace, "trial", "--fetched", fetched, "--allow-unrelated-histories"
    )

    assert trial.returncode == 0, trial.stderr
    trial_result = json.loads(trial.stdout)
    assert trial_result["fetched"] == fetched
    trial_worktree = Path(trial_result["worktree"])
    assert (trial_worktree / "system/apps/demo/main.py").is_file()
    assert _git(workspace, "rev-parse", "HEAD") == before
    assert not (workspace / "system/apps/demo").exists()

    landed = _run(workspace, "land", "--worktree", str(trial_worktree))

    assert landed.returncode == 0, landed.stderr
    assert (workspace / "system/apps/demo/main.py").read_text() == "demo = 1\n"
    assert (
        "this workspace's own line"
        in (workspace / "docs/VERSION_HISTORY.md").read_text()
    )
    assert _git(workspace, "merge-base", "--is-ancestor", fetched, "HEAD") == ""
    assert len(_worktrees(workspace)) == 1
    assert not _git(workspace, "status", "--porcelain")


def test_a_conflict_leaves_the_live_tree_and_no_worktree_behind(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)
    fetched = _fetch(workspace, _template(tmp_path, {"README.md": "# Demo template\n"}))
    before = _git(workspace, "rev-parse", "HEAD")

    trial = _run(
        workspace, "trial", "--fetched", fetched, "--allow-unrelated-histories"
    )

    assert trial.returncode == 3, trial.stderr
    assert "README.md" in trial.stderr
    assert "VERSION_HISTORY" not in trial.stderr
    assert _git(workspace, "rev-parse", "HEAD") == before
    assert len(_worktrees(workspace)) == 1


def test_an_update_refuses_a_template_that_shares_no_history(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)
    fetched = _fetch(workspace, _template(tmp_path))

    trial = _run(workspace, "trial", "--fetched", fetched)

    assert trial.returncode == 4, trial.stderr
    assert "wrong repository" in trial.stderr
    assert len(_worktrees(workspace)) == 1


def test_an_update_of_an_adopted_template_merges_the_new_version_over_the_adaptation(
    tmp_path: Path,
) -> None:
    template = _template(tmp_path)
    workspace = tmp_path / "workspace"
    _git(tmp_path, "clone", "-q", str(template), str(workspace))
    _commit(
        workspace, {"system/apps/demo/settings.py": "channel = 'ours'\n"}, "adapt it"
    )
    _commit(template, {"system/apps/demo/main.py": "demo = 2\n"}, "template: demo v2")
    fetched = _fetch(workspace, template)

    trial = _run(workspace, "trial", "--fetched", fetched)
    assert trial.returncode == 0, trial.stderr
    landed = _run(workspace, "land", "--worktree", json.loads(trial.stdout)["worktree"])

    assert landed.returncode == 0, landed.stderr
    assert (workspace / "system/apps/demo/main.py").read_text() == "demo = 2\n"
    assert (
        workspace / "system/apps/demo/settings.py"
    ).read_text() == "channel = 'ours'\n"


def test_land_keeps_the_trial_when_the_live_tree_moved_since(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)
    fetched = _fetch(workspace, _template(tmp_path))
    trial = _run(
        workspace, "trial", "--fetched", fetched, "--allow-unrelated-histories"
    )
    trial_worktree = json.loads(trial.stdout)["worktree"]
    moved = _commit(workspace, {"notes.md": "written meanwhile\n"}, "meanwhile")

    landed = _run(workspace, "land", "--worktree", trial_worktree)

    assert landed.returncode == 6, landed.stderr
    assert _git(workspace, "rev-parse", "HEAD") == moved
    assert Path(trial_worktree).is_dir()


@_can_check_boot
def test_a_template_that_leaves_no_program_never_reaches_the_live_tree(
    tmp_path: Path,
) -> None:
    template = _template(tmp_path)
    workspace = tmp_path / "workspace"
    _git(tmp_path, "clone", "-q", str(template), str(workspace))
    _git(template, "rm", "-q", "system/supervisord.conf.d/shell.conf")
    _git(template, "commit", "-qm", "template: demo v2")
    fetched = _fetch(workspace, template)
    before = _git(workspace, "rev-parse", "HEAD")

    trial = _run(workspace, "trial", "--fetched", fetched)

    assert trial.returncode == 5, trial.stderr
    assert _git(workspace, "rev-parse", "HEAD") == before
    assert (workspace / "system/supervisord.conf.d/shell.conf").is_file()
    assert len(_worktrees(workspace)) == 1


def test_land_and_discard_refuse_a_worktree_the_trial_did_not_make(
    tmp_path: Path,
) -> None:
    """Another flow's worktree (a background worker's, say) is never landed or removed."""
    workspace = _workspace(tmp_path)
    other = tmp_path / "worker-checkout"
    _git(workspace, "worktree", "add", "-q", "--detach", str(other), "HEAD")
    _commit(other, {"notes.md": "a worker's own work\n"}, "worker work")
    before = _git(workspace, "rev-parse", "HEAD")

    landed = _run(workspace, "land", "--worktree", str(other))
    discarded = _run(workspace, "discard", "--worktree", str(other))

    assert landed.returncode == 2, landed.stderr
    assert discarded.returncode == 2, discarded.stderr
    assert _git(workspace, "rev-parse", "HEAD") == before
    assert (other / "notes.md").is_file()


def test_a_discard_git_cannot_carry_out_says_so(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)
    fetched = _fetch(workspace, _template(tmp_path))
    trial = _run(
        workspace, "trial", "--fetched", fetched, "--allow-unrelated-histories"
    )
    trial_worktree = json.loads(trial.stdout)["worktree"]
    _git(workspace, "worktree", "lock", trial_worktree)

    discarded = _run(workspace, "discard", "--worktree", trial_worktree)

    assert discarded.returncode == 1, discarded.stderr
    assert "worktree remove" in discarded.stderr
    assert Path(trial_worktree).is_dir()
