import threading
from datetime import timedelta
from pathlib import Path

import pytest

from imbue.imbue_common.model_update import to_update
from inbox_app.data_types import DismissalRecord
from inbox_app.data_types import EntryContent
from inbox_app.data_types import EntryMetadata
from inbox_app.data_types import InboxState
from inbox_app.data_types import ListAnswer
from inbox_app.data_types import RemovalRecord
from inbox_app.data_types import StoredEntry
from inbox_app.settings import SettingsFile
from inbox_app.store import CapReachedError
from inbox_app.store import ENTRIES_DIRECTORY_NAME
from inbox_app.store import InboxStorageError
from inbox_app.store import InboxStore
from inbox_app.store import STATE_FILE_NAME
from inbox_app.store import StaleCursorError
from inbox_app.store import entry_file_name
from inbox_app.testing import MovableClock
from inbox_app.testing import RecordingFileWriter
from inbox_app.testing import T0
from inbox_app.testing import make_agent_message


def _ids(answer: ListAnswer) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    """The ids a listing answers, as (entries, dismissals, removals)."""
    return (
        tuple(entry.notification_id for entry in answer.entries),
        tuple(dismissal.notification_id for dismissal in answer.dismissals),
        answer.removals,
    )


def _inbox_id(store: InboxStore) -> str:
    return store.list("", 1).next_cursor.split(".")[0]


def test_add_and_list(store: InboxStore) -> None:
    answer = store.add(make_agent_message("a", destination={"app": "chat"}))
    assert (answer.is_new, answer.is_viewed) == (True, False)
    listing = store.list("", 200)
    assert len(listing.entries) == 1
    entry = listing.entries[0]
    assert (entry.notification_id, entry.chat_id, entry.title, entry.message) == (
        "a",
        "chat-1",
        "Build finished",
        "The release build passed.",
    )
    assert entry.destination == {"app": "chat"}
    assert (entry.sent_at, entry.stored_at, entry.viewed_at) == (T0, T0, None)
    inbox_id, change, mark = listing.next_cursor.split(".")
    assert len(inbox_id) == 16 and all(character in "0123456789abcdef" for character in inbox_id)
    assert (change, mark) == ("1", "0")
    assert (listing.dismissals, listing.removals, listing.has_more, listing.is_reset) == ((), (), False, False)


def test_repeat_keeps_the_first_copy_and_changes_nothing(store: InboxStore) -> None:
    store.add(make_agent_message("a", title="First"))
    cursor = store.list("", 200).next_cursor
    answer = store.add(make_agent_message("a", title="Second"))
    assert (answer.is_new, answer.is_viewed) == (False, False)
    assert [entry.title for entry in store.list("", 200).entries] == ["First"]
    assert _ids(store.list(cursor, 200)) == ((), (), ())


def test_watched_is_stored_viewed_when_stored(store: InboxStore, clock: MovableClock) -> None:
    clock.move_to(T0 + timedelta(seconds=3))
    answer = store.add(make_agent_message("a", is_watched=True))
    assert answer.is_viewed
    entry = store.list("", 200).entries[0]
    assert entry.viewed_at == entry.stored_at == T0 + timedelta(seconds=3)


def test_future_time_is_answered_as_the_clock(store: InboxStore) -> None:
    store.add(make_agent_message("a", sent_at=T0 + timedelta(hours=1)))
    assert store.list("", 200).entries[0].sent_at == T0


def _viewed_by_id(store: InboxStore) -> dict[str, bool]:
    return {entry.notification_id: entry.viewed_at is not None for entry in store.list("", 200).entries}


def test_chat_read_views_what_was_sent_before_the_look(store: InboxStore, clock: MovableClock) -> None:
    clock.move_to(T0 + timedelta(minutes=1))
    store.add(make_agent_message("early", chat_id="c", sent_at=T0))
    store.add(make_agent_message("late", chat_id="c", sent_at=T0 + timedelta(seconds=2)))
    store.add(make_agent_message("other", chat_id="d", sent_at=T0))
    clock.move_to(T0 + timedelta(minutes=2))
    assert store.read_chat("c", T0 + timedelta(seconds=1)).viewed_count == 1
    assert _viewed_by_id(store) == {"other": False, "late": False, "early": True}
    assert store.list("", 200).entries[-1].viewed_at == T0 + timedelta(minutes=2)


def test_chat_read_sent_twice_views_nothing_more(store: InboxStore, clock: MovableClock) -> None:
    clock.move_to(T0 + timedelta(minutes=1))
    store.add(make_agent_message("a", chat_id="c", sent_at=T0))
    store.read_chat("c", T0 + timedelta(seconds=1))
    assert store.read_chat("c", T0 + timedelta(seconds=1)).viewed_count == 0


def test_inclusive_chat_read_views_what_was_sent_at_the_look(store: InboxStore, clock: MovableClock) -> None:
    clock.move_to(T0 + timedelta(minutes=1))
    store.add(make_agent_message("a", chat_id="c", sent_at=T0))
    assert store.read_chat("c", T0).viewed_count == 1


def test_early_read_views_an_entry_arriving_later_that_was_sent_before_the_look(
    store: InboxStore, clock: MovableClock
) -> None:
    clock.move_to(T0 + timedelta(minutes=1))
    assert store.read_chat("c", T0 + timedelta(seconds=5)).viewed_count == 0
    assert store.add(make_agent_message("before", chat_id="c", sent_at=T0 + timedelta(seconds=4))).is_viewed
    assert not store.add(make_agent_message("after", chat_id="c", sent_at=T0 + timedelta(seconds=6))).is_viewed
    assert _viewed_by_id(store) == {"before": True, "after": False}


