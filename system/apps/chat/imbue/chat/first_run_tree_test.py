from pathlib import Path

import pytest

from imbue.chat.chat_seed import FIRST_RUN_WELCOME
from imbue.chat.chat_seed import first_run_start_suggestions
from imbue.chat.first_run_tree import FIRST_RUN_TREE_FILENAME
from imbue.chat.first_run_tree import FirstRunTree
from imbue.chat.first_run_tree import FirstRunTreeStep
from imbue.chat.first_run_tree import START_DESCRIBE_LABEL
from imbue.chat.first_run_tree import START_LEARN_LABEL
from imbue.chat.first_run_tree import START_SHOWCASE_LABEL
from imbue.chat.first_run_tree import fixed_suggestions
from imbue.chat.first_run_tree import idea_names
from imbue.chat.first_run_tree import next_first_run_tree
from imbue.chat.first_run_tree import picked_first_run_suggestion
from imbue.chat.first_run_tree import read_first_run_tree
from imbue.chat.first_run_tree import write_first_run_tree
from imbue.chat.primitives import ChatId
from imbue.chat.suggestions import ChatSuggestions
from imbue.chat.suggestions import Suggestion
from imbue.chat.suggestions import SuggestionSource

_IDEAS_REPLY = (
    "Here are some ideas for what you might want to build for **Sales and Money** with your Gmail and Stripe:\n"
    "\n"
    "- **Sales CRM with follow-up reminders**: a deal pipeline with a Follow up today view (Gmail).\n"
    "- **Subscription tracker**: every recurring charge in one place, with a warning before each renewal (Stripe).\n"
    "- **Outreach tracker**: who you wrote to, who answered, and who to nudge (Gmail).\n"
)


@pytest.mark.parametrize(
    ("step", "message", "expected"),
    [
        (FirstRunTreeStep.START, "Describe what you want to make", FirstRunTreeStep.DONE),
        (FirstRunTreeStep.START, "See what others have made", FirstRunTreeStep.DONE),
        (FirstRunTreeStep.START, "Learn about Studio", FirstRunTreeStep.DONE),
        (FirstRunTreeStep.START, "Build me a plant tracker", FirstRunTreeStep.DONE),
        (FirstRunTreeStep.START, "Get ideas for what to make", FirstRunTreeStep.DONE),
        (FirstRunTreeStep.CATEGORIES, "Sales, Money, ", FirstRunTreeStep.CONNECTORS),
        (FirstRunTreeStep.CATEGORIES, "what is this?", FirstRunTreeStep.CONNECTORS),
        (FirstRunTreeStep.CONNECTORS, "Gmail, Stripe, ", FirstRunTreeStep.IDEAS),
        (FirstRunTreeStep.CONNECTORS, "Show me some ideas", FirstRunTreeStep.IDEAS),
        (FirstRunTreeStep.IDEAS, "More ideas", FirstRunTreeStep.IDEAS),
        (FirstRunTreeStep.IDEAS, " More ideas ", FirstRunTreeStep.IDEAS),
        (FirstRunTreeStep.IDEAS, "Subscription tracker", FirstRunTreeStep.DONE),
        (FirstRunTreeStep.IDEAS, "Something else", FirstRunTreeStep.DONE),
        (FirstRunTreeStep.IDEAS, "more ideas please", FirstRunTreeStep.DONE),
        (FirstRunTreeStep.DONE, "See what others have made", FirstRunTreeStep.DONE),
        (FirstRunTreeStep.DONE, "More ideas", FirstRunTreeStep.DONE),
    ],
)
def test_a_message_moves_the_tree_by_the_step_it_is_said_at(
    step: FirstRunTreeStep, message: str, expected: FirstRunTreeStep
) -> None:
    assert next_first_run_tree(FirstRunTree(step=step, is_tour_asked=False), message).step is expected


@pytest.mark.parametrize("step", list(FirstRunTreeStep))
def test_a_written_step_is_read_back_whatever_the_chat_awaits(tmp_path: Path, step: FirstRunTreeStep) -> None:
    write_first_run_tree(tmp_path, step, is_tour_asked=False)

    written = FirstRunTree(step=step, is_tour_asked=False)
    assert read_first_run_tree(tmp_path, is_awaiting_first_agent=True) == written
    assert read_first_run_tree(tmp_path, is_awaiting_first_agent=False) == written
    assert (tmp_path / FIRST_RUN_TREE_FILENAME).read_text() == (
        f'{{\n  "is_tour_asked": false,\n  "step": "{step}",\n  "version": 1\n}}\n'
    )


