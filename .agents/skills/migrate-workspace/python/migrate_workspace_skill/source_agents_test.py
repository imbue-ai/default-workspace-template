from __future__ import annotations

import json
from pathlib import Path

import pytest
from imbue.chat.agent_manager import APP_OWNED_LABEL_KEYS
from imbue.chat.auto_open import AUTO_OPEN_LABELS
from imbue.chat.chat_intakes import APP_CHAT_LABEL

from migrate_workspace_skill import migrate_workspace, source_agents
from migrate_workspace_skill.testing import put_a_local_ssh_on_path
from routines.chat_app import LEGACY_AUTOMATION_LABEL, ROUTINE_LABEL


def test_is_excluded_agent_excludes_the_source_primary_by_label_or_name() -> None:
    assert source_agents.is_excluded_agent("anything", {"is_primary": "true"})
    assert source_agents.is_excluded_agent(source_agents.EXCLUDED_AGENT_NAME, {})
    assert source_agents.is_excluded_agent("chat-1", {"user_created": "true"}) == ""


def test_role_labels_are_the_carried_labels_no_chat_app_create_sets() -> None:
    assert source_agents.role_labels(
        {
            "user_created": "true",
            "project": "dash",
            "autocompact": "off",
            "display_name": "Assistant",
            "account": "7d2cec44336e4fcd88b8865bfdff5a68",
            "chat_id": "agent-d10a7b7a",
            "remote": "https://github.com/imbue-ai/default-workspace-template.git",
            "app_chat": "work-list",
            "custom_source": "/home/user/projects/site",
            "auto_open": "true",
            "assistant": "true",
        },
        is_room=False,
    ) == {"assistant": "true"}
    assert (
        source_agents.role_labels(
            {"user_created": "true", "assistant": "true"}, is_room=True
        )
        == {}
    )


def test_the_label_sets_cover_the_chat_apps_and_routines_labels() -> None:
    # A recreated chat carrying an auto-open label would pop open on the user's screen, a routine's
    # label would tie it to a runner that makes its own agent here, and an app-owned label read as a
    # role label would send the worker after a create template.
    assert set(AUTO_OPEN_LABELS) <= source_agents.LABELS_NOT_CARRIED
    assert {ROUTINE_LABEL, LEGACY_AUTOMATION_LABEL} <= source_agents.LABELS_NOT_CARRIED
    assert APP_OWNED_LABEL_KEYS | {APP_CHAT_LABEL} <= (
        source_agents.LABELS_NOT_CARRIED | source_agents.CHAT_CREATE_LABELS
    )


def test_resolve_agent_sessions_maps_history_ids_to_files_in_order() -> None:
    history = "sess-a startup\nsess-b clear\nsess-c compact\n"
    paths = [
        "/home/user/.minds/accounts/a/projects/-home-user-workspace/sess-c.jsonl",
        "/home/user/.minds/accounts/a/projects/-home-user-workspace/sess-a.jsonl",
    ]
    files, unresolved = source_agents.resolve_agent_sessions(history, paths)
    # History order is preserved so the LAST --adopt is the most recent session,
    # which is the one mngr resumes on startup.
    assert files == (
        "/home/user/.minds/accounts/a/projects/-home-user-workspace/sess-a.jsonl",
        "/home/user/.minds/accounts/a/projects/-home-user-workspace/sess-c.jsonl",
    )
    assert unresolved == ("sess-b",)


def test_resolve_agent_sessions_dedupes_repeated_ids() -> None:
    history = "sess-a startup\nsess-a resume\nsess-a resume\n"
    files, unresolved = source_agents.resolve_agent_sessions(
        history, ["/p/sess-a.jsonl"]
    )
    assert files == ("/p/sess-a.jsonl",)
    assert unresolved == ()


def test_resolve_agent_sessions_handles_an_agent_that_never_ran() -> None:
    assert source_agents.resolve_agent_sessions("", ["/p/sess-a.jsonl"]) == ((), ())
    assert source_agents.resolve_agent_sessions("\n  \n", []) == ((), ())


def test_resolve_codex_session_adopts_the_recorded_root_rollout() -> None:
    rollouts = [
        "/h/agents/a/plugin/codex/home/sessions/2026/11/01/rollout-2026-11-01T09-00-00-id-one.jsonl",
        "/h/agents/a/plugin/codex/home/sessions/2026/11/02/rollout-2026-11-02T09-00-00-id-two.jsonl",
    ]
    assert source_agents.resolve_codex_session("id-one", rollouts) == (
        (rollouts[0],),
        (),
    )
    # No recorded root: the newest rollout, by the timestamp in its name.
    assert source_agents.resolve_codex_session("", rollouts) == ((rollouts[1],), ())
    # A recorded root with no file is reported, not silently dropped.
    assert source_agents.resolve_codex_session("id-gone", rollouts) == (
        (),
        ("id-gone",),
    )
    assert source_agents.resolve_codex_session("", []) == ((), ())


