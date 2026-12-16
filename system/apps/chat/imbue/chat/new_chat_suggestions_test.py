import os
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path

import pytest
from app_manifest.testing import write_app_manifest
from app_manifest.testing import write_installed_app_record
from onboarding_activity.items import OnboardingItem
from onboarding_activity.markers import MARKER_DIR_ENV
from onboarding_activity.markers import Marker
from onboarding_activity.markers import mark

from imbue.chat.first_run_tree import FirstRunTreeStep
from imbue.chat.new_chat_suggestions import APP_BUILD_QUIET_PERIOD
from imbue.chat.new_chat_suggestions import MarkerReading
from imbue.chat.new_chat_suggestions import NewChatFacts
from imbue.chat.new_chat_suggestions import UNREADABLE_MARKER
from imbue.chat.new_chat_suggestions import UNSET_MARKER
from imbue.chat.new_chat_suggestions import is_new_chat_suggestion_offered
from imbue.chat.new_chat_suggestions import new_chat_suggestion
from imbue.chat.new_chat_suggestions import offered_new_chat_suggestions
from imbue.chat.new_chat_suggestions import read_marker
from imbue.chat.new_chat_suggestions import read_new_chat_facts
from imbue.chat.new_chat_suggestions import reason_no_new_chat_suggestions
from imbue.chat.suggestions import SuggestionAction
from imbue.chat.testing import block_onboarding_markers
from imbue.chat.testing import write_plain_app_registry
from imbue.chat.testing import write_workspace_with_a_user_built_app
from imbue.system_interface.shell.testing import write_registry

_NOW = datetime(2026, 11, 21, 12, 0, 0, tzinfo=timezone.utc)

# A workspace whose owner has done none of it, with everything readable: every item is offered.
_NOTHING_DONE = NewChatFacts(items_not_done=tuple(OnboardingItem), app_build_started=UNSET_MARKER)


def _all_but(*done_or_unreadable: OnboardingItem, app_build_started: MarkerReading = UNSET_MARKER) -> NewChatFacts:
    return NewChatFacts(
        items_not_done=tuple(item for item in OnboardingItem if item not in done_or_unreadable),
        app_build_started=app_build_started,
    )


def _is_offered(item: OnboardingItem, facts: NewChatFacts) -> bool:
    return is_new_chat_suggestion_offered(item, facts, _NOW)


def _offered_ids(facts: NewChatFacts) -> list[str]:
    return [suggestion.suggestion_id for suggestion in offered_new_chat_suggestions(facts, _NOW)]


def test_every_suggestion_is_offered_in_the_fixed_order_with_its_words_and_action() -> None:
    offered = offered_new_chat_suggestions(_NOTHING_DONE, _NOW)

    assert [suggestion.model_dump(mode="json") for suggestion in offered] == [
        {
            "suggestion_id": "build_app",
            "label": "Build an app",
            "action": "build_app_request",
            "is_recommended": False,
        },
        {
            "suggestion_id": "connect_data",
            "label": "Connect your data",
            "action": "connect_data_request",
            "is_recommended": False,
        },
        {
            "suggestion_id": "phone_access",
            "label": "Access Studio on mobile",
            "action": "phone_access",
            "is_recommended": False,
        },
        {
            "suggestion_id": "new_chat",
            "label": "Work in parallel",
            "action": "new_chat_coach",
            "is_recommended": False,
        },
    ]
    suggestions = {item: new_chat_suggestion(item) for item in OnboardingItem}
    assert suggestions[OnboardingItem.TOUR] is None
    assert {item: suggestion.action for item, suggestion in suggestions.items() if suggestion is not None} == {
        OnboardingItem.BUILD_APP: SuggestionAction.BUILD_APP_REQUEST,
        OnboardingItem.CONNECT_DATA: SuggestionAction.CONNECT_DATA_REQUEST,
        OnboardingItem.PHONE_ACCESS: SuggestionAction.PHONE_ACCESS,
        OnboardingItem.NEW_CHAT: SuggestionAction.NEW_CHAT_COACH,
    }


def test_the_tour_is_never_offered_in_a_new_chat_whether_or_not_it_is_done() -> None:
    assert not _is_offered(OnboardingItem.TOUR, _NOTHING_DONE)
    assert not _is_offered(OnboardingItem.TOUR, _all_but(OnboardingItem.TOUR))
    assert "tour" not in _offered_ids(_NOTHING_DONE)


def test_an_item_that_is_done_or_unreadable_drops_its_suggestion_and_keeps_the_others_in_order() -> None:
    assert _offered_ids(_all_but(OnboardingItem.PHONE_ACCESS)) == ["build_app", "connect_data", "new_chat"]
    assert _offered_ids(_all_but(OnboardingItem.NEW_CHAT, OnboardingItem.BUILD_APP)) == [
        "connect_data",
        "phone_access",
    ]
    assert offered_new_chat_suggestions(_all_but(*OnboardingItem), _NOW) == ()
    # The order is the items', whatever order the facts name them in.
    reversed_facts = NewChatFacts(items_not_done=tuple(reversed(OnboardingItem)), app_build_started=UNSET_MARKER)
    assert _offered_ids(reversed_facts) == ["build_app", "connect_data", "phone_access", "new_chat"]