def test_earlier_read_later_keeps_the_later_look(store: InboxStore, clock: MovableClock) -> None:
    clock.move_to(T0 + timedelta(minutes=1))
    store.read_chat("c", T0 + timedelta(seconds=5))
    store.read_chat("c", T0)
    assert store.add(make_agent_message("a", chat_id="c", sent_at=T0 + timedelta(seconds=4))).is_viewed


def test_chat_read_of_a_look_later_than_the_clock_counts_as_the_clock(store: InboxStore, clock: MovableClock) -> None:
    store.read_chat("c", T0 + timedelta(hours=1))
    clock.move_to(T0 + timedelta(hours=2))
    assert store.add(make_agent_message("before", chat_id="c", sent_at=T0)).is_viewed
    # The look counts as T0, so an entry sent after T0 is not viewed by it.
    assert not store.add(make_agent_message("after", chat_id="c", sent_at=T0 + timedelta(minutes=1))).is_viewed


def test_a_chat_read_never_views_an_entry_before_it_was_stored(store: InboxStore, clock: MovableClock) -> None:
    # The chat read's time is earlier than the add's, as when its clock was read before the add took the lock.
    clock.move_to(T0 + timedelta(seconds=1))
    store.add(make_agent_message("a", chat_id="c", sent_at=T0))
    clock.move_to(T0)
    assert store.read_chat("c", T0).viewed_count == 1
    entry = store.list("", 200).entries[0]
    assert entry.viewed_at is not None and entry.viewed_at >= entry.stored_at == T0 + timedelta(seconds=1)


def test_workspace_view_of_an_id_not_held_views_it_on_arrival_and_is_not_listed(store: InboxStore) -> None:
    assert store.view_by_workspace("m").viewed_count == 0
    assert _ids(store.list("", 200)) == ((), (), ())
    assert store.add(make_agent_message("m")).is_viewed
    assert _ids(store.list("", 200)) == (("m",), (), ())
    assert _viewed_by_id(store) == {"m": True}


def test_workspace_view_of_a_held_entry_views_it_once(store: InboxStore, clock: MovableClock) -> None:
    store.add(make_agent_message("m"))
    clock.advance(timedelta(seconds=5))
    assert store.view_by_workspace("m").viewed_count == 1
    assert store.view_by_workspace("m").viewed_count == 0
    assert store.list("", 200).entries[0].viewed_at == T0 + timedelta(seconds=5)


def test_dismiss_views_held_entries_and_remembers_the_rest_in_order(store: InboxStore) -> None:
    store.add(make_agent_message("a"))
    store.add(make_agent_message("b"))
    after_adds = store.list("", 200).next_cursor
    answer = store.dismiss(["b", "a", "b", "r"])
    assert (answer.viewed_count, answer.dismissed_count) == (2, 1)
    listing = store.list(after_adds, 200)
    assert _ids(listing) == (("b", "a"), ("r",), ())
    assert all(entry.viewed_at is not None for entry in listing.entries)
    assert listing.dismissals[0].dismissed_at == T0


def test_dismiss_sent_again_views_nothing_and_remembers_the_dismissal_again(
    store: InboxStore, clock: MovableClock
) -> None:
    store.add(make_agent_message("a"))
    store.dismiss(["a", "r"])
    cursor = store.list("", 200).next_cursor
    clock.advance(timedelta(minutes=1))
    answer = store.dismiss(["a", "r"])
    assert (answer.viewed_count, answer.dismissed_count) == (0, 1)
    listing = store.list(cursor, 200)
    assert _ids(listing) == ((), ("r",), ())
    assert listing.dismissals[0].dismissed_at == T0 + timedelta(minutes=1)


def test_dismiss_takes_change_numbers_in_the_order_given(store: InboxStore) -> None:
    store.add(make_agent_message("a"))
    cursor = store.list("", 200).next_cursor
    store.dismiss(["a", "r"])
    first_page = store.list(cursor, 1)
    assert _ids(first_page) == (("a",), (), ())
    assert _ids(store.list(first_page.next_cursor, 1)) == ((), ("r",), ())


def test_dismiss_all_views_only_what_arrived_by_the_cursor(store: InboxStore) -> None:
    store.add(make_agent_message("a"))
    listed_through = store.list("", 200).next_cursor
    store.add(make_agent_message("b"))
    answer = store.dismiss_all(listed_through)
    assert (answer.viewed_count, answer.is_reset) == (1, False)
    assert _viewed_by_id(store) == {"a": True, "b": False}
    assert store.dismiss_all(listed_through).viewed_count == 0


def test_dismiss_all_from_the_start_views_nothing(store: InboxStore) -> None:
    store.add(make_agent_message("a"))
    answer = store.dismiss_all("")
    assert (answer.viewed_count, answer.is_reset) == (0, False)
    assert _viewed_by_id(store) == {"a": False}


def test_dismiss_all_other_inbox_views_nothing_and_resets(store: InboxStore) -> None:
    for notification_id in ("a", "b", "c"):
        store.add(make_agent_message(notification_id))
    assert _inbox_id(store) != "0000000000000000"
    answer = store.dismiss_all("0000000000000000.3.0")
    assert (answer.viewed_count, answer.is_reset) == (0, True)
    assert _viewed_by_id(store) == {"a": False, "b": False, "c": False}


