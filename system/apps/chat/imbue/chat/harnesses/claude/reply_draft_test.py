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

    text = draft.read(_fixture("pane_reply_streaming.txt"), [_fixture("landed_previous_reply.md")])

    assert text.startswith("**How Tides Work**\n\nTides are the regular rise and fall of the sea")
    assert text.endswith("so a second bulge forms there.")
    # The rows the TUI wrapped at the pane's width are one paragraph again.
    assert "facing it, less on Earth's center" in text


def test_a_finished_reply_reads_as_the_reply_its_transcript_records_but_for_the_heading_level() -> None:
    draft = ClaudeReplyDraft()

    text = draft.read(_fixture("pane_reply_finished.txt"), [_fixture("landed_previous_reply.md")])

    assert text == _fixture("landed_reply.md").replace("## How Tides Work", "**How Tides Work**")


def test_the_previous_reply_on_screen_before_the_new_one_starts_is_no_draft() -> None:
    draft = ClaudeReplyDraft()

    assert draft.read(_fixture("pane_previous_reply_only.txt"), [_fixture("landed_previous_reply.md")]) == ""


def test_the_finished_reply_is_no_draft_once_the_transcript_holds_it() -> None:
    draft = ClaudeReplyDraft()
    landed = [_fixture("landed_previous_reply.md"), _fixture("landed_reply.md")]

    assert draft.read(_fixture("pane_reply_finished.txt"), landed) == ""


def test_a_landed_reply_above_its_finished_tool_calls_is_no_draft() -> None:
    """A real capture (Claude Code 2.1.316, 120 columns): the reply, the gray "Ran 3 shell commands"
    its tool calls collapsed into, a subagent running, and the background-agents list below."""
    draft = ClaudeReplyDraft()

    assert draft.read(_fixture("pane_landed_reply_above_ran_tools.txt"), ["Looking at what is using the disk."]) == ""


# Captures of Claude Code 2.1.227 and 2.1.323 on a 200x50 pane, the size of a workspace agent's, taken while
# it ran scripted turns.


def test_the_previous_reply_above_the_current_message_is_no_draft_whatever_the_transcript_holds() -> None:
    """The reply above the message is the last reply on screen while the turn only runs tools, and after
    enough tool calls the transcript's latest replies no longer include it."""
    draft = ClaudeReplyDraft()

    assert draft.read(_fixture("pane_previous_reply_above_current_message.txt"), []) == ""


def test_a_stitched_reply_is_no_draft_once_the_pane_shows_none_being_written() -> None:
    draft = ClaudeReplyDraft()
    assert draft.read(_fixture("pane_reply_streaming.txt"), []) != ""

    assert draft.read(_fixture("pane_previous_reply_above_current_message.txt"), []) == ""


def test_rows_that_continue_no_stitched_reply_are_no_draft() -> None:
    """A tool's output taller than the pane, here an Edit's diff, reads like the tail of a long reply."""
    draft = ClaudeReplyDraft()
    assert draft.read(_fixture("pane_new_reply_streaming_below_current_message.txt"), []) != ""
    diff_row = "     \x1b[2m\x1b[38;5;231m 20 \x1b[0m\x1b[38;5;231m 20\n"
    spinner_row = "\x1b[38;5;174m✻\x1b[39m \x1b[38;5;174mMusing… \x1b[38;5;246m(3s)\x1b[39m\n"
    input_box = "\n────────\n❯\xa0\n────────\n"

    assert draft.read(f"{diff_row * 40}\n{spinner_row}{input_box}", []) == ""


def test_a_new_reply_streaming_below_the_current_message_is_read_without_the_reply_above_it() -> None:
    draft = ClaudeReplyDraft()

    text = draft.read(_fixture("pane_new_reply_streaming_below_current_message.txt"), [])

    assert text == "The Instagram DMs template is now public: https://github.com/exampleuser/instagram-dms"


def test_a_landed_reply_with_a_bare_url_is_no_draft_while_it_is_still_the_last_thing_on_screen() -> None:
    """The terminal draws the bare URL as a link to itself."""
    draft = ClaudeReplyDraft()

    landed = [_fixture("landed_url_reply.md")]

    assert draft.read(_fixture("pane_new_reply_streaming_below_current_message.txt"), landed) == ""


def test_a_reply_streaming_above_a_queued_message_is_read() -> None:
    """A message sent while the reply streams waits in the queue, which Claude Code 2.1.323 draws under the
    reply in the first column, as it draws a sent message."""
    draft = ClaudeReplyDraft()

    text = draft.read(_fixture("pane_reply_streaming_above_queued_message_2_1_323.txt"), [])

    assert text.startswith("Paragraph 1: the scroll fix keeps the newest message in view")


def _scrolled_past_its_first_row(pane_text: str) -> str:
    """``pane_text`` without its rows down to the first row of the reply being written."""
    return pane_text[pane_text.rindex("How Tides Work") :].split("\n", 1)[1]


def test_a_reply_scrolled_past_its_first_row_is_read_on_from_what_was_stitched() -> None:
    draft = ClaudeReplyDraft()
    pane = _fixture("pane_reply_streaming.txt")
    stitched = draft.read(pane, [])

    assert draft.read(_scrolled_past_its_first_row(pane), []) == stitched


def test_a_reset_draft_forgets_the_reply_it_stitched() -> None:
    draft = ClaudeReplyDraft()
    pane = _fixture("pane_reply_streaming.txt")
    draft.read(pane, [])

    draft.reset()

    assert draft.read(_scrolled_past_its_first_row(pane), []) == ""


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
