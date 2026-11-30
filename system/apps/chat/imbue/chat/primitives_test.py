"""The chat app's primitives: the recurrence id's shape."""

import pytest

from imbue.chat.primitives import InvalidRecurrenceIdError
from imbue.chat.primitives import RecurrenceId
from imbue.chat.primitives import recurrence_id_of_first_agent


def test_a_recurrence_id_is_the_prefix_followed_by_its_first_agents_id_and_refuses_any_other_string() -> None:
    """Choice 24, point 4: nothing is minted, and the prefix sets the id apart from an agent's id for good."""
    recurrence_id = recurrence_id_of_first_agent("agent-0123456789abcdef0123456789abcdef")

    assert recurrence_id == "recurrence-agent-0123456789abcdef0123456789abcdef"
    assert RecurrenceId(recurrence_id) == recurrence_id
    with pytest.raises(InvalidRecurrenceIdError):
        RecurrenceId("agent-0123456789abcdef0123456789abcdef")
    with pytest.raises(InvalidRecurrenceIdError):
        RecurrenceId("recurrence-0123456789abcdef0123456789abcdef")
    with pytest.raises(InvalidRecurrenceIdError):
        recurrence_id_of_first_agent("routine:morning-digest")
