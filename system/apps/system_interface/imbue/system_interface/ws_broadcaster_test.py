"""Tests for the WebSocket broadcaster."""

import json
import queue

from app_manifest.manifest import ShortcutMode
from app_manifest.primitives import AppName
from app_manifest.primitives import LaunchPathId
from workspace_layout.answers import LayoutOpMessage
from workspace_layout.answers import LayoutOpMessageArgs
from workspace_layout.primitives import ClientId
from workspace_layout.primitives import LayoutOp
from workspace_layout.primitives import OWNER_PARTICIPANT_KEY
from workspace_layout.primitives import ParticipantKey
from workspace_layout.primitives import WindowId
from workspace_layout.records import GridCell
from workspace_layout.records import ShortcutTarget
from workspace_layout.records import ShortcutView
from workspace_layout.testing import fake_app
from workspace_layout.testing import fake_desktop

from imbue.system_interface.ws_broadcaster import ConnectionRegistration
from imbue.system_interface.ws_broadcaster import WebSocketBroadcaster
from imbue.system_interface.ws_broadcaster import _CLIENT_QUEUE_MAX_SIZE
from imbue.system_interface.ws_broadcaster import _MAX_CONSECUTIVE_QUEUE_FULL

# A stuck client must hit ``queue.Full`` ``_MAX_CONSECUTIVE_QUEUE_FULL`` times
# before the broadcaster evicts it. The first ``_CLIENT_QUEUE_MAX_SIZE``
# broadcasts fill the queue without overflow; broadcasts after that overflow.
_BROADCASTS_TO_TRIGGER_DISCONNECT = _CLIENT_QUEUE_MAX_SIZE + _MAX_CONSECUTIVE_QUEUE_FULL


_WINDOW = WindowId("win-0000000000000001")


def _message(
    op: LayoutOp, args: LayoutOpMessageArgs, requester: str, target_client_id: ClientId | None = None
) -> LayoutOpMessage:
    return LayoutOpMessage(op=op, args=args, requester=requester, target_client_id=target_client_id)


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


def test_broadcast_apps_updated() -> None:
    broadcaster = WebSocketBroadcaster()
    q = broadcaster.register()

    apps = [fake_app("web")]
    broadcaster.broadcast_apps_updated(apps)

    msg = json.loads(_get_message(q))
    assert msg["type"] == "apps_updated"
    assert msg["apps"] == [app.model_dump(mode="json") for app in apps]


def test_broadcast_layout_op_refresh_of_a_window() -> None:
    broadcaster = WebSocketBroadcaster()
    q = broadcaster.register()

    broadcaster.broadcast_layout_op(_message(LayoutOp.REFRESH, LayoutOpMessageArgs(window=_WINDOW), "chat:agent-1"))

    msg = json.loads(_get_message(q))
    assert msg == {
        "type": "layout_op",
        "op": "refresh",
        "args": {"window": "win-0000000000000001"},
        "requester": "chat:agent-1",
        "target_client_id": None,
    }


def test_broadcast_layout_op_carries_only_what_the_op_is_about() -> None:
    """A message's ``args`` name the window or app it is about and nothing else, so a page reading one key never
    sees another op's keys as nulls."""
    broadcaster = WebSocketBroadcaster()
    q = broadcaster.register()

    broadcaster.broadcast_layout_op(
        _message(LayoutOp.REFRESH, LayoutOpMessageArgs(app=AppName("files")), "chat:agent-2")
    )
    broadcaster.broadcast_layout_op(_message(LayoutOp.RELOAD_SYSTEM_INTERFACE, LayoutOpMessageArgs(), "chat"))
    broadcaster.broadcast_layout_op(
        _message(LayoutOp.SHOW, LayoutOpMessageArgs(window=_WINDOW, is_detached=False), "chat")
    )

    assert json.loads(_get_message(q)) == {
        "type": "layout_op",
        "op": "refresh",
        "args": {"app": "files"},
        "requester": "chat:agent-2",
        "target_client_id": None,
    }
    assert json.loads(_get_message(q)) == {
        "type": "layout_op",
        "op": "reload_system_interface",
        "args": {},
        "requester": "chat",
        "target_client_id": None,
    }
    assert json.loads(_get_message(q))["args"] == {"window": _WINDOW, "is_detached": False}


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
    """The flood-prevention fix: at most one warning per stuck client, not per drop."""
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
    # break out of its loop -- the thread-based replacement for task cancel.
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


def test_set_client_info_and_desktop_lookup() -> None:
    broadcaster = WebSocketBroadcaster()
    first_queue = broadcaster.register()
    broadcaster.register()

    broadcaster.set_client_info(first_queue, "client-1", "home")

    assert broadcaster.connected_client_ids() == {"client-1"}
    assert broadcaster.get_connected_client_infos() == [
        ConnectionRegistration(client_id="client-1", active_desktop="home", is_pop_out=False)
    ]


