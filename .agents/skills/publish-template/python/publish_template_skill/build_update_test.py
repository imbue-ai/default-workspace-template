"""What `build_update.py` assembles from a published tip and an approved delta.

The published repo holds content made by hand (the manifest's prose, the thumbnail,
the adopters' history) that only exists there. These run the real assembly over a real
repo and check an update carries that content through untouched while it lays exactly
the approved changes over it.
"""

import subprocess
import tomllib
from collections.abc import Sequence
from pathlib import Path

import pytest
from update_self_skill.update_ledger import VERSION_HISTORY_STARTER

from publish_template_skill.publish_testing import (
    REAL_ASSEMBLY_TIMEOUT_SECONDS,
    git_at,
    linked_worktree,
    make_source_repo,
    needs_scanners,
    run_assembly,
)

_HAND_WRITTEN_MANIFEST = "---\ntitle: Demo\n---\n\n# Demo\n\nProse a person wrote.\n"
_BESPOKE_THUMBNAIL = "<svg><!-- drawn for this template --></svg>\n"


def _publish(
    source: Path,
    base_ref: str,
    root: Path,
    *,
    slug: str,
    paths: Sequence[str],
    files: dict[str, str],
    dropped: Sequence[str] = (),
) -> tuple[str, Path]:
    """Publish the workspace HEAD's `paths` on the base as one `template:` snapshot, with
    `files` written and `dropped` removed; the workspace's branch is left as it was.

    Returns the published tip and a bundle holding it, as the lead hands it to the worker.
    """
    workspace_head = git_at("rev-parse", "HEAD", cwd=source)
    git_at("checkout", "-q", "-b", "published", base_ref, cwd=source)
    for relative in dropped:
        git_at("rm", "-q", relative, cwd=source)
    git_at("checkout", "-q", workspace_head, "--", *paths, cwd=source)
    for relative, text in files.items():
        (source / relative).write_text(text)
    git_at("add", "-A", cwd=source)
    git_at("commit", "-qm", f"template: {slug}", cwd=source)
    published_tip = git_at("rev-parse", "HEAD", cwd=source)
    bundle = root / "published-tip.bundle"
    git_at("bundle", "create", "-q", str(bundle), "published", cwd=source)
    git_at("checkout", "-q", "-", cwd=source)
    git_at("branch", "-q", "-D", "published", cwd=source)
    return published_tip, bundle


def _publish_and_move_on(root: Path) -> tuple[Path, str, Path]:
    """A workspace that published its demo app as v1 and has changed it since.

    Returns the workspace, the published tip, and a bundle holding the tip. The tip
    carries no version history, as a template published before the starter did.
    """
    source, base_ref = make_source_repo(root)
    (source / "system/apps/demo/old.py").write_text("old = 1\n")
    git_at("add", "-A", cwd=source)
    git_at("commit", "-qm", "an old module", cwd=source)
    published_tip, bundle = _publish(
        source,
        base_ref,
        root,
        slug="demo",
        paths=["system/apps/demo"],
        files={
            "template.md": _HAND_WRITTEN_MANIFEST,
            "template.svg": _BESPOKE_THUMBNAIL,
        },
        dropped=["docs/VERSION_HISTORY.md"],
    )

    (source / "system/apps/demo/main.py").write_text("x = 2\n")
    (source / "system/apps/demo/new.py").write_text("new = 1\n")
    git_at("rm", "-q", "system/apps/demo/old.py", cwd=source)
    (source / "system/apps/unapproved").mkdir(parents=True)
    (source / "system/apps/unapproved/main.py").write_text("private = 1\n")
    git_at("add", "-A", cwd=source)
    git_at("commit", "-qm", "work since v1", cwd=source)
    return source, published_tip, bundle


def _update(
    worktree: Path, published_tip: str, bundle: Path, delta: str
) -> subprocess.CompletedProcess[str]:
    delta_file = worktree.parent / "delta.txt"
    delta_file.write_text(delta)
    return run_assembly(
        "publish_template_skill.build_update",
        worktree,
        [
            "--slug",
            "demo",
            "--published-tip",
            published_tip,
            "--bundle",
            str(bundle),
            "--delta",
            str(delta_file),
        ],
    )


def _changed_since(worktree: Path, published_tip: str) -> set[str]:
    return set(
        git_at("diff", "--name-only", published_tip, "HEAD", cwd=worktree).splitlines()
    )


