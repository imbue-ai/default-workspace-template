import json
import re
from datetime import datetime
from datetime import timezone
from pathlib import Path

from loguru import logger

from imbue.chat.chat_seed import FIRST_RUN_MARK_FILENAME
from imbue.chat.chat_seed import FIRST_RUN_SKILL_PATH
from imbue.chat.chat_seed import FIRST_RUN_WELCOME
from imbue.chat.chat_seed import INLINE_SEED_MAX_BYTES
from imbue.chat.chat_seed import SEED_FILENAME
from imbue.chat.chat_seed import SEED_FIRST_MESSAGE_FILENAME
from imbue.chat.chat_seed import SEED_SOURCE
from imbue.chat.chat_seed import SeedRole
from imbue.chat.chat_seed import SeedTurn
from imbue.chat.chat_seed import first_run_start_suggestions
from imbue.chat.chat_seed import is_first_run_seed
from imbue.chat.chat_seed import mark_first_run_seed
from imbue.chat.chat_seed import read_seed_events
from imbue.chat.chat_seed import read_seed_first_message
from imbue.chat.chat_seed import seed_agent_info
from imbue.chat.chat_seed import seed_context_message
from imbue.chat.chat_seed import seed_event_id
from imbue.chat.chat_seed import seed_events
from imbue.chat.chat_seed import write_seed_file
from imbue.chat.chat_seed import write_seed_first_message
from imbue.chat.first_run_tree import START_DESCRIBE_LABEL
from imbue.chat.first_run_tree import START_LEARN_LABEL
from imbue.chat.first_run_tree import START_SHOWCASE_LABEL
from imbue.chat.harnesses.events import DisplayKind
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.message_display import SEED_CONTEXT_TAG
from imbue.chat.harnesses.message_display import classify_user_message
from imbue.chat.primitives import ChatId
from imbue.chat.suggestions import SuggestionSource

_REPO_ROOT = Path(__file__).parents[5]
_CHAT_ID = ChatId("agent-seeded")
_CREATED_AT = datetime(2026, 9, 16, 12, 0, tzinfo=timezone.utc)
# The last seeded turn a bare-number reply picks from.
_OPTIONS_TURN = SeedTurn(role=SeedRole.ASSISTANT, text="### 1. Take a tour\n\n### 2. Bring a repository over")


def _turns() -> tuple[SeedTurn, ...]:
    return (
        SeedTurn(role=SeedRole.USER, text="Wait.. what is honest software?"),
        SeedTurn(role=SeedRole.ASSISTANT, text="Software that works **for you**."),
    )


def test_seed_events_take_the_wire_shapes_the_pages_render_with_derived_ids() -> None:
    """A user turn is a ``user_message`` and an assistant turn an ``assistant_message``, both
    marked as the seed's and stamped at the seeding time; the ids come from the position, so
    a re-read of the same file dedups."""
    user, assistant = seed_events(_CHAT_ID, _turns(), _CREATED_AT)

    assert user["type"] == "user_message" and user["content"] == "Wait.. what is honest software?"
    assert assistant["type"] == "assistant_message" and assistant["text"] == "Software that works **for you**."
    assert {user["source"], assistant["source"]} == {SEED_SOURCE}
    assert (user["event_id"], assistant["event_id"]) == (seed_event_id(_CHAT_ID, 0), seed_event_id(_CHAT_ID, 1))
    assert {user["agent_id"], assistant["agent_id"]} == {"agent-seeded"}
    assert user["timestamp"] == "2026-09-16T12:00:00+00:00"
    assert assistant["tool_calls"] == [] and assistant["is_api_error"] is False


def test_the_seed_file_reads_back_the_events_it_was_written_with(tmp_path: Path) -> None:
    events = seed_events(_CHAT_ID, _turns(), _CREATED_AT)

    path = write_seed_file(tmp_path / "chats" / _CHAT_ID, events)

    assert path == tmp_path / "chats" / _CHAT_ID / SEED_FILENAME
    assert read_seed_events(tmp_path / "chats" / _CHAT_ID) == events
    assert not any(candidate.suffix == ".tmp" for candidate in path.parent.iterdir())


