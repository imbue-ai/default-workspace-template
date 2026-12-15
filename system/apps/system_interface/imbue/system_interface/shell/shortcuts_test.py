"""Tests for ``ShortcutStore``: the one conversion from the lists the desktops held, the standard set a fresh
workspace's owner starts with, the reconcile with the registry over every person's list, a person with no list of
their own following the workspace owner's, and the edits of one person's list."""

import json
from collections.abc import Callable
from collections.abc import Sequence
from pathlib import Path

import pytest
from app_manifest.manifest import ShortcutMode
from app_manifest.primitives import AppName
from app_manifest.primitives import LaunchPathId
from app_manifest.registry import RegistryRow
from app_manifest.registry import read_registry
from workspace_layout.primitives import DesktopId
from workspace_layout.primitives import OWNER_PARTICIPANT_KEY
from workspace_layout.primitives import ParticipantKey
from workspace_layout.records import Desktop
from workspace_layout.records import DesktopShortcut
from workspace_layout.records import GridCell

from imbue.imbue_common.model_update import to_update
from imbue.system_interface.shell.data_types import ShortcutsChangeOutcome
from imbue.system_interface.shell.desktop_document import next_shortcut_cell
from imbue.system_interface.shell.desktop_document import seed_shortcuts
from imbue.system_interface.shell.desktop_document import with_shortcut
from imbue.system_interface.shell.desktop_document import with_shortcut_moved
from imbue.system_interface.shell.desktop_document import without_shortcut
from imbue.system_interface.shell.desktops import DesktopStore
from imbue.system_interface.shell.desktops import default_desktop
from imbue.system_interface.shell.errors import LayoutOpError
from imbue.system_interface.shell.errors import ShellStateError
from imbue.system_interface.shell.shortcuts import DEFAULT_SHORTCUTS_OFFERED_FILENAME
from imbue.system_interface.shell.shortcuts import SHORTCUTS_FILENAME
from imbue.system_interface.shell.shortcuts import ShortcutStore
from imbue.system_interface.shell.shortcuts import shortcuts_shown_for
from imbue.system_interface.shell.testing import BUILTIN_SHORTCUT_APPS_BEFORE_CHAT
from imbue.system_interface.shell.testing import BUILTIN_SHORTCUT_APPS_WITH_CHAT
from imbue.system_interface.shell.testing import builtin_chat_row_toml
from imbue.system_interface.shell.testing import builtin_registry_rows
from imbue.system_interface.shell.testing import builtin_rows_toml_before_chat
from imbue.system_interface.shell.testing import default_target_pairs
from imbue.system_interface.shell.testing import offered_targets_recorded
from imbue.system_interface.shell.testing import read_shortcuts_file
from imbue.system_interface.shell.testing import registry_row_toml
from imbue.system_interface.shell.testing import screen_row_toml
from imbue.system_interface.shell.testing import shortcut_apps_of
from imbue.system_interface.shell.testing import shortcut_at
from imbue.system_interface.shell.testing import targets_and_cells
from imbue.system_interface.shell.testing import user_key
from imbue.system_interface.shell.testing import write_desktops_file_from_before_per_person_shortcuts
from imbue.system_interface.shell.testing import write_registry
from imbue.system_interface.shell.testing import write_shortcuts_file

_OWNER = OWNER_PARTICIPANT_KEY
_ALICE = user_key("user-alice")
_BOB = user_key("user-bob")
# The lists three desktops held before shortcuts were a person's.
_HOME_LIST = (shortcut_at("chat", "new", 0, 0, ShortcutMode.NEW), shortcut_at("files", "open", 2, 1))
_WORK_LIST = (shortcut_at("terminal", "new", 1, 0),)
_ALICES_LIST = (shortcut_at("files", "open", 0, 0), shortcut_at("chat", "new", 3, 2))


def _refuse_to_seed() -> tuple[DesktopShortcut, ...]:
    raise AssertionError("the standard set was seeded where there were lists to keep")


def _named(desktop_id: str, name: str, owner: ParticipantKey | None = None) -> Desktop:
    home = default_desktop()
    return home.model_copy_update(
        to_update(home.field_ref().id, DesktopId(desktop_id)),
        to_update(home.field_ref().name, name),
        to_update(home.field_ref().owner, owner),
    )


def _write_desktops_from_before_per_person_shortcuts(state_directory: Path) -> None:
    """``desktops.json`` as a shell from before per-person shortcuts left it: the owner's Home and Work and Alice's
    two desktops, each with a list of its own, Alice's first standing between the owner's."""
    write_desktops_file_from_before_per_person_shortcuts(
        state_directory,
        (default_desktop(), _HOME_LIST),
        (_named("alice", "Alice", _ALICE), _ALICES_LIST),
        (_named("work", "Work"), _WORK_LIST),
        (_named("alice-2", "Alice 2", _ALICE), _WORK_LIST),
    )