@pytest.mark.parametrize(
    "message",
    [
        START_DESCRIBE_LABEL,
        START_SHOWCASE_LABEL,
        START_LEARN_LABEL,
        f"  {START_SHOWCASE_LABEL}\n",
        f" {START_LEARN_LABEL}\n",
        "See what Studio can do",
        "Build me a plant tracker",
    ],
)
def test_every_answer_to_the_welcome_ends_the_tree_and_none_asks_for_the_tour(message: str) -> None:
    """The welcome's picks, clicked or typed, and an older welcome's words alike."""
    assert next_first_run_tree(FirstRunTree(step=FirstRunTreeStep.START, is_tour_asked=False), message) == (
        FirstRunTree(step=FirstRunTreeStep.DONE, is_tour_asked=False)
    )


@pytest.mark.parametrize("step", [FirstRunTreeStep.CATEGORIES, FirstRunTreeStep.CONNECTORS, FirstRunTreeStep.IDEAS])
def test_no_message_of_the_ideas_flow_asks_for_the_tour(step: FirstRunTreeStep) -> None:
    for message in ("See what Studio can do", START_LEARN_LABEL, "Something else"):
        assert next_first_run_tree(FirstRunTree(step=step, is_tour_asked=False), message).is_tour_asked is False


@pytest.mark.parametrize("message", [START_DESCRIBE_LABEL, "See what Studio can do", "More ideas"])
def test_a_tree_that_ended_asking_for_the_tour_stays_so_whatever_is_said_next(message: str) -> None:
    asked = FirstRunTree(step=FirstRunTreeStep.DONE, is_tour_asked=True)

    assert next_first_run_tree(asked, message) == asked


def test_a_tree_that_ended_asking_for_the_tour_reads_back_so(tmp_path: Path) -> None:
    """An older build wrote this for a conversation that ended on "See what Studio can do"."""
    write_first_run_tree(tmp_path, FirstRunTreeStep.DONE, is_tour_asked=True)

    assert read_first_run_tree(tmp_path, is_awaiting_first_agent=False) == FirstRunTree(
        step=FirstRunTreeStep.DONE, is_tour_asked=True
    )


def test_a_chat_with_no_step_recorded_is_at_the_start_only_while_nobody_has_answered_it(tmp_path: Path) -> None:
    """A first conversation from before the step was recorded is never put back into a tree, and never asked for
    the tour."""
    assert read_first_run_tree(tmp_path, is_awaiting_first_agent=True) == FirstRunTree(
        step=FirstRunTreeStep.START, is_tour_asked=False
    )
    assert read_first_run_tree(tmp_path, is_awaiting_first_agent=False) == FirstRunTree(
        step=FirstRunTreeStep.DONE, is_tour_asked=False
    )


@pytest.mark.parametrize(
    "content", ["not json", '{"version": 1, "step": "somewhere"}', '{"version": 2, "step": "ideas"}']
)
def test_a_step_file_that_cannot_be_read_counts_as_none_recorded(tmp_path: Path, content: str) -> None:
    (tmp_path / FIRST_RUN_TREE_FILENAME).write_text(content)

    assert read_first_run_tree(tmp_path, is_awaiting_first_agent=False).step is FirstRunTreeStep.DONE


def test_the_ideas_of_a_reply_are_the_bold_openings_of_its_list_items_in_order() -> None:
    assert idea_names(_IDEAS_REPLY) == (
        "Sales CRM with follow-up reminders",
        "Subscription tracker",
        "Outreach tracker",
    )


def test_bold_text_that_opens_no_list_item_is_no_idea() -> None:
    reply = (
        "**Which apps do you use most?**\n\nWe'll suggest things to build around them.\n\n- A plain item\n- Another"
    )

    assert idea_names(reply) == ()


def test_an_idea_is_read_from_any_list_marker_and_loses_a_colon_inside_its_bold() -> None:
    reply = (
        "A few more:\n"
        "\n"
        "* **Trip planner:** one page per trip.\n"
        "1. **Gift tracker** - who gets what.\n"
        "  + **My week**: the week ahead."
    )

    assert idea_names(reply) == ("Trip planner", "Gift tracker", "My week")


def test_an_idea_named_twice_or_too_long_for_a_pill_or_like_a_fixed_reply_is_left_out() -> None:
    reply = (
        "- **Habit tracker**: one.\n"
        "- **habit tracker**: the same again.\n"
        f"- **{'A very long name ' * 6}**: too long.\n"
        "- **More ideas**: would be taken for the fixed reply.\n"
        "- **Weekly planner**: two.\n"
    )

    assert idea_names(reply) == ("Habit tracker", "Weekly planner")


def test_at_most_ten_ideas_are_read_from_a_reply() -> None:
    reply = "\n".join(f"- **Idea {index}**: something." for index in range(1, 14))

    assert idea_names(reply) == tuple(f"Idea {index}" for index in range(1, 11))


def test_the_question_about_what_the_workspace_is_for_offers_no_suggestions() -> None:
    assert fixed_suggestions(FirstRunTreeStep.CATEGORIES, "**What do you want to use this Studio for?**") == ()


