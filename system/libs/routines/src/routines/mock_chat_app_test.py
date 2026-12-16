from collections.abc import Callable
from datetime import timedelta

from pydantic import Field

from imbue.imbue_common.frozen_model import FrozenModel
from routines.data_types import RecurrenceAnswer
from routines.data_types import WakeInFlight
from routines.errors import ChatAppError
from routines.errors import ChatAppNoAnswerError
from routines.interfaces import ChatAppInterface
from routines.interfaces import StateStoreInterface
from routines.primitives import ChatStatusWord
from routines.primitives import RecurrenceRequestId
from routines.primitives import RoutineId


class ScriptedChat(FrozenModel):
    """One chat as the scripted app plays it: what its status reads on each poll, and what the agent says."""

    statuses: tuple[ChatStatusWord | None, ...] = Field(
        description="The status answered on each poll, None for a poll the chat is left out of the list; the last repeats"
    )
    reply: str | None = Field(description="The agent's message once the chat is idle; None for no reply")


class RecurrenceCall(FrozenModel):
    """One call of ``newRecurrence``, as the scripted app took it."""

    routine_id: RoutineId = Field(description="Whose key")
    title: str = Field(description="The recipe's title")
    opening_message: str = Field(description="The opening message")
    request_id: RecurrenceRequestId = Field(description="The caller's id for the call")
    adopt_chat_id: str | None = Field(description="The chat named to take up")
    wait: timedelta = Field(description="How long the caller waits for the answer")


class ScriptedChatApp(ChatAppInterface):
    """A chat app that answers from a script and records what it was asked to do."""

    chats: dict[str, ScriptedChat] = Field(default_factory=dict, description="The chats it knows")
    polls_by_chat: dict[str, int] = Field(default_factory=dict, description="How many status polls each chat had")
    verbs: list[tuple[str, str]] = Field(default_factory=list, description="Every stop or interrupt")
    is_list_refused: bool = Field(default=False, description="Whether the chat list cannot be read")
    is_interrupt_refused: bool = Field(default=False, description="Whether interrupts are refused, as of an idle chat")
    findable: dict[RoutineId, str] = Field(
        default_factory=dict, description="The agent a routine's label finds, as mngr would list it"
    )
    unlisted_polls_by_chat: dict[str, int] = Field(
        default_factory=dict, description="How many status polls a chat is left out of the list for, as a fresh one is"
    )
    refused_poll_attempts: set[int] = Field(
        default_factory=set, description="Which status polls, counted from 0 over every chat, the app cannot answer"
    )
    unanswered_poll_attempts: set[int] = Field(
        default_factory=set,
        description="Which status polls, counted from 0 over every chat, the app gives no answer to",
    )
    poll_attempts: int = Field(default=0, description="How many status polls were asked for, refused ones included")
    recurrence_answers: list[RecurrenceAnswer] = Field(
        default_factory=list, description="What each call of newRecurrence answers, in order; the last repeats"
    )
    calls: list[RecurrenceCall] = Field(default_factory=list, description="Every call of newRecurrence, in order")
    unanswered_call_attempts: set[int] = Field(
        default_factory=set, description="Which calls, counted from 0, the app gives no answer to"
    )
    key_removals: list[RoutineId] = Field(
        default_factory=list, description="Every routine whose key it was asked to remove, refused ones included"
    )
    is_key_removal_refused: bool = Field(default=False, description="Whether key removals are refused")
    on_reply: Callable[[], None] | None = Field(
        default=None,
        description="What the agent did just before its reply (a `routines report-failure`), run the first time "
        "the reply is read",
    )

    def script(self, chat_id: str, statuses: tuple[ChatStatusWord | None, ...], reply: str | None) -> None:
        self.chats[chat_id] = ScriptedChat(statuses=statuses, reply=reply)
        self.polls_by_chat[chat_id] = 0

    def chat_status(self, chat_id: str) -> ChatStatusWord | None:
        attempt = self.poll_attempts
        self.poll_attempts = attempt + 1
        if self.is_list_refused or attempt in self.refused_poll_attempts:
            raise ChatAppError("The chat app answered 500 for the chat list.")
        if attempt in self.unanswered_poll_attempts:
            raise ChatAppNoAnswerError("The chat app could not be reached (connection refused).")
        if self.unlisted_polls_by_chat.get(chat_id, 0) > 0:
            self.unlisted_polls_by_chat[chat_id] -= 1
            return None
        chat = self.chats.get(chat_id)
        if chat is None:
            return None
        index = self.polls_by_chat.get(chat_id, 0)
        self.polls_by_chat[chat_id] = index + 1
        return chat.statuses[min(index, len(chat.statuses) - 1)]

    def stop_chat(self, chat_id: str) -> None:
        self.verbs.append((chat_id, "stop"))

    def interrupt_chat(self, chat_id: str) -> None:
        self.verbs.append((chat_id, "interrupt"))
        if self.is_interrupt_refused:
            raise ChatAppError("The chat app refused to interrupt the chat: the chat is idle.")

    def assistant_text_after(self, chat_id: str, cursor_event_id: str | None) -> str | None:
        chat = self.chats.get(chat_id)
        if chat is None or chat.reply is None:
            return None
        if self.on_reply is not None:
            on_reply, self.on_reply = self.on_reply, None
            on_reply()
        return chat.reply

    def find_chat(self, routine_id: RoutineId) -> str | None:
        return self.findable.get(routine_id)

    def new_recurrence(
        self,
        routine_id: RoutineId,
        title: str,
        opening_message: str,
        request_id: RecurrenceRequestId,
        adopt_chat_id: str | None,
        wait: timedelta,
    ) -> RecurrenceAnswer:
        self.calls.append(
            RecurrenceCall(
                routine_id=routine_id,
                title=title,
                opening_message=opening_message,
                request_id=request_id,
                adopt_chat_id=adopt_chat_id,
                wait=wait,
            )
        )
        if len(self.calls) - 1 in self.unanswered_call_attempts:
            raise ChatAppNoAnswerError("The chat app could not be reached (the connection dropped).")
        return self.recurrence_answers.pop(0) if len(self.recurrence_answers) > 1 else self.recurrence_answers[0]

    def remove_recurrence_key(self, routine_id: RoutineId) -> None:
        self.key_removals.append(routine_id)
        if self.is_key_removal_refused:
            raise ChatAppError("The chat app refused to remove the routine's key: A call is in flight.")


class BrokenChatApp(ScriptedChatApp):
    """A chat app whose call fails in a way the wake does not expect."""

    def new_recurrence(
        self,
        routine_id: RoutineId,
        title: str,
        opening_message: str,
        request_id: RecurrenceRequestId,
        adopt_chat_id: str | None,
        wait: timedelta,
    ) -> RecurrenceAnswer:
        raise OSError("the socket vanished")


class RunWatchingChatApp(ScriptedChatApp):
    """A scripted chat app that notes, at every status poll, which turn the watched routine's run in flight says it
    waits on: what a pause would hand to the next run at that moment."""

    states: StateStoreInterface = Field(frozen=True, description="The state the run is recorded in")
    watched_routine_id: RoutineId = Field(frozen=True, description="The routine whose run is watched")
    waits_seen: list[WakeInFlight | None] = Field(default_factory=list, description="The turn noted at each poll")

    def chat_status(self, chat_id: str) -> ChatStatusWord | None:
        current = self.states.read(self.watched_routine_id).current_run
        self.waits_seen.append(current.wake if current is not None else None)
        return super().chat_status(chat_id)
