"""Stand-ins for the recurring chats' store: one whose writes start failing, as a disk that fills up part way
through a call, and one that writes over a file it cannot read."""

import json

from pydantic import Field

from imbue.chat.recurring_chats import FileRecurringChatsStore
from imbue.chat.recurring_chats import InMemoryRecurringChatsStore
from imbue.chat.recurring_chats import RecurringChatsFile
from imbue.chat.recurring_chats import RecurringChatsWriteError


class WriteLimitedRecurringChatsStore(InMemoryRecurringChatsStore):
    """The pointer file held in memory, which takes a set number of writes and refuses every one after them, and
    refuses the next few first when told to."""

    writes_left: int = Field(description="How many more writes are taken before every write is refused")
    refused_writes: int = Field(
        default=0,
        description="How many of the next writes are refused, and not counted, before writes are taken again",
    )

    def write(self, recurring_chats: RecurringChatsFile) -> None:
        if self.refused_writes > 0:
            self.refused_writes = self.refused_writes - 1
            raise RecurringChatsWriteError("the recurring chats file could not be written: input/output error")
        if self.writes_left <= 0:
            raise RecurringChatsWriteError("the recurring chats file could not be written: no space left on device")
        self.writes_left = self.writes_left - 1
        super().write(recurring_chats)


class UnguardedFileRecurringChatsStore(FileRecurringChatsStore):
    """The pointer file on disk, read as the real store reads it and written over whatever is there: it lacks the
    real store's refusal to replace a file it cannot read, so a test sees whether its caller holds back by itself."""

    def write(self, recurring_chats: RecurringChatsFile) -> None:
        self.path.write_text(json.dumps(recurring_chats.model_dump(mode="json")), encoding="utf-8")
