"""Incremental reading of append-only JSONL files, by a stored (path, inode, byte offset) cursor.

Only whole lines are read: a trailing line without its newline is left for the next read. A line longer than one
read (``MAX_READ_BYTES``: a base64 screenshot, a huge tool output) is skipped once its newline is written, and counted
as skipped, so it never holds the cursor back. A file whose
inode changed, or that is now shorter than the stored offset (rewritten or truncated), is read again
from the start; that is safe because every insert the readers make is idempotent.
"""

import os
import sqlite3
import time
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO, Final

from imbue.imbue_common.frozen_model import FrozenModel
from pydantic import Field

# A first read of a big file is taken in pieces, so one tick never holds megabytes at once.
MAX_READ_BYTES: Final = 8 * 1024 * 1024


class Cursor(FrozenModel):
    """Where reading a file stopped."""

    inode: int = Field(description="The file's inode when it was read")
    byte_offset: int = Field(
        description="The offset just past the last whole line read"
    )


class NewLines(FrozenModel):
    """The whole lines added to a file since its cursor, and the cursor after them."""

    lines: tuple[bytes, ...] = Field(description="Each new line, without its newline")
    cursor: Cursor = Field(
        description="The cursor to store once the lines are ingested"
    )
    is_rescan: bool = Field(
        description="Whether the file was read again from its start"
    )
    skipped_long_lines: int = Field(
        description="Lines passed over because one was longer than a whole read"
    )


def load_cursor(connection: sqlite3.Connection, path: Path) -> Cursor | None:
    row = connection.execute(
        "SELECT inode, byte_offset FROM cursor WHERE path = ?", (str(path),)
    ).fetchone()
    return (
        None
        if row is None
        else Cursor(inode=row["inode"], byte_offset=row["byte_offset"])
    )


def save_cursor(connection: sqlite3.Connection, path: Path, cursor: Cursor) -> None:
    connection.execute(
        "INSERT INTO cursor (path, inode, byte_offset, updated_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT (path) DO UPDATE SET inode = excluded.inode, byte_offset = excluded.byte_offset, "
        "updated_at = excluded.updated_at",
        (str(path), cursor.inode, cursor.byte_offset, time.time()),
    )


def has_news(stat: os.stat_result, cursor: Cursor | None) -> bool:
    """Whether a file's ``stat`` says there may be lines past its cursor (or it was replaced)."""
    if cursor is None:
        return stat.st_size > 0
    return stat.st_ino != cursor.inode or stat.st_size != cursor.byte_offset


def read_new_lines(
    path: Path, stat: os.stat_result, cursor: Cursor | None
) -> NewLines | None:
    """The whole lines past ``cursor``; None when there are none (the cursor still holds)."""
    is_rescan = cursor is not None and (
        stat.st_ino != cursor.inode or stat.st_size < cursor.byte_offset
    )
    start = 0 if cursor is None or is_rescan else cursor.byte_offset
    if stat.st_size <= start and not is_rescan:
        return None
    with path.open("rb") as handle:
        handle.seek(start)
        chunk = handle.read(MAX_READ_BYTES)
        last_newline = chunk.rfind(b"\n")
        # A read with no newline in it is one line longer than a read: pass over it once it has ended.
        line_end = (
            _offset_past_next_newline(handle)
            if last_newline < 0 and len(chunk) == MAX_READ_BYTES
            else None
        )
    if line_end is not None:
        return NewLines(
            lines=(),
            cursor=Cursor(inode=stat.st_ino, byte_offset=line_end),
            is_rescan=is_rescan,
            skipped_long_lines=1,
        )
    if last_newline < 0:
        if is_rescan:
            return NewLines(
                lines=(),
                cursor=Cursor(inode=stat.st_ino, byte_offset=0),
                is_rescan=True,
                skipped_long_lines=0,
            )
        return None
    whole = chunk[: last_newline + 1]
    lines = tuple(line for line in whole.split(b"\n")[:-1] if line.strip())
    return NewLines(
        lines=lines,
        cursor=Cursor(inode=stat.st_ino, byte_offset=start + len(whole)),
        is_rescan=is_rescan,
        skipped_long_lines=0,
    )


def _offset_past_next_newline(handle: BinaryIO) -> int | None:
    """The offset just past the next newline from where ``handle`` is; None when the file ends first (still written)."""
    for chunk in iter(lambda: handle.read(MAX_READ_BYTES), b""):
        newline = chunk.find(b"\n")
        if newline >= 0:
            return handle.tell() - len(chunk) + newline + 1
    return None


def iter_jsonl_files(pattern_roots: tuple[tuple[Path, str], ...]) -> Iterator[Path]:
    """Every file matching each ``(root, glob)`` pair, in a stable order."""
    for root, pattern in pattern_roots:
        if root.is_dir():
            yield from sorted(root.glob(pattern))
