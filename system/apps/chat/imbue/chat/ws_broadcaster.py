import json
import queue
import threading
from collections.abc import Sequence
from typing import Any

from loguru import logger as _loguru_logger
from pydantic import PrivateAttr

from imbue.chat.first_run_tree import FirstConversationState
from imbue.chat.models import ChatSnapshot
from imbue.chat.models import HeldSendSnapshot
from imbue.chat.models import ProvisionalChatAsShown
from imbue.chat.primitives import ChatId
from imbue.imbue_common.mutable_model import MutableModel

# Per-client buffer depth. Holds at most this many state-change broadcasts before
# the broadcaster starts dropping the oldest. State-change broadcasts are
# typically sub-Hz, so 1000 messages represents well over a minute of falling
# behind even under burst load.
_CLIENT_QUEUE_MAX_SIZE = 1000

# How many *consecutive* broadcasts a single client can be ``queue.Full`` for
# before the broadcaster gives up on it. A momentarily-slow client whose handler
# drains even one message between broadcasts resets the counter and stays
# connected. Only a client that makes zero progress over this many broadcasts
# gets disconnected.
_MAX_CONSECUTIVE_QUEUE_FULL = 50


def provisional_chat_created_message(provisional: ProvisionalChatAsShown) -> dict[str, Any]:
    """The ``provisional_chat_created`` message: the provisional chat's fields beside the type, its held sends as
    the page draws them."""
    return {
        "type": "provisional_chat_created",
        **provisional.chat.model_dump(mode="json", exclude={"held_sends"}),
        "held_sends": [held.model_dump(mode="json") for held in provisional.held_sends],
    }


def provisional_chat_completed_message(
    chat_id: ChatId, success: bool, error: str | None, held_sends: Sequence[HeldSendSnapshot] | None = None
) -> dict[str, Any]:
    """The ``provisional_chat_completed`` message: the chat is an agent, failed, or was discarded. A discard carries
    the messages the chat held, dropped with it, so the pages that sent them put them back."""
    message: dict[str, Any] = {
        "type": "provisional_chat_completed",
        "chat_id": chat_id,
        "success": success,
        "error": error,
    }
    if held_sends is not None:
        message["held_sends"] = [held.model_dump(mode="json") for held in held_sends]
    return message


def chats_updated_message(
    snapshots: list[ChatSnapshot], main_chat_id: ChatId | None, first_conversation: FirstConversationState
) -> dict[str, Any]:
    """The ``chats_updated`` message: every chat's snapshot, the main chat's id (``main_chat.py``), whether a
    first-run chat among them is still following its tree, and whether one ended it asking to see what Studio can do
    (``first_run_tree.py``)."""
    return {
        "type": "chats_updated",
        "chats": [snapshot.model_dump(mode="json") for snapshot in snapshots],
        "main_chat_id": main_chat_id,
        "is_first_conversation_pending": first_conversation.is_pending,
        "is_tour_asked_by_first_conversation": first_conversation.is_tour_asked,
    }


def mentions_updated_message() -> dict[str, Any]:
    """The ``mentions_updated`` message: someone's pending mentions changed, so every page reads its own again."""
    return {"type": "mentions_updated"}


def unseen_updated_message() -> dict[str, Any]:
    """The ``unseen_updated`` message: a turn finished or someone saw a chat, so every page reads its own unseen
    chats again (``seen.py``)."""
    return {"type": "unseen_updated"}


def _drain_queue(client_queue: queue.Queue[str | None]) -> None:
    """Remove all pending items from ``client_queue`` so it ends up empty."""
    is_drained = False
    while not is_drained:
        try:
            client_queue.get_nowait()
        except queue.Empty:
            is_drained = True


