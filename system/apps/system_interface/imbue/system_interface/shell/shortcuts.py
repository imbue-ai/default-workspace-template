"""Shortcuts: one list per person (the per-person desktop icons plan), stored in ``shortcuts.json``, and the default
shortcuts offered to them (desktop contracts.md section 4.1a), in ``default_shortcuts_offered.json``.

A person's list is drawn on every desktop they own. The workspace owner's is kept under the ``owner`` key whichever
of their two keys they arrive under; anyone else's under their own key.
"""

from collections.abc import Callable
from collections.abc import Mapping
from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from pathlib import Path
from typing import Final

from app_manifest.registry import RegistryRow
from loguru import logger
from pydantic import Field
from workspace_layout.primitives import OWNER_PARTICIPANT_KEY
from workspace_layout.primitives import ParticipantKey
from workspace_layout.records import DesktopShortcut
from workspace_layout.records import ShortcutTarget

from imbue.imbue_common.mutable_model import MutableModel
from imbue.imbue_common.pure import pure
from imbue.system_interface.shell.data_types import AppsOfferedDocument
from imbue.system_interface.shell.data_types import DefaultShortcutsOfferedDocument
from imbue.system_interface.shell.data_types import ShortcutsChangeOutcome
from imbue.system_interface.shell.data_types import ShortcutsDocument
from imbue.system_interface.shell.data_types import ShortcutsEditOutcome
from imbue.system_interface.shell.desktop_document import default_shortcut_targets
from imbue.system_interface.shell.desktop_document import first_default_shortcut_targets
from imbue.system_interface.shell.desktop_document import shortcut_targets_on
from imbue.system_interface.shell.desktop_document import with_default_shortcuts_offered
from imbue.system_interface.shell.desktop_document import without_shortcuts_of_unregistered_apps
from imbue.system_interface.shell.errors import LayoutOpError
from imbue.system_interface.shell.state_files import STATE_FILES_LOCK
from imbue.system_interface.shell.state_files import parse_versioned_document
from imbue.system_interface.shell.state_files import read_json_object
from imbue.system_interface.shell.state_files import write_json_atomic

SHORTCUTS_FILENAME: Final[str] = "shortcuts.json"
SHORTCUTS_FILE_VERSION: Final[int] = 1
# The default shortcuts the shell has offered (desktop plan section 3.2).
DEFAULT_SHORTCUTS_OFFERED_FILENAME: Final[str] = "default_shortcuts_offered.json"
DEFAULT_SHORTCUTS_OFFERED_FILE_VERSION: Final[int] = 2
# The record's version while it named apps (``AppsOfferedDocument``).
_APPS_OFFERED_FILE_VERSION: Final[int] = 1

ShortcutLists = dict[ParticipantKey, tuple[DesktopShortcut, ...]]


def _target_sort_key(target: ShortcutTarget) -> tuple[str, str]:
    return (str(target.app), str(target.launch))


@pure
def _offered_without_a_record(
    lists: Mapping[ParticipantKey, Sequence[DesktopShortcut]], rows: Sequence[RegistryRow]
) -> frozenset[ShortcutTarget]:
    """What counts as offered when no record can be read: the first default shortcut of every app with a shortcut in
    some person's list, as a record of apps would have said."""
    return first_default_shortcut_targets(
        rows, frozenset(target.app for target in shortcut_targets_on(lists.values()))
    )


@pure
def shortcuts_shown_for(
    lists: Mapping[ParticipantKey, tuple[DesktopShortcut, ...]], person: ParticipantKey
) -> tuple[DesktopShortcut, ...]:
    """The shortcuts a person's backdrop draws: their own list, or the workspace owner's while they have none on
    file (a desktop a visiting agent created, a person who has not arrived yet)."""
    own = lists.get(person)
    return own if own is not None else lists.get(OWNER_PARTICIPANT_KEY, ())