def _write_offered_record(state_directory: Path, pairs: Sequence[tuple[str, str]]) -> str:
    """``default_shortcuts_offered.json`` recording ``pairs``, each ``(app, launch)``; answers the text written."""
    text = json.dumps({"version": 2, "targets": [{"app": app, "launch": launch} for app, launch in pairs]})
    state_directory.mkdir(parents=True, exist_ok=True)
    (state_directory / DEFAULT_SHORTCUTS_OFFERED_FILENAME).write_text(text)
    return text


def _ensure(store: ShortcutStore, seed: Callable[[], tuple[DesktopShortcut, ...]] | None) -> ShortcutsChangeOutcome:
    """Make the lists as the shell does: converted from the desktops beside the store, else from ``seed``."""
    return store.ensure_lists(DesktopStore(state_directory=store.state_directory).read_retired_shortcuts, seed)


def _store_seeded_from(state_directory: Path, rows: Sequence[RegistryRow]) -> ShortcutStore:
    """A store over a fresh workspace whose owner was seeded with the standard set of ``rows``."""
    store = ShortcutStore(state_directory=state_directory)
    assert _ensure(store, lambda: seed_shortcuts(rows)).is_written is True
    return store


def _store_where_alice_holds_the_standard_set_too(state_directory: Path, rows: Sequence[RegistryRow]) -> ShortcutStore:
    """A store over a workspace whose owner was seeded with the standard set of ``rows``, where Alice holds a list
    of her own with the same shortcuts."""
    store = _store_seeded_from(state_directory, rows)
    write_shortcuts_file(state_directory, {"owner": seed_shortcuts(rows), "user:user-alice": seed_shortcuts(rows)})
    return store


def _remove(store: ShortcutStore, person: ParticipantKey, app: str, launch: str) -> tuple[DesktopShortcut, ...]:
    return store.edit(person, lambda held: without_shortcut(held, AppName(app), LaunchPathId(launch))).shortcuts


def _move(
    store: ShortcutStore, person: ParticipantKey, app: str, launch: str, column: int, row: int
) -> tuple[DesktopShortcut, ...]:
    cell = GridCell(column=column, row=row)
    return store.edit(
        person, lambda held: with_shortcut_moved(held, AppName(app), LaunchPathId(launch), cell)
    ).shortcuts


# The one conversion from the lists the desktops held


def test_the_conversion_gives_each_person_their_first_desktops_list_and_leaves_the_offered_record(
    tmp_path: Path,
) -> None:
    """The first read after the update: the owner lands under ``owner`` with Home's list and Alice under her key with
    her first desktop's; Work's and her second desktop's are not carried over, and nothing else is written."""
    _write_desktops_from_before_per_person_shortcuts(tmp_path)
    offered_text = _write_offered_record(tmp_path, [("chat", "new"), ("files", "open"), ("terminal", "new")])
    desktops_text = (tmp_path / "desktops.json").read_text()
    store = ShortcutStore(state_directory=tmp_path)
    assert store.list_shortcuts() == {}

    outcome = _ensure(store, _refuse_to_seed)

    assert outcome.is_written is True
    assert outcome.lists == {_OWNER: _HOME_LIST, _ALICE: _ALICES_LIST}
    assert read_shortcuts_file(tmp_path) == {"owner": _HOME_LIST, "user:user-alice": _ALICES_LIST}
    assert store.list_shortcuts() == outcome.lists
    assert (tmp_path / DEFAULT_SHORTCUTS_OFFERED_FILENAME).read_text() == offered_text
    assert (tmp_path / "desktops.json").read_text() == desktops_text


def test_the_conversion_needs_no_registry(tmp_path: Path) -> None:
    """A read of the desktops before the registry has been read converts all the same: there is nothing to seed."""
    _write_desktops_from_before_per_person_shortcuts(tmp_path)

    outcome = _ensure(ShortcutStore(state_directory=tmp_path), None)

    assert outcome.is_written is True and outcome.lists == {_OWNER: _HOME_LIST, _ALICE: _ALICES_LIST}
    assert not (tmp_path / DEFAULT_SHORTCUTS_OFFERED_FILENAME).exists()


def test_a_person_whose_first_desktop_held_no_shortcut_is_converted_to_an_empty_list_not_the_standard_set(
    tmp_path: Path,
) -> None:
    write_desktops_file_from_before_per_person_shortcuts(
        tmp_path, (default_desktop(), ()), (_named("work", "Work"), _WORK_LIST)
    )

    outcome = _ensure(ShortcutStore(state_directory=tmp_path), _refuse_to_seed)

    assert outcome.is_written is True and outcome.lists == {_OWNER: ()}
    assert read_shortcuts_file(tmp_path) == {"owner": ()}


