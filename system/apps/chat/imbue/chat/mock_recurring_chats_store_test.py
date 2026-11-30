"""A :class:`RecurringChatsStore` whose writes start failing, as a disk that fills up part way through a call."""

from pydantic import Field

from imbue.chat.recurring_chats import InMemoryRecurringChatsStore
from imbue.chat.recurring_chats import RecurringChatsFile
from imbue.chat.recurring_chats import RecurringChatsWriteError


class WriteLimitedRecurringChatsStore(InMemoryRecurringChatsStore):
    """The pointer file held in memory, which takes a set number of writes and refuses every one after them."""

    writes_left: int = Field(description="How many more writes are taken before every write is refused")

    def write(self, recurring_chats: RecurringChatsFile) -> None:
        if self.writes_left <= 0:
            raise RecurringChatsWriteError("the recurring chats file could not be written: no space left on device")
        self.writes_left = self.writes_left - 1
        super().write(recurring_chats)
