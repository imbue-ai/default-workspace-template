"""A stand-in for the chat record store whose writes a test refuses, as a disk that fills up part way through a
switch."""

from pydantic import Field

from imbue.chat.chat_records import ChatRecord
from imbue.chat.chat_records import ChatRecordError
from imbue.chat.chat_records import InMemoryChatRecordStore


class RefusingChatRecordStore(InMemoryChatRecordStore):
    """Records held in memory, whose every write is refused while ``is_refusing`` is set."""

    is_refusing: bool = Field(default=False, description="Whether a write is refused")

    def write(self, record: ChatRecord) -> None:
        if self.is_refusing:
            raise ChatRecordError(f"chat record of {record.chat_id} could not be written: no space left on device")
        super().write(record)
