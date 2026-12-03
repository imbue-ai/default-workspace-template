"""The ``claude -p`` runner's names that code in the root environment imports from this package; they live in ``model_calls.claude_p``.

update-self's packaging migration points code in the root environment at this module.
"""

from model_calls.claude_p import (
    ANTHROPIC_ENV_SNAPSHOT_PATH as ANTHROPIC_ENV_SNAPSHOT_PATH,
)
from model_calls.claude_p import ClaudeCLIError as ClaudeCLIError
from model_calls.claude_p import ClaudeCLITimeoutError as ClaudeCLITimeoutError
from model_calls.claude_p import ClaudeResult as ClaudeResult
from model_calls.claude_p import Usage as Usage
from model_calls.claude_p import WorkspaceAICredentials as WorkspaceAICredentials
from model_calls.claude_p import claude_p_completion as claude_p_completion
from model_calls.claude_p import claude_p_task as claude_p_task
from model_calls.claude_p import (
    read_workspace_ai_credentials as read_workspace_ai_credentials,
)
from model_calls.claude_p import (
    write_anthropic_env_snapshot as write_anthropic_env_snapshot,
)