def test_dismiss_all_ahead_views_nothing_and_resets(store: InboxStore) -> None:
    for notification_id in ("a", "b", "c"):
        store.add(make_agent_message(notification_id))
    answer = store.dismiss_all(f"{_inbox_id(store)}.9.0")
    assert (answer.viewed_count, answer.is_reset) == (0, True)
    assert _viewed_by_id(store) == {"a": False, "b": False, "c": False}


@pytest.mark.parametrize("cursor", ["nope", "0123456789abcdef.1", "0123456789ABCDEF.1.0", "0123456789abcdef.01.0"])
def test_bad_cursor_is_refused(store: InboxStore, cursor: str) -> None:
    with pytest.raises(StaleCursorError):
        store.list(cursor, 200)
    with pytest.raises(StaleCursorError):
        store.dismiss_all(cursor)


def test_paging_lists_in_pages_of_the_limit(store: InboxStore) -> None:
    for notification_id in ("a", "b", "c"):
        store.add(make_agent_message(notification_id))
    first_page = store.list("", 2)
    assert (_ids(first_page)[0], first_page.has_more) == (("a", "b"), True)
    second_page = store.list(first_page.next_cursor, 2)
    assert (_ids(second_page)[0], second_page.has_more) == (("c",), False)
    last_page = store.list(second_page.next_cursor, 2)
    assert (_ids(last_page), last_page.has_more, last_page.next_cursor) == (
        ((), (), ()),
        False,
        second_page.next_cursor,
    )


def test_one_id_once_as_it_now_stands_by_its_latest_change(store: InboxStore) -> None:
    store.add(make_agent_message("a"))
    store.add(make_agent_message("b"))
    store.view_by_workspace("a")
    listing = store.list("", 200)
    assert _ids(listing)[0] == ("b", "a")
    assert listing.next_cursor.split(".")[1] == "3"


def test_reset_ahead_lists_from_the_start(store: InboxStore) -> None:
    for notification_id in ("a", "b", "c"):
        store.add(make_agent_message(notification_id))
    listing = store.list(f"{_inbox_id(store)}.999.0", 200)
    assert (_ids(listing)[0], listing.is_reset) == (("a", "b", "c"), True)
    assert listing.next_cursor == f"{_inbox_id(store)}.3.0"
    assert not store.list(listing.next_cursor, 200).is_reset


def test_reset_for_another_inbox_lists_from_the_start(store: InboxStore) -> None:
    store.add(make_agent_message("a"))
    listing = store.list("0000000000000000.1.0", 200)
    assert (_ids(listing)[0], listing.is_reset) == (("a",), True)


def test_dismissal_then_entry_lists_the_entry_viewed_and_drops_the_dismissal(store: InboxStore) -> None:
    store.dismiss(["m"])
    assert store.add(make_agent_message("m")).is_viewed
    listing = store.list("", 200)
    assert _ids(listing) == (("m",), (), ())
    assert listing.entries[0].viewed_at is not None


def test_empty_chat_id_is_never_viewed_by_a_chat_read(store: InboxStore, clock: MovableClock) -> None:
    clock.move_to(T0 + timedelta(minutes=1))
    store.add(make_agent_message("a", chat_id="", sent_at=T0))
    assert store.read_chat("c", T0 + timedelta(seconds=30)).viewed_count == 0
    assert store.read_chat("", T0 + timedelta(seconds=30)).viewed_count == 0
    assert not store.add(make_agent_message("b", chat_id="", sent_at=T0)).is_viewed
    assert _viewed_by_id(store) == {"a": False, "b": False}


def _entry_files(inbox_directory: Path) -> list[str]:
    entries_directory = inbox_directory / ENTRIES_DIRECTORY_NAME
    return sorted(path.name for path in entries_directory.iterdir()) if entries_directory.exists() else []


def test_retention_removes_an_unviewed_entry_after_30_days_and_lists_its_removal(
    store: InboxStore, clock: MovableClock, inbox_directory: Path
) -> None:
    store.add(make_agent_message("a"))
    cursor = store.list("", 200).next_cursor
    clock.move_to(T0 + timedelta(days=30) - timedelta(seconds=1))
    store.sweep()
    assert _ids(store.list("", 200)) == (("a",), (), ())
    clock.move_to(T0 + timedelta(days=30) + timedelta(seconds=1))
    store.sweep()
    listing = store.list(cursor, 200)
    assert (_ids(listing), listing.is_reset) == (((), (), ("a",)), False)
    assert _entry_files(inbox_directory) == []


def test_retention_removes_a_viewed_entry_7_days_after_it_was_viewed(store: InboxStore, clock: MovableClock) -> None:
    store.add(make_agent_message("a"))
    clock.move_to(T0 + timedelta(days=1))
    store.view_by_workspace("a")
    clock.move_to(T0 + timedelta(days=8) - timedelta(seconds=1))
    store.sweep()
    assert _ids(store.list("", 200)) == (("a",), (), ())
    clock.move_to(T0 + timedelta(days=8) + timedelta(seconds=1))
    store.sweep()
    assert _ids(store.list("", 200)) == ((), (), ("a",))


def test_retention_follows_the_settings_file(store: InboxStore, clock: MovableClock, inbox_directory: Path) -> None:
    inbox_directory.mkdir()
    (inbox_directory / "settings.toml").write_text("unviewed_retention_days = 2\n")
    store.add(make_agent_message("a"))
    clock.move_to(T0 + timedelta(days=2) + timedelta(seconds=1))
    store.sweep()
    assert _ids(store.list("", 200)) == ((), (), ("a",))


