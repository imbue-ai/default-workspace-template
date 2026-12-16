"""The shell's page names the app whose first-run provider page is owed, and says whether a page may hold the avatar
at load, as the app that serves that page says in one answer."""

import html
import json
import re
from pathlib import Path
from typing import Any

import pytest
from flask.testing import FlaskClient

from imbue.app_sdk.app_testing import OWNER_IDENTITY_HEADERS
from imbue.app_sdk.identity import RequestIdentity
from imbue.system_interface.shell.first_run_provider_step import FirstRunPageApp
from imbue.system_interface.shell.first_run_provider_step import FirstRunProviderStepAnswer
from imbue.system_interface.shell.first_run_provider_step import NO_FIRST_RUN_PROVIDER_STEP_ANSWER
from imbue.system_interface.shell.first_run_provider_step import ask_first_run_provider_step
from imbue.system_interface.shell.testing import build_inventory
from imbue.system_interface.shell.testing import first_run_provider_step_app
from imbue.system_interface.shell.testing import identity_headers
from imbue.system_interface.shell.testing import registry_row_toml
from imbue.system_interface.shell.testing import shell_application
from imbue.system_interface.shell.testing import write_two_app_registry
from imbue.system_interface.testing import serve_app
from imbue.system_interface.ws_broadcaster import WebSocketBroadcaster

_STEP_PATH = "/api/first-run/provider-step"
_OWING_LABEL = "assistant-k3q9x7ab"
_META_PATTERN = re.compile(r'<meta name="system-interface-first-run-provider-app" content="([^"]*)">')
_HOLD_META_PATTERN = re.compile(r'<meta name="system-interface-avatar-hold-possible-at-load" content="([^"]*)">')


def _owing_row(url: str) -> str:
    """The row of an app that serves the first run's provider page, named for nothing the shell knows."""
    return registry_row_toml(
        "assistant", url, label=_OWING_LABEL, is_system=True, first_run_provider_step_path=_STEP_PATH
    )


def _shell_page_client(
    tmp_path: Path, broadcaster: WebSocketBroadcaster, *extra_rows: str, is_preview: bool = False
) -> FlaskClient:
    """A client of the shell over the two-app registry and ``extra_rows``, with a built page to serve."""
    inventory = build_inventory(write_two_app_registry(tmp_path, *extra_rows), broadcaster)
    static_directory = tmp_path / "static"
    static_directory.mkdir()
    (static_directory / "index.html").write_text("<html><head></head><body>the desktop</body></html>")
    return shell_application(tmp_path, inventory, broadcaster, is_preview=is_preview).test_client()


def _app_named_in(page: str) -> dict[str, Any] | None:
    """The app the page's meta tag names as owing the provider page, or None when the page carries no such tag."""
    found = _META_PATTERN.search(page)
    return None if found is None else json.loads(html.unescape(found.group(1)))


def _hold_possible_at_load_in(page: str) -> str | None:
    """What the page's tag says of a page holding the avatar at load, or None when the page carries no such tag."""
    found = _HOLD_META_PATTERN.search(page)
    return None if found is None else found.group(1)


