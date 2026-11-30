"""Tests for what the chat app clears away once a recurrence has started: the agents pruning destroys, and the
workers it stops."""

from uuid import uuid4

import pytest

from imbue.chat.models import AgentStateItem
from imbue.chat.primitives import RECURRENCE_ID_LABEL_KEY
from imbue.chat.primitives import RECURRENCE_SEQ_LABEL_KEY
from imbue.chat.recurrence_cleanup import NegativeKeptRecurrencesError
from imbue.chat.recurrence_cleanup import prunable_agent_ids
from imbue.chat.recurrence_cleanup import recurrences_of_agents
from imbue.chat.recurrence_cleanup import workers_to_stop


def _agent_id() -> str:
    return f"agent-{uuid4().hex}"


def _recurrences_of_one_agent_each(count: int) -> tuple[tuple[str, ...], ...]:
    return tuple((_agent_id(),) for _ in range(count))


def _agent_in_state(agent_id: str, lead_id: str | None, state: str) -> AgentStateItem:
    labels = {} if lead_id is None else {"lead_agent": lead_id}
    return AgentStateItem(id=agent_id, name=f"worker-{agent_id}", state=state, labels=labels, work_dir=None)


def _running_agent(agent_id: str, lead_id: str | None) -> AgentStateItem:
    return _agent_in_state(agent_id, lead_id=lead_id, state="RUNNING")


def test_keeping_every_recurrence_prunes_nothing() -> None:
    recurrences = _recurrences_of_one_agent_each(5)

    assert prunable_agent_ids(recurrences, kept=None) == ()


def test_pruning_names_the_agents_of_every_recurrence_older_than_the_kept_ended_ones() -> None:
    recurrences = _recurrences_of_one_agent_each(5)

    assert prunable_agent_ids(recurrences, kept=2) == (*recurrences[0], *recurrences[1])


def test_a_recurrence_of_two_agents_is_pruned_whole_or_not_at_all() -> None:
    # A harness switch inside a recurrence gives it a second agent.
    pruned_pair = (_agent_id(), _agent_id())
    kept_pair = (_agent_id(), _agent_id())
    single = (_agent_id(),)
    recurrences = (pruned_pair, single, kept_pair, (_agent_id(),))

    assert prunable_agent_ids(recurrences, kept=1) == (*pruned_pair, *single)


def test_keeping_no_ended_recurrence_prunes_every_one_but_never_the_active_one() -> None:
    recurrences = _recurrences_of_one_agent_each(3)

    assert prunable_agent_ids(recurrences, kept=0) == (*recurrences[0], *recurrences[1])


@pytest.mark.parametrize(
    ("recurrence_count", "kept"),
    [(4, 5), (1, 0)],
    ids=["fewer-ended-than-kept", "the-active-recurrence-alone"],
)
def test_pruning_names_nothing_while_the_ended_recurrences_fit_within_the_kept_count(
    recurrence_count: int, kept: int
) -> None:
    recurrences = _recurrences_of_one_agent_each(recurrence_count)

    assert prunable_agent_ids(recurrences, kept=kept) == ()


def test_a_negative_kept_count_is_refused() -> None:
    recurrences = _recurrences_of_one_agent_each(3)

    with pytest.raises(NegativeKeptRecurrencesError, match="-1"):
        prunable_agent_ids(recurrences, kept=-1)


def test_a_leads_worker_is_stopped_and_an_unlabelled_agent_or_another_leads_worker_is_not() -> None:
    lead_id, worker_id, unlabelled_id, other_lead_id, other_worker_id = (_agent_id() for _ in range(5))
    agents = (
        _running_agent(lead_id, lead_id=None),
        _running_agent(worker_id, lead_id=lead_id),
        _running_agent(unlabelled_id, lead_id=None),
        _running_agent(other_lead_id, lead_id=None),
        _running_agent(other_worker_id, lead_id=other_lead_id),
    )

    assert workers_to_stop(agents, lead_ids=(lead_id,)) == (worker_id,)


