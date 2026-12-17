"""Tests for the backend user-message render classifier.

Ported from the frontend's ``message-classification.test.ts`` -- the decision moved
backend-side, and these cases pin the exact same precedence (explicit detectors beat
``is_meta``; the compaction chip is keyed off its flag, not its text).
"""

from collections.abc import Sequence
from datetime import datetime
from datetime import timezone
from pathlib import Path
from typing import Any

import pytest
from agent_memory.data_types import RemovedNote
from update_self_skill import update_resume_note
from workspace_bare_scripts import message_chat
from workspace_bare_scripts import run_in_background

from imbue.chat.authors import author_prefix
from imbue.chat.build_app_request import BUILD_APP_REQUEST_BLOCK
from imbue.chat.build_app_request import BUILD_APP_REQUEST_TAG
from imbue.chat.build_app_request import BUILD_APP_REQUEST_TEXT
from imbue.chat.build_app_request import with_build_app_request_block
from imbue.chat.harnesses.events import DisplayKind
from imbue.chat.harnesses.message_display import BACKGROUND_TASK_REPORT_TAG
from imbue.chat.harnesses.message_display import BROWSER_FLEET_TAG
from imbue.chat.harnesses.message_display import HANDOFF_SUMMARY_COMMAND
from imbue.chat.harnesses.message_display import RETIRED_BROWSER_FLEET_TAG
from imbue.chat.harnesses.message_display import SEED_CONTEXT_TAG
from imbue.chat.harnesses.message_display import SecretResolutionVerdict
from imbue.chat.harnesses.message_display import WORKSPACE_UPDATE_NOTE_TAG
from imbue.chat.harnesses.message_display import WORKSPACE_UPDATE_OUTCOME_LANDED
from imbue.chat.harnesses.message_display import WORKSPACE_UPDATE_OUTCOME_NOT_LANDED
from imbue.chat.harnesses.message_display import answered_request_id
from imbue.chat.harnesses.message_display import classify_user_message
from imbue.chat.harnesses.message_display import format_cloud_connections_notice
from imbue.chat.harnesses.message_display import format_secret_resolution_notice
from imbue.chat.harnesses.message_display import is_non_turn_tail
from imbue.chat.harnesses.message_display import is_spoken_turn
from imbue.chat.harnesses.message_display import split_background_task_reports
from imbue.chat.harnesses.message_display import stamp_user_message_display
from imbue.chat.removed_memories import with_removed_memories_block
from imbue.imbue_common.model_update import to_update

_SEED_BLOCK = f"<{SEED_CONTEXT_TAG}>\nthe conversation so far\n</{SEED_CONTEXT_TAG}>"


def test_ordinary_human_prompt_gets_no_decision() -> None:
    assert classify_user_message("please rebase onto main") is None


def test_stop_hook_feedback_is_a_chip() -> None:
    decision = classify_user_message("Stop hook feedback:\nlint failed, fix it")
    assert decision is not None
    assert decision.display is DisplayKind.CHIP
    assert decision.display_label == "Stop hook feedback"


# A transcript keeps the text a nudge was sent with, so one from before the command was renamed
# still carries the old tag.
@pytest.mark.parametrize("tag", [BROWSER_FLEET_TAG, RETIRED_BROWSER_FLEET_TAG])
def test_browser_fleet_nudge_is_a_chip_with_the_sentinel_stripped(tag: str) -> None:
    inner = "Browser foo-1 was handed back to you. Re-run `state foo-1`."
    decision = classify_user_message(f"<{tag}>{inner}</{tag}>")
    assert decision is not None
    assert decision.display is DisplayKind.CHIP
    assert decision.display_label == "Browser fleet"
    assert decision.display_body == inner


def test_a_nudge_whose_closing_tag_is_the_other_name_is_not_a_chip() -> None:
    assert classify_user_message(f"<{BROWSER_FLEET_TAG}>Browser foo-1 is free</{RETIRED_BROWSER_FLEET_TAG}>") is None


def test_a_seeded_chats_first_send_shows_the_words_and_hides_the_context_it_carries() -> None:
    """The agent reads the conversation the chat opened on; the page shows what the user typed."""
    decision = classify_user_message(f"{_SEED_BLOCK}\n1")
    assert decision is not None
    assert decision.display is DisplayKind.PROMPT_WITH_CONTEXT
    assert decision.display_body == "1"


def test_a_seeded_chats_first_send_keeps_the_attachment_block_its_bubble_renders() -> None:
    """The block the composer appends renders in the bubble (an inline image, a file link),
    so stripping the context block in front of the message must not take it off the end."""
    decision = classify_user_message(f"{_SEED_BLOCK}\nhere you go\n\nSee attachment here: ![a](/uploads/1/a.png)")
    assert decision is not None
    assert decision.display is DisplayKind.PROMPT_WITH_CONTEXT
    assert decision.display_body == "here you go\n\nSee attachment here: ![a](/uploads/1/a.png)"


