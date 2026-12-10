from __future__ import annotations

from migrate_workspace_skill import legacy_paths


def test_map_legacy_path_maps_the_state_tree_and_moved_root_files() -> None:
    cases = {
        "runtime/memory/note.md": "data/memories/note.md",
        "runtime/tickets/abc.json": "data/.tickets/abc.json",
        "runtime/oom_priority/events/shed.jsonl": "data/.state/oom_priority/events/shed.jsonl",
        "runtime/applications.toml": "data/.state/apps.toml",
        "runtime/backup.toml": "data/system/backup.toml",
        "runtime/secrets/restic.env": "data/.secrets/restic.env",
        "uploads/photo.png": "data/uploads/photo.png",
        "github_sync.toml": "data/system/github_sync.toml",
        "parent.toml": "system/config/parent.toml",
        "skills-lock.json": ".agents/skills-lock.json",
        "VERSION_HISTORY.md": "docs/VERSION_HISTORY.md",
        "supervisord.conf": "system/supervisord.conf",
        "scripts/forward_port.py": "system/scripts/forward_port.py",
        "vendor/mngr/pyproject.toml": "system/vendor/mngr/pyproject.toml",
        "apps/system_interface/pyproject.toml": "system/apps/system_interface/pyproject.toml",
    }
    for old, expected in cases.items():
        mapping = legacy_paths.map_legacy_path(old)
        assert mapping.new_path == expected, old
        assert not mapping.is_ambiguous, old


def test_map_legacy_path_splits_the_builtin_packages_three_ways() -> None:
    assert legacy_paths.map_legacy_path("libs/host_backup/README.md").new_path == (
        "system/services/host_backup/README.md"
    )
    assert legacy_paths.map_legacy_path("libs/bootstrap/README.md").new_path == (
        "system/libs/bootstrap/README.md"
    )
    assert legacy_paths.map_legacy_path("libs/browser/README.md").new_path == (
        "system/apps/screen/README.md"
    )


def test_map_legacy_path_prefers_the_longest_prefix() -> None:
    # `runtime/memory/` must beat the bare `runtime/` fallback, and
    # `libs/bootstrap/` must beat the bare `libs/` one -- otherwise both would
    # come back ambiguous.
    assert not legacy_paths.map_legacy_path("runtime/memory/a.md").is_ambiguous
    assert not legacy_paths.map_legacy_path("libs/bootstrap/a.py").is_ambiguous
    assert legacy_paths.map_legacy_path("dev/changelog/x.md").new_path == (
        "system/changelog/x.md"
    )


def test_map_legacy_path_flags_the_overloaded_prefixes_as_ambiguous() -> None:
    user_app = legacy_paths.map_legacy_path("libs/email_triage/runner.py")
    assert user_app.is_ambiguous
    assert user_app.new_path == "system/apps/email_triage/runner.py"
    assert user_app.alternatives == (
        "system/apps/email_triage/runner.py",
        "system/services/email_triage/runner.py",
        "system/libs/email_triage/runner.py",
    )

    app_data = legacy_paths.map_legacy_path("runtime/email_triage/latest.json")
    assert app_data.is_ambiguous
    assert app_data.alternatives == (
        "data/.apps/email_triage/latest.json",
        "data/.skills/email_triage/latest.json",
        "data/.state/email_triage/latest.json",
    )


def test_map_legacy_path_leaves_current_layout_paths_alone() -> None:
    for path in (
        ".agents/skills/caretaker/SKILL.md",
        "system/apps/screen/README.md",
        "data/memories/note.md",
    ):
        mapping = legacy_paths.map_legacy_path(path)
        assert mapping.new_path == path
        assert mapping.rule == ""
        assert not mapping.is_ambiguous


def test_map_legacy_path_normalizes_without_eating_a_leading_dot() -> None:
    # A character-wise lstrip("./") would turn .agents/... into agents/...
    assert legacy_paths.map_legacy_path("./runtime/memory/a.md").new_path == (
        "data/memories/a.md"
    )
    assert legacy_paths.map_legacy_path("./.agents/skills-lock.json").new_path == (
        ".agents/skills-lock.json"
    )


def test_rewrite_legacy_references_rewrites_absolute_roots_longest_first() -> None:
    text = "cat /mngr/code/runtime/oom_priority/events/shed.jsonl\nls /mngr/agents\n"
    rewritten, substitutions = legacy_paths.rewrite_legacy_references(text)
    assert (
        "/home/user/workspace/data/.state/oom_priority/events/shed.jsonl" in rewritten
    )
    assert "/home/user/.mngr/agents" in rewritten
    assert "/mngr" not in rewritten
    assert substitutions


def test_rewrite_legacy_references_rewrites_the_old_safety_net_symlinks() -> None:
    rewritten, _ = legacy_paths.rewrite_legacy_references(
        "cd /code && ls /worktree/x\n"
    )
    assert rewritten == "cd /home/user/workspace && ls /home/user/worktrees/x\n"


def test_rewrite_legacy_references_keeps_directory_prefixes_intact() -> None:
    rewritten, _ = legacy_paths.rewrite_legacy_references(
        "python3 scripts/forward_port.py --list\nDATA_DIR = Path('runtime/memory')\n"
    )
    assert "python3 system/scripts/forward_port.py --list" in rewritten
    # A multi-segment legacy dir is rewritten with or without a trailing slash,
    # since code most often names it without one.
    assert "Path('data/memories')" in rewritten


def test_rewrite_legacy_references_rewrites_root_qualified_relative_moves() -> None:
    # The boundary rule that stops `runtime/` matching inside `data/runtime/`
    # also stops it matching right after a repo root, so the root-qualified form
    # needs its own rule -- without it this would stop at
    # /home/user/workspace/runtime/tickets.
    rewritten, _ = legacy_paths.rewrite_legacy_references(
        "TICKETS_DIR=/mngr/code/runtime/tickets\n"
    )
    assert rewritten == "TICKETS_DIR=/home/user/workspace/data/.tickets\n"


def test_rewrite_legacy_references_leaves_single_segment_words_in_prose_alone() -> None:
    # A bare-word rule from `changelog/` or `scripts/` would fire on ordinary
    # English; only the slash-terminated form may.
    rewritten, substitutions = legacy_paths.rewrite_legacy_references(
        "Add a changelog entry, then run the scripts and check the uploads.\n"
    )
    assert substitutions == []
    assert rewritten.startswith("Add a changelog entry")


def test_rewrite_legacy_references_does_not_match_mid_token_or_already_current_paths() -> (
    None
):
    text = "myruntime/x\n/coder/bin\ndata/runtime/x\n/home/user/workspace/system/scripts/a.py\n"
    rewritten, substitutions = legacy_paths.rewrite_legacy_references(text)
    assert rewritten == text
    assert substitutions == []


def test_rewrite_legacy_references_reports_every_substitution_with_its_line() -> None:
    _, substitutions = legacy_paths.rewrite_legacy_references(
        "line one is clean\nls /mngr/code\n"
    )
    assert [(sub.line_number, sub.old_text, sub.new_text) for sub in substitutions] == [
        (2, "/mngr/code", "/home/user/workspace")
    ]


def test_rewrite_legacy_references_leaves_ambiguous_prefixes_for_the_agent() -> None:
    text = "from libs.email_triage import run\nopen('runtime/email_triage/x.json')\n"
    rewritten, _ = legacy_paths.rewrite_legacy_references(text)
    assert "runtime/email_triage" in rewritten
