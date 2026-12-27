from pathlib import Path

import pytest

from app_manifest.errors import RegistryReadError
from app_manifest.testing import write_app_manifest
from app_manifest.testing import write_installed_app_record
from app_manifest.testing import write_repo_file
from app_manifest.user_apps import has_user_app
from onboarding_activity.markers import Marker
from onboarding_activity.markers import mark
from onboarding_checklist.items import read_checklist_items


def _refuse_to_read_the_registry() -> bool:
    raise RegistryReadError("the registry cannot be read")


def _done_by_id(has_user_app: bool, marker_directory: Path) -> dict[str, bool]:
    return {item.id: item.is_done for item in read_checklist_items(lambda: has_user_app, marker_directory)}


def test_the_checklist_lists_the_five_items_in_order_with_their_words(tmp_path: Path) -> None:
    items = read_checklist_items(lambda: False, tmp_path / "markers")

    assert [(item.id, item.label, item.is_done) for item in items] == [
        ("tour", "Take a quick tour", False),
        ("build_app", "Build an app", False),
        ("connect_data", "Connect your data", False),
        ("phone_access", "Access Studio on mobile", False),
        ("new_chat", "Work in parallel", False),
    ]


@pytest.mark.parametrize(
    ("marker", "item_id"),
    [
        (Marker.TOUR_FINISHED, "tour"),
        (Marker.SECOND_CHAT_STARTED, "new_chat"),
        (Marker.PHONE_LAYOUT_USED, "phone_access"),
        (Marker.PERMISSION_REQUEST_FILED, "connect_data"),
    ],
)
def test_a_marker_checks_its_own_item_and_no_other(tmp_path: Path, marker: Marker, item_id: str) -> None:
    markers = tmp_path / "markers"
    mark(marker, markers)

    done = _done_by_id(False, markers)

    assert [checked for checked, is_done in done.items() if is_done] == [item_id]


def test_an_app_of_the_users_own_checks_building_an_app_and_no_marker_does(tmp_path: Path) -> None:
    markers = tmp_path / "markers"
    mark(Marker.APP_BUILD_STARTED, markers)

    assert not any(_done_by_id(False, markers).values())
    assert [checked for checked, is_done in _done_by_id(True, markers).items() if is_done] == ["build_app"]


def test_an_app_installed_from_someone_elses_repository_checks_building_an_app(tmp_path: Path) -> None:
    repo_root = tmp_path / "repo"
    write_repo_file(repo_root, "pyproject.toml", '[project]\nname = "workspace"\nversion = "0.1.0"\n')
    write_app_manifest(repo_root, "notes", 'name = "notes"\ndisplay_name = "Notes"\nicon = "icon.svg"\n', True)
    write_installed_app_record(repo_root, "notes", "notes")
    registry = write_repo_file(repo_root, "data/.state/apps.toml", "")

    def done() -> list[str]:
        items = read_checklist_items(lambda: has_user_app(repo_root, registry), tmp_path / "markers")
        return [item.id for item in items if item.is_done]

    # Installed, and not yet registered as an app a person can open.
    assert done() == []

    registry.write_text('[[apps]]\nname = "notes"\nurl = "http://localhost:8090"\n')

    assert done() == ["build_app"]


def test_every_item_done_is_every_item_checked(tmp_path: Path) -> None:
    markers = tmp_path / "markers"
    for marker in (
        Marker.TOUR_FINISHED,
        Marker.SECOND_CHAT_STARTED,
        Marker.PHONE_LAYOUT_USED,
        Marker.PERMISSION_REQUEST_FILED,
    ):
        mark(marker, markers)

    assert all(_done_by_id(True, markers).values())


def test_markers_that_cannot_be_read_leave_their_items_unchecked_and_the_list_whole(tmp_path: Path) -> None:
    not_a_directory = tmp_path / "markers"
    not_a_directory.write_text("")

    assert _done_by_id(True, not_a_directory) == {
        "tour": False,
        "build_app": True,
        "connect_data": False,
        "phone_access": False,
        "new_chat": False,
    }


def test_a_registry_that_cannot_be_read_leaves_building_an_app_unchecked_and_the_rest_as_read(
    tmp_path: Path,
) -> None:
    markers = tmp_path / "markers"
    mark(Marker.SECOND_CHAT_STARTED, markers)

    items = read_checklist_items(_refuse_to_read_the_registry, markers)

    assert {item.id: item.is_done for item in items} == {
        "tour": False,
        "build_app": False,
        "connect_data": False,
        "phone_access": False,
        "new_chat": True,
    }
