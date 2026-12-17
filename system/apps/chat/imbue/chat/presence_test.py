import itertools

from imbue.chat.presence import PRESENCE_EXPIRY_SECONDS
from imbue.chat.presence import PresenceReport
from imbue.chat.presence import PresenceState
from imbue.chat.presence import PresenceTracker
from imbue.chat.presence import PresenceTransition
from imbue.chat.presence import WATCHING_STALE_SECONDS
from imbue.chat.primitives import ChatId
from imbue.chat.testing import OWNER_VIEWER
from imbue.chat.testing import VISITOR_VIEWER

_CHAT = ChatId("agent-1")

# Unless a test numbers a report itself, every report is sent after the one before it.
_SEQUENCE_NUMBERS = itertools.count(1)


class _Clock:
    """A settable wall clock."""

    def __init__(self) -> None:
        self.now = 1_700_000_000.0

    def __call__(self) -> float:
        return self.now


def _tracker() -> tuple[PresenceTracker, _Clock]:
    clock = _Clock()
    return PresenceTracker(clock=clock), clock


def _report(
    instance_id: str,
    state: PresenceState,
    is_focused: bool = False,
    client_id: str = "client-a",
    sequence: int | None = None,
    is_input: bool = False,
) -> PresenceReport:
    return PresenceReport(
        instance_id=instance_id,
        client_id=client_id,
        state=state,
        is_focused=is_focused,
        is_input=is_input,
        sequence=next(_SEQUENCE_NUMBERS) if sequence is None else sequence,
    )


def test_a_visible_report_makes_the_chat_open_and_visible() -> None:
    tracker, _ = _tracker()
    tracker.record(_CHAT, _report("page-1", PresenceState.VISIBLE), OWNER_VIEWER)
    assert tracker.is_open(_CHAT)
    assert tracker.is_visible(_CHAT)
    assert tracker.open_chat_ids() == {_CHAT}
    assert tracker.visible_chat_ids() == {_CHAT}


def test_a_hidden_report_is_open_but_not_visible() -> None:
    tracker, _ = _tracker()
    tracker.record(_CHAT, _report("page-1", PresenceState.HIDDEN), OWNER_VIEWER)
    assert tracker.is_open(_CHAT)
    assert not tracker.is_visible(_CHAT)
    assert tracker.visible_chat_ids() == set()


def test_a_closed_report_leaves_the_chat_neither_open_nor_watched() -> None:
    tracker, _ = _tracker()
    tracker.record(_CHAT, _report("page-1", PresenceState.VISIBLE, is_focused=True), OWNER_VIEWER)
    tracker.record(_CHAT, _report("page-1", PresenceState.CLOSED), OWNER_VIEWER)
    assert not tracker.is_open(_CHAT)
    assert not tracker.is_visible(_CHAT)
    assert tracker.watchers(_CHAT) == []
    assert tracker.open_chat_ids() == set()


def test_a_report_that_arrives_after_a_later_one_from_its_page_is_dropped() -> None:
    # The page's handshake sends hidden and shown sends visible a moment later, as two requests the
    # server can record in either order. Recorded last, the hidden one would leave the page hidden.
    tracker, _ = _tracker()
    tracker.record(_CHAT, _report("page-1", PresenceState.VISIBLE, is_focused=True, sequence=2), OWNER_VIEWER)

    assert tracker.record(
        _CHAT, _report("page-1", PresenceState.HIDDEN, is_focused=True, sequence=1), OWNER_VIEWER
    ) == (PresenceTransition(is_newly_attended=False, is_open_changed=False, is_visible_changed=False))
    assert tracker.is_visible(_CHAT)
    assert tracker.watchers(_CHAT) == ["page-1"]


def test_a_report_that_arrives_after_its_page_closed_does_not_reopen_it() -> None:
    tracker, _ = _tracker()
    tracker.record(_CHAT, _report("page-1", PresenceState.HIDDEN, sequence=1), OWNER_VIEWER)
    tracker.record(_CHAT, _report("page-1", PresenceState.CLOSED, sequence=3), OWNER_VIEWER)

    tracker.record(_CHAT, _report("page-1", PresenceState.VISIBLE, is_focused=True, sequence=2), OWNER_VIEWER)

    assert not tracker.is_open(_CHAT)
    assert not tracker.is_visible(_CHAT)
    assert tracker.watchers(_CHAT) == []
    assert tracker.open_chat_ids() == set()


def test_closing_an_unknown_chat_is_a_no_op() -> None:
    tracker, _ = _tracker()
    tracker.record(_CHAT, _report("page-1", PresenceState.CLOSED), OWNER_VIEWER)
    assert tracker.open_chat_ids() == set()