@pytest.mark.parametrize("value", ["inf", "nan", "1e12"])
def test_sweep_under_a_retention_out_of_range_uses_the_defaults(
    store: InboxStore, clock: MovableClock, inbox_directory: Path, value: str
) -> None:
    inbox_directory.mkdir()
    (inbox_directory / "settings.toml").write_text(
        f"viewed_retention_days = {value}\nunviewed_retention_days = {value}\nearly_report_retention_days = {value}\n"
    )
    store.add(make_agent_message("a"))
    store.dismiss(["r"])
    store.read_chat("c", T0)
    clock.move_to(T0 + timedelta(days=30) + timedelta(seconds=1))
    store.sweep()
    # The default 30 days of retention apply to the entry and the dismissal alike.
    assert _ids(store.list("", 200)) == ((), (), ("a", "r"))


def test_removal_records_expire_and_raise_the_mark(store: InboxStore, clock: MovableClock) -> None:
    store.add(make_agent_message("a"))
    store.add(make_agent_message("b"))
    clock.move_to(T0 + timedelta(days=29))
    store.view_by_workspace("b")
    # a arrived at change 1, b at 2, b was viewed at 3 on day 29; a's removal on day 30 takes change 4.
    clock.move_to(T0 + timedelta(days=30) + timedelta(seconds=1))
    store.sweep()
    inbox_id = _inbox_id(store)
    assert store.list(f"{inbox_id}.3.0", 200).removals == ("a",)
    # On day 37 a's removal record is forgotten, raising the mark to 4, and b's removal takes change 5.
    clock.move_to(T0 + timedelta(days=37) + timedelta(seconds=2))
    store.sweep()
    assert _ids(store.list("", 200)) == ((), (), ("b",))
    after_forgetting = store.list(f"{inbox_id}.3.0", 200)
    assert after_forgetting.is_reset
    assert after_forgetting.next_cursor == f"{inbox_id}.5.4"
    assert not store.list(f"{inbox_id}.4.0", 200).is_reset
    assert not store.list(f"{inbox_id}.3.4", 200).is_reset


def test_no_reset_loop_for_a_fresh_client_paging_after_a_removal_record_is_forgotten(
    store: InboxStore, clock: MovableClock, inbox_directory: Path
) -> None:
    inbox_directory.mkdir()
    (inbox_directory / "settings.toml").write_text("early_report_retention_days = 1\n")
    for index in range(5):
        store.add(make_agent_message(f"e{index}"))
    store.dismiss(["r"])
    clock.move_to(T0 + timedelta(days=1) + timedelta(seconds=1))
    store.sweep()
    clock.move_to(T0 + timedelta(days=8) + timedelta(seconds=2))
    store.sweep()
    assert store.list("", 200).next_cursor.endswith(".5.7")
    cursor = ""
    listed: list[str] = []
    for _ in range(5):
        page = store.list(cursor, 1)
        assert not page.is_reset
        listed.extend(entry.notification_id for entry in page.entries)
        cursor = page.next_cursor
    assert listed == ["e0", "e1", "e2", "e3", "e4"]


def test_a_client_that_missed_a_removal_is_reset_once(
    store: InboxStore, clock: MovableClock, inbox_directory: Path
) -> None:
    inbox_directory.mkdir()
    (inbox_directory / "settings.toml").write_text("early_report_retention_days = 1\n")
    store.add(make_agent_message("a"))
    store.add(make_agent_message("b"))
    client_cursor = store.list("", 200).next_cursor
    store.dismiss(["r"])
    clock.move_to(T0 + timedelta(days=1) + timedelta(seconds=1))
    store.sweep()
    clock.move_to(T0 + timedelta(days=8) + timedelta(seconds=2))
    store.sweep()
    reset = store.list(client_cursor, 200)
    assert (_ids(reset), reset.is_reset) == ((("a", "b"), (), ()), True)
    assert not store.list(reset.next_cursor, 200).is_reset


def test_dismissal_expires_into_a_removal(store: InboxStore, clock: MovableClock) -> None:
    store.dismiss(["r"])
    clock.move_to(T0 + timedelta(days=30) - timedelta(seconds=1))
    store.sweep()
    assert _ids(store.list("", 200)) == ((), ("r",), ())
    clock.move_to(T0 + timedelta(days=30) + timedelta(seconds=1))
    store.sweep()
    assert _ids(store.list("", 200)) == ((), (), ("r",))


def test_chat_read_and_workspace_view_expire_after_30_days(store: InboxStore, clock: MovableClock) -> None:
    store.read_chat("c", T0)
    store.view_by_workspace("m")
    clock.move_to(T0 + timedelta(days=30) + timedelta(seconds=1))
    store.sweep()
    assert not store.add(make_agent_message("a", chat_id="c", sent_at=T0 - timedelta(minutes=1))).is_viewed
    assert not store.add(make_agent_message("m")).is_viewed


def test_re_added_after_removal_is_listed_once_as_an_entry(store: InboxStore, clock: MovableClock) -> None:
    store.add(make_agent_message("a", title="First"))
    clock.move_to(T0 + timedelta(days=30) + timedelta(seconds=1))
    store.sweep()
    assert _ids(store.list("", 200)) == ((), (), ("a",))
    assert store.add(make_agent_message("a", title="Again")).is_new
    listing = store.list("", 200)
    assert _ids(listing) == (("a",), (), ())
    assert listing.entries[0].title == "Again"


def test_redismissed_after_removal_is_listed_once_as_a_dismissal(store: InboxStore, clock: MovableClock) -> None:
    store.dismiss(["r"])
    clock.move_to(T0 + timedelta(days=30) + timedelta(seconds=1))
    store.sweep()
    store.dismiss(["r"])
    assert _ids(store.list("", 200)) == ((), ("r",), ())


