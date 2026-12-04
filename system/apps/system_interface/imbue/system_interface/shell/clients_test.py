import json
from datetime import timedelta
from pathlib import Path

import pytest
from app_manifest.manifest import EntryMode
from app_manifest.manifest import PinStyle
from app_manifest.primitives import AppName
from workspace_layout.primitives import ClientId
from workspace_layout.primitives import DesktopId
from workspace_layout.primitives import OWNER_PARTICIPANT_KEY
from workspace_layout.primitives import ParticipantKey
from workspace_layout.primitives import UserId
from workspace_layout.primitives import WindowId
from workspace_layout.records import EntryPresentation
from workspace_layout.records import FloatingPosition
from workspace_layout.records import Viewport

from imbue.app_sdk.identity import ANONYMOUS_OWNER
from imbue.app_sdk.identity import RequestIdentity
from imbue.system_interface.shell.clients import CLIENTS_FILENAME
from imbue.system_interface.shell.clients import CLIENT_RETENTION
from imbue.system_interface.shell.clients import ClientStore
from imbue.system_interface.shell.clients import SHOWN_HISTORY_LIMIT
from imbue.system_interface.shell.clients import client_id_of_browser
from imbue.system_interface.shell.clients import client_view
from imbue.system_interface.shell.errors import ClientNotFoundError
from imbue.system_interface.shell.primitives import BrowserId
from imbue.system_interface.shell.testing import TEST_NOW
from imbue.system_interface.shell.testing import client_report


def test_reports_are_recorded_and_listed_newest_first(tmp_path: Path) -> None:
    store = ClientStore(state_directory=tmp_path)
    assert (
        store.record_report(client_report("c1", "home"), TEST_NOW, is_redirected=False).is_active_desktop_changed
        is True
    )
    store.record_report(client_report("c2", "research"), TEST_NOW + timedelta(minutes=1), is_redirected=False)
    outcome = store.record_report(
        client_report("c1", "research"), TEST_NOW + timedelta(minutes=2), is_redirected=False
    )
    recorded = outcome.record
    assert outcome.is_active_desktop_changed is True
    unmoved = store.record_report(
        client_report("c1", "research"), TEST_NOW + timedelta(minutes=3), is_redirected=False
    )
    assert unmoved.is_active_desktop_changed is False
    # Each move bumps the desktop revision; a report naming the desktop already stored does not.
    assert (recorded.desktop_revision, unmoved.record.desktop_revision) == (2, 2)
    assert [str(client.id) for client in store.list_clients()] == ["c1", "c2"]
    assert recorded.active_desktop == "research"
    assert store.get_client("missing") is None
    assert client_view(recorded, True).model_dump(mode="json") == {
        "id": "c1",
        "active_desktop": "research",
        "last_seen": "2026-09-04T00:02:00Z",
        "is_connected": True,
        "user_id": None,
        "participant": None,
        "entries": {},
        "shown_history": [],
        "desktop_revision": 2,
        "viewport": None,
    }
    assert json.loads((tmp_path / CLIENTS_FILENAME).read_text())["version"] == 3


def test_set_active_desktop_moves_a_recorded_client_and_refuses_an_unknown_one(tmp_path: Path) -> None:
    store = ClientStore(state_directory=tmp_path)
    store.record_report(client_report("c1", "home"), TEST_NOW, is_redirected=False)
    moved = store.set_active_desktop(ClientId("c1"), DesktopId("research"), TEST_NOW + timedelta(minutes=1))
    assert moved.is_active_desktop_changed is True and moved.record.active_desktop == "research"
    unmoved = store.set_active_desktop(ClientId("c1"), DesktopId("research"), TEST_NOW)
    assert unmoved.is_active_desktop_changed is False
    assert (moved.record.desktop_revision, unmoved.record.desktop_revision) == (2, 2)
    with pytest.raises(ClientNotFoundError):
        store.set_active_desktop(ClientId("nobody"), DesktopId("research"), TEST_NOW)


