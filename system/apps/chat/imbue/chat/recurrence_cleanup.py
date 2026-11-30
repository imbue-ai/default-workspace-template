"""What the chat app clears away once a recurring chat's next recurrence has started: the agents of the
recurrences it no longer keeps, and the workers the previous recurrence's agents launched."""

from collections.abc import Sequence
from typing import Final

from imbue.imbue_common.pure import pure

# How many ended recurrences a chat keeps; None keeps every one. Lowering it is the one change a finite K needs.
KEPT_RECURRENCES: Final[int | None] = None


@pure
def prunable_agent_ids(recurrences: Sequence[Sequence[str]], kept: int | None) -> tuple[str, ...]:
    if kept is None:
        return ()
    ended = recurrences[:-1]
    pruned = ended[: max(len(ended) - kept, 0)]
    return tuple(agent_id for recurrence in pruned for agent_id in recurrence)
