import json
from collections.abc import Callable
from pathlib import Path

import pytest
from app_manifest.manifest import Pin
from app_manifest.manifest import ShortcutMode
from app_manifest.primitives import AppName
from app_manifest.primitives import LaunchPathId
from app_manifest.primitives import LaunchPathValue
from workspace_layout.primitives import ClientId
from workspace_layout.primitives import DesktopId
from workspace_layout.primitives import ParticipantKey
from workspace_layout.primitives import UserId
from workspace_layout.primitives import WallpaperKind
from workspace_layout.primitives import WallpaperName
from workspace_layout.primitives import WindowId
from workspace_layout.primitives import WindowPath
from workspace_layout.primitives import WindowTitle
from workspace_layout.records import ClientRecord
from workspace_layout.records import Desktop
from workspace_layout.records import ShortcutTarget
from workspace_layout.records import Wallpaper
from workspace_themes.primitives import ThemeId

from imbue.app_sdk.identity import RequestIdentity
from imbue.imbue_common.model_update import to_update
from imbue.system_interface.shell.data_types import AppPin
from imbue.system_interface.shell.data_types import ShortcutNames
from imbue.system_interface.shell.data_types import ThemeChoices
from imbue.system_interface.shell.desktops import DESKTOP_GLYPH_COLORS
from imbue.system_interface.shell.desktops import DesktopStore
from imbue.system_interface.shell.desktops import FALLBACK_USER_DESKTOP_NAME
from imbue.system_interface.shell.desktops import SHORTCUT_NAMES_FILENAME
from imbue.system_interface.shell.desktops import default_desktop
from imbue.system_interface.shell.desktops import desktop_kept_by_returning_client
from imbue.system_interface.shell.desktops import desktop_name_for_user
from imbue.system_interface.shell.desktops import find_desktop_by_name_or_id
from imbue.system_interface.shell.desktops import next_glyph_index
from imbue.system_interface.shell.desktops import resolve_active_desktop
from imbue.system_interface.shell.desktops import slugify_desktop_name
from imbue.system_interface.shell.errors import DesktopConflictError
from imbue.system_interface.shell.errors import DesktopNotFoundError
from imbue.system_interface.shell.errors import DesktopValueError
from imbue.system_interface.shell.errors import LastDesktopError
from imbue.system_interface.shell.errors import WindowNotFoundError
from imbue.system_interface.shell.ownership import desktop_owner_of
from imbue.system_interface.shell.ownership import is_desktop_owned_by
from imbue.system_interface.shell.primitives import GLYPH_COUNT
from imbue.system_interface.shell.testing import TEST_NOW
from imbue.system_interface.shell.testing import read_desktops_file_in_its_released_shape
from imbue.system_interface.shell.testing import shortcut_at
from imbue.system_interface.shell.testing import shortcuts_kept_in_desktops_file
from imbue.system_interface.shell.testing import window_record
from imbue.system_interface.shell.testing import write_desktops_file
from imbue.system_interface.shell.testing import write_desktops_file_from_before_per_person_shortcuts

_WIN_1 = WindowId("win-0000000000000001")
_ALICE = ParticipantKey("user:user-alice")
# The lists two desktops held before shortcuts were a person's.
_HOME_LIST = (shortcut_at("chat", "new", 0, 0, ShortcutMode.NEW), shortcut_at("files", "open", 2, 1))
_WORK_LIST = (shortcut_at("terminal", "new", 1, 0),)


def test_the_default_desktop_is_created_once_on_the_first_read_that_may_seed(tmp_path: Path) -> None:
    store = DesktopStore(state_directory=tmp_path)
    assert store.list_desktops() == []
    assert not (tmp_path / "desktops.json").exists()
    seeded = store.ensure_default()
    assert [desktop.name for desktop in seeded] == ["Home"]
    assert seeded[0].id == "home" and seeded[0].wallpaper is None and seeded[0].windows == ()
    # A later read keeps what was written.
    stamp = (tmp_path / "desktops.json").stat().st_mtime_ns
    assert store.ensure_default() == seeded
    assert (tmp_path / "desktops.json").stat().st_mtime_ns == stamp
    assert json.loads((tmp_path / "desktops.json").read_text())["version"] == 1
    # A desktop holds no shortcuts, so making one seeds none and records none as offered (shortcuts.py does).
    assert sorted(path.name for path in tmp_path.iterdir()) == ["desktops.json"]
    assert shortcuts_kept_in_desktops_file(tmp_path) == {"home": ()}