def test_two_pages_of_one_client_keep_separate_reports() -> None:
    # A pulled-out chat: its copy in the main window is hidden while the popout shows it. Keyed by
    # client, whichever reported last would win; keyed by page, both stand.
    tracker, _ = _tracker()
    tracker.record(_CHAT, _report("popout-page", PresenceState.VISIBLE, is_focused=True), OWNER_VIEWER)
    tracker.record(_CHAT, _report("main-window-page", PresenceState.HIDDEN), OWNER_VIEWER)

    assert tracker.is_visible(_CHAT)
    assert tracker.watchers(_CHAT) == ["popout-page"]

    tracker.record(_CHAT, _report("main-window-page", PresenceState.CLOSED), OWNER_VIEWER)
    assert tracker.watchers(_CHAT) == ["popout-page"]


def test_instances_aggregate_per_chat() -> None:
    # Visible in any page makes the chat visible; open until every page closes it.
    tracker, _ = _tracker()
    tracker.record(_CHAT, _report("desktop", PresenceState.HIDDEN), OWNER_VIEWER)
    tracker.record(_CHAT, _report("phone", PresenceState.VISIBLE), OWNER_VIEWER)
    assert tracker.is_visible(_CHAT)
    tracker.record(_CHAT, _report("phone", PresenceState.HIDDEN), OWNER_VIEWER)
    assert tracker.is_open(_CHAT)
    assert not tracker.is_visible(_CHAT)
    tracker.record(_CHAT, _report("phone", PresenceState.CLOSED), OWNER_VIEWER)
    assert tracker.is_open(_CHAT)
    tracker.record(_CHAT, _report("desktop", PresenceState.CLOSED), OWNER_VIEWER)
    assert not tracker.is_open(_CHAT)


def test_only_a_visible_and_focused_page_watches() -> None:
    tracker, _ = _tracker()
    tracker.record(_CHAT, _report("shown-unfocused", PresenceState.VISIBLE, is_focused=False), OWNER_VIEWER)
    tracker.record(_CHAT, _report("hidden-focused", PresenceState.HIDDEN, is_focused=True), OWNER_VIEWER)
    assert tracker.watchers(_CHAT) == []

    tracker.record(_CHAT, _report("shown-focused", PresenceState.VISIBLE, is_focused=True), OWNER_VIEWER)
    assert tracker.watchers(_CHAT) == ["shown-focused"]


def test_a_watcher_attends_only_once_its_person_pressed_a_key_or_the_pointer_in_it_lately() -> None:
    """A page shown and focused may have nobody at it; its person's input in it makes it an attending watcher, and
    that input going stale makes it a plain watcher again."""
    tracker, clock = _tracker()
    tracker.record(_CHAT, _report("page-1", PresenceState.VISIBLE, is_focused=True), OWNER_VIEWER)
    tracker.record(_CHAT, _report("page-2", PresenceState.VISIBLE, is_input=True), OWNER_VIEWER)
    assert tracker.watchers(_CHAT) == ["page-1"]
    assert tracker.attending_watchers(_CHAT) == []

    tracker.record(_CHAT, _report("page-1", PresenceState.VISIBLE, is_focused=True, is_input=True), OWNER_VIEWER)
    assert tracker.attending_watchers(_CHAT) == ["page-1"]

    clock.now += WATCHING_STALE_SECONDS - 1.0
    tracker.record(_CHAT, _report("page-1", PresenceState.VISIBLE, is_focused=True), OWNER_VIEWER)
    clock.now += 2.0
    assert tracker.watchers(_CHAT) == ["page-1"]
    assert tracker.attending_watchers(_CHAT) == []


def test_each_person_attends_through_their_own_pages() -> None:
    """Whose page a report comes from is kept with it: another person's input neither makes the owner newly attend
    nor counts them among those attending, and each person is listed once however many of their pages attend."""
    tracker, _ = _tracker()
    assert tracker.record(
        _CHAT, _report("bob-1", PresenceState.VISIBLE, is_input=True), VISITOR_VIEWER
    ).is_newly_attended
    assert not tracker.record(
        _CHAT, _report("bob-2", PresenceState.VISIBLE, is_input=True), VISITOR_VIEWER
    ).is_newly_attended
    assert tracker.attending_viewers(_CHAT) == (VISITOR_VIEWER,)

    assert tracker.record(
        _CHAT, _report("owner-1", PresenceState.VISIBLE, is_input=True), OWNER_VIEWER
    ).is_newly_attended
    assert set(tracker.attending_viewers(_CHAT)) == {VISITOR_VIEWER, OWNER_VIEWER}


