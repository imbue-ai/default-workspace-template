from pathlib import Path

from imbue.chat.harnesses.claude.reply_draft import ClaudeReplyDraft
from imbue.chat.harnesses.claude.reply_draft import pane_width_of
from imbue.chat.harnesses.claude.reply_draft import unwrap_soft_wrapped_rows

# Real captures (``tmux capture-pane -e -J -p``) of one Claude Code 2.1 agent answering a prompt
# on a 200-column pane, and the replies its session file recorded.
_FIXTURE_DIR = Path(__file__).parent / "testdata" / "reply_draft"


def _fixture(name: str) -> str:
    return (_FIXTURE_DIR / name).read_text()


def test_a_reply_still_streaming_is_read_as_its_paragraphs_so_far() -> None:
    draft = ClaudeReplyDraft()

    text = draft.read(
        _fixture("pane_reply_streaming.txt"), [_fixture("landed_previous_reply.md")], queued_message_texts=[]
    )

    assert text.startswith("**How Tides Work**\n\nTides are the regular rise and fall of the sea")
    assert text.endswith("so a second bulge forms there.")
    # The rows the TUI wrapped at the pane's width are one paragraph again.
    assert "facing it, less on Earth's center" in text


def test_a_finished_reply_reads_as_the_reply_its_transcript_records_but_for_the_heading_level() -> None:
    draft = ClaudeReplyDraft()

    text = draft.read(
        _fixture("pane_reply_finished.txt"), [_fixture("landed_previous_reply.md")], queued_message_texts=[]
    )

    assert text == _fixture("landed_reply.md").replace("## How Tides Work", "**How Tides Work**")


def test_the_previous_reply_on_screen_before_the_new_one_starts_is_no_draft() -> None:
    draft = ClaudeReplyDraft()

    assert (
        draft.read(
            _fixture("pane_previous_reply_only.txt"), [_fixture("landed_previous_reply.md")], queued_message_texts=[]
        )
        == ""
    )


def test_the_finished_reply_is_no_draft_once_the_transcript_holds_it() -> None:
    draft = ClaudeReplyDraft()
    landed = [_fixture("landed_previous_reply.md"), _fixture("landed_reply.md")]

    assert draft.read(_fixture("pane_reply_finished.txt"), landed, queued_message_texts=[]) == ""


def test_a_landed_reply_above_its_finished_tool_calls_is_no_draft() -> None:
    """A real capture (Claude Code 2.1.316, 120 columns): the reply, the gray "Ran 3 shell commands"
    its tool calls collapsed into, a subagent running, and the background-agents list below."""
    draft = ClaudeReplyDraft()

    assert (
        draft.read(
            _fixture("pane_landed_reply_above_ran_tools.txt"),
            ["Looking at what is using the disk."],
            queued_message_texts=[],
        )
        == ""
    )


# Captures of Claude Code 2.1.227 on a 200x50 pane, the size of a workspace agent's, taken while it ran
# scripted turns: a reply with a bare URL, then a turn of tool calls, a list written ``1. 1.``, and so on.


def test_the_previous_reply_above_the_current_message_is_no_draft_whatever_the_transcript_holds() -> None:
    """The reply above the message is the last thing on screen while the turn only runs tools, and after
    enough tool calls the transcript's latest replies no longer include it."""
    draft = ClaudeReplyDraft()

    assert draft.read(_fixture("pane_previous_reply_above_current_message.txt"), [], queued_message_texts=[]) == ""


def test_a_reply_read_before_the_current_message_was_drawn_is_not_shown_once_the_turn_is_under_way() -> None:
    """The first capture of a turn can predate the message on screen, so the previous reply reads as this
    turn's; the capture after it shows no reply of this turn, and so no draft."""
    draft = ClaudeReplyDraft()
    draft.read(
        _fixture("pane_previous_reply_before_current_message.txt"),
        [_fixture("landed_url_reply.md")],
        queued_message_texts=[],
    )

    assert draft.read(_fixture("pane_previous_reply_above_current_message.txt"), [], queued_message_texts=[]) == ""


def test_a_new_reply_streaming_below_the_current_message_is_read_without_the_reply_above_it() -> None:
    draft = ClaudeReplyDraft()

    text = draft.read(
        _fixture("pane_new_reply_streaming_below_current_message.txt"),
        [_fixture("landed_list_reply.md")],
        queued_message_texts=[],
    )

    assert text.startswith("The Instagram DMs template is now public:")


def test_a_reply_streaming_above_a_queued_message_is_read() -> None:
    """A message sent while the reply streams waits in the queue, drawn indented under the reply."""
    draft = ClaudeReplyDraft()

    text = draft.read(_fixture("pane_reply_streaming_above_queued_message.txt"), [], queued_message_texts=[])

    assert text.startswith("Paragraph 1: the scroll fix keeps the newest message in view")


def test_a_reply_streaming_above_a_queued_message_drawn_like_a_sent_one_is_read() -> None:
    """Claude Code 2.1.323 draws a queued message in the first column, as it draws a sent message; the queue
    says it is not the message the turn answers."""
    draft = ClaudeReplyDraft()
    pane = _fixture("pane_reply_streaming_above_queued_message_2_1_323.txt")

    text = draft.read(pane, [], queued_message_texts=["Afterwards, reply with exactly: Got the follow-up."])

    assert text.startswith("Paragraph 1: the scroll fix keeps the newest message in view")


def test_this_turns_landed_text_with_a_bare_url_is_no_draft_while_its_tools_run() -> None:
    """The terminal draws the bare URL as a link, which reads back as ``[url](url)``."""
    draft = ClaudeReplyDraft()

    landed = ["Looking at https://github.com/exampleuser/instagram-dms first."]

    assert draft.read(_fixture("pane_landed_url_text_above_running_tools.txt"), landed, queued_message_texts=[]) == ""


def test_this_turns_landed_list_is_no_draft_while_its_tools_run() -> None:
    """The terminal numbers the list ``1. 2.`` where the reply wrote ``1. 1.``."""
    draft = ClaudeReplyDraft()

    landed = ["1. Checked the repo.\n1. Next, the settings."]

    assert draft.read(_fixture("pane_landed_list_above_running_tools.txt"), landed, queued_message_texts=[]) == ""


def test_a_reset_draft_forgets_the_reply_it_stitched() -> None:
    draft = ClaudeReplyDraft()
    draft.read(_fixture("pane_reply_streaming.txt"), [], queued_message_texts=[])

    draft.reset()

    assert draft.read("", [], queued_message_texts=[]) == ""


def test_the_pane_width_is_the_width_tmux_padded_the_rows_to() -> None:
    assert pane_width_of(_fixture("pane_reply_finished.txt")) == 200
    assert pane_width_of("") == 0


def test_unwrap_joins_only_rows_whose_next_word_would_not_have_fit() -> None:
    # Width 20: a row plus its 2-column indent, a space, and the next word.
    rows = [
        "one two three four",
        "five six",
        "short",
        "next row",
    ]

    assert unwrap_soft_wrapped_rows(rows, 20) == ["one two three four five six", "short", "next row"]


def test_unwrap_leaves_list_items_tables_and_code_rows_alone() -> None:
    rows = [
        "- item one is long",
        "- item two",
        "| a long table cell |",
        "| b |",
        "```",
        "code row is long xx",
        "continued",
        "```",
    ]

    assert unwrap_soft_wrapped_rows(rows, 20) == rows


def test_unwrap_joins_a_list_items_wrapped_continuation() -> None:
    assert unwrap_soft_wrapped_rows(["- **an item** that", "  wraps over"], 18) == ["- **an item** that wraps over"]