def test_shortcut_names_are_kept_while_a_list_holds_the_shortcut_and_follow_the_app_while_it_is_registered(
    tmp_path: Path,
) -> None:
    store = DesktopStore(state_directory=tmp_path)
    docs_target = ShortcutTarget(app=AppName("docs"), launch=LaunchPathId("new"))
    files_target = ShortcutTarget(app=AppName("files"), launch=LaunchPathId("open"))
    docs = ShortcutNames(app=AppName("docs"), launch=LaunchPathId("new"), app_display_name="Docs", launch_label="New")
    files = ShortcutNames(
        app=AppName("files"), launch=LaunchPathId("open"), app_display_name="Files", launch_label="Files"
    )
    assert store.read_shortcut_names() == {}

    store.record_shortcut_names([docs, files], {docs_target, files_target})
    assert store.read_shortcut_names() == {docs_target: docs, files_target: files}

    # Docs left the app list while somebody's list still holds its shortcut: its names stay. Files' shortcut is in
    # nobody's list any more: its names go.
    store.record_shortcut_names([], {docs_target})
    assert store.read_shortcut_names() == {docs_target: docs}

    renamed = docs.model_copy_update(to_update(docs.field_ref().app_display_name, "Documents"))
    store.record_shortcut_names([renamed], {docs_target})
    assert store.read_shortcut_names() == {docs_target: renamed}
    names_file = tmp_path / SHORTCUT_NAMES_FILENAME
    stamp = names_file.stat().st_mtime_ns
    store.record_shortcut_names([renamed], {docs_target})
    assert names_file.stat().st_mtime_ns == stamp


# The list each desktop carried before shortcuts were a person's (the per-person desktop icons plan)


def _named(desktop_id: str, name: str, owner: ParticipantKey | None = None) -> Desktop:
    home = default_desktop()
    return home.model_copy_update(
        to_update(home.field_ref().id, DesktopId(desktop_id)),
        to_update(home.field_ref().name, name),
        to_update(home.field_ref().owner, owner),
    )


def _store_from_before_per_person_shortcuts(state_directory: Path) -> DesktopStore:
    """A store over the ``desktops.json`` a shell from before per-person shortcuts left: the owner's Home and Work,
    each with a list of its own."""
    write_desktops_file_from_before_per_person_shortcuts(
        state_directory, (default_desktop(), _HOME_LIST), (_named("work", "Work"), _WORK_LIST)
    )
    return DesktopStore(state_directory=state_directory)


def test_a_read_ignores_the_list_a_desktop_carried_and_writes_nothing(tmp_path: Path) -> None:
    store = _store_from_before_per_person_shortcuts(tmp_path)
    written = (tmp_path / "desktops.json").read_text()

    assert store.list_desktops() == [default_desktop(), _named("work", "Work")]
    assert store.ensure_default() == store.list_desktops()
    assert (tmp_path / "desktops.json").read_text() == written


def _rename(store: DesktopStore) -> None:
    store.update_settings("work", "Work 2", "#222222", 2)


def _set_a_wallpaper(store: DesktopStore) -> None:
    store.set_wallpaper("home", Wallpaper(kind=WallpaperKind.BUNDLED, name=WallpaperName("dunes")))


def _open_locate_and_close_a_window(store: DesktopStore) -> None:
    store.open_window("home", window_record(_WIN_1, "chat", "/"))
    store.set_window_location("home", _WIN_1, WindowPath("/?chat=agent-1"), WindowTitle("Plan"))
    store.open_window("work", window_record(WindowId("win-0000000000000002"), "files", "/"))
    store.close_window("home", _WIN_1)


def _ensure_a_pinned_window(store: DesktopStore) -> None:
    store.ensure_pinned_windows([AppPin(app=AppName("chat"), pin=Pin(path=LaunchPathValue("/")))], TEST_NOW)


