"""Unit tests for the deterministic migrate-workspace helpers.

Covers the pieces the flow rests on being exactly right: source-layout
detection, the legacy path map (including the prefixes that are genuinely
ambiguous and must NOT be silently resolved), reference rewriting, branch
merged/unmerged classification, agent-to-session resolution, the recreate argv
and its labels, port reconciliation, and the audit patterns.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

import pytest
from imbue.chat.chat_records import FileChatRecordStore
from imbue.chat.testing import make_two_member_chat_record
from imbue.imbue_common.model_update import to_update

from migrate_workspace_skill import migrate_workspace
from routines.data_types import CurrentRun, RoutineState
from routines.paths import RoutinesPaths
from routines.primitives import RoutineId, RunId, RunTrigger
from routines.state import FileStateStore

# detect_layout


def test_detect_layout_recognizes_the_current_layout() -> None:
    roots = migrate_workspace.detect_layout(
        ["/home/user/workspace/system", "/home/user/workspace/data"]
    )
    assert roots.layout == migrate_workspace.LAYOUT_CURRENT
    assert roots.repo_root == "/home/user/workspace"
    assert roots.host_dir == "/home/user/.mngr"
    assert roots.worktrees_dir == "/home/user/worktrees"
    assert roots.reason


def test_detect_layout_recognizes_a_pre_declutter_source() -> None:
    roots = migrate_workspace.detect_layout(
        ["/mngr/code/runtime", "/mngr/code/supervisord.conf"]
    )
    assert roots.layout == migrate_workspace.LAYOUT_PRE_DECLUTTER
    assert roots.repo_root == "/mngr/code"
    assert roots.host_dir == "/mngr"
    assert roots.worktrees_dir == "/mngr/worktree"


def test_detect_layout_needs_only_one_pre_declutter_marker() -> None:
    # A workspace whose runtime/ was never written still has the root
    # supervisord.conf, and vice versa; either alone identifies the layout.
    assert (
        migrate_workspace.detect_layout(["/mngr/code/runtime"]).layout
        == migrate_workspace.LAYOUT_PRE_DECLUTTER
    )
    assert (
        migrate_workspace.detect_layout(["/mngr/code/supervisord.conf"]).layout
        == migrate_workspace.LAYOUT_PRE_DECLUTTER
    )


def test_detect_layout_refuses_to_guess_on_mixed_or_absent_evidence() -> None:
    mixed = migrate_workspace.detect_layout(
        ["/home/user/workspace/system", "/mngr/code/runtime"]
    )
    assert mixed.layout == migrate_workspace.LAYOUT_UNKNOWN
    assert "both layouts" in mixed.reason

    absent = migrate_workspace.detect_layout([])
    assert absent.layout == migrate_workspace.LAYOUT_UNKNOWN
    assert absent.reason


# map_legacy_path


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
        mapping = migrate_workspace.map_legacy_path(old)
        assert mapping.new_path == expected, old
        assert not mapping.is_ambiguous, old


def test_map_legacy_path_splits_the_builtin_packages_three_ways() -> None:
    assert migrate_workspace.map_legacy_path("libs/host_backup/README.md").new_path == (
        "system/services/host_backup/README.md"
    )
    assert migrate_workspace.map_legacy_path("libs/bootstrap/README.md").new_path == (
        "system/libs/bootstrap/README.md"
    )
    assert migrate_workspace.map_legacy_path("libs/browser/README.md").new_path == (
        "system/apps/screen/README.md"
    )


def test_map_legacy_path_prefers_the_longest_prefix() -> None:
    # `runtime/memory/` must beat the bare `runtime/` fallback, and
    # `libs/bootstrap/` must beat the bare `libs/` one -- otherwise both would
    # come back ambiguous.
    assert not migrate_workspace.map_legacy_path("runtime/memory/a.md").is_ambiguous
    assert not migrate_workspace.map_legacy_path("libs/bootstrap/a.py").is_ambiguous
    assert migrate_workspace.map_legacy_path("dev/changelog/x.md").new_path == (
        "system/changelog/x.md"
    )


def test_map_legacy_path_flags_the_overloaded_prefixes_as_ambiguous() -> None:
    user_app = migrate_workspace.map_legacy_path("libs/email_triage/runner.py")
    assert user_app.is_ambiguous
    assert user_app.new_path == "system/apps/email_triage/runner.py"
    assert user_app.alternatives == (
        "system/apps/email_triage/runner.py",
        "system/services/email_triage/runner.py",
        "system/libs/email_triage/runner.py",
    )

    app_data = migrate_workspace.map_legacy_path("runtime/email_triage/latest.json")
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
        mapping = migrate_workspace.map_legacy_path(path)
        assert mapping.new_path == path
        assert mapping.rule == ""
        assert not mapping.is_ambiguous


def test_map_legacy_path_normalizes_without_eating_a_leading_dot() -> None:
    # A character-wise lstrip("./") would turn .agents/... into agents/...
    assert migrate_workspace.map_legacy_path("./runtime/memory/a.md").new_path == (
        "data/memories/a.md"
    )
    assert migrate_workspace.map_legacy_path("./.agents/skills-lock.json").new_path == (
        ".agents/skills-lock.json"
    )


# rewrite_legacy_references


def test_rewrite_legacy_references_rewrites_absolute_roots_longest_first() -> None:
    text = "cat /mngr/code/runtime/oom_priority/events/shed.jsonl\nls /mngr/agents\n"
    rewritten, substitutions = migrate_workspace.rewrite_legacy_references(text)
    assert (
        "/home/user/workspace/data/.state/oom_priority/events/shed.jsonl" in rewritten
    )
    assert "/home/user/.mngr/agents" in rewritten
    assert "/mngr" not in rewritten
    assert substitutions


def test_rewrite_legacy_references_rewrites_the_old_safety_net_symlinks() -> None:
    rewritten, _ = migrate_workspace.rewrite_legacy_references(
        "cd /code && ls /worktree/x\n"
    )
    assert rewritten == "cd /home/user/workspace && ls /home/user/worktrees/x\n"


def test_rewrite_legacy_references_keeps_directory_prefixes_intact() -> None:
    rewritten, _ = migrate_workspace.rewrite_legacy_references(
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
    rewritten, _ = migrate_workspace.rewrite_legacy_references(
        "TICKETS_DIR=/mngr/code/runtime/tickets\n"
    )
    assert rewritten == "TICKETS_DIR=/home/user/workspace/data/.tickets\n"


def test_rewrite_legacy_references_leaves_single_segment_words_in_prose_alone() -> None:
    # A bare-word rule from `changelog/` or `scripts/` would fire on ordinary
    # English; only the slash-terminated form may.
    rewritten, substitutions = migrate_workspace.rewrite_legacy_references(
        "Add a changelog entry, then run the scripts and check the uploads.\n"
    )
    assert substitutions == []
    assert rewritten.startswith("Add a changelog entry")


def test_rewrite_legacy_references_does_not_match_mid_token_or_already_current_paths() -> (
    None
):
    text = "myruntime/x\n/coder/bin\ndata/runtime/x\n/home/user/workspace/system/scripts/a.py\n"
    rewritten, substitutions = migrate_workspace.rewrite_legacy_references(text)
    assert rewritten == text
    assert substitutions == []


def test_rewrite_legacy_references_reports_every_substitution_with_its_line() -> None:
    _, substitutions = migrate_workspace.rewrite_legacy_references(
        "line one is clean\nls /mngr/code\n"
    )
    assert [(sub.line_number, sub.old_text, sub.new_text) for sub in substitutions] == [
        (2, "/mngr/code", "/home/user/workspace")
    ]


def test_rewrite_legacy_references_leaves_ambiguous_prefixes_for_the_agent() -> None:
    text = "from libs.email_triage import run\nopen('runtime/email_triage/x.json')\n"
    rewritten, _ = migrate_workspace.rewrite_legacy_references(text)
    assert "runtime/email_triage" in rewritten


# parse_baseline_diff


def test_parse_baseline_diff_maps_paths_only_for_a_pre_declutter_source() -> None:
    lines = ["A\truntime/memory/a.md", "M\tCLAUDE.md", "R100\told.py\tlibs/dash/new.py"]
    pre = migrate_workspace.parse_baseline_diff(
        lines, migrate_workspace.LAYOUT_PRE_DECLUTTER
    )
    assert [(entry.status, entry.path, entry.mapped_path) for entry in pre] == [
        ("A", "runtime/memory/a.md", "data/memories/a.md"),
        ("M", "CLAUDE.md", "CLAUDE.md"),
        # A rename is reported at its new path -- that is where the content is.
        ("R100", "libs/dash/new.py", "system/apps/dash/new.py"),
    ]
    assert pre[2].is_ambiguous

    current = migrate_workspace.parse_baseline_diff(
        lines, migrate_workspace.LAYOUT_CURRENT
    )
    assert [entry.mapped_path for entry in current] == [
        "runtime/memory/a.md",
        "CLAUDE.md",
        "libs/dash/new.py",
    ]


# classify_branches


def test_classify_branches_splits_merged_from_unmerged() -> None:
    refs = [
        "aaa1111 mngr/add-dashboard",
        "bbb2222 mngr/fix-triage",
        "ccc3333 mngr/workspace-main",
    ]
    merged = ["  mngr/add-dashboard", "* mngr/workspace-main"]
    classification = migrate_workspace.classify_branches(
        refs, merged, "mngr/workspace-main"
    )
    assert classification.merged == [{"branch": "mngr/add-dashboard", "tip": "aaa1111"}]
    # Unmerged branches carry work the migrated tree does not contain.
    assert classification.unmerged == [{"branch": "mngr/fix-triage", "tip": "bbb2222"}]


def test_classify_branches_excludes_the_checked_out_branch() -> None:
    classification = migrate_workspace.classify_branches(
        ["aaa1111 mngr/workspace-main"],
        ["* mngr/workspace-main"],
        "mngr/workspace-main",
    )
    assert classification.merged == []
    assert classification.unmerged == []


def test_classify_branches_tolerates_worktree_and_blank_ref_lines() -> None:
    # `git branch --merged` marks a branch checked out in another worktree with
    # `+`, and both listings can carry blank lines.
    classification = migrate_workspace.classify_branches(
        ["aaa1111 mngr/a", "", "bbb2222 mngr/b"], ["+ mngr/a", ""], "mngr/head"
    )
    assert classification.merged == [{"branch": "mngr/a", "tip": "aaa1111"}]
    assert classification.unmerged == [{"branch": "mngr/b", "tip": "bbb2222"}]


# agents


def test_is_excluded_agent_excludes_the_source_primary_by_label_or_name() -> None:
    assert migrate_workspace.is_excluded_agent("anything", {"is_primary": "true"})
    assert migrate_workspace.is_excluded_agent(
        migrate_workspace.EXCLUDED_AGENT_NAME, {}
    )
    assert migrate_workspace.is_excluded_agent("chat-1", {"user_created": "true"}) == ""


def test_resolve_agent_sessions_maps_history_ids_to_files_in_order() -> None:
    history = "sess-a startup\nsess-b clear\nsess-c compact\n"
    paths = [
        "/mngr/agents/x/plugin/claude/anthropic/projects/-mngr-code/sess-c.jsonl",
        "/mngr/agents/x/plugin/claude/anthropic/projects/-mngr-code/sess-a.jsonl",
    ]
    files, unresolved = migrate_workspace.resolve_agent_sessions(history, paths)
    # History order is preserved so the LAST --adopt is the most recent session,
    # which is the one mngr resumes on startup.
    assert files == (
        "/mngr/agents/x/plugin/claude/anthropic/projects/-mngr-code/sess-a.jsonl",
        "/mngr/agents/x/plugin/claude/anthropic/projects/-mngr-code/sess-c.jsonl",
    )
    assert unresolved == ("sess-b",)


def test_resolve_agent_sessions_dedupes_repeated_ids() -> None:
    history = "sess-a startup\nsess-a resume\nsess-a resume\n"
    files, unresolved = migrate_workspace.resolve_agent_sessions(
        history, ["/p/sess-a.jsonl"]
    )
    assert files == ("/p/sess-a.jsonl",)
    assert unresolved == ()


def test_resolve_agent_sessions_handles_an_agent_that_never_ran() -> None:
    assert migrate_workspace.resolve_agent_sessions("", ["/p/sess-a.jsonl"]) == ((), ())
    assert migrate_workspace.resolve_agent_sessions("\n  \n", []) == ((), ())


def test_plan_agent_names_auto_suffixes_collisions() -> None:
    plan = migrate_workspace.plan_agent_names(
        ["dashboard", "dashboard-2"],
        [("id-1", "dashboard"), ("id-2", "triage"), ("id-3", "dashboard")],
    )
    assert plan["id-2"] == "triage"
    # Keyed by agent id, so two source agents sharing a name (one of them a
    # preserved agent whose name a later one reused) both get a distinct name
    # instead of collapsing into one entry.
    assert plan["id-1"] == "dashboard-3"
    assert plan["id-3"] == "dashboard-4"


def test_plan_agent_names_avoids_names_taken_earlier_in_the_same_plan() -> None:
    plan = migrate_workspace.plan_agent_names(
        [], [("id-1", "a"), ("id-2", "a"), ("id-3", "a")]
    )
    assert sorted(plan.values()) == ["a", "a-2", "a-3"]


def test_derive_recreate_labels_keeps_the_original_creation_band() -> None:
    assert migrate_workspace.derive_recreate_labels(
        {"agent_created": "true", "project": "dash", "is_primary": "false"}
    ) == ["agent_created=true", "project=dash"]
    assert migrate_workspace.derive_recreate_labels({"user_created": "true"}) == [
        "user_created=true"
    ]
    # No creation label at all (an early or hand-made agent) defaults to
    # user_created, so the recreated chat is not shed ahead of workers.
    assert migrate_workspace.derive_recreate_labels({"project": "dash"}) == [
        "user_created=true",
        "project=dash",
    ]


def _flag_values(argv: list[str], flag: str) -> list[str]:
    return [argv[i + 1] for i, token in enumerate(argv) if token == flag]


def test_build_recreate_argv_adopts_every_session_and_stays_dormant_capable() -> None:
    argv = migrate_workspace.build_recreate_argv(
        "dashboard",
        "claude",
        ["/s/a.jsonl", "/s/b.jsonl"],
        {"user_created": "true"},
        "/home/user/workspace",
        "agent-0f3c",
    )
    assert argv[:3] == ["mngr", "create", "dashboard"]
    # The harness is selected with --type, as the chat app does (there is no
    # per-harness create template); `transfer = none` comes from the chat role template.
    assert _flag_values(argv, "--type") == ["claude"]
    assert _flag_values(argv, "--template") == ["chat"]
    assert "--transfer" not in argv
    assert "--no-connect" in argv
    assert _flag_values(argv, "--adopt") == ["/s/a.jsonl", "/s/b.jsonl"]
    assert argv[argv.index("--label") + 1] == "user_created=true"
    # The caller's fresh id, which also names the agent's chat, as the chat app's creates do.
    assert _flag_values(argv, "--id") == ["agent-0f3c"]
    assert _flag_values(argv, "--env") == ["MINDS_CHAT_ID=agent-0f3c"]
    # No account: the workspace's default account.
    assert _flag_values(argv, "--from") == [":/home/user/workspace"]
    assert "account=" not in " ".join(argv)


def test_build_recreate_argv_binds_a_claude_chat_to_its_account_through_the_config_dir() -> (
    None
):
    argv = migrate_workspace.build_recreate_argv(
        "main-chat",
        "claude",
        ["/s/a.jsonl"],
        {"user_created": "true"},
        "/home/user/workspace",
        "agent-0f3c",
        account_dir="/home/user/.minds/accounts/ff2ef7e5",
    )
    # The binding rides the create, as the chat app's does: claude reads the
    # account's config dir from the env file mngr sources into its session.
    assert _flag_values(argv, "--env") == [
        "MINDS_CHAT_ID=agent-0f3c",
        "CLAUDE_CONFIG_DIR=/home/user/.minds/accounts/ff2ef7e5",
    ]
    assert "--extra-provision-command" not in argv
    assert "account=ff2ef7e5" in _flag_values(argv, "--label")


def test_build_recreate_argv_binds_a_codex_chat_by_relinking_auth_json_in_its_own_folder() -> (
    None
):
    argv = migrate_workspace.build_recreate_argv(
        "bp-worktree",
        "codex",
        ["/s/rollout-2026-11-01T10-00-00-abc.jsonl"],
        {"user_created": "true"},
        "/home/user/project-worktrees/beautiful-pixels/codex-3",
        "agent-0f3c",
        account_dir="/home/user/.minds/accounts/7d36a9d4",
    )
    assert _flag_values(argv, "--type") == ["codex"]
    # Codex is bound after provisioning, by repointing the auth.json link mngr
    # wrote under the agent's codex home at the account's copy; the state dir
    # is only known then, so the command leaves it to the shell.
    (command,) = _flag_values(argv, "--extra-provision-command")
    assert command == (
        'mkdir -p "$MNGR_AGENT_STATE_DIR"/plugin/codex/home && '
        "ln -sfn '/home/user/.minds/accounts/7d36a9d4/auth.json' "
        '"$MNGR_AGENT_STATE_DIR"/plugin/codex/home/auth.json'
    )
    assert _flag_values(argv, "--env") == ["MINDS_CHAT_ID=agent-0f3c"]
    assert "account=7d36a9d4" in _flag_values(argv, "--label")
    # A project-folder agent is recreated in its folder rather than the checkout.
    assert _flag_values(argv, "--from") == [
        ":/home/user/project-worktrees/beautiful-pixels/codex-3"
    ]


def _run_recreate_agents(
    tmp_path: Path,
    checkout: Path,
    agents: list[dict[str, object]],
    staged_session_names: tuple[str, ...],
    existing_names: tuple[str, ...] = (),
    is_checkpoint_dir_given: bool = True,
) -> tuple[int, list[list[str]]]:
    """Run ``recreate-agents`` against a fake ``mngr`` that records each call and answers ``ls`` and ``create``."""
    sessions = tmp_path / "sessions"
    sessions.mkdir(exist_ok=True)
    for name in staged_session_names:
        (sessions / name).write_text("{}\n")
    calls = tmp_path / "mngr-calls.jsonl"
    fake_mngr = tmp_path / "mngr"
    fake_mngr.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        f"with open({str(calls)!r}, 'a') as f:\n"
        "    f.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "if sys.argv[1] == 'ls':\n"
        f"    print(json.dumps({{'agents': [{{'name': n}} for n in {list(existing_names)!r}]}}))\n"
    )
    fake_mngr.chmod(0o755)
    inventory = tmp_path / "agents.json"
    inventory.write_text(json.dumps({"host_dir": "/home/user/.mngr", "agents": agents}))
    code = migrate_workspace.main(
        [
            "recreate-agents",
            *(
                ["--checkpoint-dir", str(tmp_path / "checkpoints")]
                if is_checkpoint_dir_given
                else []
            ),
            "--agents-json",
            str(inventory),
            "--sessions-dir",
            str(sessions),
            "--source-repo-root",
            "/mngr-vol/home/workspace",
            "--local-repo-root",
            str(checkout),
            "--mngr-binary",
            str(fake_mngr),
        ]
    )
    return code, [json.loads(line) for line in calls.read_text().splitlines()]


def _checkout_chat(
    agent_id: str, name: str, labels: dict[str, str]
) -> dict[str, object]:
    return {
        "agent_id": agent_id,
        "name": name,
        "harness": "claude",
        "session_files": [
            f"/mngr-vol/home/.claude/projects/-mngr-vol-home-workspace/{agent_id}.jsonl"
        ],
        "work_dir": "/mngr-vol/home/workspace",
        "account_id": "",
        "labels": labels,
        "excluded_because": "",
    }


def test_recreate_agents_puts_a_checkout_chat_in_this_checkout_when_run_from_a_worktree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    # The migrator runs in its own worktree; a create that fell back to the git root
    # of that cwd would file every recreated chat, and its adopted sessions, under
    # the migrator's worktree instead of the workspace checkout.
    checkout = tmp_path / "workspace"
    worktree = tmp_path / "worktrees" / "migrate-workspace-1cd2"
    checkout.mkdir()
    worktree.mkdir(parents=True)
    monkeypatch.chdir(worktree)

    code, calls = _run_recreate_agents(
        tmp_path,
        checkout,
        [
            _checkout_chat(
                "agent-297279d0", "Action-item-cards", {"user_created": "true"}
            )
        ],
        ("agent-297279d0.jsonl",),
    )

    assert code == 0, capfd.readouterr().out
    (create,) = [argv for argv in calls if argv[0] == "create"]
    assert _flag_values(create, "--from") == [f":{checkout}"]


def test_recreate_agents_keeps_its_ledger_in_this_checkout_when_run_from_a_worktree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    # The migrator's worktree is destroyed with the migrator, and a merge carries
    # nothing git ignores, so a ledger written under the cwd's own data/ never
    # reaches the lead that reads it.
    checkout = tmp_path / "workspace"
    worktree = tmp_path / "worktrees" / "migrate-workspace-1cd2"
    checkout.mkdir()
    worktree.mkdir(parents=True)
    monkeypatch.chdir(worktree)

    code, _ = _run_recreate_agents(
        tmp_path,
        checkout,
        [_checkout_chat("agent-297279d0", "Action-item-cards", {})],
        ("agent-297279d0.jsonl",),
        is_checkpoint_dir_given=False,
    )

    assert code == 0, capfd.readouterr().out
    ledger = checkout / "data/.tasks/migrate-workspace/recreated-agents.jsonl"
    (record,) = [json.loads(line) for line in ledger.read_text().splitlines()]
    assert record["source_agent_id"] == "agent-297279d0"
    assert not (worktree / "data").exists()


# copy-data


def _put_executable_on_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, script: str
) -> None:
    """Put an executable ``name`` running ``script`` first on PATH."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    executable = bin_dir / name
    executable.write_text(script)
    executable.chmod(0o755)
    if not os.environ["PATH"].startswith(f"{bin_dir}{os.pathsep}"):
        monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")


