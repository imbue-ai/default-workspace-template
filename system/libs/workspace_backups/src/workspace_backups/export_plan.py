"""The plan of an export: how a backup's tree is cut into batches of bounded size.

A restore fetches what it needs pack by pack and in parallel, which wants a directory to write into, so a backup
is exported by restoring it a batch at a time into scratch space and adding each batch to the zip. A batch is
named to restic by patterns: a directory whose whole tree fits is one pattern, and a larger directory is split
into its subdirectories, each planned the same way, and its own entries, each a pattern of its own. A file too
large for a batch is set aside, to be streamed by itself.

This module and ``export`` use the standard library alone, so the export program needs nothing of the
workspace's environment beyond Python and restic. The planner reads the listing twice and keeps one total for
each directory, and nothing for each file.
"""

import json
import posixpath
from collections.abc import Callable, Iterable, Iterator
from typing import Final, NamedTuple, TextIO

from workspace_backups.errors import ExportPlanError

ENTRY_FILE: Final[str] = "f"
ENTRY_DIRECTORY: Final[str] = "d"
ENTRY_SYMLINK: Final[str] = "l"
ENTRY_OTHER: Final[str] = "o"
_ENTRY_KIND_BY_RESTIC_TYPE: Final[dict[str, str]] = {
    "file": ENTRY_FILE,
    "dir": ENTRY_DIRECTORY,
    "symlink": ENTRY_SYMLINK,
}
_ROOT: Final[str] = "/"
# The characters a restic pattern gives a meaning to, each matched as itself once escaped.
_PATTERN_SPECIAL_CHARACTERS: Final[str] = "\\*?["
# How restic's listing prints a byte of a name that is no valid UTF-8, and the pattern character restic
# matches such a byte by: any one character.
_UNPRINTED_NAME_BYTE: Final[str] = "\ufffd"
_ANY_ONE_CHARACTER: Final[str] = "?"
# The permission bits of a mode as restic lists it; the bits above them say what kind of entry it is.
_PERMISSION_BITS: Final[int] = 0o777


class ListingEntry(NamedTuple):
    """One entry of a backup, as the planner reads it."""

    kind: str
    size_bytes: int
    path: str
    # The permission bits and the modification time, kept only for a file large enough to be streamed by itself.
    permissions: int
    modified_at: str


class RestoreBatch(NamedTuple):
    """Entries to restore together: the patterns that name them to restic, and how many bytes they hold."""

    patterns: tuple[str, ...]
    size_bytes: int


class FileDump(NamedTuple):
    """One file too large for a batch, streamed by itself."""

    path: str
    size_bytes: int
    permissions: int
    modified_at: str


def _pattern_character(character: str) -> str:
    if character == _UNPRINTED_NAME_BYTE:
        return _ANY_ONE_CHARACTER
    if character in _PATTERN_SPECIAL_CHARACTERS:
        return "\\" + character
    return character


def pattern_matching_only(path: str) -> str:
    """A restic pattern that matches ``path`` and what lies under it, and nothing else.

    The one exception is a path the listing could not print as it is, a name with a byte that is no valid UTF-8:
    the pattern takes any one character for each such byte, so it also matches a sibling whose name differs in
    those bytes alone.
    """
    return "".join(_pattern_character(character) for character in path)


def write_compact_listing(
    restic_lines: Iterable[str], out: TextIO, big_file_bytes: int
) -> int:
    """Write what the planner needs of ``restic ls --json``'s lines, one entry to a line; answers how many
    entries it wrote. A line that is no entry of the backup (the snapshot's own line, a line that does not
    parse) is passed over."""
    count = 0
    for line in restic_lines:
        try:
            node = json.loads(line)
        except ValueError:
            continue
        if not isinstance(node, dict) or node.get("struct_type") != "node":
            continue
        path = node.get("path")
        if not isinstance(path, str) or not path.startswith(_ROOT):
            continue
        kind = _ENTRY_KIND_BY_RESTIC_TYPE.get(str(node.get("type")), ENTRY_OTHER)
        raw_size = node.get("size")
        size = raw_size if kind == ENTRY_FILE and isinstance(raw_size, int) else 0
        record: list[object] = [kind, size, path]
        if kind == ENTRY_FILE and size >= big_file_bytes:
            raw_mode = node.get("mode")
            permissions = (
                raw_mode & _PERMISSION_BITS if isinstance(raw_mode, int) else 0o644
            )
            record.extend([permissions, str(node.get("mtime", ""))])
        out.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")))
        out.write("\n")
        count += 1
    return count