def test_the_page_names_the_app_that_says_the_provider_page_is_owed(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    asked: list[str] = []
    with serve_app(first_run_provider_step_app({"is_pending": True}, asked, _STEP_PATH)) as served:
        client = _shell_page_client(tmp_path, broadcaster, _owing_row(served.http_url))

        response = client.get("/", headers=OWNER_IDENTITY_HEADERS)

    assert response.status_code == 200
    assert _app_named_in(response.text) == {"name": "assistant", "label": _OWING_LABEL, "url": served.http_url}
    assert asked == [_STEP_PATH]


@pytest.mark.parametrize(
    ("answer", "status"),
    [
        pytest.param({"is_pending": False}, 200, id="the page is not owed"),
        pytest.param({"is_pending": "true"}, 200, id="an answer that is no boolean"),
        pytest.param({}, 200, id="an answer that says nothing"),
        pytest.param(["is_pending"], 200, id="an answer that is no object"),
        pytest.param({"is_pending": True}, 503, id="an app that answers an error"),
    ],
)
def test_the_page_names_no_app_unless_the_app_says_the_provider_page_is_owed(
    tmp_path: Path, broadcaster: WebSocketBroadcaster, answer: Any, status: int
) -> None:
    asked: list[str] = []
    with serve_app(first_run_provider_step_app(answer, asked, _STEP_PATH, status=status)) as served:
        client = _shell_page_client(tmp_path, broadcaster, _owing_row(served.http_url))

        response = client.get("/", headers=OWNER_IDENTITY_HEADERS)

    assert response.status_code == 200
    assert _app_named_in(response.text) is None
    assert _hold_possible_at_load_in(response.text) == "false"
    assert "the desktop" in response.text
    assert asked == [_STEP_PATH]


def test_the_page_is_served_without_the_tag_when_the_app_is_not_running(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    with serve_app(first_run_provider_step_app({"is_pending": True}, [], _STEP_PATH)) as served:
        stopped_url = served.http_url
    client = _shell_page_client(tmp_path, broadcaster, _owing_row(stopped_url))

    response = client.get("/", headers=OWNER_IDENTITY_HEADERS)

    assert response.status_code == 200
    assert _app_named_in(response.text) is None
    assert _hold_possible_at_load_in(response.text) == "false"
    assert "the desktop" in response.text


def test_the_page_is_served_without_the_tag_when_the_apps_registered_url_does_not_parse(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    client = _shell_page_client(tmp_path, broadcaster, _owing_row("http://localhost:not-a-port"))

    response = client.get("/", headers=OWNER_IDENTITY_HEADERS)

    assert response.status_code == 200
    assert _app_named_in(response.text) is None
    assert "the desktop" in response.text


def test_a_page_served_to_someone_who_is_not_the_owner_names_no_app_but_says_whether_a_page_may_hold_the_avatar(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    """The provider page is the owner's, but a page of the app may hold the avatar for anybody."""
    asked: list[str] = []
    visitor = RequestIdentity(owner=False, user_id="user-visitor", email="visitor@example.com")
    answer = {"is_pending": True, "is_avatar_hold_possible_at_load": True}
    with serve_app(first_run_provider_step_app(answer, asked, _STEP_PATH)) as served:
        client = _shell_page_client(tmp_path, broadcaster, _owing_row(served.http_url))

        response = client.get("/", headers=identity_headers(visitor))

    assert response.status_code == 200
    assert _app_named_in(response.text) is None
    assert _hold_possible_at_load_in(response.text) == "true"
    assert asked == [_STEP_PATH]


def test_the_owners_page_carries_both_facts_from_one_request(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    asked: list[str] = []
    answer = {"is_pending": True, "is_avatar_hold_possible_at_load": True}
    with serve_app(first_run_provider_step_app(answer, asked, _STEP_PATH)) as served:
        client = _shell_page_client(tmp_path, broadcaster, _owing_row(served.http_url))

        response = client.get("/", headers=OWNER_IDENTITY_HEADERS)

    assert _app_named_in(response.text) == {"name": "assistant", "label": _OWING_LABEL, "url": served.http_url}
    assert _hold_possible_at_load_in(response.text) == "true"
    assert asked == [_STEP_PATH]


@pytest.mark.parametrize(
    ("answer", "expected_tag"),
    [
        pytest.param({"is_pending": False, "is_avatar_hold_possible_at_load": True}, "true", id="said yes"),
        pytest.param({"is_pending": True, "is_avatar_hold_possible_at_load": False}, "false", id="said no"),
        pytest.param({"is_pending": True}, "false", id="an app that does not know the fact"),
        pytest.param({"is_pending": True, "is_avatar_hold_possible_at_load": "true"}, "false", id="no boolean"),
        pytest.param({"is_avatar_hold_possible_at_load": True}, "true", id="an answer that says nothing of the page"),
    ],
)
def test_the_page_says_a_page_may_hold_the_avatar_at_load_only_when_the_app_says_so_as_a_boolean(
    tmp_path: Path, broadcaster: WebSocketBroadcaster, answer: dict[str, Any], expected_tag: str
) -> None:
    with serve_app(first_run_provider_step_app(answer, [], _STEP_PATH)) as served:
        client = _shell_page_client(tmp_path, broadcaster, _owing_row(served.http_url))

        response = client.get("/", headers=OWNER_IDENTITY_HEADERS)

    assert response.status_code == 200
    assert _hold_possible_at_load_in(response.text) == expected_tag


def test_no_app_is_asked_for_a_preview_shells_page(tmp_path: Path, broadcaster: WebSocketBroadcaster) -> None:
    asked: list[str] = []
    answer = {"is_pending": True, "is_avatar_hold_possible_at_load": True}
    with serve_app(first_run_provider_step_app(answer, asked, _STEP_PATH)) as served:
        client = _shell_page_client(tmp_path, broadcaster, _owing_row(served.http_url), is_preview=True)

        response = client.get("/", headers=OWNER_IDENTITY_HEADERS)

    assert _app_named_in(response.text) is None
    assert _hold_possible_at_load_in(response.text) is None
    assert asked == []


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param(OWNER_IDENTITY_HEADERS, id="the owner"),
        pytest.param(
            identity_headers(RequestIdentity(owner=False, user_id="user-visitor", email="visitor@example.com")),
            id="a visitor",
        ),
    ],
)
def test_no_app_is_asked_for_a_head_of_the_page(
    tmp_path: Path, broadcaster: WebSocketBroadcaster, headers: dict[str, str]
) -> None:
    asked: list[str] = []
    answer = {"is_pending": True, "is_avatar_hold_possible_at_load": True}
    with serve_app(first_run_provider_step_app(answer, asked, _STEP_PATH)) as served:
        client = _shell_page_client(tmp_path, broadcaster, _owing_row(served.http_url))

        response = client.head("/", headers=headers)

    assert response.status_code == 200
    assert asked == []


def test_a_workspace_whose_apps_declare_no_such_path_owes_no_page(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    inventory = build_inventory(write_two_app_registry(tmp_path), broadcaster)

    assert ask_first_run_provider_step(inventory.entries()) == NO_FIRST_RUN_PROVIDER_STEP_ANSWER


def test_the_answer_reads_both_facts_of_the_first_app_that_declares_the_path(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    asked: list[str] = []
    answer = {"is_pending": False, "is_avatar_hold_possible_at_load": True}
    with serve_app(first_run_provider_step_app(answer, asked, _STEP_PATH)) as served:
        inventory = build_inventory(write_two_app_registry(tmp_path, _owing_row(served.http_url)), broadcaster)

        read = ask_first_run_provider_step(inventory.entries())

    assert read == FirstRunProviderStepAnswer(app_owing_provider_page=None, is_avatar_hold_possible_at_load=True)
    assert asked == [_STEP_PATH]


def test_the_answer_names_the_app_that_owes_the_page(tmp_path: Path, broadcaster: WebSocketBroadcaster) -> None:
    with serve_app(first_run_provider_step_app({"is_pending": True}, [], _STEP_PATH)) as served:
        inventory = build_inventory(write_two_app_registry(tmp_path, _owing_row(served.http_url)), broadcaster)

        read = ask_first_run_provider_step(inventory.entries())

    assert read == FirstRunProviderStepAnswer(
        app_owing_provider_page=FirstRunPageApp(name="assistant", label=_OWING_LABEL, url=served.http_url),
        is_avatar_hold_possible_at_load=False,
    )