def test_every_watching_page_is_listed() -> None:
    tracker, _ = _tracker()
    tracker.record(_CHAT, _report("page-b", PresenceState.VISIBLE, is_focused=True, client_id="laptop"), OWNER_VIEWER)
    tracker.record(_CHAT, _report("page-a", PresenceState.VISIBLE, is_focused=True, client_id="phone"), OWNER_VIEWER)
    assert tracker.watchers(_CHAT) == ["page-a", "page-b"]
    assert tracker.watchers(ChatId("agent-2")) == []


def test_a_watcher_goes_stale_long_before_its_report_expires() -> None:
    tracker, clock = _tracker()
    tracker.record(_CHAT, _report("page-1", PresenceState.VISIBLE, is_focused=True), OWNER_VIEWER)

    clock.now += WATCHING_STALE_SECONDS - 1.0
    assert tracker.watchers(_CHAT) == ["page-1"]

    clock.now += 1.0
    assert tracker.watchers(_CHAT) == []
    # Still well inside the ten-minute expiry the prioritizer reads.
    assert tracker.is_visible(_CHAT)
    assert tracker.is_open(_CHAT)


def test_a_heartbeat_keeps_a_watcher_watching() -> None:
    tracker, clock = _tracker()
    tracker.record(_CHAT, _report("page-1", PresenceState.VISIBLE, is_focused=True), OWNER_VIEWER)
    clock.now += WATCHING_STALE_SECONDS - 1.0
    tracker.record(_CHAT, _report("page-1", PresenceState.VISIBLE, is_focused=True), OWNER_VIEWER)
    clock.now += WATCHING_STALE_SECONDS - 1.0
    assert tracker.watchers(_CHAT) == ["page-1"]


def test_an_unrefreshed_report_expires() -> None:
    tracker, clock = _tracker()
    tracker.record(_CHAT, _report("page-1", PresenceState.VISIBLE), OWNER_VIEWER)
    clock.now += PRESENCE_EXPIRY_SECONDS + 1.0
    assert not tracker.is_open(_CHAT)
    assert not tracker.is_visible(_CHAT)
    assert tracker.open_chat_ids() == set()


def test_a_heartbeat_refreshes_the_report() -> None:
    tracker, clock = _tracker()
    tracker.record(_CHAT, _report("page-1", PresenceState.VISIBLE), OWNER_VIEWER)
    clock.now += PRESENCE_EXPIRY_SECONDS - 1.0
    tracker.record(_CHAT, _report("page-1", PresenceState.VISIBLE), OWNER_VIEWER)
    clock.now += PRESENCE_EXPIRY_SECONDS - 1.0
    assert tracker.is_visible(_CHAT)


def test_expiry_is_per_instance() -> None:
    tracker, clock = _tracker()
    tracker.record(_CHAT, _report("stale", PresenceState.VISIBLE), OWNER_VIEWER)
    clock.now += PRESENCE_EXPIRY_SECONDS - 1.0
    tracker.record(_CHAT, _report("fresh", PresenceState.HIDDEN), OWNER_VIEWER)
    clock.now += 2.0
    # The stale page's visible report has expired; the fresh page's hidden one stands.
    assert tracker.is_open(_CHAT)
    assert not tracker.is_visible(_CHAT)


def test_forgetting_a_chat_drops_every_report() -> None:
    tracker, _ = _tracker()
    tracker.record(_CHAT, _report("desktop", PresenceState.VISIBLE, is_focused=True), OWNER_VIEWER)
    tracker.record(_CHAT, _report("phone", PresenceState.HIDDEN), OWNER_VIEWER)
    tracker.record(ChatId("agent-2"), _report("desktop-2", PresenceState.VISIBLE), OWNER_VIEWER)
    tracker.forget_chat(_CHAT)
    assert tracker.open_chat_ids() == {ChatId("agent-2")}
    assert tracker.watchers(_CHAT) == []