def test_report_caps_drop_the_oldest_dismissal_into_a_removal_and_the_oldest_chat_read(
    store: InboxStore, clock: MovableClock
) -> None:
    store.read_chat("chat-0", T0)
    store.dismiss(["r-0"])
    clock.advance(timedelta(seconds=1))
    for index in range(1, 1001):
        store.read_chat(f"chat-{index}", T0)
    store.dismiss([f"r-{index}" for index in range(1, 5001)])
    store.sweep()
    # r-0 took change 1 and r-1 to r-5000 changes 2 to 5001, so r-0's removal is the only change after 5001.
    assert _ids(store.list(f"{_inbox_id(store)}.5001.0", 200)) == ((), (), ("r-0",))
    assert _ids(store.list("", 1)) == ((), ("r-1",), ())
    assert not store.add(
        make_agent_message("in-dropped", chat_id="chat-0", sent_at=T0 - timedelta(minutes=1))
    ).is_viewed
    assert store.add(make_agent_message("in-kept", chat_id="chat-1", sent_at=T0 - timedelta(minutes=1))).is_viewed


def test_cap_refuses_a_new_entry_past_the_daily_cap_for_24_hours(
    store: InboxStore, clock: MovableClock, inbox_directory: Path
) -> None:
    inbox_directory.mkdir()
    (inbox_directory / "settings.toml").write_text("daily_add_cap = 3\n")
    for notification_id in ("a", "b", "c"):
        store.add(make_agent_message(notification_id))
    # Reports change entries but never count toward the cap.
    store.dismiss(["r", "a"])
    store.read_chat("chat-1", T0)
    with pytest.raises(CapReachedError) as raised:
        store.add(make_agent_message("d"))
    assert raised.value.limit == 3
    assert store.add(make_agent_message("a")).is_new is False
    clock.move_to(T0 + timedelta(hours=24) - timedelta(seconds=1))
    with pytest.raises(CapReachedError):
        store.add(make_agent_message("d"))
    clock.move_to(T0 + timedelta(hours=24) + timedelta(seconds=1))
    assert store.add(make_agent_message("d")).is_new
    assert _ids(store.list("", 200))[0][-1] == "d"


def _reopen(inbox_directory: Path, clock: MovableClock) -> InboxStore:
    return InboxStore.open(inbox_directory, SettingsFile(path=inbox_directory / "settings.toml"), clock.now)


