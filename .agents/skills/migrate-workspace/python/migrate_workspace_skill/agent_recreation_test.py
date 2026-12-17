from __future__ import annotations

import json
from pathlib import Path

import pytest
from imbue.chat.chat_records import FileChatRecordStore
from imbue.chat.testing import make_two_member_chat_record

from migrate_workspace_skill import agent_recreation, migrate_workspace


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


def test_derive_recreate_labels_carries_what_an_app_finds_its_chat_by_and_nothing_of_the_old_workspace() -> (
    None
):
    assert agent_recreation.derive_recreate_labels(
        {
            "user_created": "true",
            "assistant": "true",
            "autocompact": "off",
            "display_name": "Assistant",
            "account": "7d2cec44336e4fcd88b8865bfdff5a68",
            "chat_id": "agent-d10a7b7a",
            "chat_seq": "2",
            "workspace": "agent-5a3a04b2",
            "remote": "https://github.com/acme/old-template.git",
            "routine": "daily-digest",
            "automation": "daily-digest",
            "auto_open": "true",
            "assist": "true",
            "update_dispatch_attempt": "a-7f3e",
            "lead_agent": "agent-9c1d2e3f",
            "lead_agent_id": "agent-4b7e0a91",
            "runtime_dir": "data/.tasks/launch-task/digest",
            "archived_at": "2026-11-30T18:04:11+00:00",
        },
        "Assistant",
    ) == [
        "user_created=true",
        "assistant=true",
        "autocompact=off",
        "display_name=Assistant",
    ]


def test_build_recreate_argv_adopts_every_session_and_stays_dormant_capable() -> None:
    argv = agent_recreation.build_recreate_argv(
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
    argv = agent_recreation.build_recreate_argv(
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
    argv = agent_recreation.build_recreate_argv(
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


def test_a_custom_coding_agent_is_recreated_on_the_custom_template_as_its_launcher_made_it() -> (
    None
):
    # The custom template points each harness's launch command at the workspace's checkout;
    # on the chat template alone the agent's launch command resolves inside its own repo.
    labels = {
        "user_created": "true",
        "custom_source": "/home/user/projects/site",
        "display_name": "Site",
    }
    argv = agent_recreation.build_recreate_argv(
        "site",
        "claude",
        ["/s/a.jsonl"],
        labels,
        "/home/user/projects/site",
        "agent-0f3c",
        account_dir="/home/user/.minds/accounts/ff2ef7e5",
        extra_templates=["fast"],
    )
    assert _flag_values(argv, "--template") == ["custom", "fast"]
    assert _flag_values(argv, "--transfer") == ["none"]
    assert "custom_source=/home/user/projects/site" in _flag_values(argv, "--label")
    assert agent_recreation.create_process_env(
        "claude", "/home/user/.minds/accounts/ff2ef7e5", labels
    ) == {
        "CLAUDE_CONFIG_DIR": "/home/user/.minds/accounts/ff2ef7e5",
        "MNGR__ALLOW_SETTINGS_KEY_ASSIGNMENT_NARROWING": "true",
    }
    assert agent_recreation.create_process_env(
        "claude", "/home/user/.minds/accounts/ff2ef7e5", {"user_created": "true"}
    ) == {"CLAUDE_CONFIG_DIR": "/home/user/.minds/accounts/ff2ef7e5"}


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
        "extra_templates": [],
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


def test_recreate_agents_brings_an_app_made_chat_back_with_its_template_and_label(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    # An app of the user's made this chat with its own create template and finds it by its label; the
    # worker named the template in the inventory.
    checkout = tmp_path / "workspace"
    checkout.mkdir()
    chat = _checkout_chat(
        "agent-4e2331f5",
        "Assistant",
        {"user_created": "true", "assistant": "true", "display_name": "Assistant"},
    )
    chat["extra_templates"] = ["assistant"]

    code, calls = _run_recreate_agents(
        tmp_path, checkout, [chat], ("agent-4e2331f5.jsonl",)
    )

    assert code == 0, capfd.readouterr().out
    (create,) = [argv for argv in calls if argv[0] == "create"]
    assert _flag_values(create, "--template") == ["chat", "assistant"]
    assert "assistant=true" in _flag_values(create, "--label")


def test_recreate_agents_skips_a_chat_whose_extra_templates_is_not_a_list(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    # A bare string would otherwise be stacked one character per --template.
    checkout = tmp_path / "workspace"
    checkout.mkdir()
    chat = _checkout_chat("agent-4e2331f5", "Assistant", {"assistant": "true"})
    chat["extra_templates"] = "assistant"

    code, calls = _run_recreate_agents(
        tmp_path, checkout, [chat], ("agent-4e2331f5.jsonl",)
    )

    assert code == 0
    assert [argv for argv in calls if argv[0] == "create"] == []
    (result,) = json.loads(capfd.readouterr().out)["results"]
    assert result["status"] == "skipped"
    assert "extra_templates" in result["reason"]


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