def test_a_report_says_when_a_person_first_touches_the_chat_and_only_then() -> None:
    """Shown and focused is not touched: a sleeping laptop's brief wakes put a page on screen, focused, with nobody at
    it. A key or pointer press in the visible page is, and the presses after it, here or in a second page, are not
    new."""
    tracker, _ = _tracker()

    assert tracker.record(_CHAT, _report("page-1", PresenceState.VISIBLE), OWNER_VIEWER) == PresenceTransition(
        is_newly_attended=False, is_open_changed=True, is_visible_changed=True
    )
    assert not tracker.record(
        _CHAT, _report("page-1", PresenceState.VISIBLE, is_focused=True), OWNER_VIEWER
    ).is_newly_attended
    assert tracker.record(
        _CHAT, _report("page-1", PresenceState.VISIBLE, is_focused=True, is_input=True), OWNER_VIEWER
    ) == PresenceTransition(is_newly_attended=True, is_open_changed=False, is_visible_changed=False)
    assert not tracker.record(
        _CHAT, _report("page-1", PresenceState.VISIBLE, is_focused=True), OWNER_VIEWER
    ).is_newly_attended
    assert not tracker.record(
        _CHAT, _report("page-2", PresenceState.VISIBLE, is_focused=True, is_input=True), OWNER_VIEWER
    ).is_newly_attended


def test_a_touch_after_the_last_one_went_stale_is_a_new_transition_and_a_hidden_page_is_never_touched() -> None:
    tracker, clock = _tracker()
    assert not tracker.record(
        _CHAT, _report("page-1", PresenceState.HIDDEN, is_input=True), OWNER_VIEWER
    ).is_newly_attended
    assert tracker.record(
        _CHAT, _report("page-1", PresenceState.VISIBLE, is_focused=True, is_input=True), OWNER_VIEWER
    ).is_newly_attended

    # The heartbeats that follow keep the page visible, but a touch long enough ago no longer counts: the next is new.
    clock.now += WATCHING_STALE_SECONDS + 1.0
    assert not tracker.record(
        _CHAT, _report("page-1", PresenceState.VISIBLE, is_focused=True), OWNER_VIEWER
    ).is_newly_attended
    assert tracker.record(
        _CHAT, _report("page-1", PresenceState.VISIBLE, is_focused=True, is_input=True), OWNER_VIEWER
    ).is_newly_attended

    # Shown again soon after it was put away, the page attends on its earlier touch, but a report with no input in it
    # is no new touch.
    tracker.record(_CHAT, _report("page-1", PresenceState.HIDDEN), OWNER_VIEWER)
    assert not tracker.record(
        _CHAT, _report("page-1", PresenceState.VISIBLE, is_focused=True), OWNER_VIEWER
    ).is_newly_attended
    assert tracker.attending_viewers(_CHAT) == (OWNER_VIEWER,)


def _changes(transition: PresenceTransition) -> tuple[bool, bool]:
    return transition.is_open_changed, transition.is_visible_changed


def test_a_report_says_when_it_changes_whether_the_chat_is_open_or_visible() -> None:
    tracker, clock = _tracker()

    assert _changes(tracker.record(_CHAT, _report("page-1", PresenceState.HIDDEN), OWNER_VIEWER)) == (True, False)
    # The heartbeat of a page in the same state changes neither answer.
    assert _changes(tracker.record(_CHAT, _report("page-1", PresenceState.HIDDEN), OWNER_VIEWER)) == (False, False)
    assert _changes(tracker.record(_CHAT, _report("page-1", PresenceState.VISIBLE), OWNER_VIEWER)) == (False, True)
    assert _changes(
        tracker.record(_CHAT, _report("page-1", PresenceState.VISIBLE, is_focused=True), OWNER_VIEWER)
    ) == (False, False)
    # A second page showing the chat adds nothing; the first putting it away changes nothing either.
    assert _changes(tracker.record(_CHAT, _report("page-2", PresenceState.VISIBLE), OWNER_VIEWER)) == (False, False)
    assert _changes(tracker.record(_CHAT, _report("page-1", PresenceState.HIDDEN), OWNER_VIEWER)) == (False, False)
    assert _changes(tracker.record(_CHAT, _report("page-2", PresenceState.CLOSED), OWNER_VIEWER)) == (False, True)
    assert _changes(tracker.record(_CHAT, _report("page-1", PresenceState.CLOSED), OWNER_VIEWER)) == (True, False)
    # A report dropped as stale changes nothing, whatever it says.
    assert _changes(tracker.record(_CHAT, _report("page-1", PresenceState.VISIBLE, sequence=1), OWNER_VIEWER)) == (
        False,
        False,
    )

    # A heartbeat that revives an expired report reopens the chat, so it counts as a change.
    tracker.record(_CHAT, _report("page-3", PresenceState.VISIBLE), OWNER_VIEWER)
    clock.now += PRESENCE_EXPIRY_SECONDS + 1.0
    assert _changes(tracker.record(_CHAT, _report("page-3", PresenceState.VISIBLE), OWNER_VIEWER)) == (True, True)
