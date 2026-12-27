from pathlib import Path

import pytest

from onboarding_activity import markers
from onboarding_activity.items import (
    OnboardingItem,
    done_marker,
    is_item_done,
    item_label,
)
from onboarding_activity.markers import Marker


def test_the_items_are_the_five_in_order_with_their_words() -> None:
    assert [(item.value, item_label(item)) for item in OnboardingItem] == [
        ("tour", "Take a quick tour"),
        ("build_app", "Build an app"),
        ("connect_data", "Connect your data"),
        ("phone_access", "Access Studio on mobile"),
        ("new_chat", "Work in parallel"),
    ]


def test_each_item_but_building_an_app_is_done_by_its_own_marker() -> None:
    assert {item: done_marker(item) for item in OnboardingItem} == {
        OnboardingItem.TOUR: Marker.TOUR_FINISHED,
        OnboardingItem.BUILD_APP: None,
        OnboardingItem.CONNECT_DATA: Marker.PERMISSION_REQUEST_FILED,
        OnboardingItem.PHONE_ACCESS: Marker.PHONE_LAYOUT_USED,
        OnboardingItem.NEW_CHAT: Marker.SECOND_CHAT_STARTED,
    }


@pytest.mark.parametrize(
    ("item", "marker"),
    [
        (OnboardingItem.TOUR, Marker.TOUR_FINISHED),
        (OnboardingItem.CONNECT_DATA, Marker.PERMISSION_REQUEST_FILED),
        (OnboardingItem.PHONE_ACCESS, Marker.PHONE_LAYOUT_USED),
        (OnboardingItem.NEW_CHAT, Marker.SECOND_CHAT_STARTED),
    ],
)
def test_an_item_is_done_once_its_marker_is_set_whatever_the_registry_holds(
    item: OnboardingItem, marker: Marker, tmp_path: Path
) -> None:
    assert not is_item_done(item, True, tmp_path)

    markers.mark(marker, tmp_path)

    assert is_item_done(item, False, tmp_path)
    assert [
        other for other in OnboardingItem if is_item_done(other, False, tmp_path)
    ] == [item]


def test_building_an_app_is_done_when_the_registry_holds_an_app_of_the_users_own(
    tmp_path: Path,
) -> None:
    for marker in Marker:
        markers.mark(marker, tmp_path)

    assert not is_item_done(OnboardingItem.BUILD_APP, False, tmp_path)
    assert is_item_done(OnboardingItem.BUILD_APP, True, tmp_path)


def test_an_item_whose_marker_cannot_be_read_is_told_apart_from_one_not_done(
    tmp_path: Path,
) -> None:
    # A file where the directory should be: nothing under it can be looked up.
    not_a_directory = tmp_path / "onboarding_activity"
    not_a_directory.write_text("")

    for item in (
        OnboardingItem.TOUR,
        OnboardingItem.CONNECT_DATA,
        OnboardingItem.PHONE_ACCESS,
        OnboardingItem.NEW_CHAT,
    ):
        with pytest.raises(markers.MarkerUnreadableError):
            is_item_done(item, False, not_a_directory)
    assert is_item_done(OnboardingItem.BUILD_APP, True, not_a_directory)
