"""Whether something holding the workspace's memory may be stopped, decided from the facts its owner
reports (``owners``), and the kinds of thing ``bin/workspace_memory.py`` lists:

- stopped as asked: an idle chat or worker, an agent's code helpers (its language servers), an app, and a browser
  while no agent drives the Screen;
- in use, since stopping interrupts work in progress: a chat or worker the chat app reports busy (mid-turn, or
  waiting on a background task), a test run or code check, and a browser while an agent drives the Screen. So is
  anything whose owner cannot be asked, since then nothing says it is idle;
- never: the workspace's main chat (the chat app starts it again as soon as it stops), the services agent, and a
  room's reader.

Which apps are offered at all is ``app_registry.is_stoppable_app``'s rule, which leaves the Screen out.

Stdlib-only (see ``paths``): the memory command imports it under a plain ``python3``.
"""

import enum
from typing import Final, NamedTuple

from oom_priority.owners import AgentFacts, AgentKind, ScreenControl


class StopKind(enum.Enum):
    CHAT = "chat"
    WORKER = "worker"
    CODE_HELPERS = "code-helpers"
    CHECKS = "checks"
    APP = "app"
    BROWSER = "browser"


class StopAllowance(enum.Enum):
    """Whether something may be stopped: as asked, not while it is in use, or never."""

    YES = "yes"
    IN_USE = "in use"
    NEVER = "never"


class StopVerdict(NamedTuple):
    """Whether something may be stopped, and why not when it may not be as asked."""

    allowance: StopAllowance
    reason: str | None


STOPPABLE: Final[StopVerdict] = StopVerdict(StopAllowance.YES, None)
CHECKS_VERDICT: Final[StopVerdict] = StopVerdict(
    StopAllowance.IN_USE,
    "a test or check in progress: the agent sees it fail",
)
UNREAD_SCREEN_VERDICT: Final[StopVerdict] = StopVerdict(
    StopAllowance.IN_USE,
    "the Screen did not answer, so an agent may be using it",
)


def agent_verdict(agent: AgentFacts) -> StopVerdict:
    """Whether an agent may be stopped, from what the chat app reports about it."""
    if agent.kind is AgentKind.PRIMARY:
        return StopVerdict(StopAllowance.NEVER, "the workspace's own services agent")
    if agent.kind is AgentKind.ROOM:
        return StopVerdict(StopAllowance.NEVER, "a room's reader, not an agent's chat")
    if agent.is_main_chat:
        return StopVerdict(
            StopAllowance.NEVER,
            "the main chat: the chat app starts it again as soon as it stops",
        )
    if agent.is_busy:
        return StopVerdict(
            StopAllowance.IN_USE,
            "mid-turn or waiting on a background task",
        )
    return STOPPABLE


def screen_verdict(control: ScreenControl) -> StopVerdict:
    """Whether a browser on the Screen may be stopped, from who drives the Screen."""
    if control.is_agent_driving:
        who = f"agent {control.agent_name}" if control.agent_name else "an agent"
        return StopVerdict(StopAllowance.IN_USE, f"{who} is using the Screen")
    return STOPPABLE