def test_building_an_app_is_suggested_while_the_user_has_built_none_and_no_build_is_under_way() -> None:
    assert _is_offered(OnboardingItem.BUILD_APP, _NOTHING_DONE)
    assert not _is_offered(OnboardingItem.BUILD_APP, _all_but(OnboardingItem.BUILD_APP))
    # A build started long ago that left no app is no reason to hold the suggestion back, but an app is.
    long_ago = MarkerReading(is_readable=True, marked_at=_NOW - timedelta(days=2))
    assert _is_offered(OnboardingItem.BUILD_APP, _all_but(app_build_started=long_ago))
    assert not _is_offered(OnboardingItem.BUILD_APP, _all_but(OnboardingItem.BUILD_APP, app_build_started=long_ago))
    # Whether a build could be under way is unknown, which counts against this suggestion alone.
    assert _offered_ids(_all_but(app_build_started=UNREADABLE_MARKER)) == ["connect_data", "phone_access", "new_chat"]


def test_an_app_build_started_within_the_hour_holds_the_suggestion_back_until_the_hour_is_over() -> None:
    def started(ago: timedelta) -> NewChatFacts:
        return _all_but(app_build_started=MarkerReading(is_readable=True, marked_at=_NOW - ago))

    assert APP_BUILD_QUIET_PERIOD == timedelta(hours=1)
    assert not _is_offered(OnboardingItem.BUILD_APP, started(timedelta(seconds=0)))
    assert not _is_offered(OnboardingItem.BUILD_APP, started(timedelta(minutes=59, seconds=59)))
    # Older than an hour means more than one, so the hour itself still holds it back.
    assert not _is_offered(OnboardingItem.BUILD_APP, started(timedelta(hours=1)))
    assert _is_offered(OnboardingItem.BUILD_APP, started(timedelta(hours=1, seconds=1)))
    # A marker set after "now" (two clocks that disagree) is a build under way, not an old one.
    assert not _is_offered(OnboardingItem.BUILD_APP, started(timedelta(minutes=-5)))
    # A build under way holds back that one suggestion and no other.
    assert _offered_ids(started(timedelta(minutes=5))) == ["connect_data", "phone_access", "new_chat"]


_FINISHED_TOUR = MarkerReading(is_readable=True, marked_at=_NOW - timedelta(days=1))


def _reason_nothing_is_offered(
    is_owner: bool = True,
    tour_finished: MarkerReading = UNSET_MARKER,
    is_first_conversation_pending: bool = False,
    tree_step: FirstRunTreeStep | None = None,
    is_switched_on: bool = True,
) -> str | None:
    return reason_no_new_chat_suggestions(
        is_owner=is_owner,
        tour_finished=tour_finished,
        is_first_conversation_pending=is_first_conversation_pending,
        tree_step=tree_step,
        is_switched_on=is_switched_on,
    )


@pytest.mark.parametrize("tour_finished", [UNSET_MARKER, UNREADABLE_MARKER, _FINISHED_TOUR])
@pytest.mark.parametrize("tree_step", [None, FirstRunTreeStep.DONE])
def test_the_gate_is_open_for_the_owner_once_the_first_conversation_is_over_whatever_the_tour(
    tour_finished: MarkerReading, tree_step: FirstRunTreeStep | None
) -> None:
    assert _reason_nothing_is_offered(tour_finished=tour_finished, tree_step=tree_step) is None


def test_the_gate_is_open_during_the_first_conversation_only_once_the_tour_has_finished() -> None:
    """Every chat waits while the workspace's first conversation follows its tree, the chats it is not had in too,
    unless the tour is out of the way; a tour marker that cannot be read counts as none finished."""
    pending = "the workspace's first conversation is still following its tree, and no tour is known to have finished"

    assert _reason_nothing_is_offered(is_first_conversation_pending=True, tour_finished=UNSET_MARKER) == pending
    assert _reason_nothing_is_offered(is_first_conversation_pending=True, tour_finished=UNREADABLE_MARKER) == pending
    assert _reason_nothing_is_offered(is_first_conversation_pending=True, tour_finished=_FINISHED_TOUR) is None


