"""Tests for ``resolve_template_base.py``.

The base decides what a published template contains and what history it ships,
so the script tests build the commit shapes bootstrap and update-self actually
write and assert on the content the resolved base carries. The
``find_template_base`` tests cover log shapes that are awkward to build in git.
"""

import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from agents_shared import resolve_template_base

_SCRIPT = Path(__file__).resolve().with_name("resolve_template_base.py")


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


def _new_workspace(root: Path) -> tuple[Path, str, str]:
    """A template commit with bootstrap's marker on top; returns (repo, template, initial)."""
    repo = root / "workspace"
    repo.mkdir()
    _git(repo, "-c", "init.defaultBranch=main", "init", "-q")
    _git(repo, "config", "user.email", "t@t.t")
    _git(repo, "config", "user.name", "T")
    template = _commit(repo, "pyproject.toml", "Template release one")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "Initial workspace commit")
    return repo, template, _git(repo, "rev-parse", "HEAD")


def _resolve(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(_SCRIPT), "--repo", str(repo), *args],
        capture_output=True,
        text=True,
    )


def test_an_updated_workspace_resolves_to_the_upstream_template_it_merged(
    tmp_path: Path,
) -> None:
    repo, template, _ = _new_workspace(tmp_path)
    pre_update = _commit(repo, "system/apps/music_scout/main.py", "Build music scout")
    _git(repo, "checkout", "-q", "-b", "upstream", template)
    upstream = _commit(repo, "system/release_two.py", "Template release two")
    _git(repo, "checkout", "-q", "main")
    _git(
        repo,
        "merge",
        "-q",
        "--no-ff",
        "upstream",
        "-m",
        "update-self: merge upstream template (minds-v0.0.2)",
    )
    _commit(repo, "system/apps/demo/main.py", "Build the app being published")

    completed = _resolve(repo)

    assert completed.returncode == 0, completed.stderr
    base = completed.stdout.strip()
    assert base == upstream
    # What a publish on this base would ship: the new template release, and
    # neither the app built before the update nor the commit that built it.
    tree = _git(repo, "ls-tree", "-r", "--name-only", base).splitlines()
    assert "system/release_two.py" in tree
    assert "system/apps/music_scout/main.py" not in tree
    is_ancestor = subprocess.run(
        ["git", "-C", str(repo), "merge-base", "--is-ancestor", pre_update, base]
    )
    assert is_ancestor.returncode == 1


def test_an_update_self_subject_that_merged_nothing_is_not_a_marker(
    tmp_path: Path,
) -> None:
    repo, _, initial = _new_workspace(tmp_path)
    _commit(repo, ".agents/skills/update-self/SKILL.md", "update-self: tidy the skill")

    completed = _resolve(repo)

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == initial


def test_a_history_without_markers_exits_nonzero_for_the_callers_fallback(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "handmade"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@t.t")
    _git(repo, "config", "user.name", "T")
    _commit(repo, "pyproject.toml", "Initial commit")

    completed = _resolve(repo)

    assert completed.returncode == 1
    assert completed.stdout == ""
    # Both questions fall back the same way, so the caller handles one case.
    assert _resolve(repo, "--origin").returncode == 1


def test_an_unreadable_repo_is_not_reported_as_a_history_without_markers(
    tmp_path: Path,
) -> None:
    """The callers answer exit 1 with the first-parent root.

    That is the right answer for a repo git read fine and found no marker in,
    and a wrong base for one git could not read at all, so the two may not
    share a status.
    """
    not_a_repo = tmp_path / "loose"
    not_a_repo.mkdir()

    completed = _resolve(not_a_repo)

    assert completed.returncode == 2
    assert completed.stdout == ""
    assert _resolve(not_a_repo, "--origin").returncode == 2


def test_the_origin_is_this_workspaces_own_marker_not_an_ancestors(
    tmp_path: Path,
) -> None:
    """The template repo is itself developed from workspaces.

    A full-history clone therefore reaches bootstrap markers that belong to
    somebody else's workspace, and dating this one by those reports a stranger's
    creation.
    """
    repo, _, ancestor_marker = _new_workspace(tmp_path)
    _commit(repo, "system/release_two.py", "Template release two")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "Initial workspace commit")
    own_marker = _git(repo, "rev-parse", "HEAD")
    _commit(repo, "system/apps/demo/main.py", "Build the app")

    completed = _resolve(repo, "--origin")

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == own_marker
    assert own_marker != ancestor_marker


def test_an_update_self_merge_does_not_move_the_origin(tmp_path: Path) -> None:
    """Where the agent started never changes; only the base it is on does."""
    repo, template, initial = _new_workspace(tmp_path)
    _git(repo, "checkout", "-q", "-b", "upstream", template)
    upstream = _commit(repo, "system/release_two.py", "Template release two")
    _git(repo, "checkout", "-q", "main")
    _git(
        repo,
        "merge",
        "-q",
        "--no-ff",
        "upstream",
        "-m",
        "update-self: merge upstream template (minds-v0.0.2)",
    )

    assert _resolve(repo, "--origin").stdout.strip() == initial
    assert _resolve(repo).stdout.strip() == upstream