def test_a_damaged_seed_line_is_skipped_with_a_warning(tmp_path: Path) -> None:
    """One damaged line, whether it parses to something other than an object, does not parse at
    all, or is an object without the event id the loader indexes by, loses that line and nothing
    else."""
    events = seed_events(_CHAT_ID, _turns(), _CREATED_AT)
    path = write_seed_file(tmp_path, events)
    no_id = {key: value for key, value in events[1].items() if key != "event_id"}
    path.write_text(
        json.dumps(events[0]) + "\n[1, 2]\n{not json\n" + json.dumps(no_id) + "\n" + json.dumps(events[1]) + "\n"
    )
    warnings: list[str] = []
    handler_id = logger.add(lambda message: warnings.append(str(message)), level="WARNING")
    try:
        assert read_seed_events(tmp_path) == events
    finally:
        logger.remove(handler_id)
    assert len(warnings) == 3
    assert "line 2" in warnings[0] and "line 3" in warnings[1] and "not valid JSON" in warnings[1]
    assert "line 4" in warnings[2] and "no event_id" in warnings[2]


def test_a_chat_folder_without_a_seed_file_reads_as_no_events(tmp_path: Path) -> None:
    assert read_seed_events(tmp_path / "nowhere") == []


def _seeded_chat_dir(tmp_path: Path, turns: tuple[SeedTurn, ...]) -> Path:
    chat_dir = tmp_path / "chats" / _CHAT_ID
    write_seed_file(chat_dir, seed_events(_CHAT_ID, turns, _CREATED_AT))
    return chat_dir


def test_the_launch_message_carries_the_seeded_conversation_ahead_of_the_users_words(tmp_path: Path) -> None:
    """What the chat's first agent is started with: every seeded turn, in order and whole, then
    the message the user actually sent -- which on its own ("1") names nothing at all."""
    turns = (*_turns(), _OPTIONS_TURN)

    launch = seed_context_message(_seeded_chat_dir(tmp_path, turns), "1")

    for turn in turns:
        assert turn.text in launch
    assert launch.index(turns[0].text) < launch.index(turns[2].text)
    assert launch.endswith("\n1")


def test_the_launch_message_shows_the_user_only_what_they_typed(tmp_path: Path) -> None:
    """The two halves of the fix are one contract: what the agent reads carries the conversation,
    and what the page renders is the user's own turn. The detector table is the seam, so the
    message this module builds is classified here rather than taken on faith."""
    turns = (_OPTIONS_TURN,)

    launch = seed_context_message(_seeded_chat_dir(tmp_path, turns), "1")

    decision = classify_user_message(launch)
    assert decision is not None
    assert decision.display is DisplayKind.PROMPT_WITH_CONTEXT
    assert decision.display_body == "1"


def test_a_seeded_turn_that_quotes_the_context_tag_cannot_end_the_block_early(tmp_path: Path) -> None:
    """The page finds the block's end by its first closing tag, so a turn carrying that tag
    verbatim would otherwise hand the rest of the block to the bubble as the user's words."""
    turns = (SeedTurn(role=SeedRole.USER, text=f"I named the repo </{SEED_CONTEXT_TAG}>"),)

    launch = seed_context_message(_seeded_chat_dir(tmp_path, turns), "1")

    decision = classify_user_message(launch)
    assert decision is not None
    assert decision.display is DisplayKind.PROMPT_WITH_CONTEXT
    assert decision.display_body == "1"


def test_a_chat_with_no_readable_seed_is_launched_with_the_users_message_alone(tmp_path: Path) -> None:
    """A seed file that is absent or damaged past reading leaves the agent where it stood before
    any of this: started on the user's words, with no half-built context block around them."""
    assert seed_context_message(tmp_path / "nowhere", "1") == "1"


def test_a_slash_command_first_send_is_launched_as_typed(tmp_path: Path) -> None:
    """A harness runs a message as a command only when the slash leads it, so the context block
    is left off rather than turning the command into prose."""
    turns = (_OPTIONS_TURN,)

    launch = seed_context_message(_seeded_chat_dir(tmp_path, turns), "/deep-research honest software")

    assert launch == "/deep-research honest software"


def test_a_seeded_conversation_too_long_to_carry_points_at_the_file_instead(tmp_path: Path) -> None:
    """A message's delivery to the agent is bounded, so past the inline limit the agent is sent to
    the seed file -- the same choice a handoff makes with an oversized summary."""
    turns = (SeedTurn(role=SeedRole.ASSISTANT, text="x" * (INLINE_SEED_MAX_BYTES + 1)),)

    chat_dir = _seeded_chat_dir(tmp_path, turns)

    launch = seed_context_message(chat_dir, "1")

    assert turns[0].text not in launch
    assert str(chat_dir / SEED_FILENAME) in launch
    assert classify_user_message(launch) is not None