def test_the_conversion_runs_once_and_the_per_person_record_wins_from_then_on(tmp_path: Path) -> None:
    """After a rollback and a second update the lists stand as this shell left them: whatever the older shell did to
    its desktops' lists meanwhile is not read again."""
    _write_desktops_from_before_per_person_shortcuts(tmp_path)
    store = ShortcutStore(state_directory=tmp_path)
    _ensure(store, _refuse_to_seed)
    kept = _remove(store, _OWNER, "files", "open")
    stamp = (tmp_path / SHORTCUTS_FILENAME).stat().st_mtime_ns
    # The rolled-back shell rearranges its desktops' lists.
    write_desktops_file_from_before_per_person_shortcuts(
        tmp_path, (default_desktop(), _WORK_LIST), (_named("alice", "Alice", _ALICE), ())
    )

    again = _ensure(store, _refuse_to_seed)

    assert again.is_written is False
    assert again.lists == {_OWNER: kept, _ALICE: _ALICES_LIST}
    assert (tmp_path / SHORTCUTS_FILENAME).stat().st_mtime_ns == stamp


def _delete_file(path: Path) -> None:
    path.unlink()


def _set_another_version(path: Path) -> None:
    raw = json.loads(path.read_text())
    raw["version"] = 2
    path.write_text(json.dumps(raw))


def _add_an_unknown_key(path: Path) -> None:
    raw = json.loads(path.read_text())
    raw["unknown_key"] = True
    path.write_text(json.dumps(raw))


def _write_what_is_not_json(path: Path) -> None:
    path.write_text("not json")


_SPOILS = [_delete_file, _set_another_version, _add_an_unknown_key, _write_what_is_not_json]


@pytest.mark.parametrize("spoil_shortcuts_file", _SPOILS)
def test_a_state_directory_with_no_readable_per_person_record_converts_as_a_first_update_does(
    tmp_path: Path, spoil_shortcuts_file: Callable[[Path], None]
) -> None:
    _write_desktops_from_before_per_person_shortcuts(tmp_path)
    store = ShortcutStore(state_directory=tmp_path)
    _ensure(store, _refuse_to_seed)
    _remove(store, _OWNER, "files", "open")
    spoil_shortcuts_file(tmp_path / SHORTCUTS_FILENAME)
    assert store.list_shortcuts() == {}

    outcome = _ensure(store, _refuse_to_seed)

    assert outcome.is_written is True
    assert read_shortcuts_file(tmp_path) == {"owner": _HOME_LIST, "user:user-alice": _ALICES_LIST}


# The standard set a fresh workspace's owner starts with


def test_a_fresh_workspaces_owner_starts_with_the_standard_set_and_the_offered_record_starts_from_it(
    tmp_path: Path,
) -> None:
    _, with_chat = builtin_registry_rows(tmp_path / "registry")
    state_directory = tmp_path / "state"
    store = ShortcutStore(state_directory=state_directory)

    outcome = _ensure(store, lambda: seed_shortcuts(with_chat))

    assert outcome.is_written is True
    assert outcome.lists == {_OWNER: seed_shortcuts(with_chat)}
    assert shortcut_apps_of(outcome.lists[_OWNER]) == BUILTIN_SHORTCUT_APPS_WITH_CHAT
    assert read_shortcuts_file(state_directory) == {"owner": seed_shortcuts(with_chat)}
    assert offered_targets_recorded(state_directory) == default_target_pairs(with_chat)
    # A later read keeps what was written, whatever it would seed.
    assert _ensure(store, _refuse_to_seed) == ShortcutsChangeOutcome(lists=outcome.lists, is_written=False)


def test_nothing_is_seeded_while_the_registry_has_not_been_read(tmp_path: Path) -> None:
    state_directory = tmp_path / "state"
    store = ShortcutStore(state_directory=state_directory)

    outcome = _ensure(store, None)

    assert outcome == ShortcutsChangeOutcome(lists={}, is_written=False)
    assert store.list_shortcuts() == {}
    assert not state_directory.exists()


