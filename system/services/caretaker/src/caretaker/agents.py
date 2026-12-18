"""Who is at work: every agent as the chat app lists it, or, when the chat app cannot, as mngr and the background-task
markers say.

The chat app is the authority: it also knows a turn the observe stream has not caught up with, and a turn that is
closing. Without it, an agent is busy when mngr says it is running a turn or waiting on its background work, or a
marker names a live task of its chat, which is what the chat app reads too; one mngr is still creating counts as
busy, and so does one mngr could not observe, since nothing says it is not.
"""

import subprocess
from collections.abc import Mapping
from collections.abc import Set
from enum import auto
from pathlib import Path
from typing import Final

from loguru import logger
from pydantic import ConfigDict
from pydantic import Field
from pydantic import ValidationError

from chat_background_tasks.markers import live_tasks_by_chat
from chat_background_tasks.markers import marker_root
from chat_background_tasks.markers import safe_name
from imbue.imbue_common.enums import UpperCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.primitives import NonEmptyStr
from imbue.imbue_common.pure import pure
from oom_priority.owners import OwnerUnreadableError
from oom_priority.owners import read_agents
from oom_priority.owners import resolve_chat_app_url

# The lifecycle states of an agent with a turn in flight, as the chat app reads them: mngr cannot tell the turns of
# an agent of a type it has no config for from its running.
_IN_A_TURN_STATES: Final[frozenset[str]] = frozenset({"RUNNING", "RUNNING_UNKNOWN_AGENT_TYPE"})
# The lifecycle state of an agent between turns that waits on its own background work.
_WAITING_ON_BACKGROUND_STATE: Final[str] = "RUNNING_BACKGROUND"
# The lifecycle state of an agent mngr could not observe, which says nothing either way.
_UNOBSERVED_STATE: Final[str] = "UNKNOWN"
# The lifecycle state of an agent a `mngr create` has not started yet.
_BEING_CREATED_STATE: Final[str] = "STARTING"
_BUSY_STATES: Final[frozenset[str]] = _IN_A_TURN_STATES | {
    _WAITING_ON_BACKGROUND_STATE,
    _UNOBSERVED_STATE,
    _BEING_CREATED_STATE,
}
_MNGR_LIST_ARGV: Final[tuple[str, ...]] = (
    "uv",
    "run",
    "--no-sync",
    "mngr",
    "list",
    "--provider",
    "local",
    "--on-error",
    "continue",
    "--format",
    "jsonl",
)
_MNGR_LIST_TIMEOUT_SECONDS: Final[float] = 60.0
# The label of the workspace's own services agent, which a listing of this workspace's agents always holds.
_PRIMARY_LABEL: Final[str] = "is_primary"


class TurnStanding(UpperCaseStrEnum):
    """Whether an agent has a turn in flight, as ``caretaker in-turn`` prints it."""

    IN_TURN = auto()
    # Between turns, a chat only waiting on its own worker included.
    NOT_IN_TURN = auto()
    # Nobody could list the agents, mngr's incomplete listing left it out, or its state could not be observed.
    UNKNOWN = auto()


class ListedAgent(FrozenModel):
    """One agent, as far as who is at work goes."""

    name: NonEmptyStr = Field(description="Its mngr name, which a ticket's holder and a pass's worker are")
    state: str = Field(description="Its lifecycle state")
    is_busy: bool = Field(description="Whether it will carry on by itself: a turn in flight, or background work")
    is_archived: bool = Field(description="Whether it carries a non-empty archived_at label")


class _MngrAgentRecord(FrozenModel):
    """One line of ``mngr list --format jsonl``, as far as who is at work goes."""

    model_config = ConfigDict(extra="ignore")

    id: str = Field(description="Its agent id, which names its chat when it carries no chat_id label")
    name: NonEmptyStr = Field(description="Its mngr name")
    state: str = Field(description="Its lifecycle state")
    labels: dict[str, object] = Field(default_factory=dict, description="Its labels: chat_id, archived_at, ...")


class AgentListing(FrozenModel):
    """Every agent, and why the chat app could not list them when it could not."""

    agents: tuple[ListedAgent, ...] | None = Field(
        description="Every agent; None when neither the chat app nor mngr could list them"
    )
    is_complete: bool = Field(
        description="Whether an agent missing from ``agents`` is really gone: False when mngr listed some agents "
        "and failed on others"
    )
    chat_app_problem: str | None = Field(description="Why the chat app could not list them; None when it did")

    def named(self, name: str) -> tuple[ListedAgent, ...] | None:
        """The agents called ``name``; None when nothing says whether there are any."""
        if self.agents is None:
            return None
        named = tuple(agent for agent in self.agents if agent.name == name)
        return named if named or self.is_complete else None


