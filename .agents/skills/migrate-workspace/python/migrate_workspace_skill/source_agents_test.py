from __future__ import annotations

from migrate_workspace_skill import source_agents


def test_is_excluded_agent_excludes_the_source_primary_by_label_or_name() -> None:
    assert source_agents.is_excluded_agent("anything", {"is_primary": "true"})
    assert source_agents.is_excluded_agent(source_agents.EXCLUDED_AGENT_NAME, {})
    assert source_agents.is_excluded_agent("chat-1", {"user_created": "true"}) == ""


def test_resolve_agent_sessions_maps_history_ids_to_files_in_order() -> None:
    history = "sess-a startup\nsess-b clear\nsess-c compact\n"
    paths = [
        "/mngr/agents/x/plugin/claude/anthropic/projects/-mngr-code/sess-c.jsonl",
        "/mngr/agents/x/plugin/claude/anthropic/projects/-mngr-code/sess-a.jsonl",
    ]
    files, unresolved = source_agents.resolve_agent_sessions(history, paths)
    # History order is preserved so the LAST --adopt is the most recent session,
    # which is the one mngr resumes on startup.
    assert files == (
        "/mngr/agents/x/plugin/claude/anthropic/projects/-mngr-code/sess-a.jsonl",
        "/mngr/agents/x/plugin/claude/anthropic/projects/-mngr-code/sess-c.jsonl",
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