class ShortcutStore(MutableModel):
    """Reads and writes ``shortcuts.json`` and ``default_shortcuts_offered.json`` under the shell's state lock."""

    state_directory: Path = Field(frozen=True, description="The shell's state directory")

    def _path(self) -> Path:
        return self.state_directory / SHORTCUTS_FILENAME

    def _read_unlocked(self) -> ShortcutLists | None:
        """Every person's list, or None when the file is absent, unreadable, or of another version (logged)."""
        document = parse_versioned_document(
            read_json_object(self._path()), ShortcutsDocument, SHORTCUTS_FILE_VERSION, self._path()
        )
        return dict(document.people) if document is not None else None

    def _write_unlocked(self, lists: Mapping[ParticipantKey, tuple[DesktopShortcut, ...]]) -> None:
        document = ShortcutsDocument(version=SHORTCUTS_FILE_VERSION, people=dict(lists))
        write_json_atomic(self._path(), document.model_dump(mode="json"))

    def _offered_path(self) -> Path:
        return self.state_directory / DEFAULT_SHORTCUTS_OFFERED_FILENAME

    def _read_offered_unlocked(self, rows: Sequence[RegistryRow]) -> frozenset[ShortcutTarget] | None:
        """The targets recorded as offered, or None when the file is absent, unreadable, or of another version
        (logged). A record of apps, written while an app had one default shortcut, offered each app's first one; it is
        rewritten as those targets once there are rows to read them from, and reads as None until then."""
        raw = read_json_object(self._offered_path())
        if raw is not None and raw.get("version") == _APPS_OFFERED_FILE_VERSION:
            legacy = parse_versioned_document(
                raw, AppsOfferedDocument, _APPS_OFFERED_FILE_VERSION, self._offered_path()
            )
            if legacy is None or not rows:
                return None
            targets = first_default_shortcut_targets(rows, frozenset(legacy.apps))
            self._write_offered_unlocked(targets)
            return targets
        document = parse_versioned_document(
            raw, DefaultShortcutsOfferedDocument, DEFAULT_SHORTCUTS_OFFERED_FILE_VERSION, self._offered_path()
        )
        return frozenset(document.targets) if document is not None else None

    def _write_offered_unlocked(self, targets: AbstractSet[ShortcutTarget]) -> None:
        ordered: list[ShortcutTarget] = sorted(targets, key=_target_sort_key)
        document = DefaultShortcutsOfferedDocument(
            version=DEFAULT_SHORTCUTS_OFFERED_FILE_VERSION, targets=tuple(ordered)
        )
        write_json_atomic(self._offered_path(), document.model_dump(mode="json"))

    def list_shortcuts(self) -> ShortcutLists:
        """Every person's list; an absent or unreadable file lists none (``ensure_lists`` makes them)."""
        with STATE_FILES_LOCK:
            lists = self._read_unlocked()
        return lists if lists is not None else {}

    def ensure_lists(
        self,
        # The list each person held before shortcuts were a person's: their first desktop's, by person. Read only
        # when there is no file yet.
        read_converted: Callable[[], Mapping[ParticipantKey, tuple[DesktopShortcut, ...]]],
        # The standard set, for a workspace with nothing to convert; None while the registry has not been read, when
        # there is nothing to seed from yet.
        seed: Callable[[], tuple[DesktopShortcut, ...]] | None,
    ) -> ShortcutsChangeOutcome:
        """Every person's list, after making them when the file holds none (the per-person desktop icons plan): from
        the lists the desktops held, once, leaving the offered record as it stands; else from the standard set for
        the workspace owner, with the offered record started over from its targets. A file that already reads is
        left alone, so the conversion never runs twice."""
        with STATE_FILES_LOCK:
            lists = self._read_unlocked()
            if lists is not None:
                return ShortcutsChangeOutcome(lists=lists, is_written=False)
            converted = dict(read_converted())
            if converted:
                self._write_unlocked(converted)
                logger.info("Converted the desktops' shortcuts to one list per person ({} person(s))", len(converted))
                return ShortcutsChangeOutcome(lists=converted, is_written=True)
            if seed is None:
                return ShortcutsChangeOutcome(lists={}, is_written=False)
            seeded: ShortcutLists = {OWNER_PARTICIPANT_KEY: seed()}
            # The record first, so a failure between the two never leaves the record of replaced lists beside new
            # ones.
            self._write_offered_unlocked(shortcut_targets_on(seeded.values()))
            self._write_unlocked(seeded)
            logger.info("Seeded the workspace owner's {} shortcut(s)", len(seeded[OWNER_PARTICIPANT_KEY]))
            return ShortcutsChangeOutcome(lists=seeded, is_written=True)

    def reconcile_with(self, rows: Sequence[RegistryRow]) -> ShortcutsChangeOutcome:
        """Every person's list, after each drops the shortcuts of apps no row registers
        (``without_shortcuts_of_unregistered_apps``) and holds each default shortcut not yet offered
        (``with_default_shortcuts_offered``), with the record holding what is offered. Each dropped shortcut's target
        leaves the record, so it is offered again if its app registers again; a default shortcut every person had
        already taken off stays offered, so that removal sticks. shortcuts.json is written only when a list changed.
        A registry with no rows is one nothing has registered in yet, never one every app left, so it drops nothing
        and leaves the record as it is."""
        with STATE_FILES_LOCK:
            lists = self._read_unlocked()
            if not lists:
                return ShortcutsChangeOutcome(lists={}, is_written=False)
            recorded = self._read_offered_unlocked(rows)
            offered = recorded if recorded is not None else _offered_without_a_record(lists, rows)
            kept = (
                {
                    person: without_shortcuts_of_unregistered_apps(shortcuts, rows)
                    for person, shortcuts in lists.items()
                }
                if rows
                else lists
            )
            dropped = shortcut_targets_on(lists.values()) - shortcut_targets_on(kept.values())
            offered = offered - dropped
            reconciled = {
                person: with_default_shortcuts_offered(shortcuts, rows, offered) for person, shortcuts in kept.items()
            }
            changed_count = sum(1 for person in lists if reconciled[person] is not lists[person])
            if changed_count:
                self._write_unlocked(reconciled)
            newly_offered = default_shortcut_targets(rows) - offered
            if rows and offered | newly_offered != recorded:
                self._write_offered_unlocked(offered | newly_offered)
        if dropped:
            logger.info(
                "Removed the shortcuts of {}, which no app registry row names",
                sorted({target.app for target in dropped}),
            )
        if newly_offered:
            logger.info(
                "Offered the default shortcuts {} ({} list(s) changed)",
                sorted(f"{target.app}/{target.launch}" for target in newly_offered),
                changed_count,
            )
        return ShortcutsChangeOutcome(lists=reconciled, is_written=changed_count > 0)

    def ensure_person(self, person: ParticipantKey) -> ShortcutsChangeOutcome:
        """Every person's list, after a person with none on file is given a copy of the workspace owner's as it
        stands (the per-person desktop icons plan): what a first arrival starts with. Nothing is written while no
        list stands at all, when there is nothing to copy yet."""
        with STATE_FILES_LOCK:
            lists = self._read_unlocked()
            if lists is None:
                return ShortcutsChangeOutcome(lists={}, is_written=False)
            if person in lists:
                return ShortcutsChangeOutcome(lists=lists, is_written=False)
            extended = {**lists, person: lists.get(OWNER_PARTICIPANT_KEY, ())}
            self._write_unlocked(extended)
        logger.info("Gave {} a copy of the workspace owner's {} shortcut(s)", person, len(extended[person]))
        return ShortcutsChangeOutcome(lists=extended, is_written=True)

    def edit(
        self, person: ParticipantKey, transform: Callable[[tuple[DesktopShortcut, ...]], tuple[DesktopShortcut, ...]]
    ) -> ShortcutsEditOutcome:
        """Apply one edit to a person's list and store it; a person with none on file is edited from a copy of the
        workspace owner's, which is what their backdrop was drawing. An edit that changes nothing writes nothing, so
        it leaves a person with no list following the workspace owner's. Raises LayoutOpError while no list stands
        at all (a fresh workspace whose registry has not been read)."""
        with STATE_FILES_LOCK:
            lists = self._read_unlocked()
            if lists is None:
                raise LayoutOpError("there are no shortcuts to edit yet")
            current = shortcuts_shown_for(lists, person)
            edited = transform(current)
            if edited == current:
                return ShortcutsEditOutcome(shortcuts=current, is_written=False)
            self._write_unlocked({**lists, person: edited})
        return ShortcutsEditOutcome(shortcuts=edited, is_written=True)