def _create_a_desktop(store: DesktopStore) -> None:
    store.create_desktop("Alpha", "#111111", 1, (), None)


def _add_a_visitors_desktop(store: DesktopStore) -> None:
    store.add_desktop(_named("alice", "Alice", _ALICE))


def _reorder(store: DesktopStore) -> None:
    store.reorder_desktops([DesktopId("work"), DesktopId("home")], RequestIdentity(owner=True))


def _delete_a_desktop(store: DesktopStore) -> None:
    store.delete_desktop("home")


def _give_a_desktop_to_a_visitor(store: DesktopStore) -> None:
    store.adopt_visitor_desktops({DesktopId("work"): _ALICE})


@pytest.mark.parametrize(
    "write",
    [
        _rename,
        _set_a_wallpaper,
        _open_locate_and_close_a_window,
        _ensure_a_pinned_window,
        _create_a_desktop,
        _add_a_visitors_desktop,
        _reorder,
        _delete_a_desktop,
        _give_a_desktop_to_a_visitor,
    ],
)
def test_every_write_keeps_each_desktops_old_list_as_it_stood_and_an_empty_one_on_a_new_desktop(
    tmp_path: Path, write: Callable[[DesktopStore], None]
) -> None:
    """A shell from before per-person shortcuts refuses a desktop with no ``shortcuts``, so for one release every
    write leaves the file one it reads after a rollback, showing the lists as they stood when this shell took over."""
    store = _store_from_before_per_person_shortcuts(tmp_path)
    written = (tmp_path / "desktops.json").read_text()

    write(store)

    assert (tmp_path / "desktops.json").read_text() != written
    old_lists = {"home": _HOME_LIST, "work": _WORK_LIST}
    assert shortcuts_kept_in_desktops_file(tmp_path) == {
        str(desktop.id): old_lists.get(str(desktop.id), ()) for desktop in store.list_desktops()
    }
    # What this shell reads back is what it wrote, the lists apart.
    assert read_desktops_file_in_its_released_shape(tmp_path) == tuple(store.list_desktops())


def test_a_desktop_made_again_under_a_deleted_ones_id_carries_an_empty_list(tmp_path: Path) -> None:
    store = _store_from_before_per_person_shortcuts(tmp_path)
    store.delete_desktop("work")

    store.create_desktop("Work", "#111111", 1, (), None)

    assert shortcuts_kept_in_desktops_file(tmp_path) == {"home": _HOME_LIST, "work": ()}


def test_a_file_this_shell_started_keeps_an_empty_list_on_every_desktop(tmp_path: Path) -> None:
    store = DesktopStore(state_directory=tmp_path)
    store.ensure_default()
    store.create_desktop("Alpha", "#111111", 1, (), None)
    store.update_settings("alpha", "Alpha 2", None, None)

    assert shortcuts_kept_in_desktops_file(tmp_path) == {"home": (), "alpha": ()}


def test_the_retired_lists_are_each_persons_first_desktops_in_display_order(tmp_path: Path) -> None:
    """What the one conversion reads: the owner's under ``owner``, a visitor's under their key, and nothing of a
    person's other desktops."""
    alices_list = (shortcut_at("files", "open", 0, 0),)
    write_desktops_file_from_before_per_person_shortcuts(
        tmp_path,
        # Work stands before Home, so it is the owner's first desktop.
        (_named("work", "Work"), _WORK_LIST),
        (_named("alice", "Alice", _ALICE), alices_list),
        (default_desktop(), _HOME_LIST),
        (_named("alice-2", "Alice 2", _ALICE), _HOME_LIST),
        # A person whose first desktop held none has none, whatever their other desktops hold.
        (_named("bob", "Bob", ParticipantKey("user:user-bob")), ()),
        (_named("bob-2", "Bob 2", ParticipantKey("user:user-bob")), _WORK_LIST),
    )
    store = DesktopStore(state_directory=tmp_path)
    written = (tmp_path / "desktops.json").read_text()

    assert store.read_retired_shortcuts() == {"owner": _WORK_LIST, _ALICE: alices_list, "user:user-bob": ()}
    assert (tmp_path / "desktops.json").read_text() == written