@needs_scanners
@pytest.mark.timeout(REAL_ASSEMBLY_TIMEOUT_SECONDS)
def test_an_update_lays_only_the_approved_changes_over_the_published_tip(
    tmp_path: Path,
) -> None:
    source, published_tip, bundle = _publish_and_move_on(tmp_path)
    worktree = linked_worktree(source, tmp_path)

    completed = _update(
        worktree,
        published_tip,
        bundle,
        "M\tsystem/apps/demo/main.py\nA\tsystem/apps/demo/new.py\n"
        "D\tsystem/apps/demo/old.py\n",
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert git_at("rev-parse", "HEAD^", cwd=worktree) == published_tip
    assert (worktree / "template.md").read_text() == _HAND_WRITTEN_MANIFEST
    assert (worktree / "template.svg").read_text() == _BESPOKE_THUMBNAIL
    assert (worktree / "system/apps/demo/main.py").read_text() == "x = 2\n"
    assert _changed_since(worktree, published_tip) == {
        "system/apps/demo/main.py",
        "system/apps/demo/new.py",
        "system/apps/demo/old.py",
        "docs/VERSION_HISTORY.md",
    }
    assert (worktree / "docs/VERSION_HISTORY.md").read_bytes() == (
        VERSION_HISTORY_STARTER.encode("utf-8")
    )


def test_a_removal_alone_needs_no_scan_and_keeps_the_hand_made_files(
    tmp_path: Path,
) -> None:
    source, published_tip, bundle = _publish_and_move_on(tmp_path)
    worktree = linked_worktree(source, tmp_path)

    completed = _update(worktree, published_tip, bundle, "D\tsystem/apps/demo/old.py\n")

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert git_at("rev-parse", "HEAD^", cwd=worktree) == published_tip
    assert not (worktree / "system/apps/demo/old.py").exists()
    assert (worktree / "template.md").read_text() == _HAND_WRITTEN_MANIFEST
    assert not (worktree / "system/apps/unapproved").exists()


def test_a_delta_that_changes_nothing_publishes_nothing(tmp_path: Path) -> None:
    source, published_tip, bundle = _publish_and_move_on(tmp_path)
    worktree = linked_worktree(source, tmp_path)
    original_head = git_at("rev-parse", "HEAD", cwd=worktree)

    completed = _update(worktree, published_tip, bundle, "D\tsystem/apps/never-there\n")

    assert completed.returncode == 3, completed.stdout + completed.stderr
    assert "nothing to update" in completed.stderr
    assert git_at("rev-parse", "HEAD", cwd=worktree) == original_head


def test_a_bundle_without_the_named_tip_is_refused_before_the_reset(
    tmp_path: Path,
) -> None:
    source, _, bundle = _publish_and_move_on(tmp_path)
    worktree = linked_worktree(source, tmp_path)

    completed = _update(worktree, "0" * 40, bundle, "D\tsystem/apps/demo/old.py\n")

    assert completed.returncode == 5, completed.stdout + completed.stderr
    assert "does not hold the published tip" in completed.stderr
    assert (worktree / "system/apps/unapproved/main.py").is_file()


def test_an_update_refuses_to_run_outside_a_throwaway_worktree(tmp_path: Path) -> None:
    """The reset deletes gitignored files, so it must never run in the workspace itself."""
    source, published_tip, bundle = _publish_and_move_on(tmp_path)
    (source / "data").mkdir()
    (source / "data/important.db").write_text("PRECIOUS USER DATA")

    completed = _update(source, published_tip, bundle, "D\tsystem/apps/demo/old.py\n")

    assert completed.returncode == 2, completed.stdout + completed.stderr
    assert "MAIN worktree" in completed.stderr
    assert (source / "data/important.db").read_text() == "PRECIOUS USER DATA"


_PUBLISHED_TOML = """format = "v2"

[template]
slug = "digest"
title = "Digest"
description = "A digest."
thumbnail = "template.svg"
version = "v1"

[recipe]
include = [".agents/skills/digest"]
"""


def _published_skill_and_its_tip(root: Path, linked: str) -> tuple[Path, str, Path]:
    """A template that published one skill (with no `[base]` record, as before the
    crawl), and a workspace whose skill now also follows `linked`."""
    source, base_ref = make_source_repo(
        root, base_files={".agents/shared/references/core.md": "# Core\n"}
    )
    skill = source / ".agents/skills/digest/SKILL.md"
    skill.parent.mkdir(parents=True)
    front = "---\nname: digest\ndescription: Builds the digest.\n---\n\n"
    skill.write_text(front + "Read `.agents/shared/references/core.md`.\n")
    git_at("add", "-A", cwd=source)
    git_at("commit", "-qm", "the digest skill", cwd=source)
    published_tip, bundle = _publish(
        source,
        base_ref,
        root,
        slug="digest",
        paths=[".agents/skills/digest"],
        files={"template.toml": _PUBLISHED_TOML},
    )

    skill.write_text(
        front + f"Read `.agents/shared/references/core.md` and `{linked}`.\n"
    )
    git_at("add", "-A", cwd=source)
    git_at("commit", "-qm", "the skill follows more", cwd=source)
    return source, published_tip, bundle


@needs_scanners
@pytest.mark.timeout(REAL_ASSEMBLY_TIMEOUT_SECONDS)
def test_an_update_records_the_base_and_the_shared_files_its_skills_follow(
    tmp_path: Path,
) -> None:
    source, published_tip, bundle = _published_skill_and_its_tip(
        tmp_path, ".agents/shared/references/core.md#Steps"
    )
    worktree = linked_worktree(source, tmp_path)

    completed = _update(
        worktree, published_tip, bundle, "M\t.agents/skills/digest/SKILL.md\n"
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr
    manifest = tomllib.loads((worktree / "template.toml").read_text())
    assert manifest["base"] == {
        "commit": git_at("rev-parse", f"{published_tip}^", cwd=worktree),
        "shared_references": [".agents/shared/references/core.md"],
    }
    assert manifest["recipe"] == {"include": [".agents/skills/digest"]}


@needs_scanners
@pytest.mark.timeout(REAL_ASSEMBLY_TIMEOUT_SECONDS)
def test_an_update_whose_skill_follows_a_shared_file_nobody_ships_is_refused(
    tmp_path: Path,
) -> None:
    source, published_tip, bundle = _published_skill_and_its_tip(
        tmp_path, ".agents/shared/references/only-here.md"
    )
    worktree = linked_worktree(source, tmp_path)

    completed = _update(
        worktree, published_tip, bundle, "M\t.agents/skills/digest/SKILL.md\n"
    )

    assert completed.returncode == 8, completed.stdout + completed.stderr
    assert (
        ".agents/shared/references/only-here.md (named by digest)" in completed.stderr
    )


@needs_scanners
@pytest.mark.timeout(REAL_ASSEMBLY_TIMEOUT_SECONDS)
def test_a_skill_the_update_adds_beyond_the_recipe_is_crawled_too(
    tmp_path: Path,
) -> None:
    """A scope change brings in a skill the recipe does not list yet: the worker adds it
    to the recipe only after the assembly, and it ships all the same."""
    source, published_tip, bundle = _published_skill_and_its_tip(
        tmp_path, ".agents/shared/references/core.md"
    )
    weekly = source / ".agents/skills/weekly/SKILL.md"
    weekly.parent.mkdir(parents=True)
    weekly.write_text(
        "---\nname: weekly\ndescription: Builds the weekly digest.\n---\n\n"
        "Read `.agents/shared/references/only-here.md`.\n"
    )
    git_at("add", "-A", cwd=source)
    git_at("commit", "-qm", "a second skill", cwd=source)
    worktree = linked_worktree(source, tmp_path)

    completed = _update(
        worktree, published_tip, bundle, "A\t.agents/skills/weekly/SKILL.md\n"
    )

    assert completed.returncode == 8, completed.stdout + completed.stderr
    assert (
        ".agents/shared/references/only-here.md (named by weekly)" in completed.stderr
    )


@needs_scanners
@pytest.mark.timeout(REAL_ASSEMBLY_TIMEOUT_SECONDS)
def test_an_older_format_update_still_refuses_a_skill_that_follows_a_missing_shared_file(
    tmp_path: Path,
) -> None:
    """The tip has no `template.toml` to record `[base]` into; the check runs all the same."""
    source, published_tip, bundle = _publish_and_move_on(tmp_path)
    weekly = source / ".agents/skills/weekly/SKILL.md"
    weekly.parent.mkdir(parents=True)
    weekly.write_text(
        "---\nname: weekly\ndescription: Builds the weekly digest.\n---\n\n"
        "Read `.agents/shared/references/only-here.md`.\n"
    )
    git_at("add", "-A", cwd=source)
    git_at("commit", "-qm", "a skill", cwd=source)
    worktree = linked_worktree(source, tmp_path)

    completed = _update(
        worktree, published_tip, bundle, "A\t.agents/skills/weekly/SKILL.md\n"
    )

    assert completed.returncode == 8, completed.stdout + completed.stderr
    assert (
        ".agents/shared/references/only-here.md (named by weekly)" in completed.stderr
    )