def test_a_pop_out_registration_is_targeted_and_connected_but_names_no_desktop() -> None:
    broadcaster = WebSocketBroadcaster()
    pop_out_queue = broadcaster.register()
    other_queue = broadcaster.register()
    broadcaster.set_pop_out_info(pop_out_queue, "client-1")
    broadcaster.set_client_info(other_queue, "client-2", "home")

    broadcaster.broadcast_layout_op(
        _message(LayoutOp.REFRESH, LayoutOpMessageArgs(window=_WINDOW), "", ClientId("client-1"))
    )

    assert json.loads(_get_message(pop_out_queue))["target_client_id"] == "client-1"
    assert other_queue.empty()
    assert broadcaster.connected_client_ids() == {"client-1", "client-2"}
    assert broadcaster.get_client_info(pop_out_queue) == ConnectionRegistration(
        client_id="client-1", active_desktop="", is_pop_out=True
    )


def test_set_client_info_ignores_unregistered_queue() -> None:
    broadcaster = WebSocketBroadcaster()
    stray_queue: queue.Queue[str | None] = queue.Queue()

    broadcaster.set_client_info(stray_queue, "client-1", "home")

    assert broadcaster.get_connected_client_infos() == []


def test_unregister_drops_client_info() -> None:
    broadcaster = WebSocketBroadcaster()
    client_queue = broadcaster.register()
    broadcaster.set_client_info(client_queue, "client-1", "home")

    broadcaster.unregister(client_queue)

    assert broadcaster.connected_client_ids() == set()


def test_broadcast_layout_op_without_target_reaches_everyone() -> None:
    broadcaster = WebSocketBroadcaster()
    desktop_queue = broadcaster.register()
    unregistered_queue = broadcaster.register()
    broadcaster.set_client_info(desktop_queue, "client-1", "home")

    broadcaster.broadcast_layout_op(
        _message(LayoutOp.REFRESH, LayoutOpMessageArgs(app=AppName("files")), "chat:agent-1")
    )

    assert json.loads(_get_message(desktop_queue))["op"] == "refresh"
    assert json.loads(_get_message(unregistered_queue))["op"] == "refresh"


def test_broadcast_to_client_reaches_every_window_of_that_client_only() -> None:
    broadcaster = WebSocketBroadcaster()
    first_window = broadcaster.register()
    second_window = broadcaster.register()
    other_client = broadcaster.register()
    unregistered_queue = broadcaster.register()
    broadcaster.set_client_info(first_window, "client-1", "home")
    broadcaster.set_client_info(second_window, "client-1", "home")
    broadcaster.set_client_info(other_client, "client-2", "home")

    broadcaster.broadcast_layout_op(
        _message(LayoutOp.REFRESH, LayoutOpMessageArgs(window=_WINDOW), "chat:agent-1", ClientId("client-1"))
    )

    for window in (first_window, second_window):
        message = json.loads(_get_message(window))
        assert message["op"] == "refresh" and message["target_client_id"] == "client-1"
    assert other_client.empty()
    # A window that never registered its client is not targeted either.
    assert unregistered_queue.empty()


def test_desktops_placements_and_active_desktop_events_are_typed() -> None:
    broadcaster = WebSocketBroadcaster()
    client_queue = broadcaster.register()

    broadcaster.broadcast_desktops_updated([fake_desktop("home")])
    broadcaster.broadcast_placements_updated("home", "client-1", "save-0123456789abcdef")
    broadcaster.broadcast_active_desktop_changed("client-1", "home", 3, "report-0123456789abcdef")

    assert json.loads(_get_message(client_queue)) == {
        "type": "desktops_updated",
        "desktops": [fake_desktop("home").model_dump(mode="json")],
    }
    assert json.loads(_get_message(client_queue)) == {
        "type": "placements_updated",
        "desktop_id": "home",
        "client_id": "client-1",
        "save_id": "save-0123456789abcdef",
    }
    assert json.loads(_get_message(client_queue)) == {
        "type": "active_desktop_changed",
        "client_id": "client-1",
        "desktop_id": "home",
        "revision": 3,
        "report_id": "report-0123456789abcdef",
    }


def test_a_shortcuts_event_carries_every_persons_list_by_person() -> None:
    broadcaster = WebSocketBroadcaster()
    client_queue = broadcaster.register()
    chat = ShortcutView(
        target=ShortcutTarget(app=AppName("chat"), launch=LaunchPathId("new")),
        mode=ShortcutMode.NEW,
        cell=GridCell(column=2, row=1),
        app_display_name="Chat",
        launch_label="New chat",
    )

    broadcaster.broadcast_shortcuts_updated({OWNER_PARTICIPANT_KEY: (chat,), ParticipantKey("user:user-alice"): ()})

    assert json.loads(_get_message(client_queue)) == {
        "type": "shortcuts_updated",
        "shortcuts": {
            "owner": [
                {
                    "target": {"kind": "launch", "app": "chat", "launch": "new"},
                    "mode": "new",
                    "cell": {"column": 2, "row": 1},
                    "app_display_name": "Chat",
                    "launch_label": "New chat",
                }
            ],
            "user:user-alice": [],
        },
    }