def test_the_retired_lists_skip_what_is_not_a_shortcut_and_read_a_desktop_without_a_list_as_holding_none(
    tmp_path: Path,
) -> None:
    write_desktops_file_from_before_per_person_shortcuts(
        tmp_path, (default_desktop(), _HOME_LIST), (_named("alice", "Alice", _ALICE), _WORK_LIST)
    )
    raw = json.loads((tmp_path / "desktops.json").read_text())
    raw["desktops"][0]["shortcuts"].insert(1, {"target": {"app": "chat"}, "mode": "new"})
    del raw["desktops"][1]["shortcuts"]
    (tmp_path / "desktops.json").write_text(json.dumps(raw))

    assert DesktopStore(state_directory=tmp_path).read_retired_shortcuts() == {"owner": _HOME_LIST, _ALICE: ()}


def test_a_desktops_file_that_does_not_read_holds_nobodys_retired_list(tmp_path: Path) -> None:
    store = DesktopStore(state_directory=tmp_path)
    assert store.read_retired_shortcuts() == {}
    write_desktops_file_from_before_per_person_shortcuts(tmp_path, (default_desktop(), _HOME_LIST))
    raw = json.loads((tmp_path / "desktops.json").read_text())
    (tmp_path / "desktops.json").write_text(json.dumps({**raw, "version": 7}))
    assert store.read_retired_shortcuts() == {}


def test_pinned_windows_are_reconciled_across_every_desktop_and_written_only_on_a_change(tmp_path: Path) -> None:
    store = DesktopStore(state_directory=tmp_path)
    store.ensure_default()
    store.create_desktop("Alpha", "#111111", 1, (), None)
    pin = AppPin(app=AppName("chat"), pin=Pin(path=LaunchPathValue("/")))
    ensured = store.ensure_pinned_windows([pin], TEST_NOW)
    assert ensured.is_written is True
    assert [[str(window.app) for window in desktop.windows] for desktop in ensured.desktops] == [["chat"], ["chat"]]
    assert all(desktop.windows[0].is_pinned for desktop in ensured.desktops)
    stamp = (tmp_path / "desktops.json").stat().st_mtime_ns
    again = store.ensure_pinned_windows([pin], TEST_NOW)
    assert again.is_written is False and again.desktops == ensured.desktops
    assert (tmp_path / "desktops.json").stat().st_mtime_ns == stamp
    withdrawn = store.ensure_pinned_windows([], TEST_NOW)
    assert withdrawn.is_written is True
    assert all(desktop.windows[0].is_pinned is False for desktop in withdrawn.desktops)
    # A pinned window is born with a new desktop when the caller hands it over.
    born = store.create_desktop("Beta", "#222222", 2, (ensured.desktops[0].windows[0],), None)
    assert born.windows == (ensured.desktops[0].windows[0],)


def test_a_file_of_another_version_or_shape_is_treated_as_absent(tmp_path: Path) -> None:
    store = DesktopStore(state_directory=tmp_path)
    (tmp_path / "desktops.json").write_text(json.dumps({"version": 7, "desktops": []}))
    assert store.list_desktops() == []
    (tmp_path / "desktops.json").write_text(json.dumps({"version": 1, "desktops": [{"id": "x"}]}))
    assert store.list_desktops() == []
    assert [desktop.id for desktop in store.ensure_default()] == ["home"]


def test_a_desktop_made_again_never_wears_a_theme_its_id_left_behind(tmp_path: Path) -> None:
    store = DesktopStore(state_directory=tmp_path)
    store.ensure_default()
    store.create_desktop("Research", "#12B5A5", 4, (), None)
    store.set_default_theme(ThemeId("mac-classic"))
    store.set_theme("home", ThemeId("windows-2000"))
    store.set_theme("research", ThemeId("windows-2000"))
    # A shell from before themes deletes the desktop without knowing desktop_themes.json.
    write_desktops_file(tmp_path, *(desktop for desktop in store.list_desktops() if desktop.id != "research"))

    store.create_desktop("Research", "#12B5A5", 4, (), None)
    assert store.read_theme_choices() == ThemeChoices(
        default=ThemeId("mac-classic"), theme_by_desktop_id={DesktopId("home"): ThemeId("windows-2000")}
    )

    (tmp_path / "desktops.json").unlink()
    store.ensure_default()
    assert store.read_theme_choices() == ThemeChoices(default=ThemeId("mac-classic"), theme_by_desktop_id={})