def _merge_update(repo: Path, template: str, release: str, path: str) -> str:
    """Merge a new template release the way update-self lands one; returns the upstream commit."""
    _git(repo, "checkout", "-q", "-b", f"upstream-{release}", template)
    upstream = _commit(repo, path, f"Template release {release}")
    _git(repo, "checkout", "-q", "main")
    _git(
        repo,
        "merge",
        "-q",
        "--no-ff",
        f"upstream-{release}",
        "-m",
        f"update-self: merge upstream template (minds-v{release})",
    )
    return upstream


def _roll_back_to(repo: Path, restore_to: str) -> str:
    """Commit the tree at ``restore_to`` the way update-self's apply rolls an update back."""
    _git(repo, "read-tree", "-u", "--reset", restore_to)
    _git(
        repo,
        "commit",
        "-qm",
        f"Roll back update apply (restore to {restore_to[:12]})\n\nRolled back on the user's request",
    )
    return _git(repo, "rev-parse", "HEAD")


def test_a_reverted_update_leaves_the_workspace_on_the_base_before_it(
    tmp_path: Path,
) -> None:
    repo, template, initial = _new_workspace(tmp_path)
    _merge_update(repo, template, "0.0.2", "system/release_two.py")
    merge = _git(repo, "rev-parse", "HEAD")
    # How an update is undone by hand (update-self's apply-outcomes reference).
    _git(repo, "revert", "--no-edit", "-m", "1", merge)
    _commit(repo, "system/apps/demo/main.py", "Build the app")

    completed = _resolve(repo)

    assert completed.returncode == 0, completed.stderr
    base = completed.stdout.strip()
    assert base == initial
    assert (
        "system/release_two.py"
        not in _git(repo, "ls-tree", "-r", "--name-only", base).splitlines()
    )


def test_reverting_the_revert_puts_the_update_back(tmp_path: Path) -> None:
    repo, template, _ = _new_workspace(tmp_path)
    upstream = _merge_update(repo, template, "0.0.2", "system/release_two.py")
    _git(repo, "revert", "--no-edit", "-m", "1", "HEAD")
    _git(repo, "revert", "--no-edit", "HEAD")

    assert _resolve(repo).stdout.strip() == upstream


def test_an_update_rolled_back_by_the_apply_leaves_the_workspace_on_the_base_before_it(
    tmp_path: Path,
) -> None:
    repo, template, initial = _new_workspace(tmp_path)
    pre_update = _git(repo, "rev-parse", "HEAD")
    _merge_update(repo, template, "0.0.2", "system/release_two.py")
    _commit(repo, "system/mirror.py", "update-self worker's mirror edit")
    _roll_back_to(repo, pre_update)

    assert _resolve(repo).stdout.strip() == initial


def test_a_reverted_rollback_puts_the_update_back(tmp_path: Path) -> None:
    # The next update's worker reverts the rollbacks of earlier updates first.
    repo, template, _ = _new_workspace(tmp_path)
    pre_update = _git(repo, "rev-parse", "HEAD")
    upstream = _merge_update(repo, template, "0.0.2", "system/release_two.py")
    _roll_back_to(repo, pre_update)
    _git(repo, "revert", "--no-edit", "HEAD")

    assert _resolve(repo).stdout.strip() == upstream


def test_an_earlier_update_still_in_force_is_the_base(tmp_path: Path) -> None:
    repo, template, _ = _new_workspace(tmp_path)
    two = _merge_update(repo, template, "0.0.2", "system/release_two.py")
    _merge_update(repo, two, "0.0.3", "system/release_three.py")
    _git(repo, "revert", "--no-edit", "-m", "1", "HEAD")

    assert _resolve(repo).stdout.strip() == two


def _merge_a_branch_that_reverts(repo: Path, merge: str) -> None:
    """Undo ``merge`` on a branch of its own and merge that branch, as an agent asked to roll an update back does."""
    _git(repo, "checkout", "-q", "-b", "rollback/release-two")
    _git(repo, "revert", "--no-edit", "-m", "1", merge)
    _git(repo, "checkout", "-q", "main")
    _git(
        repo,
        "merge",
        "-q",
        "--no-ff",
        "rollback/release-two",
        "-m",
        "Merge branch 'rollback/release-two'",
    )


def test_a_revert_merged_in_from_a_branch_leaves_the_workspace_on_the_base_before_it(
    tmp_path: Path,
) -> None:
    repo, template, initial = _new_workspace(tmp_path)
    _merge_update(repo, template, "0.0.2", "system/release_two.py")
    merge = _git(repo, "rev-parse", "HEAD")
    _commit(repo, "system/apps/demo/main.py", "Build the app")
    _merge_a_branch_that_reverts(repo, merge)

    completed = _resolve(repo)

    assert completed.returncode == 0, completed.stderr
    base = completed.stdout.strip()
    assert base == initial
    assert (
        "system/release_two.py"
        not in _git(repo, "ls-tree", "-r", "--name-only", base).splitlines()
    )


