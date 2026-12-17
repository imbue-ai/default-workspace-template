"""Reading and writing the agent's memory notes.

The notes live in one folder (``data/memories/``): one markdown file per note, each opening with YAML frontmatter
(``name``, ``description``, ``metadata.type``), plus ``MEMORY.md``, the index the agent loads every session, with one
``- [Title](file.md) — summary`` line per note. A line in the index that points at no file is a note written
straight into the index; it is listed as a note of its own, and saving or converting it turns it into a file with a
pointer line in its place.

``NoteFiles`` keeps the index in step with the files: saving a note rewrites its pointer line, removing it removes
the line. Every change names the version (a hash of the text) the editor started from, and a note that changed
underneath since is refused rather than overwritten. It takes no lock: ``MemoryFolder`` holds the folder's lock
around every call.
"""

import hashlib
import itertools
import os
import re
import tempfile
from collections.abc import Callable
from collections.abc import Generator
from collections.abc import Mapping
from collections.abc import Sequence
from contextlib import contextmanager
from datetime import datetime
from datetime import timezone
from pathlib import Path
from typing import Any
from typing import Final

import yaml
from loguru import logger
from pydantic import Field

from agent_memory.data_types import Note
from agent_memory.data_types import NoteDraft
from agent_memory.data_types import NoteKind
from agent_memory.data_types import PointerLine
from agent_memory.errors import IndexBusyError
from agent_memory.errors import InvalidNoteError
from agent_memory.errors import NoteChangedError
from agent_memory.errors import NoteNotFoundError
from agent_memory.errors import NoteUnreadableError
from agent_memory.index_lines import NON_NOTE_FILE_NAMES
from agent_memory.index_lines import index_lines_by_key
from agent_memory.index_lines import index_text_lines
from agent_memory.index_lines import is_note_file_name
from agent_memory.index_lines import one_line
from agent_memory.index_lines import parse_pointer_line
from agent_memory.index_lines import pointer_line
from agent_memory.index_lines import replace_key_lines
from agent_memory.index_lines import set_pointer
from agent_memory.index_lines import split_lines
from agent_memory.paths import INDEX_FILE_NAME
from agent_memory.paths import NOTE_SUFFIX
from agent_memory.primitives import NoteId
from agent_memory.primitives import NoteVersion
from imbue.imbue_common.mutable_model import MutableModel
from imbue.imbue_common.pure import pure

_LOOSE_ID_PREFIX: Final[str] = "index-"
_LOOSE_LINE: Final[re.Pattern[str]] = re.compile(r"^\s*[-*]\s+(?P<text>\S.*)$")
_HEADING_LINE: Final[re.Pattern[str]] = re.compile(r"^(#{1,6})\s+(.*)$")
_FRONTMATTER: Final[re.Pattern[str]] = re.compile(r"\A---\s*\n(?P<yaml>.*?)\n---\s*(?:\n|\Z)", re.DOTALL)
_WHY_MARKER: Final[re.Pattern[str]] = re.compile(r"^\*\*Why:\*\*[ \t]*", re.MULTILINE)
_HOW_MARKER: Final[re.Pattern[str]] = re.compile(r"^\*\*How to apply:\*\*[ \t]*", re.MULTILINE)
_LINK: Final[re.Pattern[str]] = re.compile(r"\[\[([^\]\n]+)\]\]")
_SLUG_JUNK: Final[re.Pattern[str]] = re.compile(r"[^a-z0-9]+")
# A version is this many hex digits of the text's SHA-256.
_VERSION_LENGTH: Final[int] = 16
_MAX_SLUG_WORDS: Final[int] = 8
_DEFAULT_SLUG: Final[str] = "note"
# A note written straight into the index is titled by its text, cut to this length.
_MAX_LOOSE_TITLE_LENGTH: Final[int] = 60
_ELLIPSIS: Final[str] = "..."
_PERMISSION_BITS: Final[int] = 0o777
_DEFAULT_NOTE_MODE: Final[int] = 0o644
# Wide enough that PyYAML never folds a frontmatter value onto a second line.
_YAML_LINE_WIDTH: Final[int] = 10_000
DEFAULT_NOTE_KIND: Final[str] = NoteKind.USER.value
_RESERVED_FILE_NAMES: Final[frozenset[str]] = frozenset(name.casefold() for name in NON_NOTE_FILE_NAMES)
# How many times a rewrite of the index starts again when an agent writes to it meanwhile (agents take no lock).
_MAX_INDEX_REWRITE_ATTEMPTS: Final[int] = 5