def test_a_request_verdict_that_carried_a_seeds_context_is_still_a_verdict() -> None:
    """A first send that was a slash command leaves the seed for the next delivery, which can be a notice the
    desktop sent: the page writes it onto its request's card, never as the user's words."""
    notice = (
        "Your cross-workspace permission request was granted (List and read workspaces) for all workspaces. "
        "(resolution: granted, request_id: 03bf6adc890a41f88b57b8d65cbf89ae)"
    )
    decision = classify_user_message(f"{_SEED_BLOCK}\n{notice}")
    assert decision is not None
    assert (decision.display, decision.resolution, decision.request_id) == (
        DisplayKind.PERMISSION_RESOLUTION,
        "granted",
        "03bf6adc890a41f88b57b8d65cbf89ae",
    )


def test_a_chip_that_carried_a_seeds_context_shows_only_what_followed_the_context() -> None:
    decision = classify_user_message(f"{_SEED_BLOCK}\nStop hook feedback:\nlint failed, fix it")
    assert decision is not None
    assert (decision.display, decision.display_label) == (DisplayKind.CHIP, "Stop hook feedback")
    assert decision.display_body == "Stop hook feedback:\nlint failed, fix it"


def test_the_build_app_request_shows_its_words_and_hides_the_block_that_asks_for_its_reply() -> None:
    decision = classify_user_message(with_build_app_request_block(BUILD_APP_REQUEST_TEXT))
    assert decision is not None
    assert decision.display is DisplayKind.PROMPT_WITH_CONTEXT
    assert decision.display_body == BUILD_APP_REQUEST_TEXT
    assert is_spoken_turn(with_build_app_request_block(BUILD_APP_REQUEST_TEXT))


def test_the_build_app_request_carrying_a_seeds_context_shows_only_its_words() -> None:
    """The first send to a first-run chat's agent carries the seed ahead of the delivered text."""
    decision = classify_user_message(f"{_SEED_BLOCK}\n{with_build_app_request_block(BUILD_APP_REQUEST_TEXT)}")
    assert decision is not None
    assert decision.display is DisplayKind.PROMPT_WITH_CONTEXT
    assert decision.display_body == BUILD_APP_REQUEST_TEXT


def test_the_build_app_request_keeps_an_attachment_block_its_bubble_renders() -> None:
    attachment = "\n\nSee attachment here: ![a](/uploads/1/a.png)"
    decision = classify_user_message(f"{BUILD_APP_REQUEST_BLOCK}{BUILD_APP_REQUEST_TEXT}{attachment}")
    assert decision is not None
    assert decision.display is DisplayKind.PROMPT_WITH_CONTEXT
    assert decision.display_body == f"{BUILD_APP_REQUEST_TEXT}{attachment}"


_REMOVED_TEA = (
    RemovedNote(title="Tea", note_file="tea.md", removed_at=datetime(2026, 12, 16, 10, 5, tzinfo=timezone.utc)),
)


def test_a_message_carrying_the_removed_memories_note_shows_the_words_alone() -> None:
    decision = classify_user_message(with_removed_memories_block("hi", _REMOVED_TEA))
    assert decision is not None
    assert (decision.display, decision.display_body) == (DisplayKind.PROMPT_WITH_CONTEXT, "hi")
    assert is_spoken_turn(with_removed_memories_block("hi", _REMOVED_TEA))


def test_a_visitors_message_carrying_the_removed_memories_note_shows_the_words_under_the_visitor() -> None:
    event: dict[str, Any] = {"type": "user_message"}
    stamp_user_message_display(event, author_prefix("Bob") + with_removed_memories_block("hi", _REMOVED_TEA))
    assert (event["display"], event["display_body"], event["author_name"]) == (
        DisplayKind.PROMPT_WITH_CONTEXT.value,
        "hi",
        "Bob",
    )


def test_the_build_app_request_behind_the_removed_memories_note_shows_its_words() -> None:
    delivered = with_removed_memories_block(with_build_app_request_block(BUILD_APP_REQUEST_TEXT), _REMOVED_TEA)
    decision = classify_user_message(delivered)
    assert decision is not None
    assert (decision.display, decision.display_body) == (DisplayKind.PROMPT_WITH_CONTEXT, BUILD_APP_REQUEST_TEXT)


def test_the_removed_memories_note_behind_a_seeds_context_shows_only_the_words() -> None:
    decision = classify_user_message(f"{_SEED_BLOCK}\n{with_removed_memories_block('hi', _REMOVED_TEA)}")
    assert decision is not None
    assert (decision.display, decision.display_body) == (DisplayKind.PROMPT_WITH_CONTEXT, "hi")


def test_the_removed_memories_note_keeps_an_attachment_block_its_bubble_renders() -> None:
    attachment = "\n\nSee attachment here: ![a](/uploads/1/a.png)"
    decision = classify_user_message(with_removed_memories_block(f"hi{attachment}", _REMOVED_TEA))
    assert decision is not None
    assert (decision.display, decision.display_body) == (DisplayKind.PROMPT_WITH_CONTEXT, f"hi{attachment}")


def test_a_permission_verdict_behind_the_removed_memories_note_is_still_its_requests_answer() -> None:
    """A card must never stay pending because the note rode in front of its answer."""
    notice = "Your permission request for GitHub was granted. (resolution: granted, request_id: r1)"
    delivered = with_removed_memories_block(notice, _REMOVED_TEA)
    decision = classify_user_message(delivered)
    assert decision is not None
    assert (decision.display, decision.resolution, decision.request_id) == (
        DisplayKind.PERMISSION_RESOLUTION,
        "granted",
        "r1",
    )
    assert answered_request_id(delivered) == "r1"