class WebSocketBroadcaster(MutableModel):
    """Fans the chat app's live chat state out to every connected chat page.

    Thread-safe: background threads call broadcast methods which put messages
    into per-client queues. Each WebSocket handler runs in its own thread and
    drains its queue. There is no asyncio anywhere -- a wedged client is freed
    either by flask-sock's ``ping_interval`` keepalive closing the dead socket,
    or by the broadcaster evicting it (draining its queue and pushing the
    shutdown sentinel so its handler thread unblocks and exits).
    """

    model_config = {"arbitrary_types_allowed": True, "extra": "forbid", "frozen": False}

    _lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)
    _client_queues: list[queue.Queue[str | None]] = PrivateAttr(default_factory=list)
    # Number of consecutive broadcasts a given client's queue has been full for.
    # Keyed by ``id(queue)`` to avoid hashing the queue itself. Reset to 0 on any
    # successful enqueue. A client is only disconnected once its counter reaches
    # ``_MAX_CONSECUTIVE_QUEUE_FULL`` -- a brief stall is tolerated.
    _consecutive_queue_full_by_id: dict[int, int] = PrivateAttr(default_factory=dict)

    def register(self) -> queue.Queue[str | None]:
        """Register a new WebSocket client. Returns a queue to drain for messages."""
        client_queue: queue.Queue[str | None] = queue.Queue(maxsize=_CLIENT_QUEUE_MAX_SIZE)
        with self._lock:
            self._client_queues.append(client_queue)
            self._consecutive_queue_full_by_id[id(client_queue)] = 0
        return client_queue

    def unregister(self, client_queue: queue.Queue[str | None]) -> None:
        """Remove a WebSocket client's queue."""
        with self._lock:
            self._consecutive_queue_full_by_id.pop(id(client_queue), None)
            try:
                self._client_queues.remove(client_queue)
            except ValueError:
                pass

    def broadcast(self, message: dict[str, Any]) -> None:
        """Serialize and send a message to all connected clients. Thread-safe."""
        text = json.dumps(message)
        with self._lock:
            dead_queues: list[queue.Queue[str | None]] = []
            for client_queue in self._client_queues:
                try:
                    client_queue.put_nowait(text)
                    self._consecutive_queue_full_by_id[id(client_queue)] = 0
                except queue.Full:
                    new_count = self._consecutive_queue_full_by_id.get(id(client_queue), 0) + 1
                    self._consecutive_queue_full_by_id[id(client_queue)] = new_count
                    if new_count >= _MAX_CONSECUTIVE_QUEUE_FULL:
                        dead_queues.append(client_queue)
            for dead_queue in dead_queues:
                self._disconnect_locked(dead_queue)

    def _disconnect_locked(self, dead_queue: queue.Queue[str | None]) -> None:
        """Evict ``dead_queue`` and unblock its handler thread. Caller must hold ``self._lock``.

        Drains the queue and pushes the shutdown sentinel so the handler thread,
        blocked on ``client_queue.get(...)``, wakes, sees ``None``, and exits its
        loop (closing its socket).
        """
        self._consecutive_queue_full_by_id.pop(id(dead_queue), None)
        try:
            self._client_queues.remove(dead_queue)
        except ValueError:
            pass
        _drain_queue(dead_queue)
        try:
            dead_queue.put_nowait(None)
        except queue.Full:
            pass
        _loguru_logger.warning(
            "Disconnected unresponsive WebSocket client after {} consecutive queue-full broadcasts",
            _MAX_CONSECUTIVE_QUEUE_FULL,
        )

    def broadcast_chats_updated(
        self, snapshots: list[ChatSnapshot], main_chat_id: ChatId | None, first_conversation: FirstConversationState
    ) -> None:
        """Broadcast a chats_updated event (``chats_updated_message``)."""
        self.broadcast(chats_updated_message(snapshots, main_chat_id, first_conversation))

    def broadcast_provisional_chat_created(self, provisional: ProvisionalChatAsShown) -> None:
        """Broadcast a provisional_chat_created event: a provisional chat, minted or moved to a new phase."""
        self.broadcast(provisional_chat_created_message(provisional))

    def broadcast_mentions_updated(self) -> None:
        """Broadcast a mentions_updated event: a person's pending mentions changed."""
        self.broadcast(mentions_updated_message())

    def broadcast_unseen_updated(self) -> None:
        """Broadcast an unseen_updated event: what someone has not seen of the chats may have changed."""
        self.broadcast(unseen_updated_message())

    def broadcast_accounts_updated(self) -> None:
        """Broadcast an accounts_updated event: the account list changed, so every page reads it again."""
        self.broadcast({"type": "accounts_updated"})

    def broadcast_settings_updated(self) -> None:
        """Broadcast a settings_updated event: the chat settings changed, so every page reads them again."""
        self.broadcast({"type": "settings_updated"})

    def broadcast_suggestions_updated(self, chat_id: ChatId) -> None:
        """Broadcast a suggestions_updated event: the chat's stored next-step suggestions were replaced or removed,
        so a page showing the chat reads them again."""
        self.broadcast({"type": "suggestions_updated", "chat_id": chat_id})

    def broadcast_provisional_chat_completed(
        self,
        chat_id: ChatId,
        success: bool,
        error: str | None,
        held_sends: Sequence[HeldSendSnapshot] | None = None,
    ) -> None:
        """Broadcast a provisional_chat_completed event: the chat is an agent, failed, or was discarded."""
        self.broadcast(provisional_chat_completed_message(chat_id, success, error, held_sends))

    def broadcast_held_send_failed(self, chat_id: ChatId, message_id: str, detail: str, kind: str) -> None:
        """Broadcast a held_send_failed event: a message held while its agent came up never reached it, so the page
        that sent it can hand it back to its composer."""
        self.broadcast(
            {"type": "held_send_failed", "chat_id": chat_id, "message_id": message_id, "detail": detail, "kind": kind}
        )

    def shutdown(self) -> None:
        """Signal all clients to disconnect by sending None sentinel."""
        with self._lock:
            for client_queue in self._client_queues:
                _drain_queue(client_queue)
                try:
                    client_queue.put_nowait(None)
                except queue.Full:
                    pass
            self._client_queues.clear()
            self._consecutive_queue_full_by_id.clear()