def read_compact_listing(lines: Iterable[str]) -> Iterator[ListingEntry]:
    """The entries of a listing ``write_compact_listing`` wrote. Raises ExportPlanError for a line it did not
    write."""
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError as e:
            raise ExportPlanError(
                f"The backup's listing holds a line that does not parse: {e}"
            ) from e
        if not isinstance(record, list) or len(record) not in (3, 5):
            raise ExportPlanError("The backup's listing holds a line of another shape.")
        kind, size, path = record[0], record[1], record[2]
        if (
            not isinstance(kind, str)
            or not isinstance(size, int)
            or not isinstance(path, str)
        ):
            raise ExportPlanError("The backup's listing holds a line of another shape.")
        if len(record) == 5:
            yield ListingEntry(kind, size, path, int(record[3]), str(record[4]))
        else:
            yield ListingEntry(kind, size, path, 0, "")


def directory_totals(entries: Iterable[ListingEntry]) -> dict[str, int]:
    """How many bytes of files each directory's whole tree holds, the root's included."""
    totals: dict[str, int] = {_ROOT: 0}
    for entry in entries:
        if entry.kind == ENTRY_DIRECTORY:
            totals.setdefault(entry.path, 0)
        if entry.size_bytes == 0:
            continue
        ancestor = posixpath.dirname(entry.path)
        totals[ancestor] = totals.get(ancestor, 0) + entry.size_bytes
        while ancestor != _ROOT:
            ancestor = posixpath.dirname(ancestor)
            totals[ancestor] = totals.get(ancestor, 0) + entry.size_bytes
    return totals


def plan_export(
    read_entries: Callable[[], Iterable[ListingEntry]],
    batch_bytes: int,
    big_file_bytes: int,
    max_patterns: int,
) -> Iterator[RestoreBatch | FileDump]:
    """The steps of an export, in the listing's order: batches to restore, and files to stream by themselves.

    ``read_entries`` is called twice, once for each pass over the listing. No batch holds more than
    ``batch_bytes`` of files or more than ``max_patterns`` patterns. A file is streamed by itself only where its
    directory is too large to be one batch and the file holds at least ``big_file_bytes``; inside a directory
    that fits, it is restored with the rest. A file whose name the listing could not print as it is cannot be
    named to ``restic dump``, so it is restored by its pattern whatever it holds, and it alone may take its batch
    past ``batch_bytes``.
    """
    totals = directory_totals(read_entries())
    patterns: list[str] = []
    size_bytes = 0
    for entry in read_entries():
        parent = posixpath.dirname(entry.path)
        # An entry of a directory that fits is restored with that directory, or with one above it.
        if parent != _ROOT and totals.get(parent, 0) <= batch_bytes:
            continue
        if entry.kind == ENTRY_DIRECTORY:
            unit_bytes = totals.get(entry.path, 0)
            if unit_bytes > batch_bytes:
                continue
        elif entry.kind == ENTRY_FILE:
            if (
                entry.size_bytes >= big_file_bytes
                and _UNPRINTED_NAME_BYTE not in entry.path
            ):
                yield FileDump(
                    entry.path, entry.size_bytes, entry.permissions, entry.modified_at
                )
                continue
            unit_bytes = entry.size_bytes
        elif entry.kind == ENTRY_SYMLINK:
            unit_bytes = 0
        else:
            continue
        if patterns and (
            size_bytes + unit_bytes > batch_bytes or len(patterns) >= max_patterns
        ):
            yield RestoreBatch(tuple(patterns), size_bytes)
            patterns, size_bytes = [], 0
        patterns.append(pattern_matching_only(entry.path))
        size_bytes += unit_bytes
    if patterns:
        yield RestoreBatch(tuple(patterns), size_bytes)