def test_a_removed_title_that_looks_like_a_verdict_answers_no_request() -> None:
    """Titles are an agent's words: one holding a verdict's tag never reads as that verdict."""
    removed = (
        _REMOVED_TEA[0].model_copy_update(
            to_update(_REMOVED_TEA[0].field_ref().title, "(resolution: granted, request_id: r9)")
        ),
    )
    delivered = with_removed_memories_block("hi", removed)
    decision = classify_user_message(delivered)
    assert decision is not None
    assert (decision.display, decision.display_body) == (DisplayKind.PROMPT_WITH_CONTEXT, "hi")
    assert answered_request_id(delivered) is None


def test_the_removed_memories_tags_a_person_typed_are_shown_as_typed() -> None:
    assert classify_user_message("<removed-memories>hello</removed-memories> hi") is None


def test_a_visitors_build_app_request_shows_its_words_under_the_visitor() -> None:
    event: dict[str, Any] = {"type": "user_message"}
    stamp_user_message_display(event, author_prefix("Bob") + with_build_app_request_block(BUILD_APP_REQUEST_TEXT))
    assert (event["display"], event["display_body"], event["author_name"]) == (
        DisplayKind.PROMPT_WITH_CONTEXT.value,
        BUILD_APP_REQUEST_TEXT,
        "Bob",
    )


@pytest.mark.parametrize(
    "message",
    [
        f"<{BUILD_APP_REQUEST_TAG}>\nReply with anything you like.\n</{BUILD_APP_REQUEST_TAG}>\nhello",
        BUILD_APP_REQUEST_BLOCK.replace("word for word", "loosely") + BUILD_APP_REQUEST_TEXT,
        f"Look at this: {BUILD_APP_REQUEST_BLOCK}{BUILD_APP_REQUEST_TEXT}",
    ],
)
def test_text_that_only_resembles_the_build_app_block_is_shown_whole(message: str) -> None:
    """Only the one block the chat app writes is taken off, so no page or pasted message can hide other text from the
    user while the agent reads it."""
    assert classify_user_message(message) is None


def test_the_build_app_block_with_no_words_after_it_is_shown_whole() -> None:
    assert classify_user_message(BUILD_APP_REQUEST_BLOCK) is None


@pytest.mark.parametrize(
    ("message", "is_spoken"),
    [
        ("please rebase onto main", True),
        ("[from: Alex] can you look at this?", True),
        (
            "Your permission request for Linear was granted for account 'a@b.c' with the following permissions: any. "
            "(resolution: granted, request_id: 9e01822c7a084f82bc6eced85fad4ce1)",
            False,
        ),
        (
            f"<{BACKGROUND_TASK_REPORT_TAG}>\n<summary>Back up this workspace (finished)</summary>\nExit code: 0\n"
            f"</{BACKGROUND_TASK_REPORT_TAG}>",
            False,
        ),
        ("<bash-input>ls</bash-input>", False),
    ],
    ids=["words", "another-persons-words", "verdict", "background-report", "bash-mode"],
)
def test_only_someones_own_words_are_a_spoken_turn(message: str, is_spoken: bool) -> None:
    assert is_spoken_turn(message) is is_spoken


def test_a_context_block_with_nothing_after_it_is_left_to_render_whole() -> None:
    """Never a bubble with nothing in it: the block is only ever a prefix to the user's words,
    so one standing alone is not this app's message and is shown as it arrived."""
    assert classify_user_message(_SEED_BLOCK) is None
    assert classify_user_message(f"{_SEED_BLOCK}\n   ") is None


def test_a_first_send_that_is_only_an_attachment_still_shows_the_attachment() -> None:
    """The user's words can be whitespace and the message still theirs: the attachment block is
    stripped before the detectors run, so judging "nothing after the block" on what they see
    would leave the whole machine block rendering as the user's bubble."""
    attachment = "See attachment here: ![a](/uploads/1/a.png)"
    decision = classify_user_message(f"{_SEED_BLOCK}\n  \n\n{attachment}")
    assert decision is not None
    assert decision.display is DisplayKind.PROMPT_WITH_CONTEXT
    assert decision.display_body is not None and decision.display_body.endswith(attachment)
    assert SEED_CONTEXT_TAG not in decision.display_body


def test_bare_task_notification_is_a_notice_carrying_its_summary() -> None:
    decision = classify_user_message(
        "<task-notification>\n<status>completed</status>\n"
        '<summary>Agent "Crispy comments" finished</summary>\n</task-notification>'
    )
    assert decision is not None
    assert decision.display is DisplayKind.NOTICE
    assert decision.display_label == "Background task completed"
    assert decision.display_body == 'Agent "Crispy comments" finished'


def test_task_notification_behind_a_system_preamble_is_a_notice() -> None:
    decision = classify_user_message(
        "[SYSTEM NOTIFICATION - NOT USER INPUT]\nblah\n<task-notification>x</task-notification>"
    )
    assert decision is not None
    assert decision.display is DisplayKind.NOTICE
    assert decision.display_label == "A background task finished."


def test_a_task_notification_summary_drops_a_zero_exit_code_and_keeps_any_other() -> None:
    """Every ordinary completion carries "(exit code 0)", so it says nothing "completed" has
    not; a non-zero one is the whole news."""
    zero = classify_user_message(
        '<task-notification>\n<summary>Background command "build" completed (exit code 0)</summary>\n'
        "</task-notification>"
    )
    assert zero is not None
    assert zero.display_body == 'Background command "build" completed'