def test_a_report_made_before_a_move_its_page_had_not_heard_of_is_superseded(tmp_path: Path) -> None:
    store = ClientStore(state_directory=tmp_path)
    page = "page-00000000000000aa"
    store.record_report(client_report("c1", "home", 0, page), TEST_NOW, is_redirected=False)
    # An op moves the client while the page's next report, made at revision 1, is on its way.
    store.set_active_desktop(ClientId("c1"), DesktopId("research"), TEST_NOW)
    stale = store.record_report(
        client_report("c1", "home", 1, page), TEST_NOW + timedelta(minutes=1), is_redirected=False
    )
    assert (stale.is_superseded, stale.is_active_desktop_changed) == (True, False)
    recorded = store.get_client("c1")
    assert recorded is not None
    assert (recorded.active_desktop, recorded.desktop_revision, recorded.last_seen) == ("research", 2, TEST_NOW)
    # Once the page has heard the op's move, its report moves the client again.
    heard = store.record_report(client_report("c1", "home", 2, page), TEST_NOW, is_redirected=False)
    assert (heard.is_superseded, heard.is_active_desktop_changed, heard.record.desktop_revision) == (False, True, 3)


def test_a_page_reports_past_its_own_moves_but_not_past_another_pages(tmp_path: Path) -> None:
    store = ClientStore(state_directory=tmp_path)
    page, other_page = "page-00000000000000aa", "page-00000000000000bb"
    store.record_report(client_report("c1", "home", 0, page), TEST_NOW, is_redirected=False)
    # Rapid switches: every report is made at revision 1, before the page has heard its own moves.
    for desktop, revision in (("research", 2), ("home", 3), ("research", 4)):
        outcome = store.record_report(client_report("c1", desktop, 1, page), TEST_NOW, is_redirected=False)
        assert (outcome.is_superseded, outcome.record.desktop_revision) == (False, revision)
    # A second window of the client that has not heard them is superseded, and so is the first once it has moved.
    assert store.record_report(client_report("c1", "home", 1, other_page), TEST_NOW, is_redirected=False).is_superseded
    store.record_report(client_report("c1", "home", 4, other_page), TEST_NOW, is_redirected=False)
    assert store.record_report(client_report("c1", "research", 1, page), TEST_NOW, is_redirected=False).is_superseded


def test_an_entry_presentation_is_kept_on_the_client_across_its_reports_and_refused_for_an_unknown_client(
    tmp_path: Path,
) -> None:
    store = ClientStore(state_directory=tmp_path)
    store.record_report(client_report("c1", "home"), TEST_NOW, is_redirected=False)
    floating = EntryPresentation(
        mode=EntryMode.FLOATING, style=PinStyle.AVATAR, position=FloatingPosition(x=0.9, y=0.85)
    )
    record = store.set_entry_presentation(ClientId("c1"), AppName("chat"), floating, TEST_NOW + timedelta(minutes=1))
    assert record.entries == {"chat": floating}
    assert record.last_seen == TEST_NOW + timedelta(minutes=1)
    # A later report and a desktop move keep the presentation; a second app's entry sits beside it.
    store.record_report(client_report("c1", "research"), TEST_NOW + timedelta(minutes=2), is_redirected=False)
    store.set_active_desktop(ClientId("c1"), DesktopId("home"), TEST_NOW + timedelta(minutes=3))
    bar = EntryPresentation(mode=EntryMode.BAR, style=PinStyle.PLAIN, position=None)
    both = store.set_entry_presentation(ClientId("c1"), AppName("notes"), bar, TEST_NOW + timedelta(minutes=4))
    assert both.entries == {"chat": floating, "notes": bar}
    assert client_view(both, False).model_dump(mode="json")["entries"] == {
        "chat": {"mode": "floating", "style": "avatar", "position": {"x": 0.9, "y": 0.85}, "is_window_shown": True},
        "notes": {"mode": "bar", "style": "plain", "position": None, "is_window_shown": True},
    }
    stored = json.loads((tmp_path / CLIENTS_FILENAME).read_text())["clients"]["c1"]["entries"]
    assert set(stored) == {"chat", "notes"}
    with pytest.raises(ClientNotFoundError):
        store.set_entry_presentation(ClientId("nobody"), AppName("chat"), bar, TEST_NOW)


def test_clients_unseen_for_the_retention_period_are_pruned(tmp_path: Path) -> None:
    store = ClientStore(state_directory=tmp_path)
    store.record_report(
        client_report("old", "home"), TEST_NOW - CLIENT_RETENTION - timedelta(days=1), is_redirected=False
    )
    store.record_report(client_report("fresh", "home"), TEST_NOW - timedelta(days=1), is_redirected=False)
    assert store.prune_unseen(TEST_NOW) == [ClientId("old")]
    assert [str(client.id) for client in store.list_clients()] == ["fresh"]
    assert store.prune_unseen(TEST_NOW) == []


