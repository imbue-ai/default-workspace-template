"""Tests for the backend user-message render classifier.

Ported from the frontend's ``message-classification.test.ts`` -- the decision moved
backend-side, and these cases pin the exact same precedence (explicit detectors beat
``is_meta``; the compaction chip is keyed off its flag, not its text).
"""

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from update_self_skill import update_resume_note
from workspace_bare_scripts import message_chat
from workspace_bare_scripts import run_in_background

from imbue.chat.harnesses.events import DisplayKind
from imbue.chat.harnesses.message_display import BACKGROUND_TASK_REPORT_TAG
from imbue.chat.harnesses.message_display import BROWSER_FLEET_TAG
from imbue.chat.harnesses.message_display import HANDOFF_SUMMARY_COMMAND
from imbue.chat.harnesses.message_display import SEED_CONTEXT_TAG
from imbue.chat.harnesses.message_display import SecretResolutionVerdict
from imbue.chat.harnesses.message_display import WORKSPACE_UPDATE_NOTE_TAG
from imbue.chat.harnesses.message_display import WORKSPACE_UPDATE_OUTCOME_LANDED
from imbue.chat.harnesses.message_display import WORKSPACE_UPDATE_OUTCOME_NOT_LANDED
from imbue.chat.harnesses.message_display import classify_user_message
from imbue.chat.harnesses.message_display import format_secret_resolution_notice
from imbue.chat.harnesses.message_display import is_non_turn_tail
from imbue.chat.harnesses.message_display import split_background_task_reports
from imbue.chat.harnesses.message_display import stamp_user_message_display

_SEED_BLOCK = f"<{SEED_CONTEXT_TAG}>\nthe conversation so far\n</{SEED_CONTEXT_TAG}>"


def test_ordinary_human_prompt_gets_no_decision() -> None:
    assert classify_user_message("please rebase onto main") is None


def test_stop_hook_feedback_is_a_chip() -> None:
    decision = classify_user_message("Stop hook feedback:\nlint failed, fix it")
    assert decision is not None
    assert decision.display is DisplayKind.CHIP
    assert decision.display_label == "Stop hook feedback"


def test_browser_fleet_nudge_is_a_chip_with_the_sentinel_stripped() -> None:
    inner = "Browser foo-1 was handed back to you. Re-run `state foo-1`."
    decision = classify_user_message(f"<{BROWSER_FLEET_TAG}>{inner}</{BROWSER_FLEET_TAG}>")
    assert decision is not None
    assert decision.display is DisplayKind.CHIP
    assert decision.display_label == "Browser fleet"
    assert decision.display_body == inner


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
    assert decision.display_label == "Background task completed"


def test_a_task_notification_summary_drops_a_zero_exit_code_and_keeps_any_other() -> None:
    """Every ordinary completion carries "(exit code 0)", so it says nothing "completed" has
    not; a non-zero one is the whole news."""
    zero = classify_user_message(
        '<task-notification>\n<summary>Background command "build" completed (exit code 0)</summary>\n'
        "</task-notification>"
    )
    assert zero is not None
    assert zero.display_body == 'Background command "build" completed'

    failed = classify_user_message(
        '<task-notification>\n<summary>Background command "build" completed (exit code 2)</summary>\n'
        "</task-notification>"
    )
    assert failed is not None
    assert failed.display_body == 'Background command "build" completed (exit code 2)'


def test_a_task_notification_with_no_summary_shows_what_it_does_carry() -> None:
    decision = classify_user_message("<task-notification>\n<status>completed</status>\n</task-notification>")
    assert decision is not None
    assert decision.display_body == "<task-notification>\n<status>completed</status>\n</task-notification>"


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