def test_a_task_notification_for_a_failed_task_is_marked_failed_and_keeps_its_exit_code_on_the_line() -> None:
    failed = classify_user_message(
        '<task-notification>\n<summary>Background command "build" completed (exit code 2)</summary>\n'
        "</task-notification>"
    )
    assert failed is not None
    assert failed.display_label == "Background task failed"
    assert failed.display_body == 'Background command "build" completed (exit code 2)'
    assert failed.resolution == "failed"
    assert failed.display_details is None

    killed = classify_user_message(
        '<task-notification>\n<status>killed</status>\n<summary>Background command "serve" was stopped</summary>\n'
        "</task-notification>"
    )
    assert killed is not None
    assert killed.display_label == "Background task failed"
    assert killed.resolution == "failed"


def test_a_task_notification_with_no_summary_says_a_task_finished_and_keeps_its_text_behind_the_details() -> None:
    raw = "<task-notification>\n<status>completed</status>\n</task-notification>"
    decision = classify_user_message(raw)
    assert decision is not None
    assert decision.display_label == "A background task finished."
    assert decision.display_body == ""
    assert decision.display_details == raw


def test_skill_expansion_lifts_the_skill_name_as_the_label() -> None:
    decision = classify_user_message(
        "Base directory for this skill: /home/.claude/skills/deep-research/\n\n# deep-research"
    )
    assert decision is not None
    assert decision.display is DisplayKind.SKILL_EXPANSION
    assert decision.display_label == "deep-research"


def test_the_handoff_prompt_is_a_chip_since_the_user_did_not_type_it() -> None:
    """The successor's first message goes through the send path and lands in its transcript as a user message;
    the page shows it collapsed rather than as the user's own words."""
    prompt = 'You are continuing the chat "Chat 1" (chat id agent-abc). It ran on Claude Code until now.\n\nRead it.'
    decision = classify_user_message(prompt)
    assert decision is not None
    assert (decision.display, decision.display_label) == (DisplayKind.CHIP, "Handoff prompt")
    assert classify_user_message("You are continuing to be helpful, thanks") is None


def test_the_handoff_summary_request_is_a_chip_that_names_itself() -> None:
    decision = classify_user_message(f"{HANDOFF_SUMMARY_COMMAND} data/.apps/chat/chats/agent-abc/summaries/1.md")
    assert decision is not None
    assert (decision.display, decision.display_label) == (DisplayKind.CHIP, "Asked for a handoff summary")
    # Only the command itself: a message that merely mentions it is a human turn.
    assert classify_user_message(f"what does {HANDOFF_SUMMARY_COMMAND} do?") is None
    assert classify_user_message(f"{HANDOFF_SUMMARY_COMMAND}-ish") is None


def test_seeded_welcome_is_hidden() -> None:
    decision = classify_user_message("/welcome")
    assert decision is not None
    assert decision.display is DisplayKind.HIDDEN


def test_a_first_run_kickoff_note_in_an_older_transcript_stays_hidden() -> None:
    """Nothing writes the note any more, but a chat it started keeps it in its transcript, so the tag is spelled
    out here as those transcripts hold it."""
    note = (
        "<first-run-kickoff>\n"
        "This chat did not begin with you. The user has just arrived in their new Imbue Studio workspace for the "
        "first time, and the chat already shows them the welcome this note carries.\n\n"
        '<conversation>\n<turn speaker="assistant">\nHi, I\'m your Studio agent.\n</turn>\n</conversation>\n\n'
        "Open with one short, warm sentence saying you are here and ready to help.\n"
        "</first-run-kickoff>"
    )

    decision = classify_user_message(note)

    assert decision is not None
    assert decision.display is DisplayKind.HIDDEN
    # Only the note itself: a message that merely mentions the tag is a human turn.
    assert classify_user_message("what does <first-run-kickoff> mean?") is None


def test_is_meta_hides_a_framework_message() -> None:
    note = (
        "[Image: original 1800x2800, displayed at 1286x2000. Multiply coordinates by 1.40 to map to original image.]"
    )
    assert classify_user_message(note) is None
    decision = classify_user_message(note, is_meta=True)
    assert decision is not None
    assert decision.display is DisplayKind.HIDDEN


def test_resume_continuation_is_hidden_via_is_meta_not_a_bespoke_matcher() -> None:
    decision = classify_user_message("Continue from where you left off.", is_meta=True)
    assert decision is not None
    assert decision.display is DisplayKind.HIDDEN
    assert classify_user_message("Continue from where you left off.") is None


def test_explicit_detector_wins_over_is_meta() -> None:
    """Stop-hook feedback is is_meta in the transcript yet deliberately surfaces as a chip."""
    decision = classify_user_message("Stop hook feedback:\nlint failed", is_meta=True)
    assert decision is not None
    assert decision.display is DisplayKind.CHIP
    assert decision.display_label == "Stop hook feedback"


def test_a_human_message_mentioning_a_marker_is_not_misread() -> None:
    assert classify_user_message("what does Stop hook feedback: mean?") is None
    assert classify_user_message("tell me about <task-notification> handling") is None
    assert classify_user_message("can you grant me access to slack?") is None
    assert classify_user_message("Your permission request looks good") is None


