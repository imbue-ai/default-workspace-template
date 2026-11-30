"""Tests for what the chat app clears away once a recurrence has started: the agents pruning destroys, and the
workers it stops."""

from uuid import uuid4

from imbue.chat.recurrence_cleanup import prunable_agent_ids


def _agent_id() -> str:
    return f"agent-{uuid4().hex}"


def _recurrences_of_one_agent_each(count: int) -> tuple[tuple[str, ...], ...]:
    return tuple((_agent_id(),) for _ in range(count))


def test_keeping_every_recurrence_prunes_nothing() -> None:
    recurrences = _recurrences_of_one_agent_each(5)

    assert prunable_agent_ids(recurrences, kept=None) == ()


def test_pruning_names_the_agents_of_every_recurrence_older_than_the_kept_ended_ones() -> None:
    recurrences = _recurrences_of_one_agent_each(5)

    assert prunable_agent_ids(recurrences, kept=2) == (*recurrences[0], *recurrences[1])
