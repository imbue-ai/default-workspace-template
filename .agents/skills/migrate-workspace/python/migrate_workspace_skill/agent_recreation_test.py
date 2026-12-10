from __future__ import annotations

from migrate_workspace_skill import agent_recreation


def test_plan_agent_names_auto_suffixes_collisions() -> None:
    plan = agent_recreation.plan_agent_names(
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
    plan = agent_recreation.plan_agent_names(
        [], [("id-1", "a"), ("id-2", "a"), ("id-3", "a")]
    )
    assert sorted(plan.values()) == ["a", "a-2", "a-3"]


def test_derive_recreate_labels_keeps_the_original_creation_band() -> None:
    assert agent_recreation.derive_recreate_labels(
        {"agent_created": "true", "project": "dash", "is_primary": "false"}
    ) == ["agent_created=true", "project=dash"]
    assert agent_recreation.derive_recreate_labels({"user_created": "true"}) == [
        "user_created=true"
    ]
    # No creation label at all (an early or hand-made agent) defaults to
    # user_created, so the recreated chat is not shed ahead of workers.
    assert agent_recreation.derive_recreate_labels({"project": "dash"}) == [
        "user_created=true",
        "project=dash",
    ]


def _flag_values(argv: list[str], flag: str) -> list[str]:
    return [argv[i + 1] for i, token in enumerate(argv) if token == flag]


def test_build_recreate_argv_adopts_every_session_and_stays_dormant_capable() -> None:
    argv = agent_recreation.build_recreate_argv(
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
    argv = agent_recreation.build_recreate_argv(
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
    argv = agent_recreation.build_recreate_argv(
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
        agent_recreation.account_binding_args(
            "pi-coding", "/home/user/.minds/accounts/x"
        )
        == []
    )


def test_account_process_env_scopes_a_claude_create_to_the_account_folder() -> None:
    # Without a per-agent config dir, mngr files an adopted session under the
    # create process's CLAUDE_CONFIG_DIR, so the create itself has to run in the
    # account's scope or the session lands in the migrating chat's account.
    assert agent_recreation.account_process_env(
        "claude", "/home/user/.minds/accounts/ff2ef7e5"
    ) == {"CLAUDE_CONFIG_DIR": "/home/user/.minds/accounts/ff2ef7e5"}
    # An unbound claude chat, a codex chat (its rollouts go into the agent's own
    # codex home), and another harness leave the create's environment alone.
    assert agent_recreation.account_process_env("claude", "") == {}
    assert (
        agent_recreation.account_process_env(
            "codex", "/home/user/.minds/accounts/7d36a9d4"
        )
        == {}
    )
    assert (
        agent_recreation.account_process_env(
            "pi-coding", "/home/user/.minds/accounts/x"
        )
        == {}
    )