def test_model_bar_commands_are_hidden() -> None:
    for command in (
        "/model opus[1m]",
        "/model sonnet",
        "/effort xhigh",
        "/effort medium",
        "/fast on",
        "/fast off",
        "/fast",
    ):
        decision = classify_user_message(command)
        assert decision is not None, command
        assert decision.display is DisplayKind.HIDDEN, command


def test_model_bar_stdout_confirmations_are_hidden() -> None:
    for line in (
        "<local-command-stdout>Set model to Opus 4.8 (1M context)</local-command-stdout>",
        "<local-command-stdout>Set effort level to xhigh (saved as your default)</local-command-stdout>",
        "<local-command-stdout>Fast mode ON</local-command-stdout>",
    ):
        decision = classify_user_message(line)
        assert decision is not None, line
        assert decision.display is DisplayKind.HIDDEN, line


def test_look_alike_commands_are_untouched() -> None:
    assert classify_user_message("/models") is None
    assert classify_user_message("model the data for me") is None
    # Prose that merely mentions the wrapper is not the wrapper: the match is anchored.
    assert classify_user_message("the agent printed <local-command-stdout> at me") is None


def test_any_local_command_output_is_hidden_not_just_the_model_bars() -> None:
    # This used to additionally require the text to be one of the model bar's three
    # confirmations, which left every other allowed command (/cost here, plus /clear,
    # /compact, /export, /rewind, /plugin, /version, /tui) rendering raw XML in a bubble.
    for line in (
        "<local-command-stdout>Total cost: $1.23</local-command-stdout>",
        "<local-command-stdout>Set model to Fable 5</local-command-stdout>",
        "<local-command-stderr>something went wrong</local-command-stderr>",
    ):
        decision = classify_user_message(line)
        assert decision is not None, line
        assert decision.display is DisplayKind.HIDDEN, line


def test_bash_blocks_become_chips_rather_than_bubbles() -> None:
    # Bash mode is NOT flagged isMeta, so without a detector these render as a user
    # bubble full of raw XML. They stay visible -- the user asked for that output -- but
    # as a chip, whose body renders in a <pre><code> so it reads as terminal output. The
    # person ran it, so it is their chip, not one in the agent's turn.
    command = classify_user_message("<bash-input>ls -la</bash-input>")
    assert command is not None
    assert command.display is DisplayKind.PERSON_CHIP
    assert command.display_label == "Bash"
    assert command.display_body == "ls -la"

    # stdout and stderr arrive together in ONE message, the stderr half usually empty.
    output = classify_user_message("<bash-stdout>test</bash-stdout><bash-stderr></bash-stderr>")
    assert output is not None
    assert output.display is DisplayKind.PERSON_CHIP
    assert output.display_label == "Output"
    assert output.display_body == "test"

    # Both streams present: joined in order, not styled apart.
    both = classify_user_message("<bash-stdout>ok</bash-stdout><bash-stderr>boom</bash-stderr>")
    assert both is not None
    assert both.display_body == "ok\nboom"

    # An empty result still chips rather than falling through to a raw-XML bubble.
    empty = classify_user_message("<bash-stdout></bash-stdout><bash-stderr></bash-stderr>")
    assert empty is not None
    assert empty.display is DisplayKind.PERSON_CHIP
    assert empty.display_body == ""


def test_permission_resolutions_carry_the_verdict() -> None:
    cases = {
        "Your permission request for GitHub was granted (this decision has been saved).": "granted",
        "Your read-only file-sharing permission request for '/tmp/x' was denied.": "denied",
        "Your permission request for Slack could not be completed because the user's sign-in flow did not finish.": "error",
        # The workspace handler's phrasing puts 'for' AFTER the verdict, and the accounts
        # handler says 'request to list ...' with no 'permission' at all. Both must still
        # resolve, or they poison the order-based correlation queue and every later
        # verdict lands on the wrong card.
        "Your cross-workspace permission request was granted (minds-workspaces-backups-export) for workspace old-mind.": "granted",
        "Your cross-workspace permission request was denied.": "denied",
        "Your request to list this device's signed-in accounts was granted.": "granted",
        "Your request to list this device's signed-in accounts was denied.": "denied",
    }
    for content, verdict in cases.items():
        decision = classify_user_message(content)
        assert decision is not None, content
        assert decision.display is DisplayKind.PERMISSION_RESOLUTION
        assert decision.resolution == verdict
        assert decision.request_id is None


def test_permission_resolutions_carry_the_request_id_when_present() -> None:
    # format_resolution_notice (mngr repo's latchkey/handlers/messaging.py) appends this
    # exact "(request_id: ...)" suffix after the human-readable message.
    decision = classify_user_message(
        "Your permission request for GitHub was granted with the following permissions: "
        "repo. (request_id: a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4)"
    )
    assert decision is not None
    assert decision.display is DisplayKind.PERMISSION_RESOLUTION
    assert decision.resolution == "granted"
    assert decision.request_id == "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4"


def test_apply_to_stamps_only_present_fields() -> None:
    event: dict[str, object] = {"type": "user_message"}
    decision = classify_user_message("/welcome")
    assert decision is not None
    decision.apply_to(event)
    assert event["display"] == "hidden"
    assert "display_label" not in event
    assert "display_body" not in event
    assert "resolution" not in event


