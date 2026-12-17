"""The note that tells a chat's agent which memories the user removed since that chat last heard from a person.

An agent in a chat that was already open still has a removed memory in its conversation, and would go on acting on
it, or save it again. The note asks it to treat the memory as forgotten, without mentioning the note. The chat app
puts this block in front of the next message a person sends that chat, after any author prefix and before the
build-app request's block, and the page shows the words behind it alone. Only the exact form this module writes is
taken off, so nothing a person types between the same tags is ever hidden.
"""

import re
from collections.abc import Sequence
from typing import Final

from agent_memory.data_types import RemovedNote

from imbue.chat.authors import is_unprefixable_input
from imbue.chat.build_app_request import without_build_app_request_block
from imbue.imbue_common.pure import pure

REMOVED_MEMORIES_TAG: Final[str] = "removed-memories"
# When each chat was last told of the removals, kept beside the chat app's other stamps (``message_stamps.py``).
REMOVAL_NOTICE_STAMPS_FILENAME: Final[str] = "last_told_of_removals.json"
REMOVAL_NOTICE_STAMPS_KEY: Final[str] = "last_told_of_removals_at_by_chat_id"
# The most titles the note names, newest first; the rest are counted.
MAX_NAMED_TITLES: Final[int] = 20

_OPENING: Final[str] = f"<{REMOVED_MEMORIES_TAG}>"
_CLOSING: Final[str] = f"</{REMOVED_MEMORIES_TAG}>"
_LEAD: Final[str] = "The user removed these from your memory: "
_ASK: Final[str] = (
    "Treat them as forgotten: don't act on them, even where they come up earlier in this conversation, unless the "
    "user says them again. Don't save them again unless the user asks you to, and don't mention this note."
)
_WHITESPACE_RUN: Final[re.Pattern[str]] = re.compile(r"\s+")
_QUOTED_TITLE: Final[str] = r'"[^"\n]*"'
_BLOCK_PATTERN: Final[re.Pattern[str]] = re.compile(
    re.escape(f"{_OPENING}\n{_LEAD}")
    + rf"{_QUOTED_TITLE}(?:, {_QUOTED_TITLE})*(?: and [1-9][0-9]* more)?"
    + re.escape(f". {_ASK}\n{_CLOSING}\n")
)


@pure
def _title_as_named(title: str) -> str:
    """A title as the note can quote it: an agent wrote it, so it may hold the tags, a quote mark or a line break,
    any of which would end the note's quote, line or block early. The tags are taken off until none is left, since
    taking one off can join the text around it into another."""
    without_tags = title
    while _OPENING in without_tags or _CLOSING in without_tags:
        without_tags = without_tags.replace(_OPENING, "").replace(_CLOSING, "")
    return _WHITESPACE_RUN.sub(" ", without_tags.replace('"', "'")).strip()


@pure
def with_removed_memories_block(message: str, removed: Sequence[RemovedNote]) -> str:
    """``message`` behind the note naming ``removed`` (newest first), or as it is when nothing with a title was
    removed, and for a slash command or bash input, which a harness runs only when it leads the message."""
    titles = tuple(title for title in (_title_as_named(note.title) for note in removed) if title)
    if not titles or is_unprefixable_input(message):
        return message
    named = ", ".join(f'"{title}"' for title in titles[:MAX_NAMED_TITLES])
    unnamed_count = len(titles) - MAX_NAMED_TITLES
    listing = f"{named} and {unnamed_count} more" if unnamed_count > 0 else named
    return f"{_OPENING}\n{_LEAD}{listing}. {_ASK}\n{_CLOSING}\n{message}"


@pure
def split_removed_memories_block(text: str) -> tuple[str, str] | None:
    """The note at the start of ``text`` and the rest behind it, or None when ``text`` does not open with a note
    this module wrote."""
    match = _BLOCK_PATTERN.match(text)
    if match is None:
        return None
    return match.group(0), text[match.end() :]


@pure
def without_context_blocks(text: str) -> str:
    """Delivered text handed back to a composer as the user wrote it: every removed-memories note and build-app
    block taken off, wherever they sit in a queue of joined messages, since they are the app's notes to the agent."""
    return without_build_app_request_block(_BLOCK_PATTERN.sub("", text))