@pytest.mark.parametrize("spoil_shortcuts_file", _SPOILS)
def test_seeding_where_no_list_stands_starts_the_offered_record_over(
    tmp_path: Path, spoil_shortcuts_file: Callable[[Path], None]
) -> None:
    """A shortcuts.json read as absent, with no desktop to convert from, is seeded over before the chat registers:
    the record left from the lists it replaced no longer names the chat as offered, so the chat still reaches the
    new list."""
    before_chat, with_chat = builtin_registry_rows(tmp_path / "registry")
    state_directory = tmp_path / "state"
    store = _store_seeded_from(state_directory, before_chat)
    store.reconcile_with(with_chat)
    assert offered_targets_recorded(state_directory) == default_target_pairs(with_chat)
    spoil_shortcuts_file(state_directory / SHORTCUTS_FILENAME)

    seeded = _ensure(store, lambda: seed_shortcuts(before_chat))

    assert seeded.lists == {_OWNER: seed_shortcuts(before_chat)}
    assert offered_targets_recorded(state_directory) == default_target_pairs(before_chat)
    offered = store.reconcile_with(with_chat)
    assert offered.is_written is True
    assert offered.lists[_OWNER] == seed_shortcuts(with_chat)


def test_the_standard_set_is_not_written_when_its_offered_record_cannot_be(tmp_path: Path) -> None:
    """The record starts over before shortcuts.json is written, so the record of replaced lists never stays beside
    new ones."""
    store = ShortcutStore(state_directory=tmp_path)
    # A directory where the offered record goes makes every write of it fail.
    (tmp_path / DEFAULT_SHORTCUTS_OFFERED_FILENAME).mkdir()

    with pytest.raises(ShellStateError):
        _ensure(store, lambda: _HOME_LIST)

    assert not (tmp_path / SHORTCUTS_FILENAME).exists()


def test_a_shortcuts_file_of_another_version_or_shape_lists_nobody(tmp_path: Path) -> None:
    store = ShortcutStore(state_directory=tmp_path)
    (tmp_path / SHORTCUTS_FILENAME).write_text(json.dumps({"version": 7, "people": {}}))
    assert store.list_shortcuts() == {}
    (tmp_path / SHORTCUTS_FILENAME).write_text(json.dumps({"version": 1, "people": {"owner": [{"mode": "new"}]}}))
    assert store.list_shortcuts() == {}
    write_shortcuts_file(tmp_path, {"owner": _HOME_LIST, "user:user-alice": ()})
    assert store.list_shortcuts() == {_OWNER: _HOME_LIST, _ALICE: ()}


# The reconcile with the registry, over every person's list (desktop plan section 3.2)


def test_a_late_apps_default_shortcut_is_offered_once_to_every_list_and_a_removal_sticks(tmp_path: Path) -> None:
    before_chat, with_chat = builtin_registry_rows(tmp_path / "registry")
    state_directory = tmp_path / "state"
    store = _store_seeded_from(state_directory, before_chat)
    # Alice's first edit starts her own list.
    rearranged = _move(store, _ALICE, "files", "new", 0, 3)
    assert store.reconcile_with(before_chat).is_written is False

    offered = store.reconcile_with(with_chat)

    assert offered.is_written is True
    # The owner's list was untouched, so it reads as if the chat had registered first; Alice's keeps its arrangement.
    assert offered.lists[_OWNER] == seed_shortcuts(with_chat)
    alices = offered.lists[_ALICE]
    assert alices[:-1] == rearranged
    assert (shortcut_apps_of(alices)[-1], alices[-1].cell) == ("chat", next_shortcut_cell(rearranged))
    assert store.list_shortcuts() == offered.lists
    assert offered_targets_recorded(state_directory) == default_target_pairs(with_chat)
    stamp = (state_directory / SHORTCUTS_FILENAME).stat().st_mtime_ns
    assert store.reconcile_with(with_chat).is_written is False
    assert (state_directory / SHORTCUTS_FILENAME).stat().st_mtime_ns == stamp

    # A shortcut a person removes stays removed while its app stays registered, and stays in everybody else's list.
    _remove(store, _OWNER, "chat", "root")
    assert store.reconcile_with(with_chat).is_written is False
    assert "chat" not in shortcut_apps_of(store.list_shortcuts()[_OWNER])
    assert "chat" in shortcut_apps_of(store.list_shortcuts()[_ALICE])