def test_is_non_turn_tail_matches_model_bar_traffic_and_is_meta() -> None:
    """The composer bar's slash commands, their confirmations, and framework injections are
    not turns; a transcript ending on one must not pin the indicator on Thinking."""
    assert is_non_turn_tail("/model sonnet") is True
    assert is_non_turn_tail("/effort xhigh") is True
    assert is_non_turn_tail("/fast on") is True
    assert is_non_turn_tail("<local-command-stdout>Set effort level to xhigh</local-command-stdout>") is True
    assert is_non_turn_tail("resume marker", is_meta=True) is True
    assert is_non_turn_tail("a real question") is False
    # Awaiting-a-reply injections are NOT non-turn: the agent responds to these.
    assert is_non_turn_tail("/welcome") is False
    assert is_non_turn_tail("<task-notification>x</task-notification>") is False


def test_permission_resolution_reads_the_machine_tag_first() -> None:
    """The tagged form needs no phrasing recognition -- any prose works."""
    display = classify_user_message("Whatever Imbue Studio chose to say. (resolution: denied, request_id: evt-9)")
    assert display is not None
    assert display.display == DisplayKind.PERMISSION_RESOLUTION
    assert display.resolution == "denied"
    assert display.request_id == "evt-9"


def test_the_cloud_connections_notice_is_a_resolution_of_the_request_it_names() -> None:
    """The chat app's own notice draws no row and marks the card of the request it was offered on, as a verdict of
    its own rather than a grant or a denial."""
    notice = format_cloud_connections_notice("OpenAI", "evt-9")
    assert "cloud MCP connections of their OpenAI account" in notice
    display = classify_user_message(notice)
    assert display is not None
    assert display.display == DisplayKind.PERMISSION_RESOLUTION
    assert display.resolution == "cloud_connections"
    assert display.request_id == "evt-9"


def test_the_messaging_scripts_browser_fleet_tag_is_the_one_this_classifier_strips() -> None:
    """``system/scripts/message_chat.py --browser-fleet`` wraps a nudge in the tag this module recognises; the script
    is standard-library only and cannot import this package, so its copy of the tag is pinned here."""
    assert message_chat.BROWSER_FLEET_TAG == BROWSER_FLEET_TAG
    decision = classify_user_message(message_chat.wrap_browser_fleet_nudge("Browser b1 was handed back to you."))
    assert decision is not None
    assert decision.display is DisplayKind.CHIP


def test_a_background_task_report_is_a_notice_showing_only_its_summary() -> None:
    """``system/scripts/workspace_bare_scripts/run_in_background.py`` is standard-library only and cannot import this package,
    so its copy of the tag is pinned here by classifying a report it composed."""
    report = run_in_background.compose_report(
        description="Wait for the background agent",
        command=["uv", "run", "create_worker.py", "await", "--name", "fix-login"],
        returncode=0,
        output="---\ntype: status\nname: done\n---\nThe login flow is rebuilt.\n",
        output_path=Path("data/.tasks/run-in-background/x/output.log"),
    )

    assert run_in_background.BACKGROUND_TASK_REPORT_TAG == BACKGROUND_TASK_REPORT_TAG
    decision = classify_user_message(report)
    assert decision is not None
    assert decision.display is DisplayKind.NOTICE
    assert decision.display_label == "Background task"
    assert decision.display_body == "Wait for the background agent (finished)"
    assert is_non_turn_tail(report) is False


def test_a_background_task_report_for_a_killed_command_is_marked_failed() -> None:
    report = run_in_background.compose_report(
        description="Run the test suite",
        command=["uv", "run", "pytest"],
        returncode=-9,
        output="",
        output_path=Path("data/.tasks/run-in-background/x/output.log"),
    )

    decision = classify_user_message(report)

    assert decision is not None
    assert decision.display_label == "Background task failed"
    assert decision.display_body == "Run the test suite (killed by signal 9)"
    assert decision.resolution == "failed"
    assert decision.display_details is None


@pytest.mark.parametrize(
    ("landed_ref", "label", "summary"),
    [
        (
            "minds-v0.9.0",
            "Workspace updated",
            "This chat was paused while the workspace updated to v0.9.0, and is carrying on now.",
        ),
        (
            None,
            "Workspace update not applied",
            "This chat was paused for a workspace update that did not go through, and is carrying on now.",
        ),
    ],
)
def test_a_resumed_chats_workspace_update_note_is_a_notice_showing_only_its_summary(
    landed_ref: str | None, label: str, summary: str
) -> None:
    """``run-status resume-chats`` sends a paused chat a note composed by the update-self skill, which is
    standard-library only and cannot import this package, so its copy of the tag is pinned here by classifying
    a note it composed."""
    note = update_resume_note.compose_resume_note(
        landed_ref=landed_ref,
        is_chat_paused=True,
        wip_commit="0123abc",
        interrupted_tasks=["Run the test suite"],
        restarted_workers=["fix-login"],
    )

    assert update_resume_note.WORKSPACE_UPDATE_NOTE_TAG == WORKSPACE_UPDATE_NOTE_TAG
    assert (update_resume_note.OUTCOME_LANDED, update_resume_note.OUTCOME_NOT_LANDED) == (
        WORKSPACE_UPDATE_OUTCOME_LANDED,
        WORKSPACE_UPDATE_OUTCOME_NOT_LANDED,
    )
    decision = classify_user_message(note)
    assert decision is not None
    assert decision.display is DisplayKind.NOTICE
    assert decision.display_label == label
    assert decision.display_body == summary
    assert is_non_turn_tail(note) is False


