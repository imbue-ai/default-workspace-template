"""Unit tests for the deterministic migrate-workspace helpers.

Covers the pieces the flow rests on being exactly right: source-layout
detection, branch merged/unmerged classification, agent-to-session resolution,
the recreate argv and its labels, port reconciliation, and the audit patterns.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from migrate_workspace_skill import migrate_workspace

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


def test_detect_layout_refuses_a_tree_without_the_layouts_marker() -> None:
    # A data/ directory alone is not enough: the checkout's system/ tree is the marker.
    for present in ([], ["/home/user/workspace/data"]):
        roots = migrate_workspace.detect_layout(present)
        assert roots.layout == migrate_workspace.LAYOUT_UNKNOWN
        assert roots.reason


# parse_baseline_diff


def test_parse_baseline_diff_reports_a_rename_at_its_new_path() -> None:
    lines = [
        "A\tdata/memories/a.md",
        "M\tCLAUDE.md",
        "",
        "R100\told.py\tsystem/apps/dash/new.py",
    ]
    entries = migrate_workspace.parse_baseline_diff(lines)
    assert [(entry.status, entry.path) for entry in entries] == [
        ("A", "data/memories/a.md"),
        ("M", "CLAUDE.md"),
        # That is where the content is.
        ("R100", "system/apps/dash/new.py"),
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
        "/home/user/.minds/accounts/a/projects/-home-user-workspace/sess-c.jsonl",
        "/home/user/.minds/accounts/a/projects/-home-user-workspace/sess-a.jsonl",
    ]
    files, unresolved = migrate_workspace.resolve_agent_sessions(history, paths)
    # History order is preserved so the LAST --adopt is the most recent session,
    # which is the one mngr resumes on startup.
    assert files == (
        "/home/user/.minds/accounts/a/projects/-home-user-workspace/sess-a.jsonl",
        "/home/user/.minds/accounts/a/projects/-home-user-workspace/sess-c.jsonl",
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
        "dashboard", "claude", ["/s/a.jsonl", "/s/b.jsonl"], {"user_created": "true"}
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
    # A fresh id is minted deliberately: the source's id may still be live there.
    assert "--id" not in argv
    # No account and no other work dir: the workspace's default account, in the checkout.
    assert "--env" not in argv
    assert "--from" not in argv
    assert "account=" not in " ".join(argv)


def test_build_recreate_argv_binds_a_claude_chat_to_its_account_through_the_config_dir() -> (
    None
):
    argv = migrate_workspace.build_recreate_argv(
        "main-chat",
        "claude",
        ["/s/a.jsonl"],
        {"user_created": "true"},
        account_dir="/home/user/.minds/accounts/ff2ef7e5",
    )
    # The binding rides the create, as the chat app's does: claude reads the
    # account's config dir from the env file mngr sources into its session.
    assert _flag_values(argv, "--env") == [
        "CLAUDE_CONFIG_DIR=/home/user/.minds/accounts/ff2ef7e5"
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
        account_dir="/home/user/.minds/accounts/7d36a9d4",
        work_dir="/home/user/project-worktrees/beautiful-pixels/codex-3",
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
    assert "--env" not in argv
    assert "account=7d36a9d4" in _flag_values(argv, "--label")
    # A project-folder agent is recreated in its folder rather than the checkout.
    assert _flag_values(argv, "--from") == [
        ":/home/user/project-worktrees/beautiful-pixels/codex-3"
    ]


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


def test_data_rsync_exclude_args_anchor_every_per_workspace_secret_at_the_data_root() -> (
    None
):
    current = migrate_workspace.data_rsync_exclude_args()
    assert "--exclude=/.secrets/restic.env" in current
    # The credentials of a setup the source had not finished, and every copy it kept aside.
    assert "--exclude=/.secrets/restic.env.*" in current
    assert "--exclude=/.state/backup_setup/" in current
    # What the source's boot recorded of its own initial data, which this workspace's boot would read as its own.
    assert "--exclude=/.state/initial_data/" in current
    assert "--exclude=/.secrets/share.env" in current
    assert "--exclude=/.secrets/share_tls/" in current
    assert "--exclude=/.secrets/agent_access/" in current
    # What the source recorded of its own update runs, which this workspace's dispatcher would read as its own.
    update_records = [
        "run.json",
        "schedule.json",
        "schedule-origin.json",
        "last-dispatch.json",
        "last-start.json",
        "installed-version.json",
        "release-tags-fetch.json",
        "client-ceiling.json",
        "watchdog.json",
        "dispatch-attempt.json",
    ]
    for name in update_records:
        assert f"--exclude=/.state/update-apply/{name}" in current
    assert (
        len(current)
        == len(migrate_workspace.DATA_SECRETS_EXCLUDED_FROM_COPY)
        + 2
        + len(update_records)
        + 4
    )
    # The update settings and the version the owner skipped are the workspace's own, and come over.
    assert not any("settings.json" in flag for flag in current)
    assert not any("skipped-target.json" in flag for flag in current)
    # The sign-in file the migration is supposed to carry is not excluded.
    assert not any("anthropic.env" in flag for flag in current)


def test_the_data_copy_leaves_the_sources_run_state_behind_and_brings_its_backlog(
    tmp_path: Path,
) -> None:
    """Run through rsync itself, as the worker runs it: the flags must say what the copy does."""
    source = tmp_path / "source-data"
    kept = [
        ".tickets/wor-22lw.md",
        ".tickets/wor-92bv.md",
        ".tasks/holiday-flights/notes.md",
        ".apps/work-list/links.json",
        ".secrets/anthropic.env",
    ]
    left_behind = [
        ".tickets/wor-step-kr6n.md",
        ".tickets/cod-step-jivt.md",
        ".tasks/update-self/task.md",
        ".tasks/migrate-workspace/recreated-agents.jsonl",
        ".tasks/run-in-background/backup-this/output.log",
        ".secrets/restic.env",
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
            *migrate_workspace.data_rsync_exclude_args(),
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


def test_data_excludes_subcommand_prints_the_flags_for_a_shell_expansion(
    tmp_path: Path,
) -> None:
    result = subprocess.run(
        [
            "python3",
            str(Path(migrate_workspace.__file__)),
            "data-excludes",
            "--checkpoint-dir",
            str(tmp_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == migrate_workspace.data_rsync_exclude_args()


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


def test_parse_apps_registry_reads_a_registered_apps_port() -> None:
    ports = migrate_workspace.parse_apps_registry(
        '[[apps]]\nname = "dashboard"\nurl = "http://localhost:8091"\n'
    )
    assert [(port.name, port.port) for port in ports] == [("dashboard", 8091)]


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


def test_parse_cron_entries_keeps_paused_lines_and_skips_environment_lines() -> None:
    running = "* * * * *   root   /home/user/workspace/system/scripts/run_job.sh news --every 1d"
    paused = "30 9 * * 1   root   /home/user/workspace/system/scripts/weekly.sh"
    text = f"PATH=/usr/bin:/bin\n{running}\n# {paused}\n\n"
    entries = migrate_workspace.parse_cron_entries("news", text)
    # A commented-out line is a paused job, not an absent one.
    assert [(entry.line, entry.is_commented) for entry in entries] == [
        (running, False),
        (paused, True),
    ]
    assert all(entry.job_name == "news" for entry in entries)


# audit scanning


def test_scan_audit_finds_each_kind_of_call_site() -> None:
    files = {
        "system/apps/dash/runner.py": (
            "import litellm\nfrom claude_p import claude_p_task\n"
        ),
        "system/scripts/fetch.sh": (
            "latchkey curl https://slack.com/api/conversations.list\n"
        ),
        ".agents/skills/arrange/SKILL.md": "python3 system/scripts/layout.py place self --zone left\n",
    }
    findings = migrate_workspace.scan_audit(files)
    by_kind: dict[str, set[str]] = {}
    for finding in findings:
        by_kind.setdefault(finding.kind, set()).add(finding.path)
    assert by_kind["ai"] == {"system/apps/dash/runner.py"}
    assert by_kind["latchkey"] == {"system/scripts/fetch.sh"}
    assert by_kind["retired-name"] == {".agents/skills/arrange/SKILL.md"}


def test_scan_audit_reports_one_finding_per_kind_per_line() -> None:
    # A line carrying two markers of the same kind is one finding, not two.
    findings = migrate_workspace.scan_audit(
        {"a.sh": "latchkey curl http://latchkey-self.invalid/permission-requests\n"},
        kinds=["latchkey"],
    )
    assert len(findings) == 1
    assert findings[0].line_number == 1


def test_scan_audit_respects_the_kind_filter() -> None:
    files = {"a.py": "import litellm\nsubprocess.run(['python3', 'layout.py'])\n"}
    assert {
        finding.kind for finding in migrate_workspace.scan_audit(files, kinds=["ai"])
    } == {"ai"}


def test_scan_audit_does_not_take_a_longer_file_name_for_the_removed_desktop_helper() -> (
    None
):
    findings = migrate_workspace.scan_audit(
        {"b.sh": "uv run pytest system/test_supervisord_layout.py\n"},
        kinds=["retired-name"],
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
        kinds=["retired-name"],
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
        "127.0.0.1", "root", 2222, "/tmp/mind_key", "git -C /home/user/workspace status"
    )
    assert argv[0] == "ssh"
    assert argv[argv.index("-i") + 1] == "/tmp/mind_key"
    assert argv[argv.index("-p") + 1] == "2222"
    # BatchMode keeps an expired grant from hanging on a password prompt.
    assert "BatchMode=yes" in argv
    assert argv[-3:] == ["root@127.0.0.1", "--", "git -C /home/user/workspace status"]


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
        ["--checkpoint-dir", "/tmp/BEFORE", "--refresh", "audit-scan"]
    )
    assert migrate_workspace._checkpoint_dir_value(before) == Path("/tmp/BEFORE")
    assert getattr(before, "refresh", False) is True

    after = parser.parse_args(
        ["audit-scan", "--checkpoint-dir", "/tmp/AFTER", "--refresh"]
    )
    assert migrate_workspace._checkpoint_dir_value(after) == Path("/tmp/AFTER")
    assert getattr(after, "refresh", False) is True

    neither = parser.parse_args(["audit-scan"])
    assert migrate_workspace._checkpoint_dir_value(neither) == Path(
        migrate_workspace.DEFAULT_CHECKPOINT_DIR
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
