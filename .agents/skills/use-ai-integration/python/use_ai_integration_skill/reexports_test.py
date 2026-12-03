"""Code that imports the ``claude -p`` runner's names from this package gets the library's own objects."""

import ai_integration.claude_p

from use_ai_integration_skill import claude_p

# The names code in the root environment imports from use_ai_integration_skill.claude_p.
_CLAUDE_P_NAMES = frozenset(
    {
        "ANTHROPIC_ENV_SNAPSHOT_PATH",
        "ClaudeCLIError",
        "ClaudeCLITimeoutError",
        "ClaudeResult",
        "Usage",
        "WorkspaceAICredentials",
        "claude_p_completion",
        "claude_p_task",
        "read_workspace_ai_credentials",
        "write_anthropic_env_snapshot",
    }
)


def test_the_claude_p_names_are_offered_here_as_the_librarys_own_objects() -> None:
    offered = {name for name in vars(claude_p) if not name.startswith("_")}

    assert sorted(offered) == sorted(_CLAUDE_P_NAMES)
    assert [
        name
        for name in sorted(offered)
        if getattr(claude_p, name) is not getattr(ai_integration.claude_p, name, None)
    ] == []
