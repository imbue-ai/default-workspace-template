"""The tree: the fixed branches of a new workspace's first conversation (specs/chat-suggestions in mngr).

The first-run chat opens on a welcome that asks how the user wants to start, and each answer picks a
branch. The replies are the agent's, which follows the ``first-run-onboarding`` skill. This module holds
the rest: where the conversation stands (one file in the chat's folder), the one move a message makes,
and the suggestions offered under each scripted reply, which follow from the step and the reply's own
text with no model asked.

The step moves when a message is taken in the chat, so by the time a reply's turn ends the step names
that reply. Every answer to the welcome ends the tree. The ``categories``, ``connectors`` and ``ideas`` steps
(the question about what the workspace is for, the one about the apps the user has, the list of ideas) are
the ideas flow an older welcome's "Get ideas for what to make" began; only a conversation already in that flow
reaches them. The file also says whether the conversation ended on an older welcome's "See what Studio can
do", which the shell answers with its show-around tour; no message of today's tree asks for it.
"""

import re
from enum import auto
from pathlib import Path
from typing import Final
from typing import assert_never

from pydantic import Field
from workspace_layout.errors import InvalidLayoutValueError
from workspace_layout.primitives import FirstChatSuggestionId

from imbue.chat.chat_setting_files import read_chat_setting_file
from imbue.chat.chat_setting_files import write_chat_setting_file
from imbue.chat.suggestions import ChatSuggestions
from imbue.chat.suggestions import MAX_SUGGESTION_COUNT
from imbue.chat.suggestions import MAX_SUGGESTION_LABEL_LENGTH
from imbue.chat.suggestions import Suggestion
from imbue.imbue_common.enums import LowerCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.pure import pure

FIRST_RUN_TREE_FILENAME: Final[str] = "first_run_tree.json"
FIRST_RUN_TREE_FILE_VERSION: Final[int] = 1

# The replies offered under the welcome and under the tree's own replies. The skill names the welcome's words, so
# a click and its reply stay matched only while the two are edited together; the rest are the ideas flow's, whose
# replies only an older version of the skill scripted.
START_DESCRIBE_LABEL: Final[str] = "Describe what you want to make"
START_SHOWCASE_LABEL: Final[str] = "See what others have made"
START_LEARN_LABEL: Final[str] = "Learn about Studio"
SHOW_IDEAS_LABEL: Final[str] = "Show me some ideas"
MORE_IDEAS_LABEL: Final[str] = "More ideas"
SOMETHING_ELSE_LABEL: Final[str] = "Something else"

# An idea as an older version of the skill had the agent list it: a list item that opens on the idea's name in bold.
_IDEA_ITEM_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"^[ \t]*(?:[-*+]|\d+[.)])[ \t]+\*\*(?P<name>[^*\n]+)\*\*", re.MULTILINE
)


class FirstRunTreeStep(LowerCaseStrEnum):
    """Where a first-run chat's first conversation stands (a value kept on disk)."""

    # The welcome is up, and nothing was answered.
    START = auto()
    # The user asked for ideas (an older welcome's pick), and is asked what the workspace is for.
    CATEGORIES = auto()
    # The user is asked which apps they use.
    CONNECTORS = auto()
    # The ideas are listed.
    IDEAS = auto()
    DONE = auto()


class FirstRunTree(FrozenModel):
    """What a first-run chat's tree file holds."""

    version: int = Field(
        default=FIRST_RUN_TREE_FILE_VERSION,
        ge=1,
        le=FIRST_RUN_TREE_FILE_VERSION,
        description="The on-disk shape the file was written with",
    )
    step: FirstRunTreeStep = Field(description="Where the conversation stands")
    is_tour_asked: bool = Field(
        default=False,
        description="Whether the conversation ended on an older welcome's pick that asked to see what Studio can do",
    )


class FirstConversationState(FrozenModel):
    """What the shell is told of the workspace's first conversation, read off the first-run chats this app lists."""

    is_pending: bool = Field(description="Whether one is still following its tree")
    # CLEANUP: only a tree file an older build wrote can say the tour was asked for. Once no workspace is left whose
    # first conversation ended on "See what Studio can do" with its tour not yet seen, drop this field and what reads
    # it (``is_tour_asked_by_first_conversation`` on ``chats_updated``, ``isTourAsked`` on
    # ``shell:first-conversation-step``, the tour's start on it in the shell's ``model/tour.ts``). Keep
    # ``FirstRunTree.is_tour_asked``: the file is read strictly, and old files hold the key.
    is_tour_asked: bool = Field(
        description="Whether one ended on an older welcome's pick that asked to see what Studio can do"
    )


