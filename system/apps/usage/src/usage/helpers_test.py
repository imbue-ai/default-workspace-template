from datetime import UTC, datetime
from pathlib import Path

from usage.agents import AgentDir
from usage.helpers import config_dir_of, helper_files, helper_usage, session_ids_of

_OBSERVED = datetime(2026, 12, 15, 12, tzinfo=UTC)


def _agent(tmp_path: Path) -> AgentDir:
    path = tmp_path / "agents" / "agent-1"
    path.mkdir(parents=True)
    return AgentDir(agent_id="agent-1", path=path, is_live=True)


def _account_with_helper(root: Path, session: str) -> Path:
    folder = root / "projects" / "-work" / session / "subagents"
    folder.mkdir(parents=True)
    helper = folder / "agent-a.jsonl"
    helper.write_text("")
    return helper


def test_every_session_the_agent_ran_is_listed_once_oldest_first(
    tmp_path: Path,
) -> None:
    agent = _agent(tmp_path)
    (agent.path / "claude_session_id_history").write_text(
        "s1 1797290000\ns2 1797291000\n\ns1 1797292000\n"
    )
    (agent.path / "claude_session_id").write_text("s3\n")

    assert session_ids_of(agent) == ("s1", "s2", "s3")
    assert session_ids_of(_agent(tmp_path / "other")) == ()


def test_the_account_folder_comes_from_the_agents_environment_file(
    tmp_path: Path,
) -> None:
    agent = _agent(tmp_path)
    assert config_dir_of(agent) is None
    (agent.path / "env").write_text(
        "PATH=/bin\nCLAUDE_CONFIG_DIR='/home/u/.minds/accounts/abc'\n"
    )
    assert config_dir_of(agent) == Path("/home/u/.minds/accounts/abc")
    (agent.path / "env").write_text("CLAUDE_CONFIG_DIR=\n")
    assert config_dir_of(agent) is None


def test_helpers_are_looked_for_in_the_agents_own_account_and_in_every_account_once_it_is_gone(
    tmp_path: Path,
) -> None:
    agent = _agent(tmp_path)
    (agent.path / "claude_session_id").write_text("s1")
    own = tmp_path / "own"
    other = tmp_path / "other"
    own_helper = _account_with_helper(own, "s1")
    other_helper = _account_with_helper(other, "s1")

    # No environment file (a removed agent): every account folder is searched.
    assert helper_files(agent, (own, other, tmp_path / "missing")) == [
        own_helper,
        other_helper,
    ]
    # The agent's own account folder alone, when it names one that exists and holds the session.
    (agent.path / "env").write_text(f"CLAUDE_CONFIG_DIR={own}\n")
    assert helper_files(agent, (own, other)) == [own_helper]


def test_a_session_from_an_account_the_agent_ran_on_before_is_found_in_that_accounts_folder(
    tmp_path: Path,
) -> None:
    agent = _agent(tmp_path)
    (agent.path / "claude_session_id_history").write_text(
        "s-before-switch-80213 1797290000\n"
    )
    (agent.path / "claude_session_id").write_text("s-after-switch-80213")
    earlier, current = tmp_path / "earlier", tmp_path / "current"
    earlier_helper = _account_with_helper(earlier, "s-before-switch-80213")
    current_helper = _account_with_helper(current, "s-after-switch-80213")
    _account_with_helper(earlier, "s-after-switch-80213")
    (agent.path / "env").write_text(f"CLAUDE_CONFIG_DIR={current}\n")

    # The current account is searched first; only a session it does not hold is looked for in the others.
    assert helper_files(agent, (earlier, current)) == [earlier_helper, current_helper]


def test_only_an_assistant_line_with_a_usage_and_an_id_is_a_counted_reply(
    tmp_path: Path,
) -> None:
    path = tmp_path / "agent-a.jsonl"
    usage = {"input_tokens": 3, "output_tokens": 7}

    assert (
        helper_usage(
            {"type": "user", "message": {"id": "m", "usage": usage}},
            "agent-1",
            path,
            _OBSERVED,
        )
        is None
    )
    assert (
        helper_usage(
            {"type": "assistant", "message": {"id": "m"}}, "agent-1", path, _OBSERVED
        )
        is None
    )
    assert (
        helper_usage(
            {"type": "assistant", "message": {"usage": usage}},
            "agent-1",
            path,
            _OBSERVED,
        )
        is None
    )
    # With no response id, the line's own uuid keys it; a notice Claude wrote itself names no model.
    step = helper_usage(
        {
            "type": "assistant",
            "uuid": "u1",
            "message": {"model": "<synthetic>", "usage": usage},
        },
        "agent-1",
        path,
        _OBSERVED,
    )
    assert step is not None
    assert (step.source_key, step.model, step.sidechain, step.ts_estimated) == (
        "agent-1:u1",
        None,
        True,
        True,
    )
    assert (step.input_uncached, step.cache_read, step.cache_write, step.output) == (
        3,
        0,
        0,
        7,
    )


def test_a_reply_that_reports_no_tokens_is_kept_with_no_counts(tmp_path: Path) -> None:
    step = helper_usage(
        {
            "type": "assistant",
            "timestamp": "2026-12-15T10:00:00Z",
            "message": {"id": "m", "model": "claude-opus-5-5", "usage": {}},
        },
        "agent-1",
        tmp_path / "agent-a.jsonl",
        _OBSERVED,
    )

    assert step is not None
    assert (step.model, step.ts_estimated) == ("claude-opus-5-5", False)
    assert (step.input_uncached, step.cache_read, step.cache_write, step.output) == (
        None,
        None,
        None,
        None,
    )
