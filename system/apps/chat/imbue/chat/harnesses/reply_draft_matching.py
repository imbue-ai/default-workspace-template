"""Whether a reply draft is one the transcript already holds, for every harness that offers drafts.

A draft stays on screen until the reply it previews lands in the transcript, and a source of
drafts keeps showing a reply for a moment after that (a terminal between turns, a live
connection until its turn ends), so each draft is compared with the latest replies the
transcript holds and dropped when it matches one. The comparison ignores everything but
letters and digits, and code-fence languages, since a draft read back off a terminal cannot
restore heading levels, fence languages, or list markers exactly.

A terminal changes more than punctuation, so a draft read off one is compared by its words
instead (``is_landed_terminal_reply``): Claude's terminal draws a bare URL as a link the reverse mapping
writes out as ``[url](url)``, renumbers a list written ``1. 1. 1.``, and interleaves the lines of
table cells that wrap. Each keeps the reply's words while moving its letters.
"""

import re
from collections.abc import Sequence
from typing import Final

from imbue.imbue_common.pure import pure

# How much of a draft's start is looked for in the landed replies: long enough that two
# different replies rarely share it.
_COMPARED_PREFIX_CHARS: Final[int] = 80

_NON_ALPHANUMERIC_PATTERN: Final[re.Pattern[str]] = re.compile(r"[\W_]+")
_WORD_PATTERN: Final[re.Pattern[str]] = re.compile(r"[^\W_]+")
# A code fence's info string (its language), which a terminal never shows.
_CODE_FENCE_INFO_PATTERN: Final[re.Pattern[str]] = re.compile(r"^(\s*```)[^\n]*$", re.MULTILINE)
# An ordered list item's number, which the terminal draws counting up whatever the reply wrote.
_LIST_ITEM_NUMBER_PATTERN: Final[re.Pattern[str]] = re.compile(r"^(\s*)\d+[.)](?=\s)", re.MULTILINE)
# The share of a terminal draft's distinct words a landed reply must hold for the draft to be that reply.
# A doubled URL or a renumbered list adds no word (the words are a set, and list numbers are dropped);
# the share is below 1 so that a word or two the capture alters does not make a landed reply read as new.
_LANDED_WORD_SHARE: Final[float] = 0.9


@pure
def comparison_key(text: str) -> str:
    """The text as the draft comparison sees it: its letters and digits, lowercased, without fence languages."""
    return _NON_ALPHANUMERIC_PATTERN.sub("", _CODE_FENCE_INFO_PATTERN.sub(r"\1", text)).lower()


@pure
def is_landed_reply(draft_text: str, landed_reply_texts: Sequence[str]) -> bool:
    """Whether ``draft_text`` is (the start of) one of the replies the transcript already holds.

    An empty draft counts as landed: there is nothing to show.
    """
    draft_key = comparison_key(draft_text)[:_COMPARED_PREFIX_CHARS]
    if draft_key == "":
        return True
    return any(draft_key in comparison_key(landed_text) for landed_text in landed_reply_texts)


@pure
def _words(text: str) -> frozenset[str]:
    """The distinct words of ``text``, lowercased, without fence languages or list item numbers."""
    without_numbers = _LIST_ITEM_NUMBER_PATTERN.sub(r"\1", _CODE_FENCE_INFO_PATTERN.sub(r"\1", text))
    return frozenset(_WORD_PATTERN.findall(without_numbers.lower()))


@pure
def is_landed_terminal_reply(draft_text: str, landed_reply_texts: Sequence[str]) -> bool:
    """Whether a draft read off a terminal is (the start of) one of the replies the transcript already holds.

    It is when nearly all of its words are one reply's words. An empty draft counts as landed.
    """
    draft_words = _words(draft_text)
    if not draft_words:
        return True
    return any(
        len(draft_words & _words(landed_text)) >= _LANDED_WORD_SHARE * len(draft_words)
        for landed_text in landed_reply_texts
    )