def _put_a_local_ssh_on_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prelude: str = ""
) -> None:
    """Put an ``ssh`` on PATH that runs the remote command on this machine.

    rsync then makes a real transfer between two local directories through the
    same remote-shell option the script builds for the source workspace.
    ``prelude`` is Python run on each invocation before the command.
    """
    _put_executable_on_path(
        tmp_path,
        monkeypatch,
        "ssh",
        "#!/usr/bin/env python3\n"
        "import os, sys\n"
        f"{prelude}"
        "args = sys.argv[1:]\n"
        "host = next(i for i, arg in enumerate(args) if arg.endswith('source-host'))\n"
        "command = [arg for arg in args[host + 1:] if arg != '--']\n"
        "os.execvp('sh', ['sh', '-c', ' '.join(command)])\n",
    )


def _copy_data(tmp_path: Path, source_repo_root: Path, checkout: Path) -> int:
    return migrate_workspace.main(
        [
            "copy-data",
            "--ssh-host",
            "source-host",
            "--ssh-port",
            "22",
            "--ssh-user",
            "root",
            "--ssh-key",
            str(tmp_path / "key"),
            "--repo-root",
            str(source_repo_root),
            "--layout",
            migrate_workspace.LAYOUT_CURRENT,
            "--local-repo-root",
            str(checkout),
        ]
    )