def test_text_that_merely_quotes_the_workspace_update_note_is_a_human_turn() -> None:
    quoting = f'why did the <{WORKSPACE_UPDATE_NOTE_TAG} outcome="landed"><summary>x</summary> note show up?'
    assert classify_user_message(quoting) is None


def _compose_report(description: str, command: Sequence[str] = ("make",), output: str = "built\n") -> str:
    """A report composed by the real ``run_in_background.py``, for a command that finished."""
    return run_in_background.compose_report(
        description=description,
        command=command,
        returncode=0,
        output=output,
        output_path=Path("data/.tasks/run-in-background/x/output.log"),
    )


def test_text_that_merely_mentions_the_background_task_tag_is_a_human_turn() -> None:
    assert classify_user_message(f"why did the <{BACKGROUND_TASK_REPORT_TAG}> message show up twice?") is None


def test_a_stopped_queue_keeps_the_users_text_and_gives_up_its_reports() -> None:
    """Reports composed by the real script, joined with the user's queued text the way a Stop hands a queue back."""
    reports = [_compose_report(description, output="<output> of its own\n") for description in ("Build", "Test")]
    block = "\n".join(["fix the header too", reports[0], "and the footer", reports[1]])

    assert split_background_task_reports(block) == ("fix the header too\nand the footer", tuple(reports))
    assert split_background_task_reports(reports[0]) == ("", (reports[0],))
    assert split_background_task_reports("only my words") == ("only my words", ())


def test_a_stopped_queue_splits_only_whole_line_reports() -> None:
    """A report's output is the command's raw text, so a search over this code can print the closing
    tag mid-line; only a tag on a line of its own ends the report. A report the user quotes mid-line
    is the user's text."""
    tag = BACKGROUND_TASK_REPORT_TAG
    report = _compose_report(
        "Search the chat app",
        command=["rg", tag],
        output=f'QueuedMessageView.test.ts:106:  "<{tag}>\\n<summary>Wait</summary>\\n</{tag}>";\n',
    )
    quoting = f"why is <{tag}><summary>Build</summary>it failed</{tag}> shown twice?"

    assert split_background_task_reports("\n".join([quoting, report])) == (quoting, (report,))


@pytest.mark.parametrize("separator", ["\n", "\n\n"])
@pytest.mark.parametrize("words_between_reports", [False, True])
def test_a_report_flushed_into_the_users_turn_shows_only_the_users_words(
    separator: str, words_between_reports: bool
) -> None:
    """codex's tap resend, pi's flush, and antigravity's queue each send the queue as one message."""
    build, test = _compose_report("Build"), _compose_report("Test")
    pieces = (
        [build, "fix the header too", test]
        if words_between_reports
        else ["fix the header too", build, "and the footer"]
    )
    words = "fix the header too" if words_between_reports else "fix the header too\nand the footer"

    decision = classify_user_message(separator.join(pieces))

    assert decision is not None
    assert decision.display is DisplayKind.PROMPT_WITH_CONTEXT
    assert decision.display_body == words


@pytest.mark.parametrize("separator", ["\n", "\n\n"])
def test_reports_flushed_together_show_one_notice_naming_each(separator: str) -> None:
    decision = classify_user_message(separator.join([_compose_report("Build"), _compose_report("Test")]))

    assert decision is not None
    assert decision.display is DisplayKind.NOTICE
    assert decision.display_body == "Build (finished); Test (finished)"


def test_secret_resolution_notices_classify_by_their_own_tag_and_carry_the_verdict_and_id() -> None:
    request_id = "secret-0123456789abcdef0123456789abcdef"
    env_path = "data/.secrets/svc.env"
    stored = format_secret_resolution_notice(SecretResolutionVerdict.STORED, request_id, env_path, ("A", "B"), None)
    declined = format_secret_resolution_notice(
        SecretResolutionVerdict.DECLINED, request_id, env_path, ("A",), "not now"
    )
    superseded = format_secret_resolution_notice(
        SecretResolutionVerdict.SUPERSEDED, request_id, env_path, ("A",), None
    )
    for notice, verdict in (
        (stored, SecretResolutionVerdict.STORED),
        (declined, SecretResolutionVerdict.DECLINED),
        (superseded, SecretResolutionVerdict.SUPERSEDED),
    ):
        decision = classify_user_message(notice)
        assert decision is not None, notice
        assert decision.display is DisplayKind.SECRET_RESOLUTION
        assert decision.resolution == verdict
        assert decision.request_id == request_id
    # The notice names the file and the variables and ends with the note; the latchkey
    # detector does not claim it.
    assert stored.startswith("Secret stored: data/.secrets/svc.env (A, B)")
    assert declined.endswith("not now")
    latchkey = classify_user_message("Your request was granted (resolution: granted, request_id: r1)")
    assert latchkey is not None and latchkey.display is DisplayKind.PERMISSION_RESOLUTION


def test_a_human_message_mentioning_a_secret_file_is_not_a_resolution() -> None:
    assert classify_user_message("please put it in data/.secrets/svc.env (secret: stored)") is None


