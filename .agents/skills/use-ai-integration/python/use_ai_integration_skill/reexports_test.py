"""Code that imports the ``claude -p`` runner's names from this package gets the library's own objects."""

import model_calls.claude_p

from use_ai_integration_skill import claude_p

# Every public name model_calls.claude_p defines, which update-self's packaging migration and
# migrate-workspace point code at under use_ai_integration_skill.claude_p.
_CLAUDE_P_NAMES = frozenset(
    {
        "ANTHROPIC_ENV_SNAPSHOT_PATH",
        "ClaudeCLIError",
        "ClaudeCLITimeoutError",
        "ClaudeResult",
        "Usage",
        "WorkspaceAICredentials",
        "accounts_root_among",
        "claude_p_completion",
        "claude_p_task",
        "minds_accounts_root",
        "read_workspace_ai_credentials",
        "run_in_own_process_group",
        "write_anthropic_env_snapshot",
    }
)


def test_every_claude_p_name_is_offered_here_as_the_librarys_own_object() -> None:
    offered = {name for name in vars(claude_p) if not name.startswith("_")}

    assert sorted(_CLAUDE_P_NAMES - offered) == []
    assert [
        name
        for name in sorted(offered)
        if getattr(claude_p, name) is not getattr(model_calls.claude_p, name, None)
    ] == []