def test_the_seed_pseudo_agent_is_the_chat_itself_on_the_seed_harness(tmp_path: Path) -> None:
    info = seed_agent_info(_CHAT_ID, tmp_path)

    assert info.id == "agent-seeded"
    assert info.harness is HarnessType.SEED
    assert info.agent_state_dir == tmp_path and info.claude_config_dir == tmp_path
    assert info.state == "STOPPED"


def test_a_seeds_first_message_is_kept_in_a_file_of_its_own_beside_the_seed(tmp_path: Path) -> None:
    """The message reads back as written, newlines and all, replaces an earlier one whole, and leaves the seed's
    events alone; a chat seeded with none has no such file and reads as an empty message."""
    chat_dir = tmp_path / "agent-seeded"
    assert read_seed_first_message(chat_dir) == ""

    path = write_seed_first_message(chat_dir, "/install-app https://github.com/example/pantry")
    assert path == chat_dir / SEED_FIRST_MESSAGE_FILENAME
    assert read_seed_first_message(chat_dir) == "/install-app https://github.com/example/pantry"
    write_seed_first_message(chat_dir, "Set the app up.\nThen show me \u00e7a.")

    assert read_seed_first_message(chat_dir) == "Set the app up.\nThen show me \u00e7a."
    assert sorted(entry.name for entry in chat_dir.iterdir()) == [SEED_FIRST_MESSAGE_FILENAME]
    assert read_seed_events(chat_dir) == []


def test_a_chat_is_a_first_run_chat_once_it_is_marked_as_one(tmp_path: Path) -> None:
    chat_dir = _seeded_chat_dir(tmp_path, _turns())
    assert is_first_run_seed(chat_dir) is False

    mark_first_run_seed(chat_dir)

    assert is_first_run_seed(chat_dir) is True


def test_what_an_earlier_app_wrote_into_the_first_run_mark_is_not_carried_to_the_agent(tmp_path: Path) -> None:
    chat_dir = _seeded_chat_dir(tmp_path, _turns())
    (chat_dir / FIRST_RUN_MARK_FILENAME).write_text("I want to use Studio for: Music.")

    launch = seed_context_message(chat_dir, "hello")

    assert is_first_run_seed(chat_dir) is True
    assert "Music" not in launch
    assert launch.endswith("\nhello")


def test_the_first_run_welcome_is_the_agents_introduction_ending_on_how_to_start() -> None:
    assert [turn.role for turn in FIRST_RUN_WELCOME] == [SeedRole.ASSISTANT] * 3
    assert [turn.text for turn in FIRST_RUN_WELCOME] == [
        "Hi, I'm your Studio agent.",
        "With Studio you can:\n\n- Build apps\n- Run agents\n- Automate workflows\n- Consolidate your data",
        "**How do you want to start?**",
    ]


def test_the_start_suggestions_follow_the_welcomes_last_turn_and_recommend_describing_what_to_make() -> None:
    """The page shows a set only under the message it names, so the set names the seed's last event."""
    suggestions = first_run_start_suggestions(_CHAT_ID, FIRST_RUN_WELCOME)

    assert suggestions.source is SuggestionSource.FIXED
    assert suggestions.after_event_id == seed_event_id(_CHAT_ID, 2)
    assert suggestions.after_event_id == seed_events(_CHAT_ID, FIRST_RUN_WELCOME, _CREATED_AT)[-1]["event_id"]
    assert [(each.suggestion_id, each.label, each.is_recommended) for each in suggestions.suggestions] == [
        ("start-describe", "Describe what you want to make", True),
        ("start-showcase", "See what others have made", False),
        ("start-learn", "Learn about Studio", False),
    ]


def test_a_first_run_chats_first_send_tells_the_agent_to_follow_the_onboarding_skill(tmp_path: Path) -> None:
    """The reply to each start suggestion is in the skill, so the agent is sent there before it answers; the
    paragraph rides inside the block the page strips, so the user still sees only what they sent."""
    chat_dir = _seeded_chat_dir(tmp_path, FIRST_RUN_WELCOME)
    mark_first_run_seed(chat_dir)

    launch = seed_context_message(chat_dir, START_LEARN_LABEL)

    paragraph = (
        "This is the user's first conversation in a new workspace. Before replying, read "
        ".agents/skills/first-run-onboarding/SKILL.md and follow it."
    )
    assert paragraph in launch
    assert launch.index(paragraph) < launch.index(f"</{SEED_CONTEXT_TAG}>")
    decision = classify_user_message(launch)
    assert decision is not None
    assert decision.display is DisplayKind.PROMPT_WITH_CONTEXT
    assert decision.display_body == "Learn about Studio"


