"""The chat app's own primitives: the chat id, the shape every agent id shares with it, and the recurrence id.

A chat is the user-facing conversation (one window, one transcript); an agent is
one mngr agent running one harness on one account. A chat's id is the id of its first agent, so
the two strings keep the same ``agent-<hex>`` shape, but they are distinct types in code so the
type checker finds every crossing between the two, and a successor agent's chat id is not its own
(``docs/system/blueprint/chat-agent-split/``).
"""

import re
from enum import auto
from typing import Any
from typing import Final
from typing import Self

from app_manifest.primitives import AppName
from pydantic import GetCoreSchemaHandler
from pydantic_core import CoreSchema
from pydantic_core import core_schema

from imbue.chat.errors import ChatAppError
from imbue.imbue_common.enums import LowerCaseStrEnum
from imbue.imbue_common.primitives import NonEmptyStr
from imbue.imbue_common.pure import pure

# The chat app's registered name: the one app that may name itself to the shell (the client-activity
# report, the manifest, the desktop's open op).
CHAT_APP_NAME: Final[AppName] = AppName("chat")

# An agent id: ``agent-<32 hex>`` as mngr mints it, loosened so a test fixture's id counts too. A chat's id has
# the same shape (it is its first agent's id), whatever the chat's kind.
AGENT_ID_PATTERN: Final[re.Pattern[str]] = re.compile(r"^agent-[A-Za-z0-9_-]{1,120}$")

# A recurrence id is this prefix followed by the id of the recurrence's first agent, so it never has an agent id's
# shape. The label every agent of the recurrence carries it as, and the variable it has it in.
RECURRENCE_ID_PREFIX: Final[str] = "recurrence-"
RECURRENCE_ID_LABEL_KEY: Final[str] = "recurrence_id"
RECURRENCE_ID_ENV_VAR: Final[str] = "MINDS_RECURRENCE_ID"
# The label that carries the recurrence's number in its chat beside its id, as ``chat_seq`` sits beside ``chat_id``.
# The pointer file counts only the current recurrence; each agent keeps its own recurrence's number here.
RECURRENCE_SEQ_LABEL_KEY: Final[str] = "recurrence_seq"

# A subagent view's key is the chat id, the agent id, and the session id joined by dots, which
# no agent id carries; the chat serves the view at ``/<key>``.
SUBAGENT_KEY_SEPARATOR: Final[str] = "."


class ChatStatus(LowerCaseStrEnum):
    """What a chat is doing, as its snapshot reports it and the chat root's rail draws it (a wire value).

    A chat switching agents is ``working``, or ``error`` once the switch failed, whatever its agent
    does. Otherwise the first that holds: ``interrupted`` (the agent's process died mid-turn, and nothing has
    been sent to it since), ``stopped`` (the agent is dead), ``attention`` (a
    permission request waits on the user), ``working`` (a turn is in flight), ``background`` (no
    turn, but a pending background task will start one), ``idle``.
    """

    WORKING = auto()
    BACKGROUND = auto()
    IDLE = auto()
    ATTENTION = auto()
    STOPPED = auto()
    INTERRUPTED = auto()
    ERROR = auto()


class ChatKind(LowerCaseStrEnum):
    """What a chat is (a wire value on its snapshot): a conversation with an agent, or a room, which is a message
    log among the workspace's people whose agent is the room's reader rather than an AI (the multiplayer spec,
    S3). The kind follows the harness the chat's active agent runs; a later kind adds a value here, never a
    second id type."""

    AGENT = auto()
    ROOM = auto()


class CreateTemplate(LowerCaseStrEnum):
    """The ``[create_templates.<value>]`` of ``.mngr/settings.toml`` a chat's agent is built from: ``chat`` for every
    chat the app makes for itself, ``automation`` for the agent a routine runs in, and ``worker`` for the successor
    of a worker the launch-task skill launched, which another account takes over in place."""

    CHAT = auto()
    AUTOMATION = auto()
    WORKER = auto()


class AgentKind(LowerCaseStrEnum):
    """What an agent is (a wire value on the agent listing): the agent of a chat a person talks to, a worker another
    agent launched (``agent_created``), the reader of a room, or the workspace's services agent (``is_primary``)."""

    CHAT = auto()
    WORKER = auto()
    ROOM = auto()
    PRIMARY = auto()


class ChatId(NonEmptyStr):
    """A chat's id: the id of its first agent, distinct from an agent id in code.

    Its shape is ``AGENT_ID_PATTERN``'s. The presence route and the chat document check that
    shape (they accept a chat the app does not list yet); every other route resolves the id
    through the manager and answers 404 otherwise, so an id minted by mngr or by a test
    passes through unchecked.
    """


class InvalidRecurrenceIdError(ChatAppError, ValueError):
    """A string that is not a recurrence id."""


class RecurrenceId(str):
    """The id of one recurrence of a recurring chat: ``RECURRENCE_ID_PREFIX`` followed by the id of its first agent,
    made by ``recurrence_id_of_first_agent``. A chat's first recurrence's id is the prefix followed by the chat's
    id."""

    def __new__(cls, value: str) -> Self:
        agent_id = value.removeprefix(RECURRENCE_ID_PREFIX)
        if agent_id == value or not AGENT_ID_PATTERN.fullmatch(agent_id):
            raise InvalidRecurrenceIdError(
                f"recurrence id {value!r} must be {RECURRENCE_ID_PREFIX!r} followed by an agent id"
            )
        return super().__new__(cls, value)

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return core_schema.no_info_after_validator_function(
            cls, core_schema.str_schema(), serialization=core_schema.to_string_ser_schema()
        )


@pure
def recurrence_id_of_first_agent(agent_id: str) -> RecurrenceId:
    """The id of the recurrence whose first agent is ``agent_id``; raises ``InvalidRecurrenceIdError`` for a string
    that is not an agent id."""
    return RecurrenceId(f"{RECURRENCE_ID_PREFIX}{agent_id}")


@pure
def parse_chat_ref(chat_ref: str) -> ChatId | None:
    """The chat id a caller's string names, or None for a blank one.

    Routes and page keys hand the manager whatever string they were given; a blank one
    names no chat, and answering None lets the caller say "not found" instead of tripping over
    the primitive's own validation.
    """
    if not chat_ref.strip():
        return None
    return ChatId(chat_ref)
