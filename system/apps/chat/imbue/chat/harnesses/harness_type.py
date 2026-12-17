"""The closed set of harnesses, and the one place a raw mngr type becomes one.

mngr's ``AgentDetails.type`` is an open string -- it names agent types that are not
harnesses at all (``main``, ``wait``). :func:`parse_harness` is the single boundary that
narrows it, so every field, dict key and function parameter downstream is a
:class:`HarnessType` and no component has to re-check or fall back again.

Lives in its own module rather than in ``registry.py`` because ``agent_discovery`` -- the
place the narrowing happens -- is imported *by* the registry, so the enum has to sit below
both to avoid a cycle.
"""

from enum import StrEnum

from loguru import logger

from imbue.chat.primitives import ChatKind
from imbue.imbue_common.pure import pure


class HarnessType(StrEnum):
    """A harness the chat app knows how to watch."""

    CLAUDE = "claude"
    CODEX = "codex"
    # The mngr agent type is ``pi-coding`` (``pi`` is only an alias); this value MUST
    # match it so ``parse_harness`` resolves a pi agent here and not the default.
    PI_CODING = "pi-coding"
    OPENCODE = "opencode"
    # The mngr agent type is ``antigravity`` (``agy`` is only an alias); as with pi above,
    # this value MUST match the type, not the alias, or ``parse_harness`` falls through.
    ANTIGRAVITY = "antigravity"
    # xAI's Grok Build CLI; the mngr agent type is ``grok``.
    GROK = "grok"
    # Not a harness any agent runs: the pseudo-harness of a chat's seed segment, the turns
    # written before any agent joined the chat (``chat_seed.py``). Registered so
    # the segment reads through the registry like any archived one.
    SEED = "seed"
    # A chat room (the multiplayer spec, section 7.3): an mngr agent of the template's ``room`` type, whose
    # process reads its pane into the room's transcript (``system/scripts/workspace_bare_scripts/room_agent.py``) and whose chat is a
    # message log among the workspace's people with no AI agent.
    ROOM = "room"


# What an agent whose mngr type is not a harness is treated as. Such agents still get a
# readable transcript and lifecycle-plus-tail activity rather than a dead chat page.
DEFAULT_HARNESS = HarnessType.CLAUDE


def parse_harness(agent_type: str | None) -> HarnessType:
    """Narrow a raw mngr agent type to a :class:`HarnessType`, defaulting when it is not one."""
    try:
        return HarnessType(agent_type)
    except ValueError:
        logger.debug("Agent type {!r} is not a harness; treating it as {}", agent_type, DEFAULT_HARNESS)
        return DEFAULT_HARNESS


@pure
def chat_kind_of(harness: HarnessType) -> ChatKind:
    """What a chat running on ``harness`` is: a room on the room harness, a conversation with an agent otherwise."""
    return ChatKind.ROOM if harness is HarnessType.ROOM else ChatKind.AGENT