def _write_entry_file(inbox_directory: Path, notification_id: str, last_change: int) -> None:
    stored = StoredEntry(
        metadata=EntryMetadata(
            notification_id=notification_id,
            chat_id="",
            sent_at=T0,
            stored_at=T0,
            viewed_at=None,
            arrival_change=last_change,
            last_change=last_change,
        ),
        content=EntryContent(title="", message="m", destination=None),
    )
    path = inbox_directory / ENTRIES_DIRECTORY_NAME / entry_file_name(notification_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(stored.model_dump_json())


def _write_state_file(
    inbox_directory: Path,
    counter: int,
    dismissal_by_id: dict[str, DismissalRecord],
    removal_by_id: dict[str, RemovalRecord],
) -> None:
    state = InboxState(
        inbox_id="0123456789abcdef",
        counter=counter,
        removal_mark=0,
        chat_read_by_chat_id={},
        view_report_by_id={},
        dismissal_by_id=dismissal_by_id,
        removal_by_id=removal_by_id,
        add_times=(),
    )
    inbox_directory.mkdir(parents=True, exist_ok=True)
    (inbox_directory / STATE_FILE_NAME).write_text(state.model_dump_json())


def _read_state_file(inbox_directory: Path) -> InboxState:
    return InboxState.model_validate_json((inbox_directory / STATE_FILE_NAME).read_text())


def _snapshot_files(directory: Path) -> dict[str, tuple[bytes, int]]:
    return {
        str(path.relative_to(directory)): (path.read_bytes(), path.stat().st_mtime_ns)
        for path in sorted(directory.rglob("*"))
        if path.is_file()
    }


def test_restart_keeps_the_listing_the_cursors_and_the_reports(
    store: InboxStore, clock: MovableClock, inbox_directory: Path
) -> None:
    store.add(make_agent_message("a", chat_id="c"))
    store.add(make_agent_message("b", chat_id="d"))
    clock.move_to(T0 + timedelta(minutes=1))
    store.view_by_workspace("b")
    store.view_by_workspace("m")
    store.read_chat("c", T0 + timedelta(seconds=30))
    store.dismiss(["r"])
    listing = store.list("", 200)
    reopened = _reopen(inbox_directory, clock)
    assert reopened.list("", 200) == listing
    assert reopened.list(listing.next_cursor, 200) == listing.model_copy_update(
        to_update(listing.field_ref().entries, ()),
        to_update(listing.field_ref().dismissals, ()),
    )
    assert reopened.add(make_agent_message("x", chat_id="c", sent_at=T0 + timedelta(seconds=10))).is_viewed
    assert reopened.add(make_agent_message("r")).is_viewed
    assert reopened.add(make_agent_message("m")).is_viewed
    assert reopened.add(make_agent_message("a")).is_new is False


def test_restart_keeps_the_daily_cap_count(store: InboxStore, clock: MovableClock, inbox_directory: Path) -> None:
    inbox_directory.mkdir()
    (inbox_directory / "settings.toml").write_text("daily_add_cap = 1\n")
    store.add(make_agent_message("a"))
    with pytest.raises(CapReachedError):
        _reopen(inbox_directory, clock).add(make_agent_message("b"))


def test_opening_reads_only(store: InboxStore, clock: MovableClock, inbox_directory: Path) -> None:
    store.add(make_agent_message("a"))
    clock.move_to(T0 + timedelta(days=31))
    before = _snapshot_files(inbox_directory)
    reopened = _reopen(inbox_directory, clock)
    reopened.list("", 200)
    assert _snapshot_files(inbox_directory) == before
    reopened.sweep()
    assert _snapshot_files(inbox_directory) != before
    assert _entry_files(inbox_directory) == []


def test_opening_an_absent_directory_creates_nothing(inbox_directory: Path, clock: MovableClock) -> None:
    _reopen(inbox_directory, clock).list("", 200)
    assert not inbox_directory.exists()


def test_counter_recovery_takes_numbers_above_every_entry_file(inbox_directory: Path, clock: MovableClock) -> None:
    _write_entry_file(inbox_directory, "old", last_change=9)
    _write_state_file(inbox_directory, counter=5, dismissal_by_id={}, removal_by_id={})
    store = _reopen(inbox_directory, clock)
    store.add(make_agent_message("new"))
    listing = store.list("0123456789abcdef.9.0", 200)
    assert (_ids(listing), listing.next_cursor) == ((("new",), (), ()), "0123456789abcdef.10.0")


def test_crash_during_a_sweep_keeps_the_removal_and_the_next_sweep_deletes_the_file(
    inbox_directory: Path, clock: MovableClock
) -> None:
    _write_entry_file(inbox_directory, "x", last_change=4)
    _write_state_file(
        inbox_directory,
        counter=8,
        dismissal_by_id={},
        removal_by_id={"x": RemovalRecord(notification_id="x", change=8, removed_at=T0)},
    )
    store = _reopen(inbox_directory, clock)
    assert _ids(store.list("", 200)) == ((), (), ("x",))
    assert _entry_files(inbox_directory) == [entry_file_name("x")]
    store.sweep()
    assert _entry_files(inbox_directory) == []
    assert _ids(store.list("", 200)) == ((), (), ("x",))


def test_crash_during_an_add_over_a_dismissal_lists_the_entry_only(inbox_directory: Path, clock: MovableClock) -> None:
    _write_entry_file(inbox_directory, "m", last_change=6)
    _write_state_file(
        inbox_directory,
        counter=4,
        dismissal_by_id={"m": DismissalRecord(notification_id="m", change=4, dismissed_at=T0)},
        removal_by_id={},
    )
    store = _reopen(inbox_directory, clock)
    assert _ids(store.list("", 200)) == (("m",), (), ())
    store.dismiss(["other"])
    assert "m" not in _read_state_file(inbox_directory).dismissal_by_id


def test_crash_during_an_add_over_a_removal_lists_the_entry_only(inbox_directory: Path, clock: MovableClock) -> None:
    _write_entry_file(inbox_directory, "m", last_change=6)
    _write_state_file(
        inbox_directory,
        counter=4,
        dismissal_by_id={},
        removal_by_id={"m": RemovalRecord(notification_id="m", change=4, removed_at=T0)},
    )
    store = _reopen(inbox_directory, clock)
    assert _ids(store.list("", 200)) == (("m",), (), ())
    store.dismiss(["other"])
    assert "m" not in _read_state_file(inbox_directory).removal_by_id


def test_unreadable_state_starts_a_new_inbox_that_resets_old_cursors(
    store: InboxStore, clock: MovableClock, inbox_directory: Path, log_lines: list[str]
) -> None:
    store.add(make_agent_message("a"))
    old_cursor = store.list("", 200).next_cursor
    (inbox_directory / STATE_FILE_NAME).write_text("{")
    reopened = _reopen(inbox_directory, clock)
    listing = reopened.list(old_cursor, 200)
    assert (_ids(listing), listing.is_reset) == ((("a",), (), ()), True)
    assert listing.next_cursor.split(".")[0] != old_cursor.split(".")[0]
    assert any(line.startswith("WARNING ") and STATE_FILE_NAME in line for line in log_lines)
    reopened.add(make_agent_message("b"))
    assert _ids(reopened.list(listing.next_cursor, 200)) == (("b",), (), ())


@pytest.mark.parametrize("content", ["[]", "{", '{"metadata": 1}'])
def test_stray_file_is_passed_over_and_logged_by_name(
    store: InboxStore, clock: MovableClock, inbox_directory: Path, log_lines: list[str], content: str
) -> None:
    store.add(make_agent_message("a"))
    (inbox_directory / ENTRIES_DIRECTORY_NAME / "x.json").write_text(content)
    assert _ids(_reopen(inbox_directory, clock).list("", 200)) == (("a",), (), ())
    assert any(line.startswith("WARNING ") and "x.json" in line for line in log_lines)


def test_entry_file_under_another_ids_name_is_passed_over(
    store: InboxStore, clock: MovableClock, inbox_directory: Path, log_lines: list[str]
) -> None:
    store.add(make_agent_message("a"))
    entries_directory = inbox_directory / ENTRIES_DIRECTORY_NAME
    (entries_directory / entry_file_name("a")).rename(entries_directory / entry_file_name("b"))
    assert _ids(_reopen(inbox_directory, clock).list("", 200)) == ((), (), ())
    assert any(line.startswith("WARNING ") and entry_file_name("b") in line for line in log_lines)


def _add_three_held_entries(store: InboxStore) -> str:
    """Add a, b and c (changes 1 to 3), answering the cursor through them."""
    for notification_id in ("a", "b", "c"):
        store.add(make_agent_message(notification_id))
    return store.list("", 200).next_cursor


def test_partial_dismissal_raises_and_sending_it_again_after_a_restart_finishes(
    recording_store: InboxStore, file_writer: RecordingFileWriter, inbox_directory: Path, clock: MovableClock
) -> None:
    cursor = _add_three_held_entries(recording_store)
    file_writer.writes_before_failure = 1
    with pytest.raises(InboxStorageError):
        recording_store.dismiss(["a", "b", "c"])
    reopened = _reopen(inbox_directory, clock)
    # a was viewed at change 4 and written; the next number given is above it.
    assert _ids(reopened.list(cursor, 200)) == (("a",), (), ())
    reopened.add(make_agent_message("d"))
    assert reopened.list(cursor, 200).next_cursor == f"{cursor.split('.')[0]}.5.0"
    assert reopened.dismiss(["a", "b", "c"]).viewed_count == 2
    assert _viewed_by_id(reopened) == {"a": True, "b": True, "c": True, "d": False}


def test_no_number_given_twice_after_a_failed_call(
    recording_store: InboxStore, file_writer: RecordingFileWriter
) -> None:
    cursor = _add_three_held_entries(recording_store)
    file_writer.writes_before_failure = 1
    with pytest.raises(InboxStorageError):
        recording_store.dismiss(["a", "b", "c"])
    recording_store.add(make_agent_message("d"))
    listing = recording_store.list(cursor, 200)
    # The failed call took changes 4 to 6, so the add takes 7.
    assert _ids(listing) == (("a", "d"), (), ())
    assert listing.entries[0].viewed_at is not None
    assert listing.next_cursor == f"{cursor.split('.')[0]}.7.0"
    assert recording_store.dismiss(["a", "b", "c"]).viewed_count == 2


def test_one_state_write_per_call_for_a_dismissal_of_200_unheld_ids(
    recording_store: InboxStore, file_writer: RecordingFileWriter, inbox_directory: Path
) -> None:
    answer = recording_store.dismiss([f"r-{index}" for index in range(200)])
    assert answer.dismissed_count == 200
    assert file_writer.written_paths == [inbox_directory / STATE_FILE_NAME]


def test_an_add_over_a_dismissal_failing_at_its_state_write_leaves_the_id_in_one_list(
    recording_store: InboxStore, file_writer: RecordingFileWriter, inbox_directory: Path, clock: MovableClock
) -> None:
    recording_store.dismiss(["m"])
    # The add writes m's entry file, then fails writing the state, which still holds the dismissal.
    file_writer.writes_before_failure = 1
    with pytest.raises(InboxStorageError):
        recording_store.add(make_agent_message("m"))
    assert _ids(recording_store.list("", 200)) == (("m",), (), ())
    assert recording_store.add(make_agent_message("m")).is_new is False
    assert _ids(_reopen(inbox_directory, clock).list("", 200)) == (("m",), (), ())


def test_a_batch_failing_at_its_second_file_syncs_the_directory_of_the_first_before_the_error_leaves(
    recording_store: InboxStore, file_writer: RecordingFileWriter, inbox_directory: Path
) -> None:
    for notification_id in ("a", "b"):
        recording_store.add(make_agent_message(notification_id))
    file_writer.synced_directories.clear()
    written_before = len(file_writer.written_paths)
    # The dismissal writes a's and b's entry files as one batch; b's fails.
    file_writer.writes_before_failure = 1
    with pytest.raises(InboxStorageError):
        recording_store.dismiss(["a", "b"])
    entries_directory = inbox_directory / ENTRIES_DIRECTORY_NAME
    assert file_writer.written_paths[written_before:] == [entries_directory / entry_file_name("a")]
    # a's file, which the read-back now lists as viewed, was made durable before the error reached the store.
    assert file_writer.synced_directories == [entries_directory]
    assert _viewed_by_id(recording_store) == {"a": True, "b": False}


def _batch_sizes(file_writer: RecordingFileWriter, inbox_directory: Path) -> list[int | str]:
    """Each call of the writer as the number of entry files it wrote, or "state" for a write of the state."""
    return ["state" if batch == (inbox_directory / STATE_FILE_NAME,) else len(batch) for batch in file_writer.batches]


def _add_entries(store: InboxStore, count: int, chat_id: str) -> None:
    for index in range(count):
        store.add(make_agent_message(f"e-{index}", chat_id=chat_id))


def test_dismiss_all_over_450_entries_commits_in_chunks_of_200_each_with_one_batch_of_entry_files(
    recording_store: InboxStore, file_writer: RecordingFileWriter, inbox_directory: Path
) -> None:
    _add_entries(recording_store, 450, "chat-1")
    listed_through = recording_store.list("", 1).next_cursor.split(".")
    recording_store.add(make_agent_message("after"))
    file_writer.batches.clear()
    answer = recording_store.dismiss_all(f"{listed_through[0]}.450.{listed_through[2]}")
    assert (answer.viewed_count, answer.is_reset) == (450, False)
    assert _batch_sizes(file_writer, inbox_directory) == [200, "state", 200, "state", 50, "state"]
    listing = [recording_store.list("", 200)]
    for _ in range(2):
        listing.append(recording_store.list(listing[-1].next_cursor, 200))
    viewed_by_id = {entry.notification_id: entry.viewed_at is not None for page in listing for entry in page.entries}
    assert viewed_by_id == {**{f"e-{index}": True for index in range(450)}, "after": False}
    # The changes run on from the adds' 451 without a gap: one per entry viewed.
    assert listing[-1].next_cursor.split(".")[1] == "901"


def test_dismiss_all_failing_in_its_second_chunk_keeps_the_first_and_a_resend_finishes(
    recording_store: InboxStore, file_writer: RecordingFileWriter
) -> None:
    _add_entries(recording_store, 450, "chat-1")
    listed_through = recording_store.list("", 450).next_cursor
    # The first chunk writes 200 entry files and the state; the second fails at its first entry file.
    file_writer.writes_before_failure = 201
    with pytest.raises(InboxStorageError):
        recording_store.dismiss_all(listed_through)
    assert sum(entry.viewed_at is not None for entry in recording_store.list("", 450).entries) == 200
    assert recording_store.dismiss_all(listed_through).viewed_count == 250
    assert all(entry.viewed_at is not None for entry in recording_store.list("", 450).entries)


def test_chat_read_over_450_entries_commits_in_chunks_of_200_and_keeps_the_look_from_the_first(
    recording_store: InboxStore, file_writer: RecordingFileWriter, inbox_directory: Path, clock: MovableClock
) -> None:
    _add_entries(recording_store, 450, "c")
    clock.advance(timedelta(minutes=1))
    file_writer.batches.clear()
    assert recording_store.read_chat("c", T0).viewed_count == 450
    assert _batch_sizes(file_writer, inbox_directory) == [200, "state", 200, "state", 50, "state"]
    assert recording_store.add(make_agent_message("later", chat_id="c", sent_at=T0)).is_viewed


def test_a_listing_takes_the_lock_between_the_chunks_of_a_dismiss_all(store: InboxStore, clock: MovableClock) -> None:
    _add_entries(store, 450, "chat-1")
    listed_through = store.list("", 450).next_cursor
    listings_between_chunks: list[ListAnswer] = []

    def list_from_another_thread() -> None:
        lister = threading.Thread(target=lambda: listings_between_chunks.append(store.list("", 450)))
        lister.start()
        # The dismiss-all is between its chunks here, so the listing finishes at once; a lock still held would
        # leave it waiting, and the join would end without it.
        lister.join(timeout=10)

    # The dismiss-all reads the clock once per chunk, before it takes the lock for that chunk.
    clock.next_call_hooks.extend([lambda: None, list_from_another_thread])
    assert store.dismiss_all(listed_through).viewed_count == 450
    assert len(listings_between_chunks) == 1
    # The listing saw the first chunk of 200 viewed, and nothing of the second.
    assert sum(entry.viewed_at is not None for entry in listings_between_chunks[0].entries) == 200


def test_a_state_time_without_an_offset_opens_a_new_inbox(
    inbox_directory: Path, clock: MovableClock, log_lines: list[str]
) -> None:
    _write_state_file(inbox_directory, counter=0, dismissal_by_id={}, removal_by_id={})
    state_path = inbox_directory / STATE_FILE_NAME
    state_path.write_text(state_path.read_text().replace('"add_times":[]', '"add_times":["2026-12-17T10:00:00"]'))
    assert '"2026-12-17T10:00:00"' in state_path.read_text()
    store = _reopen(inbox_directory, clock)
    assert any(line.startswith("WARNING ") and STATE_FILE_NAME in line for line in log_lines)
    assert _inbox_id(store) != "0123456789abcdef"
    store.sweep()
    assert store.add(make_agent_message("a")).is_new


def test_an_entry_time_without_an_offset_is_passed_over(
    store: InboxStore, clock: MovableClock, inbox_directory: Path, log_lines: list[str]
) -> None:
    store.add(make_agent_message("a"))
    entry_path = inbox_directory / ENTRIES_DIRECTORY_NAME / entry_file_name("a")
    entry_path.write_text(entry_path.read_text().replace("2026-12-17T10:00:00Z", "2026-12-17T10:00:00"))
    reopened = _reopen(inbox_directory, clock)
    assert _ids(reopened.list("", 200)) == ((), (), ())
    assert any(line.startswith("WARNING ") and entry_file_name("a") in line for line in log_lines)
    reopened.sweep()


def test_no_text_in_logs_only_ids(
    store: InboxStore, clock: MovableClock, inbox_directory: Path, log_lines: list[str]
) -> None:
    store.add(
        make_agent_message(
            "msg-logged",
            chat_id="c",
            title="SECRET-TITLE",
            message="SECRET-MESSAGE",
            destination={"SECRET-KEY": "SECRET-VALUE"},
        )
    )
    store.add(make_agent_message("msg-logged", title="SECRET-TITLE", message="SECRET-MESSAGE"))
    clock.move_to(T0 + timedelta(minutes=1))
    store.read_chat("c", T0)
    store.dismiss(["msg-logged", "r"])
    store.dismiss_all(store.list("", 200).next_cursor)
    reopened = _reopen(inbox_directory, clock)
    clock.move_to(T0 + timedelta(days=60))
    reopened.sweep()
    assert any("msg-logged" in line for line in log_lines)
    assert [line for line in log_lines if "SECRET" in line] == []


def test_concurrent_adds_each_take_a_distinct_change_number(store: InboxStore) -> None:
    barrier = threading.Barrier(20)

    def add_after_barrier(notification_id: str) -> None:
        barrier.wait()
        store.add(make_agent_message(notification_id))

    threads = [threading.Thread(target=add_after_barrier, args=(f"id-{index}",)) for index in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    change_numbers: list[str] = []
    cursor = ""
    for _ in range(20):
        page = store.list(cursor, 1)
        assert len(page.entries) == 1
        cursor = page.next_cursor
        change_numbers.append(cursor.split(".")[1])
    assert change_numbers == [str(change) for change in range(1, 21)]
    assert len(store.list("", 200).entries) == 20