def test_a_version_one_file_is_read_with_the_view_as_the_desktop_and_rewritten_at_version_three(
    tmp_path: Path,
) -> None:
    """The tabbed shell's file carried a device kind and a view per client; a client that reported a desktop keeps
    it, one that never did lands on the desktop of its view's id (or the first desktop, when none has it)."""
    legacy = {
        "version": 1,
        "clients": {
            "viewer": {"device_kind": "mobile", "active_view": "alpha", "last_seen": "2026-09-01T00:00:00+00:00"},
            "desktopper": {
                "device_kind": "desktop",
                "active_view": "everything",
                "active_desktop": "home",
                "last_seen": "2026-09-02T00:00:00+00:00",
            },
        },
    }
    (tmp_path / CLIENTS_FILENAME).write_text(json.dumps(legacy))
    store = ClientStore(state_directory=tmp_path)

    by_id = {str(client.id): client for client in store.list_clients()}
    assert by_id["viewer"].active_desktop == "alpha"
    assert by_id["desktopper"].active_desktop == "home"

    store.record_report(client_report("c3", "home"), TEST_NOW, is_redirected=False)
    written = json.loads((tmp_path / CLIENTS_FILENAME).read_text())
    assert written["version"] == 3
    assert set(written["clients"]) == {"viewer", "desktopper", "c3"}
    assert set(written["clients"]["viewer"]) == {
        "active_desktop",
        "last_seen",
        "user_id",
        "participant",
        "entries",
        "shown_history",
        "desktop_revision",
        "desktop_moved_by",
        "viewport",
    }


def test_a_version_two_file_moves_every_pinned_entry_into_the_taskbar_once_and_a_later_choice_sticks(
    tmp_path: Path,
) -> None:
    """A version-2 shell saved a pinned entry's then-default floating mode on any drag, so reading one puts every
    entry in the taskbar with no position, keeping its style and shown flag; a choice made after it is kept."""
    earlier = {
        "version": 2,
        "clients": {
            "laptop": {
                "active_desktop": "home",
                "last_seen": "2026-10-20T00:00:00+00:00",
                "entries": {
                    "chat": {
                        "mode": "floating",
                        "style": "avatar",
                        "position": {"x": 0.9, "y": 0.85},
                        "is_window_shown": False,
                    },
                    "notes": {"mode": "floating", "style": "plain", "position": None},
                },
            },
            "monitor": {"active_desktop": "home", "last_seen": "2026-10-21T00:00:00+00:00", "entries": {}},
        },
    }
    (tmp_path / CLIENTS_FILENAME).write_text(json.dumps(earlier))
    store = ClientStore(state_directory=tmp_path)

    laptop = store.get_client("laptop")
    assert laptop is not None
    assert laptop.entries == {
        "chat": EntryPresentation(mode=EntryMode.BAR, style=PinStyle.AVATAR, position=None, is_window_shown=False),
        "notes": EntryPresentation(mode=EntryMode.BAR, style=PinStyle.PLAIN, position=None),
    }
    monitor = store.get_client("monitor")
    assert monitor is not None and monitor.entries == {}

    # The first write saves the taskbar entries at version 3; floating the avatar again then survives fresh reads.
    store.record_report(client_report("monitor", "home"), TEST_NOW, is_redirected=False)
    written = json.loads((tmp_path / CLIENTS_FILENAME).read_text())
    assert written["version"] == 3
    assert written["clients"]["laptop"]["entries"]["chat"]["mode"] == "bar"
    refloated = EntryPresentation(
        mode=EntryMode.FLOATING, style=PinStyle.AVATAR, position=FloatingPosition(x=0.5, y=0.5)
    )
    store.set_entry_presentation(ClientId("laptop"), AppName("chat"), refloated, TEST_NOW + timedelta(minutes=1))
    reread = ClientStore(state_directory=tmp_path).get_client("laptop")
    assert reread is not None and reread.entries["chat"] == refloated


