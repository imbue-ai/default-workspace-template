"""What the chat app clears away once a recurring chat's next recurrence has started: the agents of the
recurrences it no longer keeps, and the workers the chat's ended recurrences launched."""

from collections.abc import Iterable
from collections.abc import Mapping
from collections.abc import Sequence
from typing import Final

from imbue.chat.activity_state import is_lifecycle_dead
from imbue.chat.chat_transcript import carried_recurrence_ids
from imbue.chat.chat_transcript import recurrence_membership_of_labels
from imbue.chat.errors import ChatAppError
from imbue.chat.models import AgentStateItem
from imbue.chat.worker_labels import CHAT_ID_LABEL_KEY
from imbue.chat.worker_labels import LEAD_AGENT_ID_LABEL
from imbue.chat.worker_labels import LEAD_AGENT_LABEL
from imbue.imbue_common.pure import pure

# How many ended recurrences a chat keeps; None keeps every one.
KEPT_RECURRENCES: Final[int | None] = None


class NegativeKeptRecurrencesError(ChatAppError, ValueError):
    """Raised when pruning is asked to keep fewer than no ended recurrences."""


def recurrences_of_agents(
    # The chat's agents in its record's order, its seed segment left out.
    agent_ids: Sequence[str],
    # The labels of each agent mngr lists; an agent missing here is left out.
    labels_by_listed_agent_id: Mapping[str, Mapping[str, str]],
) -> tuple[tuple[str, ...], ...]:
    """The chat's agents that mngr lists, grouped into recurrences, oldest first: a group ends where the next
    agent belongs to another recurrence (``carried_recurrence_ids``)."""
    listed_agent_ids = [agent_id for agent_id in agent_ids if agent_id in labels_by_listed_agent_id]
    carried = carried_recurrence_ids(
        [
            recurrence_membership_of_labels(agent_id, labels_by_listed_agent_id[agent_id])
            for agent_id in listed_agent_ids
        ]
    )
    recurrences: list[list[str]] = []
    for index, agent_id in enumerate(listed_agent_ids):
        if index == 0 or carried[index] != carried[index - 1]:
            recurrences.append([])
        recurrences[-1].append(agent_id)
    return tuple(tuple(recurrence) for recurrence in recurrences)


@pure
def prunable_agent_ids(
    # Each recurrence's agent ids, oldest recurrence first and the active one last.
    recurrences: Sequence[Sequence[str]],
    kept: int | None,
) -> tuple[str, ...]:
    """The agents of every recurrence older than the ``kept`` most recent ended ones, oldest first.

    The active recurrence is never named, and a ``kept`` of None names nothing.
    """
    if kept is None:
        return ()
    if kept < 0:
        raise NegativeKeptRecurrencesError(f"a chat cannot keep {kept} ended recurrences")
    ended = recurrences[:-1]
    pruned = ended[: max(len(ended) - kept, 0)]
    return tuple(agent_id for recurrence in pruned for agent_id in recurrence)


@pure
def workers_to_stop(agents: Sequence[AgentStateItem], ended_agent_ids: Iterable[str]) -> tuple[str, ...]:
    """Every worker one of ``ended_agent_ids`` launched, and every worker below those, each after its own workers.

    A worker names the agent that launched it in ``lead_agent_id``; below that, a worker's own workers name it by its
    chat in ``lead_agent``: its ``chat_id`` label once a switch made it a successor, else its own id. Each is named
    once, the ended agents never, and a dead agent not at all, though its running workers are.
    """
    worker_ids_by_launching_agent_id: dict[str, list[str]] = {}
    worker_ids_by_lead_id: dict[str, list[str]] = {}
    for agent in agents:
        lead_id = agent.labels.get(LEAD_AGENT_LABEL)
        # CLEANUP: a worker from before launches stamped ``lead_agent_id`` names its launching agent in ``lead_agent``;
        # drop the fallback once no workspace keeps a worker from before that stamp.
        launching_agent_id = agent.labels.get(LEAD_AGENT_ID_LABEL) or lead_id
        if launching_agent_id is not None:
            worker_ids_by_launching_agent_id.setdefault(launching_agent_id, []).append(agent.id)
        if lead_id is not None:
            worker_ids_by_lead_id.setdefault(lead_id, []).append(agent.id)
    chat_id_by_agent_id = {agent.id: agent.labels.get(CHAT_ID_LABEL_KEY) or agent.id for agent in agents}
    ended_id_tuple = tuple(ended_agent_ids)
    # Seeded with the ended agents, so that none of them is named, even one that another agent launched.
    seen_ids = set(ended_id_tuple)
    ordered_ids: list[str] = []
    for ended_id in ended_id_tuple:
        for worker_id in worker_ids_by_launching_agent_id.get(ended_id, ()):
            _append_worker_deepest_first(worker_id, worker_ids_by_lead_id, chat_id_by_agent_id, seen_ids, ordered_ids)
    # A dead worker has nothing left to stop, but the workers it launched may still run.
    dead_ids = frozenset(agent.id for agent in agents if is_lifecycle_dead(agent.state))
    return tuple(agent_id for agent_id in ordered_ids if agent_id not in dead_ids)


def _append_worker_deepest_first(
    worker_id: str,
    worker_ids_by_lead_id: Mapping[str, Sequence[str]],
    chat_id_by_agent_id: Mapping[str, str],
    seen_ids: set[str],
    ordered_ids: list[str],
) -> None:
    """Append ``worker_id`` to ``ordered_ids`` unless it is in ``seen_ids``, after every worker below it."""
    if worker_id in seen_ids:
        return
    seen_ids.add(worker_id)
    # CLEANUP: the worker's own id, where it is not its chat's, matches a label from before launches stamped the chat,
    # which names the launching agent; drop it once no workspace keeps a worker from before those stamps.
    for lead_key in dict.fromkeys((worker_id, chat_id_by_agent_id.get(worker_id, worker_id))):
        for child_id in worker_ids_by_lead_id.get(lead_key, ()):
            _append_worker_deepest_first(child_id, worker_ids_by_lead_id, chat_id_by_agent_id, seen_ids, ordered_ids)
    ordered_ids.append(worker_id)
