"""Tests for the WebSocket broadcaster."""

import json
import queue

from imbue.chat.agent_manager import _ResolvedChat
from imbue.chat.agent_manager import chat_snapshot_for_active_agent
from imbue.chat.first_run_tree import FirstConversationState
from imbue.chat.models import AgentStateItem
from imbue.chat.models import ProvisionalChat
from imbue.chat.models import ProvisionalChatAsShown
from imbue.chat.models import ProvisionalChatPhase
from imbue.chat.primitives import ChatId
from imbue.chat.ws_broadcaster import WebSocketBroadcaster
from imbue.chat.ws_broadcaster import _CLIENT_QUEUE_MAX_SIZE
from imbue.chat.ws_broadcaster import _MAX_CONSECUTIVE_QUEUE_FULL

# A stuck client must hit ``queue.Full`` ``_MAX_CONSECUTIVE_QUEUE_FULL`` times
# before the broadcaster evicts it. The first ``_CLIENT_QUEUE_MAX_SIZE``
# broadcasts fill the queue without overflow; broadcasts after that overflow.
_BROADCASTS_TO_TRIGGER_DISCONNECT = _CLIENT_QUEUE_MAX_SIZE + _MAX_CONSECUTIVE_QUEUE_FULL


def _get_message(q: queue.Queue[str | None]) -> str:
    """Get a non-None message from the queue."""
    value = q.get_nowait()
    assert value is not None
    return value


def test_register_returns_queue() -> None:
    broadcaster = WebSocketBroadcaster()
    q = broadcaster.register()
    assert isinstance(q, queue.Queue)


def test_broadcast_puts_message_in_all_queues() -> None:
    broadcaster = WebSocketBroadcaster()
    q1 = broadcaster.register()
    q2 = broadcaster.register()

    broadcaster.broadcast({"type": "test", "data": 42})

    msg1 = json.loads(_get_message(q1))
    msg2 = json.loads(_get_message(q2))
    assert msg1 == {"type": "test", "data": 42}
    assert msg2 == {"type": "test", "data": 42}


def test_unregister_removes_queue() -> None:
    broadcaster = WebSocketBroadcaster()
    q = broadcaster.register()
    broadcaster.unregister(q)

    broadcaster.broadcast({"type": "test"})
    assert q.empty()


def test_unregister_nonexistent_is_safe() -> None:
    broadcaster = WebSocketBroadcaster()
    other_queue: queue.Queue[str | None] = queue.Queue()
    broadcaster.unregister(other_queue)


def test_broadcast_chats_updated() -> None:
    broadcaster = WebSocketBroadcaster()
    q = broadcaster.register()

    agent = AgentStateItem(id="a1", name="agent-1", state="RUNNING", labels={}, work_dir=None)
    own_chat = _ResolvedChat(chat_id=ChatId("a1"), member_agent_ids=("a1",), active_agent_id="a1", record=None)
    snapshot = chat_snapshot_for_active_agent(
        agent,
        own_chat,
        is_permission_pending=False,
        shoulder_tap_available=False,
        is_connecting=False,
        is_waking_up=False,
        is_resending_after_sign_in=False,
        limit_retry=None,
        last_messaged_at=None,
        last_replied_at=None,
        background_tasks=(),
        compaction_cause=None,
        is_interrupted=False,
    )
    broadcaster.broadcast_chats_updated(
        [snapshot], ChatId("a1"), FirstConversationState(is_pending=False, is_tour_asked=True)
    )

    msg = json.loads(_get_message(q))
    assert msg["type"] == "chats_updated"
    assert msg["chats"] == [snapshot.model_dump(mode="json")]
    assert msg["main_chat_id"] == "a1"
    assert msg["is_first_conversation_pending"] is False
    assert msg["is_tour_asked_by_first_conversation"] is True
    assert msg["chats"][0]["chat_id"] == "a1"
    assert msg["chats"][0]["active_agent"]["agent_id"] == "a1"


def test_broadcast_provisional_chat_created() -> None:
    broadcaster = WebSocketBroadcaster()
    q = broadcaster.register()

    broadcaster.broadcast_provisional_chat_created(
        ProvisionalChatAsShown(
            chat=ProvisionalChat(chat_id=ChatId("a1"), name="test", phase=ProvisionalChatPhase.CREATING),
            held_sends=(),
        )
    )

    msg = json.loads(_get_message(q))
    assert msg["type"] == "provisional_chat_created"
    assert msg["chat_id"] == "a1"
    assert msg["name"] == "test"
    assert msg["phase"] == "creating"
    assert msg["error"] is None


