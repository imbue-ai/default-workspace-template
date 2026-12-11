#!/usr/bin/env python3
"""Move Claude memory notes from a stray folder into the workspace's shared memory folder.

Notes land in ``/root/workspace/data/memories`` when a Claude agent's ``HOME`` is ``/root``
and its memory path follows ``HOME``. This copies each note into the shared folder without
overwriting anything (a note whose name is taken by a different note is copied under a
``-from-root`` name), appends the stray index's lines that the shared ``MEMORY.md`` lacks,
and renames the stray folder to ``<name>.moved-<UTC timestamp>`` so a later run has nothing
to do. Stdlib only: the ``env.d`` unit runs it under the system ``python3``.
"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

INDEX_FILE_NAME = "MEMORY.md"
RENAMED_NOTE_SUFFIX = "-from-root"
_INDEX_LINK = re.compile(r"\]\(([^)\s]+)\)")


class MoveReport(NamedTuple):
    copied: tuple[str, ...]
    already_present: tuple[str, ...]
    renamed: tuple[tuple[str, str], ...]
    index_lines_added: int
    moved_to: Path


def _free_name(shared_dir: Path, note_name: str) -> str:
    stem, suffix = Path(note_name).stem, Path(note_name).suffix
    candidate = f"{stem}{RENAMED_NOTE_SUFFIX}{suffix}"
    counter = 2
    while (shared_dir / candidate).exists():
        candidate = f"{stem}{RENAMED_NOTE_SUFFIX}-{counter}{suffix}"
        counter += 1
    return candidate


def _rewrite_link(line: str, renamed: dict[str, str]) -> str:
    match = _INDEX_LINK.search(line)
    if match is None or match.group(1) not in renamed:
        return line
    return line[: match.start(1)] + renamed[match.group(1)] + line[match.end(1) :]


def _append_missing_index_lines(
    stray_index: Path, shared_index: Path, renamed: dict[str, str]
) -> int:
    """Append each stray index line that points at a note and is not already in the shared index."""
    existing = (
        set(shared_index.read_text(encoding="utf-8").splitlines())
        if shared_index.exists()
        else set()
    )
    to_add: list[str] = []
    for line in stray_index.read_text(encoding="utf-8").splitlines():
        if _INDEX_LINK.search(line) is None:
            continue
        rewritten = _rewrite_link(line, renamed)
        if rewritten not in existing and rewritten not in to_add:
            to_add.append(rewritten)
    if not to_add:
        return 0
    current = shared_index.read_text(encoding="utf-8") if shared_index.exists() else ""
    needs_newline = bool(current) and not current.endswith("\n")
    with shared_index.open("a", encoding="utf-8") as handle:
        if needs_newline:
            handle.write("\n")
        handle.write("".join(f"{line}\n" for line in to_add))
    return len(to_add)


def move_stray_notes(
    stray_dir: Path, shared_dir: Path, now: datetime
) -> MoveReport | None:
    """Merge ``stray_dir`` into ``shared_dir`` and rename it; None when there is nothing to move."""
    if not stray_dir.is_dir() or stray_dir.resolve() == shared_dir.resolve():
        return None
    shared_dir.mkdir(parents=True, exist_ok=True)
    copied: list[str] = []
    already_present: list[str] = []
    renamed: dict[str, str] = {}
    for note in sorted(stray_dir.iterdir()):
        if not note.is_file() or note.suffix != ".md" or note.name == INDEX_FILE_NAME:
            continue
        target = shared_dir / note.name
        if not target.exists():
            shutil.copy2(note, target)
            copied.append(note.name)
        elif target.read_bytes() == note.read_bytes():
            already_present.append(note.name)
        else:
            new_name = _free_name(shared_dir, note.name)
            shutil.copy2(note, shared_dir / new_name)
            renamed[note.name] = new_name
    stray_index = stray_dir / INDEX_FILE_NAME
    index_lines_added = (
        _append_missing_index_lines(stray_index, shared_dir / INDEX_FILE_NAME, renamed)
        if stray_index.is_file()
        else 0
    )
    moved_to = stray_dir.with_name(
        f"{stray_dir.name}.moved-{now.strftime('%Y%m%dT%H%M%SZ')}"
    )
    stray_dir.rename(moved_to)
    return MoveReport(
        copied=tuple(copied),
        already_present=tuple(already_present),
        renamed=tuple(renamed.items()),
        index_lines_added=index_lines_added,
        moved_to=moved_to,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--stray-dir", type=Path, required=True)
    parser.add_argument("--shared-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    report = move_stray_notes(
        args.stray_dir, args.shared_dir, datetime.now(timezone.utc)
    )
    if report is None:
        print(f"no stray memory notes at {args.stray_dir}")
        return 0
    print(
        f"moved memory notes from {args.stray_dir} into {args.shared_dir}: "
        f"{len(report.copied)} copied, {len(report.already_present)} already present, "
        f"{len(report.renamed)} copied under new names, {report.index_lines_added} index lines added; "
        f"the old folder is now {report.moved_to}"
    )
    for old_name, new_name in report.renamed:
        print(f"  {old_name} -> {new_name} (a different note already had that name)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