@pure
def turn_standing_of(name: str, listing: AgentListing) -> TurnStanding:
    """Whether the agent called ``name`` has a turn in flight, UNKNOWN when the listing cannot say."""
    named = listing.named(name)
    if named is None:
        return TurnStanding.UNKNOWN
    states = {agent.state for agent in named}
    if states & _IN_A_TURN_STATES:
        return TurnStanding.IN_TURN
    if _UNOBSERVED_STATE in states:
        return TurnStanding.UNKNOWN
    return TurnStanding.NOT_IN_TURN


def read_agent_listing(repo_root: Path, environ: Mapping[str, str]) -> AgentListing:
    """Every agent as the chat app lists it, else as mngr and the background-task markers say."""
    try:
        listed = read_agents(resolve_chat_app_url(repo_root))
    except OwnerUnreadableError as e:
        logger.warning("The chat app could not list the agents, so mngr is asked instead: {}", e)
        return _read_from_mngr(repo_root, environ, str(e))
    return AgentListing(
        agents=tuple(
            ListedAgent(
                name=NonEmptyStr(agent.name), state=agent.state, is_busy=agent.is_busy, is_archived=agent.is_archived
            )
            for agent in listed
        ),
        is_complete=True,
        chat_app_problem=None,
    )


def _read_from_mngr(repo_root: Path, environ: Mapping[str, str], chat_app_problem: str) -> AgentListing:
    """The agents mngr lists, with a warning when it cannot list them all. With ``--on-error continue`` it lists
    every agent it could and exits non-zero for the rest, so a non-zero exit leaves the listing incomplete, and
    unknown when it did not list the workspace's services agent."""
    try:
        completed = subprocess.run(
            _MNGR_LIST_ARGV,
            cwd=repo_root,
            capture_output=True,
            text=True,
            timeout=_MNGR_LIST_TIMEOUT_SECONDS,
            check=False,
            stdin=subprocess.DEVNULL,
            env=dict(environ),
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        logger.warning("mngr could not list the agents either: {}", e)
        return AgentListing(agents=None, is_complete=False, chat_app_problem=chat_app_problem)
    records = _parse_mngr_records(completed.stdout)
    # A listing without the services agent read another host dir (an environment that did not restore the
    # agent's variables), and would make every agent read as gone.
    if not any(record.labels.get(_PRIMARY_LABEL) == "true" for record in records):
        logger.warning(
            "mngr could not list the agents either: it listed {} without this workspace's services agent and "
            "exited {}: {}",
            len(records),
            completed.returncode,
            completed.stderr,
        )
        return AgentListing(agents=None, is_complete=False, chat_app_problem=chat_app_problem)
    chats_with_tasks = frozenset(live_tasks_by_chat(marker_root(environ, repo_root)))
    agents = tuple(_listed_agent(record, chats_with_tasks) for record in records)
    if completed.returncode == 0:
        return AgentListing(agents=agents, is_complete=True, chat_app_problem=chat_app_problem)
    logger.warning(
        "mngr listed {} agents but exited {}, so any agent it left out is unknown: {}",
        len(agents),
        completed.returncode,
        completed.stderr,
    )
    return AgentListing(agents=agents, is_complete=False, chat_app_problem=chat_app_problem)


def _parse_mngr_records(stdout: str) -> tuple[_MngrAgentRecord, ...]:
    """The agents in ``mngr list --format jsonl``'s output. A line that is not an agent is one of mngr's error
    records, logged and skipped."""
    records: list[_MngrAgentRecord] = []
    for line in stdout.splitlines():
        if not line.strip():
            continue
        try:
            records.append(_MngrAgentRecord.model_validate_json(line))
        except ValidationError:
            logger.warning("mngr's listing held a line that is not an agent: {}", line)
    return tuple(records)


@pure
def _listed_agent(record: _MngrAgentRecord, chats_with_tasks: Set[str]) -> ListedAgent:
    """``record`` as far as who is at work goes. ``chats_with_tasks`` names, as the markers' folders do, the chats
    with a live background task."""
    chat_id = record.labels.get("chat_id") or record.id
    return ListedAgent(
        name=record.name,
        state=record.state,
        is_busy=record.state in _BUSY_STATES or safe_name(str(chat_id)) in chats_with_tasks,
        is_archived=bool(record.labels.get("archived_at")),
    )