def test_desktops_are_created_settled_and_deleted_with_the_last_one_refused(tmp_path: Path) -> None:
    store = DesktopStore(state_directory=tmp_path)
    home = store.ensure_default()[0]
    research = store.create_desktop("Research!", "#12B5A5", 4, (), None)
    assert research.id == "research" and research.windows == ()
    with pytest.raises(DesktopConflictError):
        store.create_desktop("research", "#12B5A5", 4, (), None)
    with pytest.raises(DesktopValueError):
        store.create_desktop("Bad", "red", 4, (), None)
    with pytest.raises(DesktopValueError):
        store.create_desktop("Bad", "#12B5A5", 12, (), None)
    with pytest.raises(DesktopValueError):
        slugify_desktop_name("!!!")
    settled = store.update_settings("research", "Research 2", "#222222", 2)
    assert (settled.id, settled.name, settled.color, settled.glyph) == ("research", "Research 2", "#222222", 2)
    # A rename alone keeps the colour and glyph as written (the multiplayer spec, S7).
    renamed = store.update_settings("research", "Research 3", None, None)
    assert (renamed.name, renamed.color, renamed.glyph) == ("Research 3", "#222222", 2)
    assert store.update_settings("research", "Research 2", None, None).name == "Research 2"
    papered = store.set_wallpaper("research", Wallpaper(kind=WallpaperKind.BUNDLED, name=WallpaperName("dunes")))
    assert papered.wallpaper is not None and papered.wallpaper.name == "dunes"
    assert store.set_wallpaper("research", None).wallpaper is None
    assert store.read_theme_choices() == ThemeChoices(default=None, theme_by_desktop_id={})
    assert store.set_theme("research", ThemeId("windows-2000")).name == "Research 2"
    assert store.read_theme_choices().theme_by_desktop_id == {"research": "windows-2000"}
    # desktops.json keeps the shape a shell from before themes reads; the theme lives beside it.
    read_desktops_file_in_its_released_shape(store.state_directory)
    assert store.set_default_theme(ThemeId("mac-classic")).default == "mac-classic"
    store.set_theme("research", None)
    assert store.read_theme_choices() == ThemeChoices(default=ThemeId("mac-classic"), theme_by_desktop_id={})
    with pytest.raises(DesktopNotFoundError):
        store.set_theme("nowhere", ThemeId("mac-classic"))
    assert find_desktop_by_name_or_id(store.list_desktops(), "research 2") is not None
    assert find_desktop_by_name_or_id(store.list_desktops(), "nowhere") is None

    store.set_theme("home", ThemeId("windows-2000"))
    outcome = store.delete_desktop("home")
    assert outcome.deleted.id == home.id and outcome.fallback_desktop_id == "research"
    assert store.read_theme_choices() == ThemeChoices(default=ThemeId("mac-classic"), theme_by_desktop_id={})
    with pytest.raises(LastDesktopError):
        store.delete_desktop("research")
    with pytest.raises(DesktopNotFoundError):
        store.delete_desktop("home")
    assert [desktop.id for desktop in store.list_desktops()] == ["research"]


def test_windows_are_opened_located_and_closed_idempotently(tmp_path: Path) -> None:
    store = DesktopStore(state_directory=tmp_path)
    store.ensure_default()
    opened = store.open_window("home", window_record(_WIN_1, "chat", "/"))
    assert [window.id for window in opened.windows] == [_WIN_1]
    located = store.set_window_location("home", _WIN_1, WindowPath("/?chat=agent-1"), WindowTitle("Plan"))
    assert located.is_written is True and located.desktop.windows[0].path == "/?chat=agent-1"
    again = store.set_window_location("home", _WIN_1, WindowPath("/?chat=agent-1"), WindowTitle("Plan"))
    assert again.is_written is False
    with pytest.raises(WindowNotFoundError):
        store.set_window_location("home", WindowId("win-00000000000000ff"), WindowPath("/"), WindowTitle(""))
    closed = store.close_window("home", _WIN_1)
    assert closed.is_written is True and closed.desktop.windows == ()
    assert store.close_window("home", _WIN_1).is_written is False
    with pytest.raises(DesktopNotFoundError):
        store.close_window("nowhere", _WIN_1)