@pure
def text_version(text: str) -> NoteVersion:
    return NoteVersion(hashlib.sha256(text.encode()).hexdigest()[:_VERSION_LENGTH])


@pure
def note_title(file_name: str) -> str:
    """A note's file name as words: ``likes-tea.md`` is "Likes tea"."""
    words = " ".join(word for word in file_name.removesuffix(NOTE_SUFFIX).replace("_", "-").split("-") if word)
    return words[:1].upper() + words[1:]


@pure
def _slugify(title: str) -> str:
    slug = _SLUG_JUNK.sub("-", title.lower()).strip("-")
    return "-".join(slug.split("-")[:_MAX_SLUG_WORDS]) or _DEFAULT_SLUG


@pure
def _section_end(start: re.Match[str], other: re.Match[str] | None, text: str) -> int:
    """Where the section opened by ``start`` ends: at ``other``'s marker when that comes after it."""
    if other is not None and other.start() > start.start():
        return other.start()
    return len(text)


@pure
def _split_body(text: str) -> tuple[str, str, str]:
    """A note's text after the frontmatter as (body, why, how)."""
    why_match = _WHY_MARKER.search(text)
    how_match = _HOW_MARKER.search(text)
    cut_points = [match.start() for match in (why_match, how_match) if match is not None]
    body_end = min(cut_points) if cut_points else len(text)
    why = "" if why_match is None else text[why_match.end() : _section_end(why_match, how_match, text)].strip()
    how = "" if how_match is None else text[how_match.end() : _section_end(how_match, why_match, text)].strip()
    return text[:body_end].strip(), why, how


@pure
def _join_body(body: str, why: str, how: str) -> str:
    reasons = [
        f"{label} {value.strip()}" for label, value in (("**Why:**", why), ("**How to apply:**", how)) if value.strip()
    ]
    parts = [part for part in (body.strip(), "\n\n".join(reasons)) if part]
    return "\n\n".join(parts) + "\n"


def parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """A note's frontmatter (empty when it has none, or none PyYAML can read) and the text after it."""
    match = _FRONTMATTER.match(text)
    if match is None:
        return {}, text
    try:
        loaded = yaml.safe_load(match["yaml"])
    except yaml.YAMLError as error:
        logger.warning("Skipped a memory note's frontmatter that is not valid YAML: {}", error)
        return {}, text
    if not isinstance(loaded, dict):
        return {}, text
    return loaded, text[match.end() :]


@pure
def _readable_index_line(line: str) -> str:
    pointer = parse_pointer_line(line)
    if pointer is not None:
        return f"{pointer.title} — {pointer.hook}" if pointer.hook else pointer.title
    if line.lstrip().startswith("#"):
        return line.lstrip("#").strip()
    loose = _LOOSE_LINE.match(line)
    if loose is not None:
        return loose["text"].strip()
    return line


def readable_text(file_name: str, text: str | None) -> str | None:
    """A memory file as a person reads it, for showing what a change did to it.

    A note keeps its summary and its text (with any Why and How to apply), and drops the frontmatter's link name and
    bookkeeping. The index shows each line as "Title — summary", a heading as its words, and a line written straight
    into it as that line's text.
    """
    if text is None:
        return None
    if file_name == INDEX_FILE_NAME:
        return "\n".join(_readable_index_line(line) for line in index_text_lines(text)).strip()
    frontmatter, rest = parse_frontmatter(text)
    body, why, how = _split_body(rest)
    description = one_line(str(frontmatter.get("description") or ""))
    parts = (
        f"Summary: {description}" if description else "",
        body,
        f"Why: {why}" if why else "",
        f"How to apply: {how}" if how else "",
    )
    return "\n\n".join(part for part in parts if part)