def test_a_workers_own_worker_is_stopped_before_it() -> None:
    lead_id, worker_id, nested_worker_id = (_agent_id() for _ in range(3))
    agents = (
        _running_agent(lead_id, lead_id=None),
        _running_agent(worker_id, lead_id=lead_id),
        _running_agent(nested_worker_id, lead_id=worker_id),
    )

    assert workers_to_stop(agents, lead_ids=(lead_id,)) == (nested_worker_id, worker_id)


def test_two_leads_and_a_labelling_cycle_name_each_worker_once_and_the_walk_ends() -> None:
    first_lead_id, second_lead_id, worker_id, nested_worker_id, second_leads_worker_id = (
        _agent_id() for _ in range(5)
    )
    looped_id, other_looped_id = _agent_id(), _agent_id()
    agents = (
        # Labelled as its own worker's worker, the first lead closes a cycle through its subtree.
        _running_agent(first_lead_id, lead_id=nested_worker_id),
        # The second lead is the first one's worker too, so its own worker is reached from both leads.
        _running_agent(second_lead_id, lead_id=first_lead_id),
        _running_agent(worker_id, lead_id=first_lead_id),
        _running_agent(nested_worker_id, lead_id=worker_id),
        _running_agent(second_leads_worker_id, lead_id=second_lead_id),
        # A cycle whose chain never reaches a lead.
        _running_agent(looped_id, lead_id=other_looped_id),
        _running_agent(other_looped_id, lead_id=looped_id),
    )

    stopped = workers_to_stop(agents, lead_ids=(first_lead_id, second_lead_id))

    assert sorted(stopped) == sorted((worker_id, nested_worker_id, second_leads_worker_id))


def test_a_dead_worker_is_left_out_while_its_running_worker_is_stopped() -> None:
    lead_id, dead_worker_id, running_worker_id = (_agent_id() for _ in range(3))
    agents = (
        _running_agent(lead_id, lead_id=None),
        _agent_in_state(dead_worker_id, lead_id=lead_id, state="STOPPED"),
        _running_agent(running_worker_id, lead_id=dead_worker_id),
    )

    assert workers_to_stop(agents, lead_ids=(lead_id,)) == (running_worker_id,)


def _labels_of_recurrence(first_agent_id: str, number: int) -> dict[str, str]:
    return {RECURRENCE_ID_LABEL_KEY: f"recurrence-{first_agent_id}", RECURRENCE_SEQ_LABEL_KEY: str(number)}


def test_a_chats_agents_group_into_recurrences_where_the_carried_recurrence_id_changes() -> None:
    """Spec section 11.2: an agent whose id differs from the one carried, a carried "none" included, starts a
    recurrence; an agent with no id belongs to the one before it; an agent mngr no longer lists is left out."""
    taken_up_first, taken_up_second = _agent_id(), _agent_id()
    second_first, second_handed_off_to, second_unlabelled = _agent_id(), _agent_id(), _agent_id()
    destroyed, third_first = _agent_id(), _agent_id()
    labels_by_listed_agent_id = {
        taken_up_first: {"routine": "morning-digest"},
        taken_up_second: {},
        second_first: _labels_of_recurrence(second_first, 2),
        second_handed_off_to: _labels_of_recurrence(second_first, 2),
        second_unlabelled: {},
        third_first: _labels_of_recurrence(third_first, 4),
    }
    agent_ids = (
        taken_up_first,
        taken_up_second,
        second_first,
        second_handed_off_to,
        second_unlabelled,
        destroyed,
        third_first,
    )

    assert recurrences_of_agents(agent_ids, labels_by_listed_agent_id) == (
        (taken_up_first, taken_up_second),
        (second_first, second_handed_off_to, second_unlabelled),
        (third_first,),
    )