def test_a_workspaces_own_apps_are_added_once_to_every_list_and_a_removal_sticks(tmp_path: Path) -> None:
    """A workspace whose lists were made before its user-built apps had shortcuts: each app a program runs is added
    once to every person's list, a preview frame is not, and a shortcut a person then removes stays removed."""
    _, with_chat = builtin_registry_rows(tmp_path / "registry")
    with_own_apps = read_registry(
        write_registry(
            tmp_path / "registry" / "with_own_apps.toml",
            *builtin_rows_toml_before_chat(),
            builtin_chat_row_toml(),
            registry_row_toml("notes", "http://localhost:8100", program="notes"),
            # An app from before manifests: registered with ``--name --icon-file --program``, no display name.
            registry_row_toml("recipes", "http://localhost:8200", program="recipes"),
            registry_row_toml("preview-1", "http://localhost:8300", display_name="Notes (preview)"),
        )
    )
    state_directory = tmp_path / "state"
    store = _store_where_alice_holds_the_standard_set_too(state_directory, with_chat)

    offered = store.reconcile_with(with_own_apps)

    assert offered.is_written is True
    assert set(offered.lists) == {_OWNER, _ALICE}
    for shortcuts in offered.lists.values():
        assert shortcut_apps_of(shortcuts) == (*BUILTIN_SHORTCUT_APPS_WITH_CHAT, "notes", "recipes")
    assert offered_targets_recorded(state_directory) == default_target_pairs(with_own_apps)

    _remove(store, _OWNER, "notes", "open")
    assert store.reconcile_with(with_own_apps).is_written is False
    assert "notes" not in shortcut_apps_of(store.list_shortcuts()[_OWNER])


def test_a_workspace_updated_off_the_browser_app_trades_its_browser_shortcut_for_the_screens(tmp_path: Path) -> None:
    """A workspace that ran the browser app, as the update to the Screen leaves it: lists arranged by hand holding
    the browser's shortcut, the Screen's one shortcut already added, and a record of apps. The browser's shortcut goes,
    the Screen's Browser shortcut lands at the next free cell, nothing else moves or is added (the chat counts as
    offered though the list holds a shortcut of another launch path of it), and the record is rewritten as targets."""
    rows = read_registry(
        write_registry(
            tmp_path / "registry" / "apps.toml",
            builtin_chat_row_toml(),
            registry_row_toml(
                "files",
                "http://localhost:7000",
                program="files",
                launcher_rank=20,
                default_shortcuts=[("new", "new")],
                launch_paths=[("new", "Files", "/")],
            ),
            screen_row_toml([("screen", "focus"), ("browser", "focus")]),
            registry_row_toml("notes", "http://localhost:8100", program="notes"),
        )
    )
    state_directory = tmp_path / "state"
    arranged = (
        shortcut_at("chat", "new", 0, 0),
        shortcut_at("browser", "new", 0, 1),
        shortcut_at("files", "new", 0, 2),
        shortcut_at("notes", "open", 1, 0),
        shortcut_at("screen", "screen", 2, 1),
    )
    write_shortcuts_file(state_directory, {"owner": arranged, "user:user-alice": arranged})
    (state_directory / DEFAULT_SHORTCUTS_OFFERED_FILENAME).write_text(
        json.dumps({"version": 1, "apps": ["browser", "chat", "files", "notes", "screen"]})
    )
    store = ShortcutStore(state_directory=state_directory)

    reconciled = store.reconcile_with(rows)

    assert reconciled.is_written is True
    assert set(reconciled.lists) == {_OWNER, _ALICE}
    for shortcuts in reconciled.lists.values():
        assert targets_and_cells(shortcuts) == [
            ("chat", "new", 0, 0),
            ("files", "new", 0, 2),
            ("notes", "open", 1, 0),
            ("screen", "screen", 2, 1),
            ("screen", "browser", 2, 0),
        ]
    assert offered_targets_recorded(state_directory) == default_target_pairs(rows)
    assert read_shortcuts_file(state_directory) == {str(person): held for person, held in reconciled.lists.items()}
    stamp = (state_directory / SHORTCUTS_FILENAME).stat().st_mtime_ns
    assert store.reconcile_with(rows).is_written is False
    assert (state_directory / SHORTCUTS_FILENAME).stat().st_mtime_ns == stamp


def _rows_without_files(directory: Path) -> list[RegistryRow]:
    return read_registry(
        write_registry(
            directory / "without_files.toml",
            *(row for row in builtin_rows_toml_before_chat() if 'name = "files"' not in row),
            builtin_chat_row_toml(),
        )
    )


def test_an_app_that_leaves_the_registry_loses_its_shortcuts_in_every_list_and_is_offered_them_again_when_it_returns(
    tmp_path: Path,
) -> None:
    _, with_chat = builtin_registry_rows(tmp_path / "registry")
    without_files = _rows_without_files(tmp_path / "registry")
    state_directory = tmp_path / "state"
    store = _store_where_alice_holds_the_standard_set_too(state_directory, with_chat)

    dropped = store.reconcile_with(without_files)

    assert dropped.is_written is True
    assert set(dropped.lists) == {_OWNER, _ALICE}
    for shortcuts in dropped.lists.values():
        assert "files" not in shortcut_apps_of(shortcuts)
    assert ("files", "new") not in offered_targets_recorded(state_directory)
    assert store.reconcile_with(without_files).is_written is False

    returned = store.reconcile_with(with_chat)

    assert returned.is_written is True
    for person, before in dropped.lists.items():
        after = returned.lists[person]
        assert after[:-1] == before
        assert (shortcut_apps_of(after)[-1], after[-1].cell) == ("files", next_shortcut_cell(before))
    assert offered_targets_recorded(state_directory) == default_target_pairs(with_chat)