def test_broadcast_provisional_chat_completed() -> None:
    broadcaster = WebSocketBroadcaster()
    q = broadcaster.register()

    broadcaster.broadcast_provisional_chat_completed(chat_id=ChatId("a1"), success=True, error=None)

    msg = json.loads(_get_message(q))
    assert msg["type"] == "provisional_chat_completed"
    assert msg["success"] is True
    assert msg["error"] is None


def test_broadcast_suggestions_updated_names_the_chat_whose_set_changed() -> None:
    broadcaster = WebSocketBroadcaster()
    client_queue = broadcaster.register()

    broadcaster.broadcast_suggestions_updated(ChatId("agent-suggested"))

    assert json.loads(client_queue.get_nowait() or "") == {"type": "suggestions_updated", "chat_id": "agent-suggested"}


def test_broadcast_memory_changes_updated_carries_no_payload() -> None:
    broadcaster = WebSocketBroadcaster()
    client_queue = broadcaster.register()

    broadcaster.broadcast_memory_changes_updated()

    assert json.loads(client_queue.get_nowait() or "") == {"type": "memory_changes_updated"}


def test_shutdown_sends_none_sentinel() -> None:
    broadcaster = WebSocketBroadcaster()
    q = broadcaster.register()

    broadcaster.shutdown()

    assert q.get_nowait() is None


def test_broadcast_disconnects_client_after_consecutive_queue_full_threshold() -> None:
    """A client whose queue stays full for the threshold's worth of broadcasts is disconnected."""
    broadcaster = WebSocketBroadcaster()
    stuck_queue = broadcaster.register()
    live_queue = broadcaster.register()

    # Push enough broadcasts to fill the stuck queue and then overflow it
    # ``_MAX_CONSECUTIVE_QUEUE_FULL`` times without the stuck client draining
    # anything. The live client drains as it goes (mimicking a healthy WS
    # handler) so only the stuck queue ever overflows.
    received_by_live_client: list[dict[str, int]] = []
    for index in range(_BROADCASTS_TO_TRIGGER_DISCONNECT):
        broadcaster.broadcast({"index": index})
        received_by_live_client.append(json.loads(_get_message(live_queue)))

    # Eviction drains the stuck queue and pushes the shutdown sentinel so the
    # client's handler thread (blocked on ``get``) wakes and exits. After
    # consuming that one sentinel the queue is empty and removed from the
    # roster, so a later broadcast must not touch it.
    assert stuck_queue.get_nowait() is None
    assert stuck_queue.empty()
    broadcaster.broadcast({"after": "evict"})
    assert stuck_queue.empty()

    # The live client got every broadcast -- the eviction did not interrupt it.
    assert len(received_by_live_client) == _BROADCASTS_TO_TRIGGER_DISCONNECT
    assert received_by_live_client[-1] == {"index": _BROADCASTS_TO_TRIGGER_DISCONNECT - 1}


def test_broadcast_does_not_disconnect_below_consecutive_threshold() -> None:
    """A client whose queue is full for fewer broadcasts than the threshold must NOT be disconnected."""
    broadcaster = WebSocketBroadcaster()
    stuck_queue = broadcaster.register()

    # Fill the queue, then overflow exactly one fewer time than the threshold.
    overflow_count_short_of_threshold = _MAX_CONSECUTIVE_QUEUE_FULL - 1
    for index in range(_CLIENT_QUEUE_MAX_SIZE + overflow_count_short_of_threshold):
        broadcaster.broadcast({"index": index})

    # No sentinel yet -- the client is still considered alive. The queue is at
    # capacity with the original (oldest) ``_CLIENT_QUEUE_MAX_SIZE`` messages.
    drained: list[str | None] = []
    while not stuck_queue.empty():
        drained.append(stuck_queue.get_nowait())
    assert None not in drained
    assert len(drained) == _CLIENT_QUEUE_MAX_SIZE


