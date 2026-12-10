from __future__ import annotations

from migrate_workspace_skill import source_layout


def test_detect_layout_recognizes_the_current_layout() -> None:
    roots = source_layout.detect_layout(
        ["/home/user/workspace/system", "/home/user/workspace/data"]
    )
    assert roots.layout == source_layout.LAYOUT_CURRENT
    assert roots.repo_root == "/home/user/workspace"
    assert roots.host_dir == "/home/user/.mngr"
    assert roots.worktrees_dir == "/home/user/worktrees"
    assert roots.reason


def test_detect_layout_refuses_a_tree_without_the_layouts_marker() -> None:
    # A data/ directory alone is not enough: the checkout's system/ tree is the marker.
    for present in ([], ["/home/user/workspace/data"]):
        roots = source_layout.detect_layout(present)
        assert roots.layout == source_layout.LAYOUT_UNKNOWN
        assert roots.reason