def test_a_clients_active_desktop_falls_back_from_its_desktop_to_the_first(tmp_path: Path) -> None:
    store = DesktopStore(state_directory=tmp_path)
    home, alpha = store.ensure_default()[0], store.create_desktop("Alpha", "#111111", 1, (), None)
    desktops = [home, alpha]
    assert resolve_active_desktop(None, desktops) == home.id
    assert resolve_active_desktop(None, []) is None
    on_alpha = ClientRecord(id=ClientId("c1"), active_desktop=DesktopId("alpha"), last_seen=TEST_NOW)
    assert resolve_active_desktop(on_alpha, desktops) == alpha.id
    stale = ClientRecord(id=ClientId("c1"), active_desktop=DesktopId("gone"), last_seen=TEST_NOW)
    assert resolve_active_desktop(stale, desktops) == home.id
    unplaced = ClientRecord(id=ClientId("c1"), last_seen=TEST_NOW)
    assert resolve_active_desktop(unplaced, desktops) == home.id


def test_a_desktops_file_carrying_the_retired_sharing_key_still_reads(tmp_path: Path) -> None:
    store = DesktopStore(state_directory=tmp_path)
    home = store.ensure_default()[0]
    raw = json.loads((tmp_path / "desktops.json").read_text())
    raw["desktops"][0]["sharing"] = "personal"
    (tmp_path / "desktops.json").write_text(json.dumps(raw))
    assert store.list_desktops() == [home]
    store.update_settings("home", "Home", "#2f6b4f", 1)
    assert "sharing" not in json.loads((tmp_path / "desktops.json").read_text())["desktops"][0]


def test_a_desktops_file_carrying_the_retired_window_settling_key_still_reads(tmp_path: Path) -> None:
    store = DesktopStore(state_directory=tmp_path)
    store.ensure_default()
    opened = store.open_window("home", window_record(_WIN_1, "chat", "/"))
    raw = json.loads((tmp_path / "desktops.json").read_text())
    raw["desktops"][0]["windows"][0]["is_settling"] = True
    (tmp_path / "desktops.json").write_text(json.dumps(raw))
    assert store.list_desktops() == [opened]
    store.update_settings("home", "Home", "#2f6b4f", 1)
    assert "is_settling" not in json.loads((tmp_path / "desktops.json").read_text())["desktops"][0]["windows"][0]


def test_a_users_desktop_is_named_after_them_and_made_unique() -> None:
    home = default_desktop()
    assert desktop_name_for_user("Alice", "alice@example.com", [home]) == "Alice"
    assert desktop_name_for_user(None, "bob.smith@example.com", [home]) == "bob.smith"
    assert desktop_name_for_user("   ", "!!!@example.com", [home]) == FALLBACK_USER_DESKTOP_NAME
    assert desktop_name_for_user(None, None, [home]) == FALLBACK_USER_DESKTOP_NAME
    taken = [
        home,
        home.model_copy_update(
            to_update(home.field_ref().id, DesktopId("alice")), to_update(home.field_ref().name, "alice")
        ),
    ]
    assert desktop_name_for_user("Alice", "alice@example.com", taken) == "Alice 2"
    # The name is unique by id as well as by name: "Home" is taken however it is spelled.
    assert desktop_name_for_user("home!", "h@example.com", [home]) == "home! 2"


def test_the_next_glyph_is_the_first_unused_then_cycles() -> None:
    assert next_glyph_index([]) == 0
    assert next_glyph_index([0, 1, 3]) == 2
    assert next_glyph_index(list(range(GLYPH_COUNT))) == 0
    assert next_glyph_index([*range(GLYPH_COUNT), 0]) == 1


def test_the_shell_has_a_colour_for_every_glyph() -> None:
    assert len(DESKTOP_GLYPH_COLORS) == GLYPH_COUNT