def check_draft(draft: NoteDraft) -> None:
    """Refuse a draft the editor cannot save, in the sentence the editor shows.

    Not pydantic validators on ``NoteDraft``: the shared request parser reports a failed field as
    "field 'title': Value error, ...", and the editor shows these sentences to the person as they are.
    """
    if not draft.title.strip():
        raise InvalidNoteError("Give the note a title.")
    # A bracket would end the index line's link text early, so the line would no longer point at the note.
    if "[" in draft.title or "]" in draft.title:
        raise InvalidNoteError("Titles can't contain square brackets. Remove them to save.")
    if not draft.summary.strip():
        raise InvalidNoteError("Add a one-line summary.")
    if not (draft.body.strip() or draft.why.strip() or draft.how.strip()):
        raise InvalidNoteError("Write what should be remembered.")


def check_version(note: Note, version: str) -> None:
    """Refuse a change made from a version other than the note's own: it changed since it was opened."""
    if note.version != version:
        raise NoteChangedError(f"The memory {note.id!r} changed since it was opened.")


@pure
def _link_rewriter(old_name: str, new_name: str) -> Callable[[str], str]:
    """A function rewriting every ``[[old_name]]`` link in a text to ``[[new_name]]``."""
    if not old_name:
        return lambda text: text
    old_link = re.compile(r"\[\[\s*" + re.escape(old_name) + r"\s*\]\]")
    return lambda text: old_link.sub(f"[[{new_name}]]", text)


def _modified_stamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _file_text(name: str, draft: NoteDraft, existing_frontmatter: Mapping[str, Any]) -> str:
    """The note file for ``draft``, keeping the frontmatter's other keys (Claude's bookkeeping) and the kind as the
    draft names it, one this library does not know included."""
    old_metadata = existing_frontmatter.get("metadata")
    kept_metadata = dict(old_metadata) if isinstance(old_metadata, dict) else {}
    stamp = {"modified": _modified_stamp()} if "modified" in kept_metadata else {}
    metadata = {**kept_metadata, "type": draft.kind.strip() or DEFAULT_NOTE_KIND, **stamp}
    kept = {key: value for key, value in existing_frontmatter.items() if key != "type"}
    frontmatter = {**kept, "name": name, "description": one_line(draft.summary), "metadata": metadata}
    header = yaml.safe_dump(frontmatter, sort_keys=False, allow_unicode=True, width=_YAML_LINE_WIDTH).strip()
    return f"---\n{header}\n---\n\n{_join_body(draft.body, draft.why, draft.how)}"


@pure
def _note_kind(frontmatter: Mapping[str, Any]) -> str:
    metadata = frontmatter.get("metadata")
    kind = str(metadata.get("type", "")) if isinstance(metadata, dict) else ""
    return kind or str(frontmatter.get("type") or DEFAULT_NOTE_KIND)


@pure
def _links(text: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(link.strip() for link in _LINK.findall(text)))


@pure
def _loose_title(text: str) -> str:
    if len(text) <= _MAX_LOOSE_TITLE_LENGTH:
        return text
    return text[: _MAX_LOOSE_TITLE_LENGTH - len(_ELLIPSIS)].rstrip() + _ELLIPSIS


@pure
def loose_note_id(line: str) -> NoteId:
    """The id a note written straight into the index is listed under: its line's version, so it is stable."""
    return NoteId(_LOOSE_ID_PREFIX + text_version(line))