def test_set_viewport_stores_a_recorded_clients_backdrop_size_which_its_reports_and_arrivals_keep(
    tmp_path: Path,
) -> None:
    store = ClientStore(state_directory=tmp_path)
    store.record_report(client_report("c1", "home"), TEST_NOW, is_redirected=False)
    assert store.list_clients()[0].viewport is None

    recorded = store.set_viewport(ClientId("c1"), Viewport(width=1280, height=720), TEST_NOW + timedelta(minutes=1))
    assert recorded.viewport == Viewport(width=1280, height=720)
    assert recorded.last_seen == TEST_NOW + timedelta(minutes=1)
    reported = store.record_report(client_report("c1", "work"), TEST_NOW + timedelta(minutes=2), is_redirected=False)
    assert reported.record.viewport == Viewport(width=1280, height=720)
    arrived = store.record_arrival(
        ClientId("c1"), None, ParticipantKey(OWNER_PARTICIPANT_KEY), DesktopId("home"), TEST_NOW + timedelta(minutes=3)
    )
    assert arrived.record.viewport == Viewport(width=1280, height=720)
    # The newest size replaces the one before, and the record survives a fresh read of the file.
    store.set_viewport(ClientId("c1"), Viewport(width=1440.5, height=900), TEST_NOW + timedelta(minutes=4))
    reread = ClientStore(state_directory=tmp_path).get_client("c1")
    assert reread is not None and reread.viewport == Viewport(width=1440.5, height=900)
    with pytest.raises(ClientNotFoundError):
        store.set_viewport(ClientId("missing"), Viewport(width=1, height=1), TEST_NOW)


def test_a_file_of_an_unknown_version_or_shape_is_treated_as_empty(tmp_path: Path) -> None:
    (tmp_path / CLIENTS_FILENAME).write_text(json.dumps({"version": 7, "clients": {}}))
    assert ClientStore(state_directory=tmp_path).list_clients() == []
    (tmp_path / CLIENTS_FILENAME).write_text(json.dumps({"version": 3, "clients": "nope"}))
    assert ClientStore(state_directory=tmp_path).list_clients() == []


def test_an_arrival_records_the_user_and_the_landing_desktop_and_a_report_keeps_the_user(tmp_path: Path) -> None:
    store = ClientStore(state_directory=tmp_path)
    arrived = store.record_arrival(
        ClientId("c1"), UserId("user-alice"), ParticipantKey("user:user-alice"), DesktopId("alice"), TEST_NOW
    )
    assert arrived.is_active_desktop_changed is True
    assert arrived.record.user_id == "user-alice" and arrived.record.active_desktop == "alice"
    assert arrived.record.participant == "user:user-alice"
    # The client_state report, made by a page that read the arrival's record, carries no user, so the recorded one
    # stays.
    reported = store.record_report(
        client_report("c1", "home", arrived.record.desktop_revision),
        TEST_NOW + timedelta(minutes=1),
        is_redirected=False,
    ).record
    assert reported.user_id == "user-alice" and reported.active_desktop == "home"
    assert reported.participant == "user:user-alice"
    # Arriving again on the desktop the client is on changes nothing about the desktop.
    assert (
        store.record_arrival(
            ClientId("c1"), UserId("user-alice"), ParticipantKey("user:user-alice"), DesktopId("home"), TEST_NOW
        ).is_active_desktop_changed
        is False
    )
    assert client_view(reported, False).model_dump(mode="json")["user_id"] == "user-alice"


def test_a_browser_is_the_owners_own_client_and_a_client_of_their_own_for_anyone_else() -> None:
    laptop = BrowserId("0b1f6f0e-52b0-4d0e-9a55-0f6f2f1f3c11")
    alice = RequestIdentity(owner=False, user_id="user-alice", email="alice@example.com")
    bob = RequestIdentity(owner=False, user_id="user-bob", email="bob@example.com")
    visiting_agent = RequestIdentity(owner=False, agent_id="grant-1", agent_name="Scout")

    # The owner keeps the browser's own id under either of their keys, so sharing a workspace (which gives the
    # owner an account's key) leaves their clients, and so their layouts, where they were.
    for owner in (ANONYMOUS_OWNER, RequestIdentity(owner=True, user_id="user-owner", email="owner@example.com")):
        assert client_id_of_browser(laptop, owner) == laptop
    others = [client_id_of_browser(laptop, identity) for identity in (alice, bob, visiting_agent)]
    assert len({str(laptop), *others}) == 4
    # The same pair is the same client on every arrival, and a person's two browsers are two clients.
    assert client_id_of_browser(laptop, alice) == others[0]
    assert client_id_of_browser(BrowserId("phone"), alice) != others[0]


