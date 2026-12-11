"""How the workspace's objects get their names.

The naming scheme mirrors how the Imbue Studio app names hosts: every object wears a
human-readable display name ("Chat 2"), and its true name -- the identifier
embedded in tmux sessions, paths, and refs -- is a deterministic canonical form
of that display name ("Chat-2"). The pair is established at create time and
kept matched on rename, so no surface ever shows a machine-minted coolname.

For chat agents the display name lives on the mngr agent itself, as its
``display_name`` label, with the canonical form as the agent's mngr name.
Display names are minted here, server-side, as the first free "Chat N", so two
clients creating at the same time cannot both mint "Chat 1". A chat still wearing
its minted name (or a seeded chat still wearing its seed title) is given a
descriptive one from its first message (``chat_naming.py``).
"""

import re
from collections.abc import Iterable
from typing import Final

from app_manifest.primitives import canonical_name_from_title
from app_manifest.primitives import is_name_conflict as is_title_conflict

from imbue.imbue_common.pure import pure

# The word every auto-minted chat name counts under, whatever harness or lane the
# chat starts on: a chat can switch harness (docs/system/blueprint/chat-agent-split/),
# so a name that said "Codex" would be wrong the moment it moved to claude.
AUTO_NAME_WORD: Final[str] = "Chat"

_MINTED_NAME_PATTERN: Final[re.Pattern[str]] = re.compile(rf"{AUTO_NAME_WORD} [1-9][0-9]*")


@pure
def canonical_agent_name(name: str) -> str:
    """The true-name form of a human-readable chat name ("Chat 2" -> "Chat-2").

    The workspace app model's naming rule, shared with every app through the
    manifest library. It mirrors mngr's own canonicalization rather than
    importing it: a workspace's mngr may predate free-form names, and
    passing it a name it would reject fails the create outright. Sending the
    canonical name (plus the typed one as a ``display_name`` label) is accepted
    by every mngr version. Returns "" when nothing usable remains (e.g. the
    input was all emoji).
    """
    return canonical_name_from_title(name)


@pure
def _canonical_name_key(name: str) -> str:
    """The collision key for a name: its canonical form, case-insensitively.

    Two names conflict exactly when their true names would collide in mngr, so
    the comparison happens on canonical forms; the casefold makes the check
    strictly stronger, refusing near-duplicates ("chat 2" vs "Chat 2") that
    would only confuse.
    """
    return canonical_agent_name(name).casefold()


@pure
def first_free_numbered_name(word: str, taken_names: Iterable[str]) -> str:
    """The first free "<word> N" display name: "Chat 1", "Chat 2", ...

    "First free" fills gaps -- destroying "Chat 1" frees the slot for the next
    create. ``taken_names`` is every name already in use on the machine: agent
    display names, agent true names, in-flight creates, and every chosen member
    title, so a terminal someone renamed to "Chat 2" blocks that slot too.
    Names are compared by their canonical forms (case-insensitively), which is
    the collision rule mngr itself enforces on the true names.
    """
    taken_keys = {_canonical_name_key(name) for name in taken_names}
    n = 1
    while _canonical_name_key(f"{word} {n}") in taken_keys:
        n += 1
    return f"{word} {n}"


@pure
def first_free_title(title: str, taken_names: Iterable[str]) -> str:
    """``title`` when no taken name collides with it, else the first free "<title> N" from 2: "Updates 2".

    For a chat a program creates under a fixed title, which must not fail because a chat already holds it. Names
    collide as they do for :func:`first_free_numbered_name`.
    """
    taken_keys = {_canonical_name_key(name) for name in taken_names}
    if _canonical_name_key(title) not in taken_keys:
        return title
    n = 2
    while _canonical_name_key(f"{title} {n}") in taken_keys:
        n += 1
    return f"{title} {n}"


@pure
def is_minted_chat_name(name: str) -> bool:
    """Whether ``name`` is exactly a name :func:`first_free_numbered_name` mints ("Chat 3", not "chat 3" or "Chat 3 notes")."""
    return _MINTED_NAME_PATTERN.fullmatch(name) is not None


@pure
def is_name_conflict(candidate_name: str, taken_names: Iterable[str]) -> bool:
    """Whether ``candidate_name`` collides with any taken name.

    Same rule as :func:`first_free_numbered_name`: canonical forms, compared
    case-insensitively.
    """
    return is_title_conflict(candidate_name, taken_names)