def test_the_question_about_apps_offers_a_way_to_skip_it() -> None:
    assert fixed_suggestions(FirstRunTreeStep.CONNECTORS, "**Which apps do you use most?**") == (
        Suggestion(suggestion_id="show-ideas", label="Show me some ideas"),
    )


def test_a_list_of_ideas_offers_each_idea_then_more_ideas_then_something_else() -> None:
    assert fixed_suggestions(FirstRunTreeStep.IDEAS, _IDEAS_REPLY) == (
        Suggestion(suggestion_id="idea-1", label="Sales CRM with follow-up reminders"),
        Suggestion(suggestion_id="idea-2", label="Subscription tracker"),
        Suggestion(suggestion_id="idea-3", label="Outreach tracker"),
        Suggestion(suggestion_id="more-ideas", label="More ideas"),
        Suggestion(suggestion_id="something-else", label="Something else"),
    )


def test_a_reply_at_the_ideas_step_that_names_no_idea_is_left_to_the_general_prompt() -> None:
    assert fixed_suggestions(FirstRunTreeStep.IDEAS, "Here are some ideas: a habit tracker, or a planner.") is None


@pytest.mark.parametrize("step", [FirstRunTreeStep.START, FirstRunTreeStep.DONE])
def test_the_tree_has_no_say_outside_its_scripted_steps(step: FirstRunTreeStep) -> None:
    assert fixed_suggestions(step, _IDEAS_REPLY) is None


def _offered(*suggestions: Suggestion, source: SuggestionSource = SuggestionSource.FIXED) -> ChatSuggestions:
    return ChatSuggestions(after_event_id="evt-1", source=source, suggestions=suggestions)


_IDEAS_OFFERED = _offered(
    Suggestion(suggestion_id="idea-1", label="Sales CRM with follow-up reminders"),
    Suggestion(suggestion_id="more-ideas", label="More ideas"),
    Suggestion(suggestion_id="something-else", label="Something else"),
)


def test_a_message_that_is_an_offered_suggestions_words_picks_it_by_its_id() -> None:
    at_ideas = FirstRunTree(step=FirstRunTreeStep.IDEAS)

    assert picked_first_run_suggestion(at_ideas, _IDEAS_OFFERED, "Sales CRM with follow-up reminders") == "idea-1"
    assert picked_first_run_suggestion(at_ideas, _IDEAS_OFFERED, "  More ideas\n") == "more-ideas"
    assert picked_first_run_suggestion(at_ideas, _IDEAS_OFFERED, "something else") is None
    assert picked_first_run_suggestion(at_ideas, _IDEAS_OFFERED, "I want a CRM, and More ideas") is None
    assert picked_first_run_suggestion(at_ideas, None, "More ideas") is None


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        (START_DESCRIBE_LABEL, "start-describe"),
        (START_SHOWCASE_LABEL, "start-showcase"),
        (f" {START_LEARN_LABEL}\n", "start-learn"),
        ("Learn about Studio's apps", None),
    ],
)
def test_a_pick_of_the_welcomes_start_suggestions_is_named_by_its_id(message: str, expected: str | None) -> None:
    offered = first_run_start_suggestions(ChatId("agent-1"), FIRST_RUN_WELCOME)

    assert picked_first_run_suggestion(FirstRunTree(step=FirstRunTreeStep.START), offered, message) == expected


def test_a_pick_of_an_older_welcomes_start_suggestions_is_still_named_by_its_id() -> None:
    """A welcome seeded before its suggestions changed keeps the set it was written with."""
    offered = _offered(
        Suggestion(suggestion_id="start-ideas", label="Get ideas for what to make"),
        Suggestion(suggestion_id="start-features", label="See what Studio can do"),
    )
    at_start = FirstRunTree(step=FirstRunTreeStep.START)

    assert picked_first_run_suggestion(at_start, offered, "Get ideas for what to make") == "start-ideas"
    assert picked_first_run_suggestion(at_start, offered, "See what Studio can do") == "start-features"


def test_no_suggestion_is_picked_once_the_tree_is_done_nor_one_that_is_not_the_first_conversations_own() -> None:
    generated = _offered(
        Suggestion(suggestion_id="generated-1", label="Add a chart"), source=SuggestionSource.GENERATED
    )
    new_chat = _offered(Suggestion(suggestion_id="build_app", label="Build an app"))

    assert picked_first_run_suggestion(FirstRunTree(step=FirstRunTreeStep.DONE), _IDEAS_OFFERED, "More ideas") is None
    assert picked_first_run_suggestion(FirstRunTree(step=FirstRunTreeStep.IDEAS), generated, "Add a chart") is None
    assert picked_first_run_suggestion(FirstRunTree(step=FirstRunTreeStep.START), new_chat, "Build an app") is None