def test_broadcast_resets_overflow_count_after_successful_enqueue() -> None:
    """A briefly-stalled client that drains a message resets the overflow counter."""
    broadcaster = WebSocketBroadcaster()
    stuck_queue = broadcaster.register()

    # Fill the queue then overflow one short of the threshold.
    for index in range(_CLIENT_QUEUE_MAX_SIZE + (_MAX_CONSECUTIVE_QUEUE_FULL - 1)):
        broadcaster.broadcast({"index": index})

    # Client drains a single message, simulating recovery from a stall.
    stuck_queue.get_nowait()

    # The next broadcast succeeds (queue had room) and resets the counter to 0.
    broadcaster.broadcast({"recovered": True})

    # Now overflow ``_MAX_CONSECUTIVE_QUEUE_FULL - 1`` more times -- still below
    # threshold from the post-reset baseline. The client should remain connected.
    for index in range(_MAX_CONSECUTIVE_QUEUE_FULL - 1):
        broadcaster.broadcast({"after_reset_index": index})

    # Drain everything; no sentinel should be present.
    drained: list[str | None] = []
    while not stuck_queue.empty():
        drained.append(stuck_queue.get_nowait())
    assert None not in drained


def test_broadcast_after_disconnect_does_not_touch_dead_queue() -> None:
    """Once a stuck client is disconnected, further broadcasts skip its queue entirely."""
    broadcaster = WebSocketBroadcaster()
    stuck_queue = broadcaster.register()

    for index in range(_BROADCASTS_TO_TRIGGER_DISCONNECT):
        broadcaster.broadcast({"index": index})

    # The eviction path drains the queue and leaves only the shutdown sentinel;
    # subsequent broadcasts must not touch it.
    assert stuck_queue.get_nowait() is None
    assert stuck_queue.empty()

    broadcaster.broadcast({"after": "disconnect"})
    assert stuck_queue.empty()


def test_broadcast_warns_once_per_disconnect_not_per_dropped_message(
    loguru_records: list[str],
) -> None:
    """At most one warning per stuck client, not one per dropped message."""
    broadcaster = WebSocketBroadcaster()
    broadcaster.register()

    # Filling and then over-pushing many times: a single eviction warning fires
    # at the threshold; later broadcasts have no client at all (the queue was
    # removed) so nothing additional is logged.
    for index in range(_BROADCASTS_TO_TRIGGER_DISCONNECT * 2):
        broadcaster.broadcast({"index": index})

    queue_full_warnings = [r for r in loguru_records if "Disconnected unresponsive" in r]
    assert len(queue_full_warnings) == 1


def test_broadcast_disconnect_unregisters_queue_so_unregister_is_idempotent() -> None:
    """After the broadcaster evicts a stuck client, the WS handler's later unregister is a noop."""
    broadcaster = WebSocketBroadcaster()
    stuck_queue = broadcaster.register()

    for index in range(_BROADCASTS_TO_TRIGGER_DISCONNECT):
        broadcaster.broadcast({"index": index})

    # Calling unregister (which the WS handler's finally does) must not raise even
    # though the broadcaster already removed the queue when it evicted the client.
    broadcaster.unregister(stuck_queue)
    broadcaster.unregister(stuck_queue)


def test_evicted_client_receives_shutdown_sentinel() -> None:
    """Eviction pushes the None sentinel so the blocked handler thread unblocks and exits."""
    broadcaster = WebSocketBroadcaster()
    stuck_queue = broadcaster.register()

    for index in range(_BROADCASTS_TO_TRIGGER_DISCONNECT):
        broadcaster.broadcast({"index": index})

    # The handler thread, blocked on ``get``, would receive this sentinel and
    # break out of its loop.
    assert stuck_queue.get_nowait() is None


def test_shutdown_delivers_sentinel_even_to_full_queue() -> None:
    """Shutdown must signal even clients whose queues happen to be full."""
    broadcaster = WebSocketBroadcaster()
    stuck_queue = broadcaster.register()
    for index in range(_CLIENT_QUEUE_MAX_SIZE):
        # Bypass the broadcaster's full-handling so we can prepopulate the queue
        # exactly to capacity without triggering the disconnect path.
        stuck_queue.put_nowait(json.dumps({"index": index}))

    broadcaster.shutdown()

    # Drain everything; the very last value must be the None sentinel.
    drained: list[str | None] = []
    while not stuck_queue.empty():
        drained.append(stuck_queue.get_nowait())
    assert drained[-1] is None