@pure
def _loose_note(line: str) -> Note | None:
    """The note a line written straight into the index stands for, or None for any other line."""
    if parse_pointer_line(line) is not None:
        return None
    match = _LOOSE_LINE.match(line)
    if match is None:
        return None
    text = match["text"].strip()
    return Note(
        id=loose_note_id(line),
        name="",
        file_name="",
        title=_loose_title(text),
        summary=one_line(text),
        kind=DEFAULT_NOTE_KIND,
        body=text,
        why="",
        how="",
        links=_links(text),
        raw=line,
        version=text_version(line),
        is_index_only=True,
    )


@pure
def _converted_title(words: str) -> str:
    """The title of a line written straight into the index as it becomes a note file: its words without square
    brackets (which would end the pointer line's link text early), cut at a word boundary to at most
    ``_MAX_LOOSE_TITLE_LENGTH`` characters (one longer word is cut where it reaches it)."""
    title = one_line(words.replace("[", "").replace("]", ""))
    if len(title) <= _MAX_LOOSE_TITLE_LENGTH:
        return title
    head = title[: _MAX_LOOSE_TITLE_LENGTH + 1]
    boundary = head.rfind(" ")
    return head[:boundary].rstrip() if boundary > 0 else title[:_MAX_LOOSE_TITLE_LENGTH]


@pure
def _converted_note_text(name: str, words: str) -> str:
    """The note file a line written straight into the index becomes: its words as the description and the body, and
    no type."""
    header = yaml.safe_dump(
        {"name": name, "description": words}, sort_keys=False, allow_unicode=True, width=_YAML_LINE_WIDTH
    ).strip()
    return f"---\n{header}\n---\n\n{words}\n"


@pure
def loose_lines(index_text: str | None) -> frozenset[str]:
    """The lines of an index that are notes written straight into it."""
    return frozenset(line for line in index_text_lines(index_text or "") if _loose_note(line) is not None)


@pure
def file_note(file_name: str, text: str, pointer: PointerLine | None) -> Note:
    """A note file as a note; its index line, when it has one, gives its title and, lacking a description, its
    summary."""
    frontmatter, rest = parse_frontmatter(text)
    name = str(frontmatter.get("name") or file_name.removesuffix(NOTE_SUFFIX))
    body, why, how = _split_body(rest)
    description = one_line(str(frontmatter.get("description") or ""))
    return Note(
        id=NoteId(file_name.removesuffix(NOTE_SUFFIX)),
        name=name,
        file_name=file_name,
        title=(pointer.title if pointer is not None else "") or note_title(name),
        summary=description or (pointer.hook if pointer is not None else ""),
        kind=_note_kind(frontmatter),
        body=body,
        why=why,
        how=how,
        links=_links(rest),
        raw=text,
        version=text_version(text),
        is_index_only=False,
    )


@pure
def notes_of_folder(text_by_file_name: Mapping[str, str]) -> tuple[Note, ...]:
    """Every note in a copy of the folder, in the index's order; files the index does not list come after."""
    lines = index_text_lines(text_by_file_name.get(INDEX_FILE_NAME, ""))
    pointer_by_file: dict[str, PointerLine] = {}
    position_by_file: dict[str, int] = {}
    for position, line in enumerate(lines):
        pointer = parse_pointer_line(line)
        if pointer is not None:
            pointer_by_file.setdefault(pointer.file_name, pointer)
            position_by_file.setdefault(pointer.file_name, position)
    file_notes = [
        (position_by_file.get(file_name, len(lines)), file_note(file_name, text, pointer_by_file.get(file_name)))
        for file_name, text in sorted(text_by_file_name.items())
        if is_note_file_name(file_name)
    ]
    loose_notes = [
        (position, loose) for position, line in enumerate(lines) if (loose := _loose_note(line)) is not None
    ]
    ordered = sorted([*file_notes, *loose_notes], key=lambda pair: pair[0])
    return tuple(note for _, note in ordered)