def test_an_app_that_returns_reaches_a_person_who_had_removed_its_shortcut_while_another_kept_it(
    tmp_path: Path,
) -> None:
    """The record is the workspace's, not a person's: a shortcut that was dropped from anybody's list is offered to
    everybody when its app registers again."""
    _, with_chat = builtin_registry_rows(tmp_path / "registry")
    without_files = _rows_without_files(tmp_path / "registry")
    store = _store_where_alice_holds_the_standard_set_too(tmp_path / "state", with_chat)
    _remove(store, _OWNER, "files", "new")

    store.reconcile_with(without_files)
    returned = store.reconcile_with(with_chat)

    assert "files" in shortcut_apps_of(returned.lists[_OWNER])
    assert "files" in shortcut_apps_of(returned.lists[_ALICE])


def test_an_app_that_returns_is_offered_only_the_shortcuts_it_lost_not_one_the_person_removed(tmp_path: Path) -> None:
    with_screen = read_registry(
        write_registry(
            tmp_path / "registry" / "apps.toml",
            builtin_chat_row_toml(),
            screen_row_toml([("screen", "focus"), ("browser", "focus")]),
        )
    )
    without_screen = read_registry(write_registry(tmp_path / "registry" / "chat_only.toml", builtin_chat_row_toml()))
    state_directory = tmp_path / "state"
    store = _store_seeded_from(state_directory, with_screen)
    _remove(store, _OWNER, "screen", "browser")

    assert store.reconcile_with(without_screen).is_written is True
    returned = store.reconcile_with(with_screen).lists[_OWNER]

    assert [(app, launch) for app, launch, _, _ in targets_and_cells(returned)] == [
        ("chat", "root"),
        ("screen", "screen"),
    ]
    assert offered_targets_recorded(state_directory) == default_target_pairs(with_screen)


def test_a_registry_with_no_rows_drops_no_shortcut(tmp_path: Path) -> None:
    """An empty read is a registry nothing has registered in yet (or one that was removed), never every app retired."""
    _, with_chat = builtin_registry_rows(tmp_path / "registry")
    state_directory = tmp_path / "state"
    store = _store_where_alice_holds_the_standard_set_too(state_directory, with_chat)
    seeded = store.list_shortcuts()
    assert set(seeded) == {_OWNER, _ALICE}
    store.reconcile_with(with_chat)
    recorded = offered_targets_recorded(state_directory)

    outcome = store.reconcile_with([])

    assert outcome.is_written is False
    assert store.list_shortcuts() == seeded
    assert offered_targets_recorded(state_directory) == recorded
    # With no record either, it writes none, so the next reconcile with rows counts the lists' apps as offered.
    offered_path = state_directory / DEFAULT_SHORTCUTS_OFFERED_FILENAME
    offered_path.unlink()
    store.reconcile_with([])
    assert not offered_path.exists()
    assert store.reconcile_with(with_chat).is_written is False
    assert offered_targets_recorded(state_directory) == recorded


@pytest.mark.parametrize(
    "offered_record_text",
    [None, '{"version": 3, "targets": []}', '{"version": 2, "apps": []}', '{"version": 1}', "not json"],
)
def test_lists_with_no_usable_offered_record_count_their_shortcuts_as_offered(
    tmp_path: Path, offered_record_text: str | None
) -> None:
    """A workspace whose lists were seeded before the chat registered, beside no record or one this shell cannot
    read: the chat is added once, as if registered first, and the record is written. An app with a shortcut in
    somebody's list counts as offered to everybody, so a person who removed Files is not handed it back."""
    before_chat, with_chat = builtin_registry_rows(tmp_path / "registry")
    state_directory = tmp_path / "state"
    without_files = without_shortcut(seed_shortcuts(before_chat), AppName("files"), LaunchPathId("new"))
    write_shortcuts_file(state_directory, {"owner": seed_shortcuts(before_chat), "user:user-alice": without_files})
    if offered_record_text is not None:
        (state_directory / DEFAULT_SHORTCUTS_OFFERED_FILENAME).write_text(offered_record_text)
    store = ShortcutStore(state_directory=state_directory)

    offered = store.reconcile_with(with_chat)

    assert offered.is_written is True
    assert shortcut_apps_of(offered.lists[_OWNER]) == BUILTIN_SHORTCUT_APPS_WITH_CHAT
    assert shortcut_apps_of(offered.lists[_ALICE]) == (
        *(app for app in BUILTIN_SHORTCUT_APPS_BEFORE_CHAT if app != "files"),
        "chat",
    )
    assert offered_targets_recorded(state_directory) == default_target_pairs(with_chat)


