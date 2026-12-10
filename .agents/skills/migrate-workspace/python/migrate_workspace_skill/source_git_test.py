from __future__ import annotations

from migrate_workspace_skill import source_git, source_layout


def test_parse_baseline_diff_maps_paths_only_for_a_pre_declutter_source() -> None:
    lines = ["A\truntime/memory/a.md", "M\tCLAUDE.md", "R100\told.py\tlibs/dash/new.py"]
    pre = source_git.parse_baseline_diff(lines, source_layout.LAYOUT_PRE_DECLUTTER)
    assert [(entry.status, entry.path, entry.mapped_path) for entry in pre] == [
        ("A", "runtime/memory/a.md", "data/memories/a.md"),
        ("M", "CLAUDE.md", "CLAUDE.md"),
        # A rename is reported at its new path -- that is where the content is.
        ("R100", "libs/dash/new.py", "system/apps/dash/new.py"),
    ]
    assert pre[2].is_ambiguous

    current = source_git.parse_baseline_diff(lines, source_layout.LAYOUT_CURRENT)
    assert [entry.mapped_path for entry in current] == [
        "runtime/memory/a.md",
        "CLAUDE.md",
        "libs/dash/new.py",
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