def test_the_viewer_the_switch_and_the_chats_own_tree_each_close_the_gate_whatever_the_tour() -> None:
    for tour_finished in (UNSET_MARKER, _FINISHED_TOUR):
        assert (
            _reason_nothing_is_offered(is_owner=False, tour_finished=tour_finished)
            == "the viewer is not the workspace's owner"
        )
        assert (
            _reason_nothing_is_offered(is_switched_on=False, tour_finished=tour_finished)
            == "the placement is switched off"
        )
        for in_progress in (
            FirstRunTreeStep.START,
            FirstRunTreeStep.CATEGORIES,
            FirstRunTreeStep.CONNECTORS,
            FirstRunTreeStep.IDEAS,
        ):
            assert (
                _reason_nothing_is_offered(
                    tree_step=in_progress, is_first_conversation_pending=True, tour_finished=tour_finished
                )
                == "the chat's first conversation is still following its tree"
            )


def test_a_marker_is_read_as_unset_set_with_its_time_or_unreadable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert read_marker(Marker.APP_BUILD_STARTED) == UNSET_MARKER

    mark(Marker.APP_BUILD_STARTED)
    set_at = _NOW - timedelta(minutes=30)
    os.utime(Path(os.environ[MARKER_DIR_ENV]) / "app_build_started", (set_at.timestamp(), set_at.timestamp()))

    assert read_marker(Marker.APP_BUILD_STARTED) == MarkerReading(is_readable=True, marked_at=set_at)

    block_onboarding_markers(tmp_path, monkeypatch)

    assert read_marker(Marker.APP_BUILD_STARTED) == UNREADABLE_MARKER


def test_the_facts_are_read_from_the_markers_and_the_registry(tmp_path: Path) -> None:
    write_workspace_with_a_user_built_app(tmp_path)
    registry = write_plain_app_registry(tmp_path / "data" / ".state" / "apps.toml", "chat")

    assert read_new_chat_facts(tmp_path, registry) == _NOTHING_DONE

    mark(Marker.SECOND_CHAT_STARTED)
    assert read_new_chat_facts(tmp_path, registry) == _all_but(OnboardingItem.NEW_CHAT)

    mark(Marker.PERMISSION_REQUEST_FILED)
    write_plain_app_registry(registry, "chat", "todo-list")
    facts = read_new_chat_facts(tmp_path, registry)

    assert facts == _all_but(OnboardingItem.NEW_CHAT, OnboardingItem.BUILD_APP, OnboardingItem.CONNECT_DATA)
    assert _offered_ids(facts) == ["phone_access"]

    mark(Marker.PHONE_LAYOUT_USED)
    mark(Marker.TOUR_FINISHED)
    mark(Marker.APP_BUILD_STARTED)
    everything_done = read_new_chat_facts(tmp_path, registry)

    assert everything_done.items_not_done == ()
    assert everything_done.app_build_started.marked_at is not None


def test_building_an_app_is_suggested_until_an_app_installed_from_someone_elses_repository_can_be_opened(
    tmp_path: Path,
) -> None:
    write_workspace_with_a_user_built_app(tmp_path)
    write_app_manifest(tmp_path, "notes", 'name = "notes"\ndisplay_name = "Notes"\nicon = "icon.svg"\n', True)
    write_installed_app_record(tmp_path, "notes", "notes")
    registry = write_plain_app_registry(tmp_path / "data" / ".state" / "apps.toml", "chat")

    assert _is_offered(OnboardingItem.BUILD_APP, read_new_chat_facts(tmp_path, registry))

    write_plain_app_registry(registry, "chat", "notes")

    assert not _is_offered(OnboardingItem.BUILD_APP, read_new_chat_facts(tmp_path, registry))


def test_connecting_data_is_suggested_until_a_permission_request_is_filed(tmp_path: Path) -> None:
    write_workspace_with_a_user_built_app(tmp_path)
    registry = write_plain_app_registry(tmp_path / "data" / ".state" / "apps.toml", "chat")
    # Every marker but the one that says a request was filed leaves the suggestion standing.
    for marker in (Marker.TOUR_FINISHED, Marker.SECOND_CHAT_STARTED, Marker.PHONE_LAYOUT_USED):
        mark(marker)

    assert _is_offered(OnboardingItem.CONNECT_DATA, read_new_chat_facts(tmp_path, registry))

    mark(Marker.PERMISSION_REQUEST_FILED)

    assert not _is_offered(OnboardingItem.CONNECT_DATA, read_new_chat_facts(tmp_path, registry))


def test_a_registry_or_markers_that_cannot_be_read_offer_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_workspace_with_a_user_built_app(tmp_path)
    registry = write_registry(tmp_path / "data" / ".state" / "apps.toml", "[[apps]\nname = \n")

    unreadable_registry = read_new_chat_facts(tmp_path, registry)

    assert unreadable_registry == _all_but(OnboardingItem.BUILD_APP)
    assert _offered_ids(unreadable_registry) == ["connect_data", "phone_access", "new_chat"]

    block_onboarding_markers(tmp_path, monkeypatch)
    unreadable_markers = read_new_chat_facts(tmp_path, registry)

    assert unreadable_markers == NewChatFacts(items_not_done=(), app_build_started=UNREADABLE_MARKER)
    assert _offered_ids(unreadable_markers) == []