# Grok 1.0.62's own wake prompts and Stop-hook note, verbatim from the captured sessions under
# ``harnesses/grok/fixtures``.
_GROK_SHELL_WAKE = (
    '<system-reminder>\nBackground task "01a156da-5fa8-7e01-bed9-b3e2112a053a" completed (exit code: 0).\n'
    "Description: background sleep | Duration: 8.0s\n"
    'Use get_command_or_subagent_output("01a156da-5fa8-7e01-bed9-b3e2112a053a") to see the full output.\n'
    "</system-reminder>"
)
_GROK_SUBAGENT_WAKE = (
    "<system-reminder>\nWhile you were idle, 1 background subagent completed:\n"
    '- [general-purpose] "stub subagent bg" \u2014 completed successfully (16.4s, 0 tool calls)\n'
    "=== Task 01a156db-10ae-70c2-9a0f-a0dff6d5f376 ===\nCommand: [subagent:general-purpose] stub subagent bg\n"
    "Status: completed\nDuration: 16.43s\nExit Code: 0\n\n=== Output ===\n"
    "STUB_CHILD: slow child one two three four five six seven eight nine ten eleven twelve\n\n"
    "<subagent_meta>id=01a156db-10ae-70c2-9a0f-a0dff6d5f376, tool_calls=0, turns=1, duration_ms=16430</subagent_meta>\n\n"
    "<subagent_result>\nsubagent_id: 01a156db-10ae-70c2-9a0f-a0dff6d5f376\n"
    'To continue this subagent\'s conversation, use resume_from="01a156db-10ae-70c2-9a0f-a0dff6d5f376".\n'
    "</subagent_result>\n\n</system-reminder>"
)
_GROK_MONITOR_END_WAKE = (
    '<system-reminder>\nMonitor "01a167b8-138d-7a02-9fbe-d755f98795ab" ended: [monitor ended: exited (code 0)].\n'
    "Description: two ticks | Duration: 1.0s\n"
    'Use get_command_or_subagent_output("01a167b8-138d-7a02-9fbe-d755f98795ab") for full output.\n\n'
    "</system-reminder>"
)
_GROK_MONITOR_EVENT_WAKE = (
    '<monitor-event task_id="01a167b8-138d-7a02-9fbe-d755f98795ab">\n[two ticks] tick 2\n</monitor-event>'
)
_GROK_STOP_NOTE = "\u21a9 Stop blocked by global/stopblock, continuing: STOPGATE_FEEDBACK please continue once more"


def test_a_grok_stop_hook_note_is_a_chip_showing_the_hooks_feedback() -> None:
    decision = classify_user_message(_GROK_STOP_NOTE, is_harness_note=True)

    assert decision is not None
    assert decision.display is DisplayKind.CHIP
    assert decision.display_label == "Stop hook feedback"
    assert decision.display_body == "STOPGATE_FEEDBACK please continue once more"

    unnamed = classify_user_message(
        "\u21a9 Stop hook feedback, continuing: run the linter first", is_harness_note=True
    )
    assert unnamed is not None
    assert unnamed.display_body == "run the linter first"


def test_a_human_message_worded_like_a_grok_stop_note_is_a_human_turn() -> None:
    assert classify_user_message("Stop blocked by the firewall, continuing: what now?") is None


@pytest.mark.parametrize(
    ("end", "expected_body"),
    [("exit code: 0", "background sleep"), ("exit code: 2", "background sleep (exit code: 2)")],
)
def test_a_grok_background_task_wake_is_a_notice_naming_the_task(end: str, expected_body: str) -> None:
    decision = classify_user_message(_GROK_SHELL_WAKE.replace("exit code: 0", end))

    assert decision is not None
    assert decision.display is DisplayKind.NOTICE
    assert decision.display_label == "Background task completed"
    assert decision.display_body == expected_body


def test_a_grok_background_task_wake_without_a_description_names_the_task_id() -> None:
    decision = classify_user_message(_GROK_SHELL_WAKE.replace("Description: background sleep | ", "Elapsed | "))

    assert decision is not None
    assert decision.display_body == "01a156da-5fa8-7e01-bed9-b3e2112a053a"


