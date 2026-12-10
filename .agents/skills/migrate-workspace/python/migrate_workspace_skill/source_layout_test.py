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


def test_detect_layout_recognizes_a_pre_declutter_source() -> None:
    roots = source_layout.detect_layout(
        ["/mngr/code/runtime", "/mngr/code/supervisord.conf"]
    )
    assert roots.layout == source_layout.LAYOUT_PRE_DECLUTTER
    assert roots.repo_root == "/mngr/code"
    assert roots.host_dir == "/mngr"
    assert roots.worktrees_dir == "/mngr/worktree"


def test_detect_layout_needs_only_one_pre_declutter_marker() -> None:
    # A workspace whose runtime/ was never written still has the root
    # supervisord.conf, and vice versa; either alone identifies the layout.
    assert (
        source_layout.detect_layout(["/mngr/code/runtime"]).layout
        == source_layout.LAYOUT_PRE_DECLUTTER
    )
    assert (
        source_layout.detect_layout(["/mngr/code/supervisord.conf"]).layout
        == source_layout.LAYOUT_PRE_DECLUTTER
    )


def test_detect_layout_refuses_to_guess_on_mixed_or_absent_evidence() -> None:
    mixed = source_layout.detect_layout(
        ["/home/user/workspace/system", "/mngr/code/runtime"]
    )
    assert mixed.layout == source_layout.LAYOUT_UNKNOWN
    assert "both layouts" in mixed.reason

    absent = source_layout.detect_layout([])
    assert absent.layout == source_layout.LAYOUT_UNKNOWN
    assert absent.reason