@pure
def next_first_run_tree(tree: FirstRunTree, message: str) -> FirstRunTree:
    """The tree as it stands once the user has said ``message``.

    A suggestion's words count whether they were clicked or typed. Any answer to the welcome ends the tree, and
    none asks for the tour. In the ideas flow, a step that offers picks ends the tree on any other message; the two
    questions take whatever is answered, since their answer is typed.
    """
    said = message.strip()
    match tree.step:
        case FirstRunTreeStep.START:
            return FirstRunTree(step=FirstRunTreeStep.DONE, is_tour_asked=False)
        case FirstRunTreeStep.CATEGORIES:
            return FirstRunTree(step=FirstRunTreeStep.CONNECTORS, is_tour_asked=False)
        case FirstRunTreeStep.CONNECTORS:
            return FirstRunTree(step=FirstRunTreeStep.IDEAS, is_tour_asked=False)
        case FirstRunTreeStep.IDEAS:
            if said == MORE_IDEAS_LABEL:
                return tree
            return FirstRunTree(step=FirstRunTreeStep.DONE, is_tour_asked=False)
        case FirstRunTreeStep.DONE:
            return tree
        case _ as unreachable:
            assert_never(unreachable)


def read_first_run_tree(chat_dir: Path, is_awaiting_first_agent: bool) -> FirstRunTree:
    """The tree of the first-run chat under ``chat_dir``.

    A chat with no readable file had its welcome written before the tree was recorded: it is at the start while
    nobody has answered it, and done otherwise, so a conversation already under way is never put back into a tree.
    It never asked for the tour.
    """
    tree = read_chat_setting_file(chat_dir, FIRST_RUN_TREE_FILENAME, FirstRunTree, "first-run tree")
    if tree is not None:
        return tree
    step = FirstRunTreeStep.START if is_awaiting_first_agent else FirstRunTreeStep.DONE
    return FirstRunTree(step=step, is_tour_asked=False)


def write_first_run_tree(chat_dir: Path, step: FirstRunTreeStep, is_tour_asked: bool) -> None:
    write_chat_setting_file(chat_dir, FIRST_RUN_TREE_FILENAME, FirstRunTree(step=step, is_tour_asked=is_tour_asked))


@pure
def idea_names(reply_text: str) -> tuple[str, ...]:
    """The ideas a reply lists, by name and in order: the bold text that opens each list item, which is the form
    an older version of the skill gave an idea. A name is kept when it can be a suggestion's label and no earlier
    one says the same."""
    names: list[str] = []
    seen_names: set[str] = {MORE_IDEAS_LABEL.casefold(), SOMETHING_ELSE_LABEL.casefold()}
    for item in _IDEA_ITEM_PATTERN.finditer(reply_text):
        if len(names) == MAX_SUGGESTION_COUNT:
            break
        name = item.group("name").strip().rstrip(":").strip()
        if not name or len(name) > MAX_SUGGESTION_LABEL_LENGTH or name.casefold() in seen_names:
            continue
        seen_names.add(name.casefold())
        names.append(name)
    return tuple(names)


@pure
def fixed_suggestions(step: FirstRunTreeStep, reply_text: str) -> tuple[Suggestion, ...] | None:
    """The suggestions the tree offers under a reply that ended at ``step``; none is a set of its own.

    None when the tree has no say about the reply: outside its scripted steps, and for a reply at the ideas step
    that names no idea this can read.
    """
    match step:
        case FirstRunTreeStep.CATEGORIES:
            return ()
        case FirstRunTreeStep.CONNECTORS:
            return (Suggestion(suggestion_id="show-ideas", label=SHOW_IDEAS_LABEL),)
        case FirstRunTreeStep.IDEAS:
            names = idea_names(reply_text)
            if not names:
                return None
            return (
                *(Suggestion(suggestion_id=f"idea-{index}", label=name) for index, name in enumerate(names, start=1)),
                Suggestion(suggestion_id="more-ideas", label=MORE_IDEAS_LABEL),
                Suggestion(suggestion_id="something-else", label=SOMETHING_ELSE_LABEL),
            )
        case FirstRunTreeStep.START | FirstRunTreeStep.DONE:
            return None
        case _ as unreachable:
            assert_never(unreachable)


@pure
def picked_first_run_suggestion(
    tree: FirstRunTree, offered: ChatSuggestions | None, message: str
) -> FirstChatSuggestionId | None:
    """The suggestion of the first conversation that ``message`` picked, by its id: the one offered under the last
    reply whose words the message is, while the tree is still being followed. A pick reaches the chat as its words,
    so this is how the chat knows one was made. None for any other message, once the tree is done, and for a
    suggestion whose id is not one of the first conversation's own (``FirstChatSuggestionId``)."""
    if tree.step is FirstRunTreeStep.DONE or offered is None:
        return None
    said = message.strip()
    for suggestion in offered.suggestions:
        if suggestion.label != said:
            continue
        try:
            return FirstChatSuggestionId(suggestion.suggestion_id)
        except InvalidLayoutValueError:
            return None
    return None