def test_copy_data_lands_in_this_checkout_and_keeps_what_is_already_here(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    _put_a_local_ssh_on_path(tmp_path, monkeypatch)
    source = tmp_path / "source" / "workspace"
    for relative, text in (
        ("data/documents/notes.md", "written in the old workspace\n"),
        ("data/documents/README.md", "the same on both sides\n"),
        ("data/memories/MEMORY.md", "the old workspace's memory index\n"),
        ("data/documents/résumé.md", "the old workspace's resume\n"),
        ("data/.secrets/anthropic.env", "ANTHROPIC_API_KEY=old\n"),
        ("data/.secrets/restic.env", "RESTIC_PASSWORD=old\n"),
        ("data/.state/user_timezone", "America/Los_Angeles\n"),
        ("data/.state/update-apply/run.json", "{}\n"),
        ("data/.state/share_gateway/Caddyfile", "old.example.com\n"),
        ("data/.state/paseo-relay/snapshot.json", "{}\n"),
    ):
        (source / relative).parent.mkdir(parents=True, exist_ok=True)
        (source / relative).write_text(text)
    checkout = tmp_path / "workspace"
    for relative, text in (
        ("data/documents/README.md", "the same on both sides\n"),
        ("data/memories/MEMORY.md", "a memory made here\n"),
        ("data/documents/résumé.md", "a resume written here\n"),
    ):
        (checkout / relative).parent.mkdir(parents=True, exist_ok=True)
        (checkout / relative).write_text(text)
    # The README is the same file with another timestamp, as a template's seeded
    # files are in any two workspaces: it must not be reported as differing.
    os.utime(checkout / "data/documents/README.md", (1_700_000_000, 1_700_000_000))
    # The migrator runs in its own worktree, whose data/ a merge never carries.
    worktree = tmp_path / "worktrees" / "migrate-workspace-1cd2"
    worktree.mkdir(parents=True)
    monkeypatch.chdir(worktree)
    # A container may run with no locale set, where rsync escapes a non-ASCII
    # file name in what it prints unless told not to.
    monkeypatch.setenv("LC_ALL", "C")

    code = _copy_data(tmp_path, source, checkout)

    captured = capfd.readouterr()
    assert code == 0, captured.err
    assert (checkout / "data/documents/notes.md").read_text() == (
        "written in the old workspace\n"
    )
    assert (checkout / "data/.secrets/anthropic.env").read_text() == (
        "ANTHROPIC_API_KEY=old\n"
    )
    assert not (checkout / "data/.secrets/restic.env").exists()
    assert (checkout / "data/memories/MEMORY.md").read_text() == "a memory made here\n"
    report = json.loads(captured.out)
    assert report["kept_here"] == ["documents/résumé.md", "memories/MEMORY.md"]
    assert (checkout / "data/.state/user_timezone").read_text() == (
        "America/Los_Angeles\n"
    )
    # The old machine's own state stays, and so does state nobody has sorted.
    assert not (checkout / "data/.state/share_gateway").exists()
    assert not (checkout / "data/.state/paseo-relay").exists()
    assert not (worktree / "data").exists()


def _with_run_in_flight(
    pid: int, is_enabled: bool | None
) -> Callable[[RoutineState], RoutineState]:
    current_run = CurrentRun(
        run_id=RunId.generate(),
        pid=pid,
        trigger=RunTrigger.SCHEDULED,
        started_at=datetime(2026, 12, 9, 18, 0, tzinfo=timezone.utc),
        command_pgid=pid,
    )

    def transform(state: RoutineState) -> RoutineState:
        return state.model_copy_update(
            to_update(state.field_ref().current_run, current_run),
            to_update(state.field_ref().is_enabled, is_enabled),
            to_update(state.field_ref().chat_id, f"agent-chat-of-{pid}"),
        )

    return transform


def test_copy_data_brings_a_routines_history_without_the_run_it_had_in_flight(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    # A run in flight names a process and a process group of the old machine.
    # Here the tick would take the run for one a dead runner left, and stop
    # whatever process group has that number on this machine, so the tick here
    # stays off until the copy has landed and cleared it.
    source = tmp_path / "source" / "workspace"
    checkout = tmp_path / "workspace"
    theirs = FileStateStore(paths=RoutinesPaths(repo_root=source))
    ours = FileStateStore(paths=RoutinesPaths(repo_root=checkout))
    tick_probes = tmp_path / "tick-probes.txt"
    _put_a_local_ssh_on_path(
        tmp_path,
        monkeypatch,
        prelude=(
            "import fcntl\n"
            f"with open({str(ours.paths.tick_lock_path)!r}, 'a+') as lock:\n"
            "    try:\n"
            "        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
            "        probe = 'free'\n"
            "    except BlockingIOError:\n"
            "        probe = 'held'\n"
            f"with open({str(tick_probes)!r}, 'a') as probes:\n"
            "    probes.write(probe + '\\n')\n"
        ),
    )
    digest, caretaker = RoutineId("daily-digest"), RoutineId("caretaker")
    theirs.update(digest, _with_run_in_flight(4242, is_enabled=False))
    run_log = theirs.paths.run_log_path(digest, RunId.generate())
    run_log.parent.mkdir(parents=True)
    run_log.write_text("sent the digest\n")
    ours.update(caretaker, _with_run_in_flight(os.getpid(), is_enabled=None))

    code = _copy_data(tmp_path, source, checkout)

    assert code == 0, capfd.readouterr().err
    brought = ours.read(digest)
    assert brought.is_enabled is False
    assert brought.current_run is None
    assert brought.chat_id is None
    assert (checkout / run_log.relative_to(source)).read_text() == "sent the digest\n"
    here = ours.read(caretaker)
    assert here.current_run is not None and here.current_run.pid == os.getpid()
    assert here.chat_id == f"agent-chat-of-{os.getpid()}"
    # The first ssh is the copy's; the last is the comparison's, after it.
    probes = tick_probes.read_text().split()
    assert (probes[0], probes[-1]) == ("held", "free")


def test_copy_data_carries_on_when_files_vanish_from_the_live_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "source" / "workspace"
    checkout = tmp_path / "workspace"
    for root, text in (
        (source, "a draft there\n"),
        (checkout, "a longer draft here\n"),
    ):
        (root / "data/documents").mkdir(parents=True)
        (root / "data/documents/draft.md").write_text(text)
    real_rsync = shutil.which("rsync")
    assert real_rsync is not None
    _put_a_local_ssh_on_path(tmp_path, monkeypatch)
    # The copy run ends as rsync's does when a file vanishes mid-transfer, and
    # the draft is deleted on the source between the quick check and the
    # checksum run.
    _put_executable_on_path(
        tmp_path,
        monkeypatch,
        "rsync",
        "#!/usr/bin/env python3\n"
        "import os, subprocess, sys\n"
        f"real = {real_rsync!r}\n"
        "args = sys.argv[1:]\n"
        "if '--server' in args:\n"
        "    os.execv(real, [real, *args])\n"
        "if '--checksum' in args:\n"
        f"    os.remove({str(source / 'data/documents/draft.md')!r})\n"
        "code = subprocess.call([real, *args])\n"
        "if code == 0 and '--ignore-existing' in args:\n"
        "    print('file has vanished: \"/source/data/scratch.tmp\"', file=sys.stderr)\n"
        "    code = 24\n"
        "sys.exit(code)\n",
    )

    code = _copy_data(tmp_path, source, checkout)

    captured = capfd.readouterr()
    assert code == 0, captured.err
    assert json.loads(captured.out)["kept_here"] == []
    assert "file has vanished" in captured.err


def test_copy_data_reports_an_unreachable_source_as_a_lapsed_grant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    _put_executable_on_path(
        tmp_path,
        monkeypatch,
        "ssh",
        "#!/bin/sh\necho 'Permission denied (publickey).' >&2\nexit 255\n",
    )
    checkout = tmp_path / "workspace"
    checkout.mkdir()

    code = _copy_data(tmp_path, tmp_path / "source" / "workspace", checkout)

    assert code == migrate_workspace.EXIT_SSH_UNREACHABLE
    assert json.loads(capfd.readouterr().err)["error"] == "ssh_unreachable"


def test_recreate_agents_keeps_a_chats_title_and_records_under_its_new_id(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    # The chat app titles a chat by its display_name label and keeps its records in a
    # folder named by its agent's id, which a recreated chat no longer shares.
    checkout = tmp_path / "workspace"
    source_records = checkout / "data/.apps/chat/chats/agent-d10a7b7a"
    source_records.mkdir(parents=True)
    (source_records / "authors.jsonl").write_text('{"message_id": "m-1"}\n')

    code, calls = _run_recreate_agents(
        tmp_path,
        checkout,
        [
            _checkout_chat(
                "agent-d10a7b7a",
                "Main",
                {"user_created": "true", "display_name": "Main"},
            )
        ],
        ("agent-d10a7b7a.jsonl",),
        existing_names=("Main",),
    )

    assert code == 0, capfd.readouterr().out
    (create,) = [argv for argv in calls if argv[0] == "create"]
    assert create[1] == "Main-2"
    assert "display_name=Main 2" in _flag_values(create, "--label")
    assert ["stop", "Main-2"] in calls
    (created_id,) = _flag_values(create, "--id")
    assert created_id != "agent-d10a7b7a"
    copied = checkout / "data/.apps/chat/chats" / created_id / "authors.jsonl"
    assert copied.read_text() == (source_records / "authors.jsonl").read_text()


def test_recreate_agents_leaves_the_records_of_a_chat_that_ran_on_several_agents(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    # Such a chat keeps its records under its first member's id, in a record naming agents that are not
    # here, so neither member's recreated agent takes them over; the second has no folder of its own.
    checkout = tmp_path / "workspace"
    chats_root = checkout / "data/.apps/chat/chats"
    FileChatRecordStore(root=chats_root).write(
        make_two_member_chat_record("agent-5e1f0a2b", "agent-77c4d9e3")
    )

    code, calls = _run_recreate_agents(
        tmp_path,
        checkout,
        [
            _checkout_chat("agent-5e1f0a2b", "Planning", {"user_created": "true"}),
            _checkout_chat("agent-77c4d9e3", "Planning-next", {"user_created": "true"}),
        ],
        ("agent-5e1f0a2b.jsonl", "agent-77c4d9e3.jsonl"),
    )

    assert code == 0, capfd.readouterr().out
    created_ids = [
        _flag_values(argv, "--id")[0] for argv in calls if argv[0] == "create"
    ]
    assert len(created_ids) == 2
    assert not any((chats_root / created_id).exists() for created_id in created_ids)
    ledger = [
        json.loads(line)
        for line in (tmp_path / "checkpoints" / "recreated-agents.jsonl")
        .read_text()
        .splitlines()
    ]
    assert [entry["chat_records"] for entry in ledger] == [
        "left in place: the source chat's record names its agents by their old ids"
    ] * 2


def test_account_binding_args_leaves_another_harness_on_the_default_account() -> None:
    assert (
        migrate_workspace.account_binding_args(
            "pi-coding", "/home/user/.minds/accounts/x"
        )
        == []
    )


def test_account_process_env_scopes_a_claude_create_to_the_account_folder() -> None:
    # Without a per-agent config dir, mngr files an adopted session under the
    # create process's CLAUDE_CONFIG_DIR, so the create itself has to run in the
    # account's scope or the session lands in the migrating chat's account.
    assert migrate_workspace.account_process_env(
        "claude", "/home/user/.minds/accounts/ff2ef7e5"
    ) == {"CLAUDE_CONFIG_DIR": "/home/user/.minds/accounts/ff2ef7e5"}
    # An unbound claude chat, a codex chat (its rollouts go into the agent's own
    # codex home), and another harness leave the create's environment alone.
    assert migrate_workspace.account_process_env("claude", "") == {}
    assert (
        migrate_workspace.account_process_env(
            "codex", "/home/user/.minds/accounts/7d36a9d4"
        )
        == {}
    )
    assert (
        migrate_workspace.account_process_env(
            "pi-coding", "/home/user/.minds/accounts/x"
        )
        == {}
    )


def test_resolve_codex_session_adopts_the_recorded_root_rollout() -> None:
    rollouts = [
        "/h/agents/a/plugin/codex/home/sessions/2026/11/01/rollout-2026-11-01T09-00-00-id-one.jsonl",
        "/h/agents/a/plugin/codex/home/sessions/2026/11/02/rollout-2026-11-02T09-00-00-id-two.jsonl",
    ]
    assert migrate_workspace.resolve_codex_session("id-one", rollouts) == (
        (rollouts[0],),
        (),
    )
    # No recorded root: the newest rollout, by the timestamp in its name.
    assert migrate_workspace.resolve_codex_session("", rollouts) == ((rollouts[1],), ())
    # A recorded root with no file is reported, not silently dropped.
    assert migrate_workspace.resolve_codex_session("id-gone", rollouts) == (
        (),
        ("id-gone",),
    )
    assert migrate_workspace.resolve_codex_session("", []) == ((), ())


def test_the_data_copy_leaves_the_sources_run_state_behind_and_brings_its_backlog(
    tmp_path: Path,
) -> None:
    """Run through rsync itself, as the worker runs it: the flags must say what the copy does."""
    source = tmp_path / "source-data"
    kept = [
        ".tickets/wor-22lw.md",
        ".tickets/wor-92bv.md",
        ".tasks/holiday-flights/notes.md",
        ".tasks/fetch-process-show/flights/sample.json",
        ".apps/work-list/links.json",
        ".secrets/anthropic.env",
        # What the user chose, and what their routines have run, of the machine state.
        ".state/jobs/work-dashboard-refresh/last_success",
        ".state/caretaker/permissions.md",
        ".state/user_timezone",
        ".state/user_timezone_source",
        ".state/update-apply/settings.json",
        ".state/update-apply/skipped-target.json",
        ".state/update-apply/dismissals.json",
        ".state/routines/daily-digest/state.json",
        ".state/routines/daily-digest/runs/run-8f2c/log",
        ".state/routines/events/runs/events.jsonl",
        ".state/system_interface/avatar_selection.json",
        ".state/system_interface/tour.json",
        ".state/system_interface/resource_gauge_state.json",
    ]
    left_behind = [
        ".tickets/wor-step-kr6n.md",
        ".tickets/cod-step-jivt.md",
        ".tasks/update-self/task.md",
        ".tasks/migrate-workspace/recreated-agents.jsonl",
        ".tasks/launch-task/daily-digest/task.md",
        ".tasks/harden/update-instagram-dms/reports/consumed/done.md",
        ".tasks/critical-live/update-chat/.git",
        ".tasks/run-in-background/backup-this/output.log",
        ".secrets/restic.env",
        ".secrets/restic.env.pending",
        ".secrets/share_tls/cert.pem",
        # The rest of the machine state stays with its machine, whatever wrote it.
        ".state/apps.toml",
        ".state/backup_setup/state.json",
        ".state/initial_data/state.json",
        ".state/update-apply/run.json",
        ".state/update-apply/schedule.json",
        ".state/share_gateway/Caddyfile",
        ".state/system_interface/desktops.json",
        ".state/system_interface/clients.json",
        ".state/system_interface/users.json",
        ".state/system_interface/placements/work-prs/c-studio.json",
        ".state/system_interface/window_paths/c-studio.json",
        ".state/routines/tick.lock",
        ".state/routines/housekeeping.json",
        ".state/routines/daily-digest/run.lock",
        ".state/routines/events/runs/ledger.lock",
        ".state/a-program-written-later/state.json",
    ]
    for relative in [*kept, *left_behind]:
        (source / relative).parent.mkdir(parents=True, exist_ok=True)
        (source / relative).write_text(relative)
    destination = tmp_path / "data"
    destination.mkdir()

    subprocess.run(
        [
            "rsync",
            "-a",
            *migrate_workspace.data_rsync_filter_args("current"),
            f"{source}/",
            f"{destination}/",
        ],
        check=True,
        capture_output=True,
    )

    arrived = sorted(
        str(path.relative_to(destination))
        for path in destination.rglob("*")
        if path.is_file()
    )
    assert arrived == sorted(kept)


def test_the_data_copy_of_a_pre_declutter_source_leaves_its_share_behind(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source-runtime"
    kept = ["secrets/anthropic.env", "memory/MEMORY.md", "dashboard/records.json"]
    left_behind = ["secrets/share_grants.toml", "secrets/restic.env"]
    for relative in [*kept, *left_behind]:
        (source / relative).parent.mkdir(parents=True, exist_ok=True)
        (source / relative).write_text(relative)
    destination = tmp_path / "data"
    destination.mkdir()

    subprocess.run(
        [
            "rsync",
            "-a",
            *migrate_workspace.data_rsync_filter_args("pre-declutter"),
            f"{source}/",
            f"{destination}/",
        ],
        check=True,
        capture_output=True,
    )

    arrived = sorted(
        str(path.relative_to(destination))
        for path in destination.rglob("*")
        if path.is_file()
    )
    assert arrived == sorted(kept)


def test_parse_agent_record_reads_a_deleted_agent_from_its_preservation_manifest() -> (
    None
):
    manifest = """{"schema_version": 1, "preserved_at": "2026-11-20T20:09:00Z",
      "identity": {"host_id": "host-bcf8c1b2824a4126a966d793db48ca05", "host_name": "geebspace",
        "provider_name": "local", "agent_id": "agent-154bad73d0334788a0a157b4c8343047",
        "agent_name": "Notes-file-location", "agent_type": "claude",
        "labels": {"account": "7d2cec44336e4fcd88b8865bfdff5a68", "user_created": "true"}},
      "items": [], "transcript_flush": []}"""

    record = migrate_workspace.parse_agent_record(
        manifest, is_preserved=True, fallback_name="Notes-file-location--agent-154b"
    )

    assert record == migrate_workspace.AgentRecord(
        name="Notes-file-location",
        agent_id="agent-154bad73d0334788a0a157b4c8343047",
        harness="claude",
        labels={"account": "7d2cec44336e4fcd88b8865bfdff5a68", "user_created": "true"},
        work_dir="",
    )


def test_the_sources_state_entries_are_sorted_into_brought_left_and_to_decide() -> None:
    """Every top-level entry of the source's .state/ lands in one of three lists, so a kind of state no one
    has classified yet reaches the user as a decision rather than being copied or lost unnoticed."""
    entries = migrate_workspace.classify_state_entries(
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

    assert entries == migrate_workspace.StateEntries(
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

    entries = migrate_workspace.classify_state_entries(sorted(named))

    assert named
    assert entries.unclassified == ()


def test_state_entries_sorts_what_the_source_keeps_about_its_machine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    _put_a_local_ssh_on_path(tmp_path, monkeypatch)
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
            migrate_workspace.LAYOUT_CURRENT,
        ]
    )

    captured = capfd.readouterr()
    assert code == 0, captured.err
    report = json.loads(captured.out)
    assert report["carried"] == ["user_timezone"]
    assert report["left_behind"] == ["apps.toml"]
    # A name with a space in it is one entry.
    assert report["unclassified"] == ["garden log"]


def test_an_archive_with_no_record_of_its_own_is_read_from_its_folder_name() -> None:
    """The oldest deleted chats' archives hold a transcript and no manifest or data.json: the folder's
    ``<name>--<agent id>`` still says which agent it was, so it is counted with the other deleted chats."""
    assert migrate_workspace.agent_record_from_archive_name(
        "Chat-1--agent-22c2e7dcf5224a5182d6a5e16d9c71a1", is_codex=False
    ) == migrate_workspace.AgentRecord(
        name="Chat-1",
        agent_id="agent-22c2e7dcf5224a5182d6a5e16d9c71a1",
        harness=migrate_workspace.HARNESS_CLAUDE,
        labels={},
        work_dir="",
    )
    assert migrate_workspace.agent_record_from_archive_name(
        "A--b--agent-ab12", is_codex=True
    ) == migrate_workspace.AgentRecord(
        name="A--b",
        agent_id="agent-ab12",
        harness=migrate_workspace.HARNESS_CODEX,
        labels={},
        work_dir="",
    )
    assert (
        migrate_workspace.agent_record_from_archive_name("notes.txt", is_codex=False)
        is None
    )


def test_parse_agent_record_reads_a_live_agent_and_a_pre_manifest_archive_from_data_json() -> (
    None
):
    data = """{"name": "Main", "id": "agent-d10a7b7a564b4e0b9c3bb542d77a97d4", "type": "codex",
      "work_dir": "/mngr-vol/home/workspace", "labels": {"account": "4a61187ada4a4009be59523c69e79189"}}"""

    live = migrate_workspace.parse_agent_record(
        data, is_preserved=False, fallback_name="x"
    )
    legacy = migrate_workspace.parse_agent_record(
        data, is_preserved=True, fallback_name="x"
    )

    assert live == legacy
    assert live is not None
    assert (live.name, live.harness, live.work_dir) == (
        "Main",
        "codex",
        "/mngr-vol/home/workspace",
    )
    assert migrate_workspace.parse_agent_record("not json", False, "x") is None
    assert migrate_workspace.parse_agent_record("[1, 2]", False, "x") is None


# ports

_SUPERVISORD_SNIPPET = """
[program:dashboard]
command=python3 system/scripts/oom_tag_service.py user bash -c "python3 system/scripts/forward_port.py --url http://localhost:8091 --name dashboard && uv run dashboard"

[program:cron]
command=cron -f
"""


def test_parse_supervisord_ports_reads_the_forward_port_call() -> None:
    ports = migrate_workspace.parse_supervisord_ports(_SUPERVISORD_SNIPPET)
    assert [(port.name, port.port) for port in ports] == [("dashboard", 8091)]
    assert ports[0].found_in == "supervisord.conf"


# The manifest form the build-app scaffold and every built-in write: no --name,
# the app's name is the program's. Alongside it, a --name call with its flags in
# the other order, and a registration line in a comment that names no port.
_MANIFEST_SUPERVISORD_SNIPPET = """
# The Files app registers its manifest via forward_port.py, then execs dufs.
[program:files]
command=python3 system/services/oom_priority/bin/oom_tag_service.py files bash -c "python3 system/scripts/forward_port.py --manifest system/apps/files/app.toml --url http://localhost:8300 && exec dufs --port 8300"

[program:inbox-status]
command=python3 system/services/oom_priority/bin/oom_tag_service.py user bash -c "python3 system/scripts/forward_port.py --manifest system/apps/inbox_status/app.toml --url http://localhost:8091 && inbox-status"

[program:docs-viewer]
command=bash -c "python3 system/scripts/forward_port.py --name docs-viewer --url http://localhost:8092 --no-icon && jupyter notebook --port 8092"

[eventlistener:oom-tag-backstop]
command=python3 system/services/oom_priority/bin/oom_tag_backstop.py
"""


def test_parse_supervisord_ports_names_a_manifest_registration_after_its_program() -> (
    None
):
    ports = migrate_workspace.parse_supervisord_ports(_MANIFEST_SUPERVISORD_SNIPPET)
    assert [(port.name, port.port) for port in ports] == [
        ("files", 8300),
        ("inbox-status", 8091),
        ("docs-viewer", 8092),
    ]


def test_parse_supervisord_ports_reads_the_real_template_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Read through the scan's own file list rather than a copy of it, so this checks the parser
    # against the config the scan is actually given: the main file plus its drop-ins, which is
    # where every program now lives. A hand-rolled list would keep passing if the scan itself
    # stopped finding the drop-ins. The list is relative to the workspace root, hence the chdir.
    monkeypatch.chdir(Path(__file__).resolve().parents[5])
    ports = [
        port
        for conf in migrate_workspace._local_supervisord_configs(Path())
        for port in migrate_workspace.parse_supervisord_ports(
            conf.read_text(encoding="utf-8")
        )
    ]
    # The shell, the chat, the terminal, and Files register from inside their own processes
    # (the registry scan covers them); the others register from their program lines.
    assert ("screen", 8090) in {(port.name, port.port) for port in ports}
    assert not {port.name for port in ports} & {
        "system_interface",
        "terminal",
        "chat",
        "files",
    }
    assert [port.name for port in ports].count("screen") == 1


def _write_dropin_workspace(root: Path) -> Path:
    """A workspace with two drop-ins, a directory named like one, and a decoy directory beside them.

    ``archive.conf/`` is what the listing must skip (it lists regular files only), and
    ``programs.d/`` holds a program no reader of this template is meant to find: the drop-in
    directory is fixed, not read out of the config.
    """
    dropins = root / "system" / "supervisord.conf.d"
    dropins.mkdir(parents=True)
    for program in ("alpha", "beta"):
        (dropins / f"{program}.conf").write_text(
            f"[program:{program}]\ncommand={program}-app\n"
        )
    (dropins / "archive.conf").mkdir()
    (root / "system" / "programs.d").mkdir()
    (root / "system" / "programs.d" / "ghost.conf").write_text(
        "[program:ghost]\ncommand=ghost-app\n"
    )
    conf = root / "system" / "supervisord.conf"
    conf.write_text(
        "[supervisord]\nnodaemon=true\n\n[include]\nfiles = supervisord.conf.d/*.conf\n"
    )
    return conf


def _run_dropin_listing(supervisord_conf: Path) -> list[str]:
    """What the listing shell prints for that config, through a real shell instead of over SSH.

    Run from the filesystem root, which is neither the workspace nor the config's directory: the
    login shell this really runs in is not ours to choose.
    """
    command = migrate_workspace._supervisord_dropin_listing_command(
        str(supervisord_conf)
    )
    listing = subprocess.run(
        ["bash", "-c", command],
        capture_output=True,
        text=True,
        check=True,
        cwd=Path(supervisord_conf.anchor),
        timeout=60,
    ).stdout
    return sorted(line.strip() for line in listing.splitlines() if line.strip())


@pytest.mark.parametrize("directory_name", ["workspace", "with space", "amp&and"])
def test_remote_dropin_listing_names_every_regular_file_in_the_dropin_directory(
    tmp_path: Path, directory_name: str
) -> None:
    """The listing is the source's ``system/supervisord.conf.d/*.conf`` and nothing else.

    The source's path is interpolated into the shell, so one holding a space or an ``&`` has to
    stay one path: splitting it costs the listing every drop-in at once, which is the same empty
    answer a source with none gives, so every real app's port is reported free.
    """
    conf = _write_dropin_workspace(tmp_path / directory_name)

    assert _run_dropin_listing(conf) == [
        str(tmp_path / directory_name / "system/supervisord.conf.d/alpha.conf"),
        str(tmp_path / directory_name / "system/supervisord.conf.d/beta.conf"),
    ]


def test_remote_dropin_listing_is_empty_for_a_source_predating_the_split(
    tmp_path: Path,
) -> None:
    (tmp_path / "system").mkdir()
    conf = tmp_path / "system" / "supervisord.conf"
    conf.write_text(
        "[supervisord]\nnodaemon=true\n\n[program:todo]\ncommand=todo-app\n"
    )

    assert _run_dropin_listing(conf) == []


def test_parse_apps_registry_accepts_both_registry_vintages() -> None:
    current = migrate_workspace.parse_apps_registry(
        '[[apps]]\nname = "dashboard"\nurl = "http://localhost:8091"\n'
    )
    legacy = migrate_workspace.parse_apps_registry(
        '[[applications]]\nname = "dashboard"\nurl = "http://localhost:8091"\n'
    )
    assert [(port.name, port.port) for port in current] == [("dashboard", 8091)]
    assert [(port.name, port.port) for port in legacy] == [("dashboard", 8091)]
    assert "applications" in legacy[0].found_in


def test_parse_apps_registry_reports_a_distinct_instances_url_port_too() -> None:
    ports = migrate_workspace.parse_apps_registry(
        '[[apps]]\nname = "terminal"\nurl = "http://localhost:7681"\n'
        'instances_url = "http://127.0.0.1:7682"\n'
        '[[apps]]\nname = "browser"\nurl = "http://localhost:8081"\n'
        'instances_url = "http://localhost:8081"\n'
    )

    assert [(port.name, port.port, port.found_in) for port in ports] == [
        ("terminal", 7681, "registry [[apps]] url"),
        ("terminal", 7682, "registry [[apps]] instances_url"),
        ("browser", 8081, "registry [[apps]] url"),
    ]


def test_parse_apps_registry_skips_an_entry_with_no_parseable_port() -> None:
    assert (
        migrate_workspace.parse_apps_registry(
            '[[apps]]\nname = "x"\nurl = "unix:///tmp/x.sock"\n'
        )
        == []
    )


def test_reconcile_ports_never_auto_resolves_a_real_wiring_collision() -> None:
    source = [
        migrate_workspace.AppPort(
            "dashboard", 8091, "http://localhost:8091", "supervisord.conf"
        ),
        migrate_workspace.AppPort(
            "triage", 8092, "http://localhost:8092", "supervisord.conf"
        ),
        migrate_workspace.AppPort(
            "news", 8093, "http://localhost:8093", "supervisord.conf"
        ),
    ]
    local = [
        migrate_workspace.AppPort(
            "dashboard", 9000, "http://localhost:9000", "supervisord.conf"
        ),
        migrate_workspace.AppPort(
            "weather", 8092, "http://localhost:8092", "supervisord.conf"
        ),
    ]
    result = migrate_workspace.reconcile_ports(source, local)
    assert [entry["name"] for entry in result["name_collisions"]] == ["dashboard"]
    assert [entry["name"] for entry in result["port_collisions"]] == ["triage"]
    assert [entry["name"] for entry in result["free"]] == ["news"]
    collides_with = result["port_collisions"][0]["collides_with"]
    assert isinstance(collides_with, dict)
    assert collides_with["name"] == "weather"


# scheduled jobs


def test_parse_cron_entries_rewrites_paths_and_keeps_paused_lines() -> None:
    text = (
        "PATH=/usr/bin:/bin\n"
        "* * * * *   root   /mngr/code/scripts/with_agent_env.sh "
        "/mngr/code/scripts/run_job.sh news --every 1d >> /var/log/supervisor/news.log 2>&1\n"
        "# 30 9 * * 1   root   /mngr/code/scripts/weekly.sh\n"
        "\n"
    )
    entries = migrate_workspace.parse_cron_entries("news", text)
    assert len(entries) == 2
    assert "/home/user/workspace/system/scripts/run_job.sh" in entries[0].rewritten
    assert not entries[0].is_commented
    # A commented-out line is a paused job, not an absent one.
    assert entries[1].is_commented
    assert "/home/user/workspace/system/scripts/weekly.sh" in entries[1].rewritten
    assert all(entry.job_name == "news" for entry in entries)


# audit scanning


def test_scan_audit_finds_each_kind_of_call_site() -> None:
    files = {
        "system/apps/dash/runner.py": (
            "import litellm\n"
            "from claude_p import claude_p_task\n"
            "DATA = 'runtime/dash'\n"
        ),
        "system/scripts/fetch.sh": (
            "latchkey curl https://slack.com/api/conversations.list\n"
            "cat /mngr/code/uploads/x\n"
        ),
        ".agents/skills/dash/SKILL.md": "See the build-web-service skill and heal-artifact.\n",
        ".agents/skills/arrange/SKILL.md": "python3 system/scripts/layout.py place self --zone left\n",
    }
    findings = migrate_workspace.scan_audit(files)
    by_kind: dict[str, set[str]] = {}
    for finding in findings:
        by_kind.setdefault(finding.kind, set()).add(finding.path)
    assert by_kind["ai"] == {"system/apps/dash/runner.py"}
    assert by_kind["latchkey"] == {"system/scripts/fetch.sh"}
    assert by_kind["legacy-path"] == {
        "system/apps/dash/runner.py",
        "system/scripts/fetch.sh",
        ".agents/skills/arrange/SKILL.md",
    }
    assert by_kind["retired-skill"] == {".agents/skills/dash/SKILL.md"}


def test_scan_audit_reports_one_finding_per_kind_per_line() -> None:
    # A line carrying two markers of the same kind is one finding, not two.
    findings = migrate_workspace.scan_audit(
        {"a.sh": "latchkey curl http://latchkey-self.invalid/permission-requests\n"},
        kinds=["latchkey"],
    )
    assert len(findings) == 1
    assert findings[0].line_number == 1


def test_scan_audit_respects_the_kind_filter() -> None:
    files = {"a.py": "import litellm\nDATA = 'runtime/x'\n"}
    assert {
        finding.kind for finding in migrate_workspace.scan_audit(files, kinds=["ai"])
    } == {"ai"}


def test_scan_audit_legacy_path_pattern_ignores_current_layout_paths() -> None:
    findings = migrate_workspace.scan_audit(
        {
            "a.py": "P = 'data/runtime/x'\nQ = 'data/uploads/y'\nR = 'myruntime/z'\n",
            "b.sh": "uv run pytest system/test_supervisord_layout.py\n",
        },
        kinds=["legacy-path"],
    )
    assert findings == []


def test_scan_audit_flags_a_reference_to_the_renamed_latchkey_skill() -> None:
    # The skill is `connect-external-service` now, so a migrated doc naming the old
    # one sends the agent looking for a directory that is gone. A plain CLI call is
    # not a reference to the skill and belongs to the `latchkey` kind alone.
    findings = migrate_workspace.scan_audit(
        {
            "notes.md": "Follow the `latchkey` skill.\n",
            "SKILL.md": "See .agents/skills/latchkey/SKILL.md for the payload.\n",
            "fetch.sh": "latchkey curl https://slack.com/api/conversations.list\n",
        },
        kinds=["retired-skill"],
    )
    assert {finding.path for finding in findings} == {"notes.md", "SKILL.md"}


def test_scan_audit_flags_an_account_scoped_latchkey_call() -> None:
    findings = migrate_workspace.scan_audit(
        {
            "a.sh": "latchkey --account alice@example.com curl https://api.github.com/user\n"
        },
        kinds=["latchkey"],
    )
    assert len(findings) == 1


# ssh plumbing


def test_build_ssh_argv_uses_batch_mode_and_the_brokered_key() -> None:
    argv = migrate_workspace.build_ssh_argv(
        "127.0.0.1", "root", 2222, "/tmp/mind_key", "git -C /mngr/code status"
    )
    assert argv[0] == "ssh"
    assert argv[argv.index("-i") + 1] == "/tmp/mind_key"
    assert argv[argv.index("-p") + 1] == "2222"
    # BatchMode keeps an expired grant from hanging on a password prompt.
    assert "BatchMode=yes" in argv
    assert argv[-3:] == ["root@127.0.0.1", "--", "git -C /mngr/code status"]


def test_split_file_stream_splits_batched_reads_and_omits_missing_files() -> None:
    sentinel = migrate_workspace._FILE_SENTINEL
    stream = f"{sentinel} /a\nline1\nline2\n{sentinel} /b\n"
    assert migrate_workspace._split_file_stream(stream) == {
        "/a": "line1\nline2",
        "/b": "",
    }
    assert migrate_workspace._split_file_stream("") == {}


def _simulate_shell_read(files: dict[str, str | None]) -> str:
    """Reproduce the stdout the batched read script produces on a real shell.

    ``files`` maps a path to its on-disk content, or ``None`` for a file that
    does not exist (the ``[ -f ]`` guard emits nothing). Content is written
    verbatim -- crucially including files with no trailing newline -- followed by
    the trailing ``echo`` the command appends.
    """
    sentinel = migrate_workspace._FILE_SENTINEL
    out: list[str] = []
    for path, content in files.items():
        if content is None:
            continue
        out.append(f"{sentinel} {path}\n")
        out.append(content)
        out.append("\n")  # the command's trailing `echo`
    return "".join(out)


def test_read_command_recovers_files_without_trailing_newline() -> None:
    # data.json-style content with no final newline must not swallow the next
    # file's sentinel line.
    files = {
        "/a/data.json": '{"id": "a"}',  # no trailing newline
        "/a/missing": None,
        "/b/data.json": '{"id": "b"}\n',  # trailing newline
        "/c/data.json": "line1\nline2",  # multi-line, no trailing newline
    }
    stream = _simulate_shell_read(files)
    recovered = migrate_workspace._split_file_stream(stream)
    # The point: a newline-less file no longer swallows the next file's sentinel,
    # so every present file is recovered and json-parses. The trailing `echo` may
    # leave at most one trailing newline, which is immaterial to json/grep callers.
    assert "/a/missing" not in recovered
    assert set(recovered) == {"/a/data.json", "/b/data.json", "/c/data.json"}
    assert recovered["/a/data.json"] == '{"id": "a"}'
    assert recovered["/c/data.json"] == "line1\nline2"
    assert recovered["/b/data.json"].rstrip("\n") == '{"id": "b"}'
    import json as _json

    assert {
        _json.loads(recovered[p])["id"] for p in ("/a/data.json", "/b/data.json")
    } == {
        "a",
        "b",
    }


def test_read_file_command_terminates_content_with_newline() -> None:
    command = migrate_workspace._read_file_command("/a/data.json")
    assert command.endswith("; echo; fi")
    assert "[ -f '/a/data.json' ]" in command


# CLI wiring


def test_shared_options_survive_being_passed_before_the_subcommand() -> None:
    # A subparser re-applies its own defaults over the top-level parser's
    # namespace, so a concrete default on the shared parent would silently discard
    # a flag given before the subcommand -- writing checkpoints to the wrong
    # directory with no error. SUPPRESS plus _checkpoint_dir_value is what keeps
    # both positions working.
    parser = migrate_workspace.build_parser()

    before = parser.parse_args(
        ["--checkpoint-dir", "/tmp/BEFORE", "--refresh", "map-paths"]
    )
    assert migrate_workspace._checkpoint_dir_value(before) == Path("/tmp/BEFORE")
    assert getattr(before, "refresh", False) is True

    after = parser.parse_args(
        ["map-paths", "--checkpoint-dir", "/tmp/AFTER", "--refresh"]
    )
    assert migrate_workspace._checkpoint_dir_value(after) == Path("/tmp/AFTER")
    assert getattr(after, "refresh", False) is True

    neither = parser.parse_args(["map-paths"])
    assert migrate_workspace._checkpoint_dir_value(neither) == Path(
        migrate_workspace.CURRENT_REPO_ROOT, migrate_workspace.DEFAULT_CHECKPOINT_DIR
    )
    assert getattr(neither, "refresh", False) is False


def test_convert_packages_dry_runs_every_landed_package_that_is_not_standalone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "workspace"
    root.mkdir()
    (root / "pyproject.toml").write_text(
        '[tool.uv.workspace]\nmembers = ["system/libs/applib"]\n\n'
        "[tool.uv.sources]\napplib = { workspace = true }\n"
    )
    (root / "uv.lock").write_text("version = 1\n")
    for relative, text in (
        ("system/libs/applib", '[project]\nname = "applib"\n'),
        (
            "system/apps/landed",
            '[project]\nname = "landed"\ndependencies = ["applib"]\n',
        ),
        ("system/apps/already", '[project]\nname = "already"\n'),
    ):
        (root / relative).mkdir(parents=True)
        (root / relative / "pyproject.toml").write_text(text)
    (root / "system/apps/already/uv.lock").write_text("version = 1\n")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    monkeypatch.chdir(root)
    landed_before = (root / "system/apps/landed/pyproject.toml").read_text()

    code = migrate_workspace.main(["convert-packages", "--dry-run"])

    out = capfd.readouterr().out
    assert code == 0
    assert "system/apps/already: already a standalone project; nothing to do" in out
    assert "`applib` becomes an editable path source (../../libs/applib)" in out
    assert (root / "system/apps/landed/pyproject.toml").read_text() == landed_before
    assert not (root / "system/apps/landed/uv.lock").exists()


def test_convert_packages_converts_a_user_lib_before_the_app_that_uses_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    # The app cannot lock on the lib until the lib is standalone, so the lib goes first.
    root = tmp_path / "workspace"
    root.mkdir()
    (root / "pyproject.toml").write_text(
        '[tool.uv.workspace]\nmembers = ["system/libs/app_schema"]\n\n'
        "[tool.uv.sources]\napp-schema = { workspace = true }\n"
    )
    (root / "uv.lock").write_text("version = 1\n")
    for relative, text in (
        ("system/libs/app_schema", '[project]\nname = "app-schema"\n'),
        (
            "system/libs/notes_core",
            '[project]\nname = "notes-core"\ndependencies = ["app-schema"]\n',
        ),
        (
            "system/apps/board",
            '[project]\nname = "board"\ndependencies = ["notes-core"]\n\n'
            "[tool.uv.sources]\nnotes-core = { workspace = true }\n",
        ),
    ):
        (root / relative).mkdir(parents=True)
        (root / relative / "pyproject.toml").write_text(text)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    monkeypatch.chdir(root)

    code = migrate_workspace.main(["convert-packages", "--dry-run"])

    out = capfd.readouterr().out
    assert code == 0
    assert out.index("system/libs/notes_core:") < out.index("system/apps/board:")


def test_convert_packages_goes_on_past_a_package_it_cannot_convert(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "workspace"
    root.mkdir()
    (root / "pyproject.toml").write_text("[tool.uv.workspace]\nmembers = []\n")
    (root / "uv.lock").write_text("version = 1\n")
    for relative, text in (
        ("system/libs/unnamed", "[tool.uv]\npackage = false\n"),
        ("system/apps/board", '[project]\nname = "board"\n'),
    ):
        (root / relative).mkdir(parents=True)
        (root / relative / "pyproject.toml").write_text(text)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    monkeypatch.chdir(root)

    code = migrate_workspace.main(["convert-packages", "--dry-run"])

    captured = capfd.readouterr()
    assert code == 1
    assert "system/libs/unnamed/pyproject.toml names no project" in captured.err
    assert "system/apps/board:" in captured.out