def test_reverting_the_merge_of_a_reverting_branch_puts_the_update_back(
    tmp_path: Path,
) -> None:
    repo, template, _ = _new_workspace(tmp_path)
    upstream = _merge_update(repo, template, "0.0.2", "system/release_two.py")
    _merge_a_branch_that_reverts(repo, _git(repo, "rev-parse", "HEAD"))
    _git(repo, "revert", "--no-edit", "-m", "1", "HEAD")

    assert _resolve(repo).stdout.strip() == upstream


def test_merging_a_reverting_branch_again_after_its_merge_was_reverted_keeps_the_update(
    tmp_path: Path,
) -> None:
    """Git does not re-apply a revert a reverted merge already brought in, so the update stays."""
    repo, template, _ = _new_workspace(tmp_path)
    upstream = _merge_update(repo, template, "0.0.2", "system/release_two.py")
    _merge_a_branch_that_reverts(repo, _git(repo, "rev-parse", "HEAD"))
    _git(repo, "revert", "--no-edit", "-m", "1", "HEAD")
    _git(repo, "checkout", "-q", "rollback/release-two")
    _commit(repo, "system/apps/demo/main.py", "Build the app")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "--no-ff", "rollback/release-two", "-m", "Merge again")

    assert (
        "system/release_two.py"
        in _git(repo, "ls-tree", "-r", "--name-only", "HEAD").splitlines()
    )
    assert _resolve(repo).stdout.strip() == upstream


def test_a_revert_reverted_on_another_branch_merged_in_together_keeps_the_update(
    tmp_path: Path,
) -> None:
    """The re-revert's branch merges the revert's branch, so the walk meets the revert first."""
    repo, template, _ = _new_workspace(tmp_path)
    upstream = _merge_update(repo, template, "0.0.2", "system/release_two.py")
    _git(repo, "checkout", "-q", "-b", "undo")
    _git(repo, "revert", "--no-edit", "-m", "1", "main")
    _git(repo, "checkout", "-q", "-b", "redo")
    _git(repo, "revert", "--no-edit", "HEAD")
    _git(repo, "checkout", "-q", "undo")
    _commit(repo, "system/apps/demo/main.py", "Build the app")
    _git(repo, "checkout", "-q", "redo")
    _git(repo, "merge", "-q", "--no-ff", "undo", "-m", "Merge branch 'undo'")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "--no-ff", "redo", "-m", "Merge branch 'redo'")

    assert _resolve(repo).stdout.strip() == upstream


def _log(*commits: tuple[str, str, str]) -> Callable[[Sequence[str]], str]:
    """A ``git`` over a linear history, newest first, from (sha, parents, subject)."""
    log = "".join(
        f"{sha}\x1f{parents}\x1f{subject}\x1f\0" for sha, parents, subject in commits
    )
    return lambda git_args: log


def test_find_template_base_takes_the_newest_marker() -> None:
    log = _log(
        ("aaa1111", "bbb2222", "Add the email triage app"),
        (
            "bbb2222",
            "ccc3333 up09999",
            "update-self: merge upstream template (minds-v0.3.9)",
        ),
        ("ccc3333", "ddd4444", "Tweak the welcome skill"),
        (
            "ddd4444",
            "eee5555 up06666",
            "update-self: merge upstream template (minds-v0.3.6)",
        ),
        ("eee5555", "fff6666", "Initial workspace commit"),
    )
    # `--origin` takes the newest `Initial workspace commit` instead, ignoring
    # the merges entirely: where the agent started, not the base it is on now.
    assert resolve_template_base.find_template_base(log) == "up09999"


def test_find_template_base_returns_none_without_a_marker() -> None:
    assert resolve_template_base.find_template_base(_log()) is None
    assert (
        resolve_template_base.find_template_base(
            _log(("aaa1111", "", "Initial commit"))
        )
        is None
    )


def test_find_template_base_ignores_a_marker_that_is_not_the_subject_prefix() -> None:
    # A commit merely *mentioning* update-self is not a template-state marker;
    # only the `update-self:` subject prefix is.
    log = _log(("aaa1111", "bbb2222", "Fix the update-self skill's conflict triage"))
    assert resolve_template_base.find_template_base(log) is None


def test_find_template_base_reads_past_an_empty_subject_commit() -> None:
    # `git commit --allow-empty-message` leaves the subject field empty.
    log = _log(
        ("aaa1111", "bbb2222", ""), ("bbb2222", "ccc3333", "Initial workspace commit")
    )
    assert resolve_template_base.find_template_base(log) == "bbb2222"