@contextmanager
def _temp_file_beside(path: Path) -> Generator[tuple[int, Path], None, None]:
    """A new temp file in ``path``'s folder (its descriptor and path), removed if it is still there after."""
    handle, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        yield handle, Path(temp_name)
    finally:
        Path(temp_name).unlink(missing_ok=True)


def write_atomically(path: Path, text: str) -> None:
    """Replace ``path`` with ``text`` in one step, keeping the mode the file had, or the folder's usual one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = path.stat().st_mode & _PERMISSION_BITS if path.exists() else _DEFAULT_NOTE_MODE
    with _temp_file_beside(path) as (handle, temp_path):
        with os.fdopen(handle, "w", encoding="utf-8") as temp_file:
            temp_file.write(text)
        os.chmod(temp_path, mode)
        os.replace(temp_path, path)


def _read_text_or_empty(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""


def rewrite_index_file(index_path: Path, transform: Callable[[Sequence[str]], list[str]]) -> None:
    """Rewrite the index's lines through ``transform``, starting again when the index changed while it ran.

    Agents write the index without the folder's lock, so it is read again just before it is replaced; after
    ``_MAX_INDEX_REWRITE_ATTEMPTS`` tries that each lost such a race, IndexBusyError.
    """
    for _ in range(_MAX_INDEX_REWRITE_ATTEMPTS):
        text = _read_text_or_empty(index_path)
        rewritten = "\n".join(transform(index_text_lines(text))).rstrip("\n") + "\n"
        if _read_text_or_empty(index_path) == text:
            write_atomically(index_path, rewritten)
            return
        logger.debug("Started the rewrite of {} again: it changed meanwhile", index_path)
    raise IndexBusyError(
        "The memory index kept changing while this was saved, so the memory may be only partly saved. Try again."
    )


def _is_utf8_file(path: Path) -> bool:
    try:
        path.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


class NoteFiles(MutableModel):
    """The memory folder's notes: lists, adds, saves and removes them, keeping the index in step."""

    memory_dir: Path = Field(frozen=True, description="The memory folder the notes and the index live in")

    @property
    def index_path(self) -> Path:
        return self.memory_dir / INDEX_FILE_NAME

    def rewrite_index(self, transform: Callable[[Sequence[str]], list[str]]) -> None:
        """Rewrite the index's lines through ``transform``, starting again when an agent wrote to it meanwhile."""
        rewrite_index_file(self.index_path, transform)

    def read_folder(self) -> dict[str, str]:
        """Every note file and the index, by name, with its text (a byte that is not UTF-8 read as U+FFFD)."""
        if not self.memory_dir.is_dir():
            return {}
        return {
            path.name: path.read_text(encoding="utf-8", errors="replace")
            for path in sorted(self.memory_dir.iterdir())
            if path.is_file() and (path.name == INDEX_FILE_NAME or is_note_file_name(path.name))
        }

    def list_notes(self) -> tuple[Note, ...]:
        return notes_of_folder(self.read_folder())

    def find(self, note_id: NoteId) -> Note:
        for note in self.list_notes():
            if note.id == note_id:
                return note
        raise NoteNotFoundError(note_id)

    def _found_at_version(self, note_id: NoteId, version: str) -> Note:
        note = self.find(note_id)
        check_version(note, version)
        return note

    def check_readable(self, note: Note) -> None:
        """Refuse to save over a note file that is not UTF-8, which saving would damage."""
        if not note.is_index_only and not _is_utf8_file(self.memory_dir / note.file_name):
            raise NoteUnreadableError(
                f"The memory {note.id!r} holds text that is not UTF-8; saving it here would damage it."
            )

    def _unused_name(self, title: str, own_stem: str) -> str:
        """A link name for ``title`` no other note file uses (``own_stem``, the note being renamed, may keep its own)."""
        base = _slugify(title)
        # Compared without case: on a case-insensitive filesystem "memory.md" is the index itself.
        taken = {Path(file_name).stem.casefold() for file_name in self.read_folder()} - {own_stem.casefold()}
        candidates = (base if suffix == 1 else f"{base}-{suffix}" for suffix in itertools.count(1))
        return next(
            name
            for name in candidates
            if name.casefold() not in taken and f"{name}{NOTE_SUFFIX}".casefold() not in _RESERVED_FILE_NAMES
        )

    def _write_new_note_file(self, draft: NoteDraft) -> str:
        """Write ``draft`` as a new note under an unused name, and answer that name."""
        name = self._unused_name(draft.title, own_stem="")
        write_atomically(self.memory_dir / f"{name}{NOTE_SUFFIX}", _file_text(name, draft, {}))
        return name

    def create(self, draft: NoteDraft) -> Note:
        check_draft(draft)
        name = self._write_new_note_file(draft)
        file_name = f"{name}{NOTE_SUFFIX}"
        pointer = pointer_line(draft.title, file_name, draft.summary)
        self.rewrite_index(lambda lines: set_pointer(lines, file_name, pointer))
        return self.find(NoteId(name))

    def update(self, note_id: NoteId, version: str, draft: NoteDraft) -> Note:
        """Save ``draft`` over the note; a new title renames its file. Answers the note as saved."""
        check_draft(draft)
        note = self._found_at_version(note_id, version)
        if note.is_index_only:
            return self._give_loose_note_a_file(note, draft)
        self.check_readable(note)
        existing_frontmatter, _ = parse_frontmatter(note.raw)
        # A new title gives the note the link name it would get as a new note, so its file name keeps reading as
        # its title.
        if one_line(draft.title) != note.title:
            new_name = self._unused_name(draft.title, own_stem=note.id)
            if new_name.casefold() != note.id.casefold():
                return self._rename(note, new_name, draft, existing_frontmatter)
        write_atomically(self.memory_dir / note.file_name, _file_text(note.name, draft, existing_frontmatter))
        # The index line is rewritten only when what it shows changed, so a hand-written line survives a body edit.
        is_shown_changed = one_line(draft.title) != note.title or one_line(draft.summary) != note.summary
        pointer = pointer_line(draft.title, note.file_name, draft.summary)
        self.rewrite_index(
            lambda lines: (
                set_pointer(lines, note.file_name, pointer)
                if is_shown_changed or not _has_pointer(lines, note.file_name)
                else list(lines)
            ),
        )
        return self.find(note_id)

    def _give_loose_note_a_file(self, note: Note, draft: NoteDraft) -> Note:
        name = self._write_new_note_file(draft)
        pointer = pointer_line(draft.title, f"{name}{NOTE_SUFFIX}", draft.summary)
        self.rewrite_index(lambda lines: [pointer if line == note.raw else line for line in lines])
        return self.find(NoteId(name))

    def _rename(self, note: Note, new_name: str, draft: NoteDraft, existing_frontmatter: Mapping[str, Any]) -> Note:
        """Save ``note`` under ``new_name``: a new file, its index line pointed at it, every ``[[old-name]]`` link
        rewritten (in every note file that is valid UTF-8, so no other note's bytes are damaged)."""
        relink = _link_rewriter(note.name, new_name)
        new_file_name = f"{new_name}{NOTE_SUFFIX}"
        write_atomically(self.memory_dir / new_file_name, relink(_file_text(new_name, draft, existing_frontmatter)))
        for file_name, text in self.read_folder().items():
            path = self.memory_dir / file_name
            if file_name in (note.file_name, new_file_name, INDEX_FILE_NAME) or not _is_utf8_file(path):
                continue
            relinked = relink(text)
            if relinked != text:
                write_atomically(path, relinked)
        pointer = pointer_line(draft.title, new_file_name, draft.summary)
        self.rewrite_index(lambda lines: set_pointer([relink(line) for line in lines], note.file_name, pointer))
        (self.memory_dir / note.file_name).unlink(missing_ok=True)
        return self.find(NoteId(new_name))

    def put_file_back(self, file_name: str, text: str | None) -> None:
        """Write a note file as it was (None: remove it), for an undo."""
        path = self.memory_dir / Path(file_name).name
        if text is None:
            path.unlink(missing_ok=True)
        else:
            write_atomically(path, text)

    def put_index_lines_back(self, key: str, lines: Sequence[str]) -> None:
        """Rewrite one note's lines of the index (the index-only key: its other lines) to ``lines``, for an undo."""

        def with_lines_put_back(current: Sequence[str]) -> list[str]:
            text = "\n".join(current)
            rewritten = replace_key_lines(text, key, index_lines_by_key(text).get(key, []), lines)
            return split_lines(rewritten)

        self.rewrite_index(with_lines_put_back)

    def convert_loose_lines(self, kept_line: str | None) -> dict[str, str]:
        """Give every note written straight into the index but ``kept_line`` a file of its own, its line replaced in
        place with a pointer line whose summary is the line's words. Answers each converted line's note file, in the
        index's order; identical lines share one file.

        A line an agent removed before the index was rewritten keeps no file, and when the rewrite fails no line
        does, so a later conversion never makes a second file for one line.
        """
        lines = index_text_lines(_read_text_or_empty(self.index_path))
        loose_notes = {
            loose.raw: loose for line in lines if (loose := _loose_note(line)) is not None and loose.raw != kept_line
        }
        if not loose_notes:
            return {}
        file_by_line: dict[str, str] = {}
        pointer_by_line: dict[str, str] = {}
        converted: set[str] = set()

        def with_lines_converted(current: Sequence[str]) -> list[str]:
            converted.clear()
            converted.update(line for line in current if line in pointer_by_line)
            return [pointer_by_line.get(line, line) for line in current]

        is_rewritten = False
        try:
            for line, loose in loose_notes.items():
                file_by_line[line], pointer_by_line[line] = self._write_converted_note(loose)
            self.rewrite_index(with_lines_converted)
            is_rewritten = True
        finally:
            for line, file_name in file_by_line.items():
                if not (is_rewritten and line in converted):
                    (self.memory_dir / file_name).unlink(missing_ok=True)
        return {line: file_name for line, file_name in file_by_line.items() if line in converted}

    def _write_converted_note(self, loose: Note) -> tuple[str, str]:
        """Write a note written straight into the index as a note file; answers its file name and its pointer line,
        indented as the line was, so a nested item stays under its parent."""
        words = loose.summary
        title = _converted_title(words)
        name = self._unused_name(title, own_stem="")
        file_name = f"{name}{NOTE_SUFFIX}"
        write_atomically(self.memory_dir / file_name, _converted_note_text(name, words))
        indent = loose.raw[: len(loose.raw) - len(loose.raw.lstrip())]
        return file_name, f"{indent}{pointer_line(title, file_name, words)}"

    def remove(self, note_id: NoteId, version: str) -> Note:
        """Remove the note and its index line; answers the note as it was."""
        note = self._found_at_version(note_id, version)
        if note.is_index_only:
            self.rewrite_index(lambda lines: _without_first(lines, note.raw))
            return note
        # The index line goes first, so a rewrite that fails leaves the note whole and the removal can be tried again.
        self.rewrite_index(lambda lines: set_pointer(lines, note.file_name, None))
        (self.memory_dir / note.file_name).unlink(missing_ok=True)
        return note


@pure
def _has_pointer(lines: Sequence[str], file_name: str) -> bool:
    return any((pointer := parse_pointer_line(line)) is not None and pointer.file_name == file_name for line in lines)


@pure
def _without_first(lines: Sequence[str], removed_line: str) -> list[str]:
    """``lines`` without the first one that reads ``removed_line``."""
    if removed_line not in lines:
        return list(lines)
    position = list(lines).index(removed_line)
    return [*lines[:position], *lines[position + 1 :]]