def test_a_moved_record_keeps_everything_and_never_replaces_one_already_there(tmp_path: Path) -> None:
    store = ClientStore(state_directory=tmp_path)
    store.record_arrival(
        ClientId("c1"), UserId("user-alice"), ParticipantKey("user:user-alice"), DesktopId("alice"), TEST_NOW
    )
    stored = store.set_viewport(ClientId("c1"), Viewport(width=1440, height=900), TEST_NOW)

    assert store.move_client(ClientId("c1"), ClientId("c2")) is True

    assert store.get_client("c1") is None
    moved = store.get_client("c2")
    assert moved is not None and moved.model_dump(exclude={"id"}) == stored.model_dump(exclude={"id"})
    # A record already under the new id stays, and the one moved onto it is dropped.
    store.record_report(client_report("c3", "home", 0), TEST_NOW, is_redirected=False)
    assert store.move_client(ClientId("c3"), ClientId("c2")) is False
    assert store.list_clients() == [moved]
    with pytest.raises(ClientNotFoundError):
        store.move_client(ClientId("c3"), ClientId("c4"))


def _window_id(index: int) -> str:
    return f"win-{index:016x}"


def test_the_shown_history_holds_the_newest_distinct_entries_most_recent_last(tmp_path: Path) -> None:
    store = ClientStore(state_directory=tmp_path)
    store.record_report(client_report("c1", "home"), TEST_NOW, is_redirected=False)
    for index in range(SHOWN_HISTORY_LIMIT + 5):
        store.record_shown(ClientId("c1"), WindowId(_window_id(index)), TEST_NOW)
    store.record_shown(ClientId("c1"), None, TEST_NOW)
    # Showing a window again moves it to the end rather than listing it twice.
    again = store.record_shown(ClientId("c1"), WindowId(_window_id(10)), TEST_NOW + timedelta(minutes=1))

    expected = (
        *(_window_id(index) for index in range(6, SHOWN_HISTORY_LIMIT + 5) if index != 10),
        "home",
        _window_id(10),
    )
    assert again.shown_history == expected
    assert len(again.shown_history) == SHOWN_HISTORY_LIMIT
    assert again.last_seen == TEST_NOW + timedelta(minutes=1)
    # A later report and arrival keep it, and it is what the store reads back.
    store.record_report(client_report("c1", "research"), TEST_NOW + timedelta(minutes=2), is_redirected=False)
    store.record_arrival(
        ClientId("c1"), None, OWNER_PARTICIPANT_KEY, DesktopId("home"), TEST_NOW + timedelta(minutes=3)
    )
    reread = ClientStore(state_directory=tmp_path).get_client("c1")
    assert reread is not None and reread.shown_history == expected
    assert client_view(reread, False).model_dump(mode="json")["shown_history"] == list(expected)
    with pytest.raises(ClientNotFoundError):
        store.record_shown(ClientId("nobody"), None, TEST_NOW)


def test_dropping_closed_windows_prunes_every_clients_history_and_writes_nothing_otherwise(tmp_path: Path) -> None:
    store = ClientStore(state_directory=tmp_path)
    for client_id in ("c1", "c2"):
        store.record_report(client_report(client_id, "home"), TEST_NOW, is_redirected=False)
    for shown in (WindowId(_window_id(1)), None, WindowId(_window_id(2))):
        store.record_shown(ClientId("c1"), shown, TEST_NOW)
    store.record_shown(ClientId("c2"), WindowId(_window_id(2)), TEST_NOW)

    store.drop_windows([WindowId(_window_id(2))])

    by_id = {str(client.id): client.shown_history for client in store.list_clients()}
    assert by_id == {"c1": (_window_id(1), "home"), "c2": ()}
    written = (tmp_path / CLIENTS_FILENAME).stat().st_ino
    store.drop_windows([WindowId(_window_id(9))])
    assert (tmp_path / CLIENTS_FILENAME).stat().st_ino == written


def test_a_version_two_file_written_before_the_shown_history_reads_it_as_empty(tmp_path: Path) -> None:
    earlier = {
        "version": 2,
        "clients": {
            "c1": {"active_desktop": "home", "last_seen": "2026-09-01T00:00:00+00:00", "user_id": None, "entries": {}}
        },
    }
    (tmp_path / CLIENTS_FILENAME).write_text(json.dumps(earlier))
    store = ClientStore(state_directory=tmp_path)

    (client,) = store.list_clients()
    assert client.shown_history == ()
    assert store.record_shown(ClientId("c1"), WindowId(_window_id(1)), TEST_NOW).shown_history == (_window_id(1),)
    assert json.loads((tmp_path / CLIENTS_FILENAME).read_text())["version"] == 3
