"""What the chat app clears away once a recurring chat's next recurrence has started: the agents of the
recurrences it no longer keeps, and the workers the previous recurrence's agents launched."""

from collections.abc import Iterable
from collections.abc import Mapping
from collections.abc import Sequence
from typing import Final

from imbue.chat.activity_state import is_lifecycle_dead
from imbue.chat.chat_transcript import recurrence_membership_of_labels
from imbue.chat.errors import ChatAppError
from imbue.chat.models import AgentStateItem
from imbue.chat.primitives import RecurrenceId
from imbue.imbue_common.pure import pure

# How many ended recurrences a chat keeps; None keeps every one. Lowering it is the one change a finite K needs.
KEPT_RECURRENCES: Final[int | None] = None

# The label the launch-task skill gives a worker: the id of the agent that launched it
# (``.agents/skills/launch-task/python/launch_task_skill/create_worker.py``).
LEAD_AGENT_LABEL: Final[str] = "lead_agent"


class NegativeKeptRecurrencesError(ChatAppError, ValueError):
    """Raised when pruning is asked to keep fewer than no ended recurrences."""


def recurrences_of_agents(
    # The chat's agents in its record's order, its seed segment left out.
    agent_ids: Sequence[str],
    # The labels of each agent mngr lists; an agent missing here is left out.
    labels_by_listed_agent_id: Mapping[str, Mapping[str, str]],
) -> tuple[tuple[str, ...], ...]:
    """The chat's agents that mngr lists, grouped into recurrences, oldest first.

    The recurrence id is carried forward through the agents in order: one whose id differs from the one carried, a
    carried "none" included, starts a recurrence, and one with no id belongs to the recurrence before it.
    """
    recurrences: list[list[str]] = []
    carried: RecurrenceId | None = None
    for agent_id in agent_ids:
        labels = labels_by_listed_agent_id.get(agent_id)
        if labels is None:
            continue
        membership = recurrence_membership_of_labels(agent_id, labels)
        if not recurrences or (membership is not None and membership.recurrence_id != carried):
            recurrences.append([])
        if membership is not None:
            carried = membership.recurrence_id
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
def workers_to_stop(agents: Sequence[AgentStateItem], lead_ids: Iterable[str]) -> tuple[str, ...]:
    """Every agent whose ``lead_agent`` chain reaches one of ``lead_ids``, each after all of its own workers.

    Each is named once, the leads never, and a dead agent not at all, though its running workers are.
    """
    worker_ids_by_lead_id: dict[str, list[str]] = {}
    for agent in agents:
        lead_id = agent.labels.get(LEAD_AGENT_LABEL)
        if lead_id is not None:
            worker_ids_by_lead_id.setdefault(lead_id, []).append(agent.id)
    lead_id_tuple = tuple(lead_ids)
    # Seeded with the leads, so that no lead is named, even one that another lead launched.
    seen_ids = set(lead_id_tuple)
    ordered_ids: list[str] = []
    for lead_id in lead_id_tuple:
        _append_workers_deepest_first(lead_id, worker_ids_by_lead_id, seen_ids, ordered_ids)
    # A dead worker has nothing left to stop, but the workers it launched may still run.
    dead_ids = frozenset(agent.id for agent in agents if is_lifecycle_dead(agent.state))
    return tuple(agent_id for agent_id in ordered_ids if agent_id not in dead_ids)


def _append_workers_deepest_first(
    lead_id: str,
    worker_ids_by_lead_id: Mapping[str, Sequence[str]],
    seen_ids: set[str],
    ordered_ids: list[str],
) -> None:
    """Append to ``ordered_ids`` each worker below ``lead_id`` not in ``seen_ids``, after its own workers."""
    for worker_id in worker_ids_by_lead_id.get(lead_id, ()):
        if worker_id in seen_ids:
            continue
        seen_ids.add(worker_id)
        _append_workers_deepest_first(worker_id, worker_ids_by_lead_id, seen_ids, ordered_ids)
        ordered_ids.append(worker_id)
