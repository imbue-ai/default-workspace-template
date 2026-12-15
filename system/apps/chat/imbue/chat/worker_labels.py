"""The labels the chat app reads to tell a worker from a chat, whose worker it is, and which chat an agent is of."""

from typing import Final

# Every agent another agent launched carries it, set to "true".
AGENT_CREATED_LABEL_KEY: Final[str] = "agent_created"
# The worker's lead: its chat id, or, on a worker launched before launches stamped the chat, the id of the agent
# that launched it. Either names one of the lead chat's agents.
LEAD_AGENT_LABEL: Final[str] = "lead_agent"
# The agent that launched the worker, beside its chat in ``lead_agent``: which of the chat's agents, and so which
# recurrence of a recurring chat, the worker belongs to. A worker launched before launches stamped it has none.
LEAD_AGENT_ID_LABEL: Final[str] = "lead_agent_id"
# The chat an agent belongs to, on every agent of a chat but its first, whose own id is the chat's id.
CHAT_ID_LABEL_KEY: Final[str] = "chat_id"
# Where the worker's task file and reports live, relative to the workspace root.
RUNTIME_DIR_LABEL_KEY: Final[str] = "runtime_dir"
# The labels a worker's successor carries over, so it stays the same lead's worker with the same runtime dir.
WORKER_LAUNCH_LABEL_KEYS: Final[tuple[str, ...]] = (
    AGENT_CREATED_LABEL_KEY,
    LEAD_AGENT_LABEL,
    LEAD_AGENT_ID_LABEL,
    RUNTIME_DIR_LABEL_KEY,
)