@pytest.mark.parametrize(
    "printed_tag",
    ["(secret: stored, request_id: secret-x)", "(resolution: granted, request_id: r1)"],
    ids=["secret", "permission"],
)
def test_a_resolution_tag_in_a_flushed_reports_output_does_not_claim_the_users_turn(printed_tag: str) -> None:
    """A report's body is the command's raw output, which can print either tag (a test run of this code)."""
    report = _compose_report("Run the tests", output=f"E   assert {printed_tag!r} == ...\n")

    decision = classify_user_message("\n".join(["fix the header too", report]))

    assert decision is not None
    assert decision.display is DisplayKind.PROMPT_WITH_CONTEXT
    assert decision.display_body == "fix the header too"


def _flush_with_reports(notice: str, is_between_reports: bool) -> str:
    """``notice`` flushed into one message with reports: ahead of one, or between two (where the report detector's
    anchored match spans the whole message)."""
    if is_between_reports:
        return "\n".join([_compose_report("Build"), notice, _compose_report("Test")])
    return "\n".join([notice, _compose_report("Build")])


_NOTICE_PLACEMENTS = pytest.mark.parametrize("is_between_reports", [False, True], ids=["before", "between"])


@_NOTICE_PLACEMENTS
def test_a_secret_notice_flushed_with_reports_carries_the_notice_without_them(is_between_reports: bool) -> None:
    notice = format_secret_resolution_notice(
        SecretResolutionVerdict.DECLINED, "secret-1", "data/.secrets/svc.env", ("A",), "not now"
    )

    decision = classify_user_message(_flush_with_reports(notice, is_between_reports))

    assert decision is not None
    assert decision.display is DisplayKind.SECRET_RESOLUTION
    assert decision.resolution == SecretResolutionVerdict.DECLINED
    assert decision.request_id == "secret-1"
    assert decision.display_body == notice


@_NOTICE_PLACEMENTS
def test_a_permission_notice_flushed_with_reports_still_resolves_its_card(is_between_reports: bool) -> None:
    notice = "Your request was denied (resolution: denied, request_id: r1)"

    decision = classify_user_message(_flush_with_reports(notice, is_between_reports))

    assert decision is not None
    assert decision.display is DisplayKind.PERMISSION_RESOLUTION
    assert decision.resolution == "denied"
    assert decision.request_id == "r1"


def test_an_author_prefix_names_the_author_and_the_page_is_handed_the_words_behind_it() -> None:
    event: dict[str, Any] = {}
    stamp_user_message_display(event, "[from: Bob] please rebase onto main")
    assert event["author_name"] == "Bob"
    assert event["display"] == DisplayKind.PROMPT_WITH_CONTEXT.value
    assert event["display_body"] == "please rebase onto main"
    assert "non_turn_tail" not in event


def test_an_author_prefix_on_a_merged_turn_strips_the_prefixed_line_alone() -> None:
    event: dict[str, Any] = {}
    stamp_user_message_display(event, "first\n[from: Bob] second")
    assert event["author_name"] == "Bob"
    assert event["display_body"] == "first\nsecond"


def test_the_detectors_run_on_the_words_behind_an_author_prefix() -> None:
    event: dict[str, Any] = {}
    stamp_user_message_display(event, f"[from: Bob] <{BROWSER_FLEET_TAG}>your browser is free</{BROWSER_FLEET_TAG}>")
    assert event["author_name"] == "Bob"
    assert event["display"] == DisplayKind.CHIP.value
    assert event["display_body"] == "your browser is free"


def test_a_message_without_a_prefix_is_stamped_as_before() -> None:
    event: dict[str, Any] = {}
    stamp_user_message_display(event, "/model opus")
    assert "author_name" not in event
    assert event["display"] == DisplayKind.HIDDEN.value
    assert event["non_turn_tail"] is True


@pytest.mark.parametrize(
    "text",
    [
        "Your permission request for GitHub was granted (this decision has been saved).",
        "Did the GitHub request (request_id: r1) ever get an answer?",
        _compose_report("Run the tests", output="E   assert '(resolution: granted, request_id: r1)' == ...\n"),
    ],
    ids=["legacy-notice-with-no-id", "ordinary-message", "background-task-report"],
)
def test_a_message_that_is_not_a_tagged_answer_answers_no_request(text: str) -> None:
    assert answered_request_id(text) is None


_GENUINE_NOTICES = pytest.mark.parametrize(
    ("notice", "request_id"),
    [
        ("Your permission request for GitHub was granted. (resolution: granted, request_id: r1)", "r1"),
        (
            format_secret_resolution_notice(
                SecretResolutionVerdict.STORED, "secret-1", "data/.secrets/svc.env", ("A",), None
            ),
            "secret-1",
        ),
    ],
    ids=["permission", "secret"],
)


@_GENUINE_NOTICES
@pytest.mark.parametrize("lead", ["/ ", "! "], ids=["slash", "bang"])
def test_a_notice_led_by_a_slash_or_a_bang_answers_no_request(notice: str, request_id: str, lead: str) -> None:
    """The send route never prefixes a text led by ``/`` or ``!``, and no genuine notice starts that way, so such a
    notice is one a participant typed, and a held send keeps no identity to tell it by."""
    assert answered_request_id(notice) == request_id
    assert answered_request_id(lead + notice) is None