def test_with_no_list_nothing_is_offered_or_recorded(tmp_path: Path) -> None:
    _, with_chat = builtin_registry_rows(tmp_path / "registry")
    store = ShortcutStore(state_directory=tmp_path / "state")

    outcome = store.reconcile_with(with_chat)

    assert outcome == ShortcutsChangeOutcome(lists={}, is_written=False)
    assert not (tmp_path / "state").exists()


# A person with no list of their own, who is shown the workspace owner's


def test_a_person_with_no_list_follows_the_owners_until_their_first_edit_and_the_two_are_independent_from_then_on(
    tmp_path: Path,
) -> None:
    before_chat, with_chat = builtin_registry_rows(tmp_path / "registry")
    state_directory = tmp_path / "state"
    store = _store_seeded_from(state_directory, before_chat)
    # The owner took the files' shortcut off and moved the terminal's before Alice first looked.
    _remove(store, _OWNER, "files", "new")
    owners = _move(store, _OWNER, "terminal", "new", 5, 2)

    # She is shown the owner's list as it stands, and none is written for her.
    assert shortcuts_shown_for(store.list_shortcuts(), _ALICE) == owners
    assert read_shortcuts_file(state_directory) == {"owner": owners}

    # She follows what becomes of it: a shortcut the owner takes off, and a late app's default shortcut.
    owners = _remove(store, _OWNER, "browser", "new")
    assert shortcuts_shown_for(store.list_shortcuts(), _ALICE) == owners
    offered = store.reconcile_with(with_chat)
    assert offered.is_written is True and set(offered.lists) == {_OWNER}
    owners = offered.lists[_OWNER]
    assert shortcut_apps_of(owners)[-1] == "chat"
    assert shortcuts_shown_for(store.list_shortcuts(), _ALICE) == owners
    assert read_shortcuts_file(state_directory) == {"owner": owners}

    # Her first edit that changes something starts her list from the owner's as it then stands, and leaves the
    # owner's alone.
    alices = _remove(store, _ALICE, "terminal", "new")
    assert alices == without_shortcut(owners, AppName("terminal"), LaunchPathId("new"))
    assert read_shortcuts_file(state_directory) == {"owner": owners, "user:user-alice": alices}
    # Nothing the owner removed comes back for her: the workspace already records it as offered.
    assert store.reconcile_with(with_chat).is_written is False

    # From then on the owner's changes no longer reach her.
    owners_later = _remove(store, _OWNER, "chat", "root")
    assert store.list_shortcuts() == {_OWNER: owners_later, _ALICE: alices}
    assert shortcuts_shown_for(store.list_shortcuts(), _ALICE) == alices
    assert "chat" in shortcut_apps_of(alices) and "chat" not in shortcut_apps_of(owners_later)
    assert "terminal" in shortcut_apps_of(owners_later) and "terminal" not in shortcut_apps_of(alices)


def test_a_person_with_a_list_keeps_it_whatever_the_owners_holds_now(tmp_path: Path) -> None:
    write_shortcuts_file(tmp_path, {"owner": _HOME_LIST, "user:user-alice": _ALICES_LIST, "user:user-bob": ()})
    store = ShortcutStore(state_directory=tmp_path)

    _remove(store, _OWNER, "files", "open")
    owners = _move(store, _OWNER, "chat", "new", 4, 4)

    lists = store.list_shortcuts()
    assert lists == {_OWNER: owners, _ALICE: _ALICES_LIST, _BOB: ()}
    assert owners != _HOME_LIST
    assert shortcuts_shown_for(lists, _ALICE) == _ALICES_LIST
    # A person who took every shortcut off has a list too, and is not handed the owner's again: their next edit
    # starts from their empty list.
    assert shortcuts_shown_for(lists, _BOB) == ()
    stamp = (tmp_path / SHORTCUTS_FILENAME).stat().st_mtime_ns
    unchanged = store.edit(_BOB, lambda held: without_shortcut(held, AppName("chat"), LaunchPathId("new")))
    assert unchanged.is_written is False and unchanged.shortcuts == ()
    assert (tmp_path / SHORTCUTS_FILENAME).stat().st_mtime_ns == stamp
    added = store.edit(_BOB, lambda held: with_shortcut(held, shortcut_at("terminal", "new", 1, 1)))
    assert added.shortcuts == (shortcut_at("terminal", "new", 1, 1),)
    assert store.list_shortcuts() == {_OWNER: owners, _ALICE: _ALICES_LIST, _BOB: added.shortcuts}