def test_a_grok_subagent_wake_names_each_subagent_and_how_it_ended() -> None:
    decision = classify_user_message(_GROK_SUBAGENT_WAKE)

    assert decision is not None
    assert decision.display is DisplayKind.NOTICE
    assert decision.display_label == "Background subagent completed"
    assert decision.display_body == '"stub subagent bg" completed successfully'

    second = '- [explore] "map the repo" \u2014 failed (2.0s, 3 tool calls)\n'
    two = classify_user_message(
        _GROK_SUBAGENT_WAKE.replace(
            "1 background subagent completed:\n", "2 background subagents completed:\n"
        ).replace("=== Task", second + "=== Task", 1)
    )
    assert two is not None
    assert two.display_label == "Background subagents completed"
    assert two.display_body == '"stub subagent bg" completed successfully; "map the repo" failed'


def test_a_grok_subagent_wake_whose_line_does_not_parse_shows_no_part_of_the_prompt() -> None:
    unparsed = _GROK_SUBAGENT_WAKE.replace('"stub subagent bg"', '"review "auth" module"', 1)

    decision = classify_user_message(unparsed)

    assert decision is not None
    assert decision.display_label == "Background subagent completed"
    assert decision.display_body == ""


def test_grok_monitor_wakes_are_notices() -> None:
    ended = classify_user_message(_GROK_MONITOR_END_WAKE)
    event = classify_user_message(_GROK_MONITOR_EVENT_WAKE)

    assert ended is not None and ended.display is DisplayKind.NOTICE
    assert (ended.display_label, ended.display_body) == ("Monitor ended", "two ticks")
    assert event is not None and event.display is DisplayKind.NOTICE
    assert (event.display_label, event.display_body) == ("Monitor event", "[two ticks] tick 2")
    assert classify_user_message(f"{_GROK_MONITOR_EVENT_WAKE}\nwhat is this?") is None


def test_a_wake_turn_no_detector_names_is_still_a_notice_carrying_its_first_line() -> None:
    wake = "<system-reminder>\nYour scheduled check fired.\n</system-reminder>"

    assert classify_user_message(wake) is None
    decision = classify_user_message(wake, is_wake=True)
    assert decision is not None
    assert decision.display is DisplayKind.NOTICE
    assert decision.display_label == "Background update"
    assert decision.display_body == "Your scheduled check fired."

    bare = classify_user_message("<system-reminder></system-reminder>", is_wake=True)
    assert bare is not None
    assert bare.display is DisplayKind.NOTICE
    assert bare.display_body == ""


def test_a_detector_still_names_a_wake_turn() -> None:
    decision = classify_user_message(_GROK_SHELL_WAKE, is_wake=True)

    assert decision is not None
    assert decision.display_label == "Background task completed"


def test_a_grok_wake_turn_awaits_a_reply() -> None:
    event: dict[str, object] = {"type": "user_message"}

    stamp_user_message_display(event, _GROK_SUBAGENT_WAKE, is_wake=True)

    assert event["display"] == "notice"
    assert "non_turn_tail" not in event
    assert is_non_turn_tail(_GROK_MONITOR_EVENT_WAKE) is False


def test_text_that_quotes_a_grok_wake_line_is_a_human_turn() -> None:
    assert classify_user_message('why did Background task "x" completed (exit code: 0). show up?') is None
    assert classify_user_message("what does While you were idle, 1 background subagent completed: mean?") is None


def test_grok_s_note_on_a_turn_its_process_exited_during_is_a_chip() -> None:
    """Verbatim from grok 1.0.62's ``turn_completed{stop_reason: "interrupted"}`` after a ``--resume``."""
    note = (
        "Grok stopped before this turn finished (the agent process exited or was restarted). "
        "Committed tool results were kept."
    )

    decision = classify_user_message(note, is_harness_note=True)

    assert decision is not None
    assert (decision.display, decision.display_label, decision.display_body) == (
        DisplayKind.CHIP,
        "Turn interrupted",
        None,
    )
    assert classify_user_message(f"{note} What happened here?") is None
    assert classify_user_message(_GROK_STOP_NOTE) is None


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