def test_parse_agent_record_reads_a_deleted_agent_from_its_preservation_manifest() -> (
    None
):
    manifest = """{"schema_version": 1, "preserved_at": "2026-11-20T20:09:00Z",
      "identity": {"host_id": "host-bcf8c1b2824a4126a966d793db48ca05", "host_name": "geebspace",
        "provider_name": "local", "agent_id": "agent-154bad73d0334788a0a157b4c8343047",
        "agent_name": "Notes-file-location", "agent_type": "claude",
        "labels": {"account": "7d2cec44336e4fcd88b8865bfdff5a68", "user_created": "true"}},
      "items": [], "transcript_flush": []}"""

    record = source_agents.parse_agent_record(
        manifest, is_preserved=True, fallback_name="Notes-file-location--agent-154b"
    )

    assert record == source_agents.AgentRecord(
        name="Notes-file-location",
        agent_id="agent-154bad73d0334788a0a157b4c8343047",
        harness="claude",
        labels={"account": "7d2cec44336e4fcd88b8865bfdff5a68", "user_created": "true"},
        work_dir="",
    )


def test_an_archive_with_no_record_of_its_own_is_read_from_its_folder_name() -> None:
    """The oldest deleted chats' archives hold a transcript and no manifest or data.json: the folder's
    ``<name>--<agent id>`` still says which agent it was, so it is counted with the other deleted chats."""
    assert source_agents.agent_record_from_archive_name(
        "Chat-1--agent-22c2e7dcf5224a5182d6a5e16d9c71a1", is_codex=False
    ) == source_agents.AgentRecord(
        name="Chat-1",
        agent_id="agent-22c2e7dcf5224a5182d6a5e16d9c71a1",
        harness=source_agents.HARNESS_CLAUDE,
        labels={},
        work_dir="",
    )
    assert source_agents.agent_record_from_archive_name(
        "A--b--agent-ab12", is_codex=True
    ) == source_agents.AgentRecord(
        name="A--b",
        agent_id="agent-ab12",
        harness=source_agents.HARNESS_CODEX,
        labels={},
        work_dir="",
    )
    assert (
        source_agents.agent_record_from_archive_name("notes.txt", is_codex=False)
        is None
    )


def test_parse_agent_record_reads_a_live_agent_and_a_pre_manifest_archive_from_data_json() -> (
    None
):
    data = """{"name": "Main", "id": "agent-d10a7b7a564b4e0b9c3bb542d77a97d4", "type": "codex",
      "work_dir": "/mngr-vol/home/workspace", "labels": {"account": "4a61187ada4a4009be59523c69e79189"}}"""

    live = source_agents.parse_agent_record(data, is_preserved=False, fallback_name="x")
    legacy = source_agents.parse_agent_record(
        data, is_preserved=True, fallback_name="x"
    )

    assert live == legacy
    assert live is not None
    assert (live.name, live.harness, live.work_dir) == (
        "Main",
        "codex",
        "/mngr-vol/home/workspace",
    )
    assert source_agents.parse_agent_record("not json", False, "x") is None
    assert source_agents.parse_agent_record("[1, 2]", False, "x") is None


def test_list_agents_names_work_dirs_under_the_sources_home_as_its_agents_see_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    # A workspace's home is a link to its volume, and mngr records the folder
    # an agent worked in by its resolved path.
    put_a_local_ssh_on_path(tmp_path, monkeypatch)
    # list-agents loads the chat app, whose import reads mngr's config: there is none here to read.
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path / "mngr-host"))
    monkeypatch.setenv("MNGR_PROJECT_CONFIG_DIR", str(tmp_path / "mngr-project"))
    volume_home = tmp_path / "volume" / "home"
    home = tmp_path / "home"
    (volume_home / "workspace").mkdir(parents=True)
    (volume_home / "projects" / "garden").mkdir(parents=True)
    home.symlink_to(volume_home)
    resolved_home = home.resolve()
    for agent_id, name, work_dir in (
        ("agent-1d8f0e2c4b6a4f1e9d3c5b7a9e1f3d5c", "Main", resolved_home / "workspace"),
        (
            "agent-2e9a1f3d5c7b4a2e8f4d6c8b0a2e4f6d",
            "garden-planner",
            resolved_home / "projects" / "garden",
        ),
        ("agent-3fab2a4e6d8c4b3f9a5e7d9c1b3f5a7e", "elsewhere", tmp_path / "scratch"),
    ):
        record = volume_home / ".mngr" / "agents" / agent_id / "data.json"
        record.parent.mkdir(parents=True)
        record.write_text(
            json.dumps(
                {
                    "name": name,
                    "id": agent_id,
                    "type": "claude",
                    "work_dir": str(work_dir),
                }
            )
        )

    code = migrate_workspace.main(
        [
            "list-agents",
            "--ssh-host",
            "source-host",
            "--ssh-port",
            "22",
            "--ssh-user",
            "root",
            "--ssh-key",
            str(tmp_path / "key"),
            "--host-dir",
            str(home / ".mngr"),
            "--accounts-dir",
            str(home / ".minds" / "accounts"),
            "--checkpoint-dir",
            str(tmp_path / "checkpoints"),
        ]
    )

    captured = capfd.readouterr()
    assert code == 0, captured.err
    work_dir_by_name = {
        agent["name"]: agent["work_dir"] for agent in json.loads(captured.out)["agents"]
    }
    assert work_dir_by_name == {
        "Main": str(home / "workspace"),
        "garden-planner": str(home / "projects" / "garden"),
        "elsewhere": str(tmp_path / "scratch"),
    }
