"""The index's lines (``MEMORY.md``): which note each belongs to, and rewriting one note's lines in place."""

import difflib
import re
from collections.abc import Sequence
from pathlib import PurePosixPath
from typing import Final

from agent_memory.data_types import PointerLine
from agent_memory.paths import INDEX_FILE_NAME
from agent_memory.paths import NOTE_SUFFIX
from imbue.imbue_common.pure import pure

# The key of the index's lines that point at no note: headings, lines written straight into it, and the rest.
INDEX_ONLY_KEY: Final[str] = ""
README_FILE_NAME: Final[str] = "README.md"
# Files in the folder that are not notes: the index itself, and the folder's documentation.
NON_NOTE_FILE_NAMES: Final[frozenset[str]] = frozenset({INDEX_FILE_NAME, README_FILE_NAME})

# A pointer line: its title, the file it points at, and an optional separator (an em or en dash, a hyphen or a
# colon) before the summary.
_POINTER_LINE: Final[re.Pattern[str]] = re.compile(
    r"^\s*[-*]\s+\[(?P<title>[^\]]*)\]\((?P<target>[^)\s]+\.md)\)\s*(?:(?:[—–-]+|:)\s*)?(?P<hook>.*?)\s*$"
)
_TARGET_IN_LINE: Final[str] = r"(\]\()(?P<target>[^)\s]*?{file_name})(\))"


@pure
def is_note_file_name(file_name: str) -> bool:
    """Whether a file directly in the folder is a note: a ``.md`` file that is not hidden, the index or the README."""
    return file_name.endswith(NOTE_SUFFIX) and not file_name.startswith(".") and file_name not in NON_NOTE_FILE_NAMES


@pure
def parse_pointer_line(line: str) -> PointerLine | None:
    match = _POINTER_LINE.match(line)
    if match is None:
        return None
    return PointerLine(
        title=match["title"].strip(), file_name=PurePosixPath(match["target"]).name, hook=match["hook"].strip()
    )


@pure
def line_key(line: str) -> str:
    """The note file an index line belongs to, or the index-only key for any other line."""
    pointer = parse_pointer_line(line)
    if pointer is None or not is_note_file_name(pointer.file_name):
        return INDEX_ONLY_KEY
    return pointer.file_name


@pure
def split_lines(text: str | None) -> list[str]:
    """A text's lines, broken on newlines only: every split and join of the index in this library breaks lines this
    way, so a form feed or a line separator inside a line never makes two lines of it in one place and one in
    another."""
    return [] if text is None else text.split("\n")


@pure
def index_text_lines(text: str) -> list[str]:
    """A file's lines as ``split_lines`` breaks them, a final newline ending the last line rather than starting an
    empty one."""
    return split_lines(text.removesuffix("\n")) if text else []


@pure
def joined_lines(lines: Sequence[str]) -> str | None:
    return "\n".join(lines) if lines else None


@pure
def index_lines_by_key(text: str | None) -> dict[str, list[str]]:
    """The index's lines grouped by the note each belongs to (the index-only key for the rest)."""
    grouped: dict[str, list[str]] = {}
    for line in split_lines(text):
        grouped.setdefault(line_key(line), []).append(line)
    return grouped


@pure
def one_line(text: str) -> str:
    return " ".join(text.split())


@pure
def pointer_line(title: str, file_name: str, summary: str) -> str:
    """The index line pointing at a note, as the library writes it: ``- [Title](file.md) — summary``."""
    return f"- [{one_line(title)}]({file_name}) — {one_line(summary)}"


@pure
def _insertion_anchor(positions: Sequence[int], old_start: int, end: int) -> int:
    """Where a line added at ``old_start`` of a key's old lines goes in the current text."""
    if old_start < len(positions):
        return positions[old_start]
    if positions:
        return positions[-1] + 1
    return end


@pure
def replace_key_lines(text: str | None, key: str, old: Sequence[str], new: Sequence[str]) -> str | None:
    """``text`` with ``key``'s lines (which read ``old``) rewritten to ``new``, every other line kept.

    A line ``new`` adds goes where its neighbour in ``old`` stands, or (when ``key`` has no line left) at the end,
    ahead of the final newline.
    """
    current = split_lines(text)
    positions = [position for position, line in enumerate(current) if line_key(line) == key]
    end = len(current) - 1 if current and current[-1] == "" else len(current)
    drops: set[int] = set()
    inserts: dict[int, list[str]] = {}
    matcher = difflib.SequenceMatcher(a=list(old), b=list(new), autojunk=False)
    for tag, old_start, old_end, new_start, new_end in matcher.get_opcodes():
        if tag == "equal":
            continue
        drops.update(positions[old_start:old_end])
        anchor = _insertion_anchor(positions, old_start, end)
        inserts.setdefault(anchor, []).extend(new[new_start:new_end])
    rewritten: list[str] = []
    for position in range(len(current) + 1):
        rewritten.extend(inserts.get(position, []))
        if position < len(current) and position not in drops:
            rewritten.append(current[position])
    return joined_lines(rewritten)


@pure
def set_pointer(lines: Sequence[str], file_name: str, pointer: str | None) -> list[str]:
    """``lines`` with the note's first pointer line replaced (or removed, for None) and any other dropped; appended
    when the note has none."""
    updated: list[str] = []
    is_found = False
    for line in lines:
        if line_key(line) != file_name:
            updated.append(line)
            continue
        if pointer is not None and not is_found:
            updated.append(pointer)
        is_found = True
    if not is_found and pointer is not None:
        updated.append(pointer)
    return updated


@pure
def retarget_pointer_lines(text: str | None, old_file_name: str, new_file_name: str) -> str | None:
    """``text`` with the lines pointing at ``old_file_name`` pointing at ``new_file_name`` instead."""
    if text is None:
        return None
    target = re.compile(_TARGET_IN_LINE.format(file_name=re.escape(old_file_name)))
    return "\n".join(
        target.sub(rf"\g<1>{new_file_name}\g<3>", line, count=1) if line_key(line) == old_file_name else line
        for line in split_lines(text)
    )