def test_a_backdrop_draws_its_owners_list_or_the_workspace_owners_for_an_owner_with_none() -> None:
    lists = {_OWNER: _HOME_LIST, _ALICE: _ALICES_LIST, _BOB: ()}
    assert shortcuts_shown_for(lists, _OWNER) == _HOME_LIST
    assert shortcuts_shown_for(lists, _ALICE) == _ALICES_LIST
    # An emptied list is a list: its owner sees no shortcuts, not the workspace owner's.
    assert shortcuts_shown_for(lists, _BOB) == ()
    # A person with none on file (a visiting agent that created a desktop, a visiting user who has edited nothing).
    assert shortcuts_shown_for(lists, ParticipantKey("agent:agent-1")) == _HOME_LIST
    assert shortcuts_shown_for(lists, user_key("user-carol")) == _HOME_LIST
    assert shortcuts_shown_for({}, _ALICE) == ()


# The edits of one person's list


def test_a_persons_shortcuts_are_set_moved_and_removed(tmp_path: Path) -> None:
    write_shortcuts_file(tmp_path, {"owner": (shortcut_at("chat", "new", 0, 0, ShortcutMode.NEW),)})
    store = ShortcutStore(state_directory=tmp_path)

    added = store.edit(_OWNER, lambda held: with_shortcut(held, shortcut_at("files", "open", 0, 1)))
    assert added.is_written is True and shortcut_apps_of(added.shortcuts) == ("chat", "files")
    moved = _move(store, _OWNER, "files", "open", 0, 0)
    assert {str(shortcut.target.app): shortcut.cell for shortcut in moved} == {
        "files": GridCell(column=0, row=0),
        "chat": GridCell(column=0, row=1),
    }
    assert shortcut_apps_of(_remove(store, _OWNER, "chat", "new")) == ("files",)
    assert read_shortcuts_file(tmp_path) == {"owner": (shortcut_at("files", "open", 0, 0),)}


def test_an_edit_that_changes_nothing_writes_nothing(tmp_path: Path) -> None:
    write_shortcuts_file(tmp_path, {"owner": _HOME_LIST})
    store = ShortcutStore(state_directory=tmp_path)
    stamp = (tmp_path / SHORTCUTS_FILENAME).stat().st_mtime_ns

    unmoved = store.edit(
        _OWNER, lambda held: with_shortcut_moved(held, AppName("nope"), LaunchPathId("new"), GridCell(column=3, row=3))
    )
    unremoved = store.edit(_OWNER, lambda held: without_shortcut(held, AppName("nope"), LaunchPathId("new")))
    reset = store.edit(_OWNER, lambda held: with_shortcut(held, _HOME_LIST[0]))

    assert (unmoved.is_written, unremoved.is_written, reset.is_written) == (False, False, False)
    assert unmoved.shortcuts == unremoved.shortcuts == reset.shortcuts == _HOME_LIST
    assert (tmp_path / SHORTCUTS_FILENAME).stat().st_mtime_ns == stamp


def test_a_person_with_no_list_is_edited_from_a_copy_of_the_owners_which_stays_as_it_was(tmp_path: Path) -> None:
    """Their backdrop was drawing the owner's list, so the edit starts from it, and from then on they hold their
    own."""
    write_shortcuts_file(tmp_path, {"owner": _HOME_LIST})
    store = ShortcutStore(state_directory=tmp_path)

    edited = store.edit(_ALICE, lambda held: without_shortcut(held, AppName("chat"), LaunchPathId("new")))

    assert edited.is_written is True
    assert edited.shortcuts == (shortcut_at("files", "open", 2, 1),)
    assert store.list_shortcuts() == {_OWNER: _HOME_LIST, _ALICE: edited.shortcuts}
    # An edit that changes nothing gives a person without a list none: they go on following the owner's.
    kept = store.edit(_BOB, lambda held: without_shortcut(held, AppName("nope"), LaunchPathId("new")))
    assert kept.is_written is False and kept.shortcuts == _HOME_LIST
    assert store.list_shortcuts() == {_OWNER: _HOME_LIST, _ALICE: edited.shortcuts}


@pytest.mark.parametrize("person", [_OWNER, _ALICE])
def test_an_edit_is_refused_while_no_list_stands(tmp_path: Path, person: ParticipantKey) -> None:
    """A fresh workspace whose registry has not been read: there is no owner's list for anybody's edit to start
    from, so nobody is given one."""
    store = ShortcutStore(state_directory=tmp_path / "state")

    with pytest.raises(LayoutOpError, match="no shortcuts to edit yet"):
        store.edit(person, lambda held: with_shortcut(held, _HOME_LIST[0]))

    assert store.list_shortcuts() == {}
    assert not (tmp_path / "state").exists()