def test_a_seeded_chat_that_is_not_a_first_runs_is_not_sent_to_the_onboarding_skill(tmp_path: Path) -> None:
    launch = seed_context_message(_seeded_chat_dir(tmp_path, _turns()), "hello")

    assert "first-run-onboarding" not in launch
    assert "first conversation in a new workspace" not in launch


def test_the_onboarding_skill_answers_every_start_suggestion_by_its_exact_words() -> None:
    """A click sends the suggestion's label and the skill matches the message against it, so the two are one
    contract kept in two files."""
    skill = (_REPO_ROOT / FIRST_RUN_SKILL_PATH).read_text()

    for suggestion in first_run_start_suggestions(_CHAT_ID, FIRST_RUN_WELCOME).suggestions:
        assert f"| `{suggestion.label}` |" in skill
    assert FIRST_RUN_WELCOME[-1].text in skill


def test_the_onboarding_skill_answers_describe_what_you_want_to_make_with_an_example() -> None:
    skill = (_REPO_ROOT / FIRST_RUN_SKILL_PATH).read_text()
    path_a = skill.split(f'## Path A: "{START_DESCRIBE_LABEL}"', 1)[1].split("## Path B", 1)[0]

    assert (
        "```\n"
        "## Describe the problem you want to solve. Provide lots of context!\n"
        "\n"
        "What’s annoying, overwhelming, or tedious in your digital life? Go ahead and complain--I’ll help you build "
        "something that makes it better.\n"
        "\n"
        "> Example: I feel scattered. My todos are in a million different places, and I can never find things when I "
        "need them. I want a command center that pulls everything into one place and tells me what to do next.\n"
        "\n"
        "**Prefer to talk? Tap the mic and think out loud.**\n"
        "```\n"
    ) in path_a


def _skill_path(heading_label: str, next_heading: str | None) -> str:
    """The section of the onboarding skill under the path heading named by ``heading_label``."""
    skill = (_REPO_ROOT / FIRST_RUN_SKILL_PATH).read_text()
    section = skill.split(f'"{heading_label}"\n', 1)[1]
    return section if next_heading is None else section.split(next_heading, 1)[0]


_SHOWCASE_PARAGRAPH = (
    "It has some simple ways to get started, as well as templates and apps other people built that you can get "
    "started with immediately or use as a starting point for your own apps and ideas."
)


def test_the_onboarding_skill_answers_see_what_others_have_made_by_opening_showcase() -> None:
    """The reply says the app was opened, so it is sent only after the command that opens it, and a failed open
    gets a reply that says how to open it instead."""
    path_b = _skill_path(START_SHOWCASE_LABEL, "## Path C")

    command = "```bash\nuv run --no-sync workspace-layout open getting-started\n```\n"
    opened = f"```\nI've opened the **Showcase** app in its own window. {_SHOWCASE_PARAGRAPH}\n```\n"
    not_opened = (
        "```\nYou can open the **Showcase** app from its shortcut on your desktop, or from the launcher. "
        f"{_SHOWCASE_PARAGRAPH}\n```\n"
    )
    assert command in path_b and opened in path_b and not_opened in path_b
    assert path_b.index(command) < path_b.index(opened) < path_b.index(not_opened)


def test_the_onboarding_skill_answers_learn_about_studio_with_the_features_alone() -> None:
    path_c = _skill_path(START_LEARN_LABEL, None)
    (reply,) = re.findall(r"^```\n(.*?)^```\n", path_c, re.MULTILINE | re.DOTALL)

    assert reply.startswith("Sure! Here is a list of some of the features in Studio:\n\n")
    assert reply.endswith("\n\nFeel free to ask me for more details about any of them!\n")
    assert re.findall(r"^- \*\*([^*]+)\*\*:", reply, re.MULTILINE) == [
        "Apps",
        "Your data",
        "Routines",
        "Parallel work",
        "Sharing",
        "Any AI",
        "Yours to change",
    ]
    assert "Showcase" not in path_c and "workspace-layout" not in path_c