def test_a_desktop_is_the_owners_with_no_key_and_its_keys_owner_otherwise() -> None:
    """ "Mine" (the multiplayer spec, section 8.1): a desktop with no owner is the workspace owner's under either of
    the owner's keys; a visitor's is the one carrying their key."""
    home = default_desktop()
    alices = home.model_copy_update(
        to_update(home.field_ref().id, DesktopId("alice")),
        to_update(home.field_ref().owner, ParticipantKey("user:user-alice")),
    )
    anonymous_owner = RequestIdentity(owner=True)
    signed_in_owner = RequestIdentity(owner=True, user_id="user-josh", email="josh@example.com")
    alice = RequestIdentity(owner=False, user_id="user-alice", email="alice@example.com")
    assert is_desktop_owned_by(home, anonymous_owner) and is_desktop_owned_by(home, signed_in_owner)
    assert not is_desktop_owned_by(home, alice)
    assert is_desktop_owned_by(alices, alice)
    assert not is_desktop_owned_by(alices, signed_in_owner) and not is_desktop_owned_by(alices, anonymous_owner)
    assert desktop_owner_of(anonymous_owner) is None and desktop_owner_of(signed_in_owner) is None
    assert desktop_owner_of(alice) == "user:user-alice"


def test_reordering_moves_the_requesters_own_desktops_and_leaves_the_others_in_place(tmp_path: Path) -> None:
    """The order route's rule (the multiplayer spec, section 8.2): the requester's desktops take the order given in
    the places their desktops held; an order naming any other desktop, or not every one of theirs, is refused."""
    store = DesktopStore(state_directory=tmp_path)
    store.ensure_default()
    store.create_desktop("Alpha", "#111111", 1, (), _ALICE)
    store.create_desktop("Beta", "#222222", 2, (), None)
    store.create_desktop("Gamma", "#333333", 3, (), None)
    owner = RequestIdentity(owner=True)
    alice = RequestIdentity(owner=False, user_id="user-alice", email="alice@example.com")
    reordered = store.reorder_desktops([DesktopId("gamma"), DesktopId("home"), DesktopId("beta")], owner)
    assert [desktop.id for desktop in reordered] == ["gamma", "alpha", "home", "beta"]
    assert [desktop.id for desktop in store.list_desktops()] == ["gamma", "alpha", "home", "beta"]
    # Alice's one desktop is already in order; nothing is rewritten.
    stamp = (tmp_path / "desktops.json").stat().st_mtime_ns
    assert [desktop.id for desktop in store.reorder_desktops([DesktopId("alpha")], alice)] == [
        "gamma",
        "alpha",
        "home",
        "beta",
    ]
    assert (tmp_path / "desktops.json").stat().st_mtime_ns == stamp
    with pytest.raises(DesktopValueError):
        store.reorder_desktops([DesktopId("home")], owner)
    with pytest.raises(DesktopValueError):
        store.reorder_desktops([DesktopId("home"), DesktopId("beta"), DesktopId("gamma"), DesktopId("alpha")], owner)
    with pytest.raises(DesktopValueError):
        store.reorder_desktops([DesktopId("home"), DesktopId("home"), DesktopId("beta")], owner)


def test_a_returning_client_keeps_its_desktop_only_when_it_last_arrived_as_the_same_user() -> None:
    alice = UserId("user-alice")
    desktop_ids = {DesktopId("home"), DesktopId("alice")}
    on_home = ClientRecord(id=ClientId("c1"), active_desktop=DesktopId("home"), last_seen=TEST_NOW, user_id=alice)
    assert desktop_kept_by_returning_client(on_home, alice, desktop_ids) == "home"
    assert desktop_kept_by_returning_client(None, alice, desktop_ids) is None
    bobs = on_home.model_copy_update(to_update(on_home.field_ref().user_id, UserId("user-bob")))
    assert desktop_kept_by_returning_client(bobs, alice, desktop_ids) is None
    anonymous = on_home.model_copy_update(to_update(on_home.field_ref().user_id, None))
    assert desktop_kept_by_returning_client(anonymous, alice, desktop_ids) is None
    gone = on_home.model_copy_update(to_update(on_home.field_ref().active_desktop, DesktopId("deleted")))
    assert desktop_kept_by_returning_client(gone, alice, desktop_ids) is None
